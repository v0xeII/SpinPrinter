#ifdef ARDUINO
#include <Arduino.h>
#include <esp_timer.h>
#include "input.h"
#include "dial.h"
#include "soc/gpio_reg.h"

static_assert(ENC_EDGES == 2 || ENC_EDGES == 4 || ENC_EDGES == 8, "Use 2, 4, or 8 transitions per step");
static constexpr int64_t SW_DEBOUNCE_US = 20000;  // 20 ms
static constexpr int64_t SW_SYNC_US = 25000;      // 25 ms
static constexpr int64_t SW_DOUBLE_US = 320000;   // 320 ms
static constexpr int64_t SW_HOLD_US = 800000;     // 800 ms

static DRAM_ATTR int clkPin, dtPin, swPin;
static DRAM_ATTR Dial dial;
static portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;
static volatile DRAM_ATTR int pending = 0;
static volatile DRAM_ATTR bool swDown = false, swHoldFired = false;
static volatile DRAM_ATTR int swClicks = 0;
static volatile DRAM_ATTR int64_t swLastUs = 0, swDownUs = 0, swUpUs = 0;
static uint32_t lastStepMs = 0;

static inline uint8_t IRAM_ATTR readPinFast(int pin) {
#ifdef GPIO_IN1_REG
  if (pin >= 32) return (REG_READ(GPIO_IN1_REG) >> (pin - 32)) & 1u;
#endif
  return (REG_READ(GPIO_IN_REG) >> pin) & 1u;
}

static inline uint8_t IRAM_ATTR readAB() {
  return (readPinFast(clkPin) << 1) | readPinFast(dtPin);
}

static inline void IRAM_ATTR swTransition(bool pressed, int64_t nowUs) {
  if (pressed && !swDown) {
    swDown = true;
    swDownUs = nowUs;
    swLastUs = nowUs;
    swHoldFired = false;
    swClicks = swClicks + 1;
  } else if (!pressed && swDown) {
    swDown = false;
    swUpUs = nowUs;
    swLastUs = nowUs;
    if (swHoldFired) swClicks = 0;
  }
}

// Capture edges even while a frame is being transferred to the display.
static void IRAM_ATTR onEdge() {
  portENTER_CRITICAL_ISR(&mux);
  int delta = dial.edge(readAB(), ENC_EDGES);
  if (ENC_REVERSE) delta = -delta;
  if (pending + delta >= -32 && pending + delta <= 32) pending = pending + delta;
  portEXIT_CRITICAL_ISR(&mux);
}

// Capture fast button clicks/double-clicks between display frames.
static void IRAM_ATTR onSwEdge() {
  portENTER_CRITICAL_ISR(&mux);
  int64_t nowUs = esp_timer_get_time();
  bool pressed = readPinFast(swPin) == 0;
  if (pressed != swDown && (nowUs - swLastUs) >= SW_DEBOUNCE_US) {
    swTransition(pressed, nowUs);
  }
  portEXIT_CRITICAL_ISR(&mux);
}

void input_init(const Board& b) {
  clkPin = b.joyX;
  dtPin = b.joyY;
  swPin = b.joySw;
  pinMode(clkPin, INPUT_PULLUP);
  pinMode(dtPin, INPUT_PULLUP);
  pinMode(swPin, INPUT_PULLUP);
  dial.prev = readAB();
  int64_t nowUs = esp_timer_get_time();
  swDown = readPinFast(swPin) == 0;
  swHoldFired = swDown;
  swClicks = 0;
  swLastUs = swDownUs = swUpUs = nowUs;
  attachInterrupt(digitalPinToInterrupt(clkPin), onEdge, CHANGE);
  attachInterrupt(digitalPinToInterrupt(dtPin), onEdge, CHANGE);
  attachInterrupt(digitalPinToInterrupt(swPin), onSwEdge, CHANGE);
}

Key input_poll(uint32_t now) {
  int64_t nowUs = esp_timer_get_time();
  Key key = K_NONE;
  portENTER_CRITICAL(&mux);
  bool curPressed = readPinFast(swPin) == 0;
  if (curPressed != swDown && (nowUs - swLastUs) >= SW_SYNC_US) {
    swTransition(curPressed, nowUs);
  }
  if (swClicks >= 2) {
    swClicks = 0;
    swHoldFired = true;
    pending = 0;
    key = K_BACK;
  } else if (swDown && !swHoldFired && (nowUs - swDownUs) >= SW_HOLD_US) {
    swHoldFired = true;
    swClicks = 0;
    pending = 0;
    key = K_BACK;
  } else if (!swDown && swClicks == 1 && swHoldFired) {
    swClicks = 0;
  } else if (!swDown && swClicks == 1 && (nowUs - swUpUs) >= SW_DOUBLE_US) {
    swClicks = 0;
    key = K_OK;
  } else if (swDown) {
    pending = 0;
  } else if (!swDown && swClicks == 1 && pending != 0) {
    swClicks = 0;
    key = K_OK;
  } else if (pending != 0) {
    if (now - lastStepMs >= 45) {
      key = pending > 0 ? K_DOWN : K_UP;
      pending = 0;
      lastStepMs = now;
    } else {
      pending = 0;
    }
  }
  portEXIT_CRITICAL(&mux);
  return key;
}

void input_debug(char* out, int n) {
  snprintf(out, n, "ENC CLK%d=%d DT%d=%d SW%d=%d", clkPin, digitalRead(clkPin),
           dtPin, digitalRead(dtPin), swPin, digitalRead(swPin));
}
#endif
