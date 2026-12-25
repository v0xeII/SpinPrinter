// Stepper driver with a 10 MHz hardware timer.
// Every STEP edge is scheduled by the timer interrupt with a fractional (16.16) period
// accumulator, so the average speed is exact (no rounding to whole Hz) and every step is
// counted: the Raspberry Pi can ask for the precise vial angle and keep the video in sync.
#ifdef ARDUINO
#include "motor.h"
#include "step_clock.h"

#include <Arduino.h>

#include "config.h"
#include "driver/gptimer.h"
#include "esp_timer.h"
#include "soc/gpio_reg.h"

static const uint32_t TICK_HZ = 10000000;  // timer resolution: 0.1 µs
// The fastest step rate asked of the driver (two timer interrupts a step). A speed that needs more
// (a big gear with fine microsteps) is turned at this rate, and motor_rpm() says so honestly.
static const float MAX_STEP_HZ = 80000.f;
static gptimer_handle_t gpt;
static esp_timer_handle_t rampTimer;

static volatile uint64_t halfFP = 0;  // half step period in ticks, 16.16 fixed point; 0 = idle
// signed step counter (direction applied). 64 bits: 32 overflowed after ~9 h of turning at
// 1/64 microsteps with a 10:1 gear, and the angle the Raspberry syncs to jumped. 64 bits are not
// atomic on this core, so every read and write outside the interrupt takes the lock.
static volatile int64_t steps = 0;
static volatile int dirSign = 1;
static StepClock stepClock;
static portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;
static bool level = false;
#ifdef SPIN_SHORT_STEP
// Extra falling edge between two ordinary timer slices. Keep the logical
// phase intact so shortening STEP never changes the rising edge frequency.
static uint64_t resumeAt = 0;
static constexpr uint32_t PULSE_TICKS = TICK_HZ / 40000;  // 25 us
#endif
static volatile bool moving = false, hitTarget = false;  // motor_move(): stop exactly on a step count
// Remaining physical pulses are independent of ZERO/SETANGLE and direction.
static volatile int64_t moveLeft = 0;

static MotorConfig C;
static volatile float target = 0, current = 0;
static volatile bool wantOn = false;
static bool dirState = false;  // current DIR pin level

// pins from the board's wiring (board.h); STEP is toggled by writing the GPIO set / clear register straight from the
// timer interrupt (GPIO 0..31 and 32..48 have a register each)
static int pinStep = 1, pinDir = 2, pinEn = -1;
static DRAM_ATTR uint32_t stepSet, stepClr, stepMask;
static inline void stepPin(bool on) { REG_WRITE(on ? stepSet : stepClr, stepMask); }
// driver enable (LOW = on); en -1: no pin, the driver's EN is tied to GND
static inline void enPin(int lvl) {
  if (pinEn >= 0) digitalWrite(pinEn, lvl);
}

// halfFP is 64 bits on a 32-bit core: written by the ramp task and read in the step interrupt, it
// could be read half old, half new (a wild step period for one step). Both sides take the lock.
static void setHalf(uint64_t h) {
  portENTER_CRITICAL(&mux);
  // The final edge can arrive while ramp() is computing a new period.
  halfFP = hitTarget ? 0 : h;
  portEXIT_CRITICAL(&mux);
}

static bool IRAM_ATTR onAlarm(gptimer_handle_t t, const gptimer_alarm_event_data_t* e, void*) {
  gptimer_alarm_config_t a = {};
#ifdef SPIN_SHORT_STEP
  if (resumeAt) {
    stepPin(false);
    a.alarm_count = resumeAt;
    resumeAt = 0;
    // Never replay missed edges in a tight burst after a late interrupt.
    if (a.alarm_count < e->count_value + PULSE_TICKS)
      a.alarm_count = e->count_value + PULSE_TICKS;
    gptimer_set_alarm_action(t, &a);
    return false;
  }
#endif
  portENTER_CRITICAL_ISR(&mux);
  uint64_t h = halfFP;
  portEXIT_CRITICAL_ISR(&mux);
  uint32_t ticks;
  bool edge = stepClock.advance(h, ticks);
  if (h == 0) {
    if (level) { stepPin(false); level = false; }
  } else if (edge) {
    level = !level;
    stepPin(level);
    if (level) {
      portENTER_CRITICAL_ISR(&mux);
      steps += dirSign;
      if (moving && --moveLeft == 0) {
        halfFP = 0;
        moving = false;
        hitTarget = true;
      }
      portEXIT_CRITICAL_ISR(&mux);
    }
  }
  a.alarm_count = e->alarm_value + ticks;
#ifdef SPIN_SHORT_STEP
  if (a.alarm_count <= e->count_value) a.alarm_count = e->count_value + ticks;
  if (edge && level && a.alarm_count >= e->count_value + 2 * PULSE_TICKS) {
    resumeAt = a.alarm_count;
    a.alarm_count = e->count_value + PULSE_TICKS;
  }
#endif
  gptimer_set_alarm_action(t, &a);
  return false;
}

static float microPerVialRev() { return C.stepsPerRev * C.microsteps * C.gear; }
// the fastest the vial can turn with this driver setup, rpm
static float maxRpm() { return MAX_STEP_HZ * 60.f / microPerVialRev(); }
// what the motor really goes to: the wanted speed, within what the step rate allows
static float effTarget() {
  float m = maxRpm();
  return target > m ? m : target;
}
static int64_t stepsNow() {
  portENTER_CRITICAL(&mux);
  int64_t s = steps;
  portEXIT_CRITICAL(&mux);
  return s;
}

// 5 ms: ramp the speed, handle direction changes and the driver enable pin
static void ramp(void*) {
  if (hitTarget) {
    hitTarget = false;
    wantOn = false;
    current = 0;
  }
  bool wantDir = C.dirInvert;
  float tgt = wantOn ? effTarget() : 0;
#ifdef SPIN_SHORT_STEP
  // Give the driver 25 ms to energize before starting the speed ramp.
  // A stop during this interval cancels the pending start.
  static unsigned enabledTicks = 0;
  if (!wantOn && current == 0) enabledTicks = 0;
  if (wantOn && current == 0 && wantDir == dirState && enabledTicks < 5) {
    enPin(LOW);
    ++enabledTicks;
    setHalf(0);
    return;
  }
#endif
  if (moving) {  // brake in time to land on the target step
    portENTER_CRITICAL(&mux);
    int64_t left = moveLeft;
    portEXIT_CRITICAL(&mux);
    float remaining = (float)left;
    float aSteps = C.accel / 60.f * microPerVialRev();
    float vMax = sqrtf(2.f * aSteps * remaining) / microPerVialRev() * 60.f;
    if (vMax < 0.3f) vMax = 0.3f;
    if (tgt > vMax) tgt = vMax;
  }
  if (wantDir != dirState) tgt = 0;  // slow down, flip, speed up again
  float a = C.accel * 0.005f;
  float d = tgt - current;
  float cur = current + (d > a ? a : (d < -a ? -a : d));
  if (cur < 0.0005f) cur = 0;
  current = cur;
  if (cur == 0 && wantDir != dirState) {
    dirState = wantDir;
    digitalWrite(pinDir, dirState ? HIGH : LOW);
    dirSign = dirState ? -1 : 1;
  }
  float stepHz = cur / 60.f * microPerVialRev();
  if (stepHz < 1.f) {
    setHalf(0);
    if (!wantOn && cur == 0) enPin(HIGH);  // driver off: cool and silent
    return;
  }
  enPin(LOW);
  if (stepHz > MAX_STEP_HZ) stepHz = MAX_STEP_HZ;
  double half = (double)TICK_HZ / (2.0 * stepHz);
  setHalf((uint64_t)(half * 65536.0));
}

void motor_init(const MotorConfig& cfg, int step, int dir, int en) {
  C = cfg;
  pinStep = step;
  pinDir = dir;
  pinEn = en;
#ifdef GPIO_OUT1_W1TS_REG
  stepSet = step < 32 ? GPIO_OUT_W1TS_REG : GPIO_OUT1_W1TS_REG;
  stepClr = step < 32 ? GPIO_OUT_W1TC_REG : GPIO_OUT1_W1TC_REG;
#else
  stepSet = GPIO_OUT_W1TS_REG;
  stepClr = GPIO_OUT_W1TC_REG;
#endif
  stepMask = 1u << (step & 31);
  if (pinEn >= 0) pinMode(pinEn, OUTPUT);
  enPin(HIGH);
  pinMode(pinDir, OUTPUT);
  dirState = C.dirInvert;
  dirSign = dirState ? -1 : 1;
  digitalWrite(pinDir, dirState ? HIGH : LOW);
  pinMode(pinStep, OUTPUT);
  digitalWrite(pinStep, LOW);

  gptimer_config_t tc = {};
  tc.clk_src = GPTIMER_CLK_SRC_DEFAULT;
  tc.direction = GPTIMER_COUNT_UP;
  tc.resolution_hz = TICK_HZ;
  gptimer_new_timer(&tc, &gpt);
  gptimer_event_callbacks_t cb = {};
  cb.on_alarm = onAlarm;
  gptimer_register_event_callbacks(gpt, &cb, nullptr);
  gptimer_alarm_config_t a = {};
  a.alarm_count = 2000;
  gptimer_set_alarm_action(gpt, &a);
  gptimer_enable(gpt);
  gptimer_start(gpt);

  esp_timer_create_args_t args = {};
  args.callback = ramp;
  args.name = "ramp";
  esp_timer_create(&args, &rampTimer);
  esp_timer_start_periodic(rampTimer, 5000);
}

void motor_config(const MotorConfig& cfg) {
  // keep the angle continuous when the step resolution changes
  double ang = motor_angle();
  portENTER_CRITICAL(&mux);
  C = cfg;
  steps = (int64_t)llround(ang / 360.0 * microPerVialRev());
  portEXIT_CRITICAL(&mux);
}

void motor_set(bool on, float rpm) {
  portENTER_CRITICAL(&mux);
  moving = false;
  hitTarget = false;
  target = rpm;
  wantOn = on;
  portEXIT_CRITICAL(&mux);
}

void motor_move(double deg, float rpm) {
  int64_t n = llround(fabs(deg) / 360.0 * microPerVialRev());
  // nothing to turn (0°, or less than half a microstep): a target already reached would never be
  // hit again, and the motor would turn on for good
  if (n == 0) return;
  portENTER_CRITICAL(&mux);
  moveLeft = n;
  moving = true;
  hitTarget = false;
  target = rpm;
  wantOn = true;
  portEXIT_CRITICAL(&mux);
}
bool motor_moving() { return moving; }
float motor_rpm() { return current; }
bool motor_at_speed() { return wantOn && !moving && fabsf(current - effTarget()) < 1e-4f; }
double motor_angle() { return (double)stepsNow() * 360.0 / microPerVialRev(); }
void motor_set_angle(double deg) {
  portENTER_CRITICAL(&mux);
  steps = (int64_t)llround(deg / 360.0 * microPerVialRev());
  portEXIT_CRITICAL(&mux);
}

void motor_zero() {
  portENTER_CRITICAL(&mux);
  steps = 0;
  portEXIT_CRITICAL(&mux);
}
#endif
