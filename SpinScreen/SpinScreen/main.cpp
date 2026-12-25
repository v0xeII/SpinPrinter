// setup() and loop() live here (not in the .ino) so the Arduino IDE needs no code generation.
#include <Arduino.h>
#include <Preferences.h>
#include <esp_timer.h>
#include "soc/soc_caps.h"
#if defined(SPIN_MOTOR_DIAG) && SOC_PCNT_SUPPORTED
#include "driver/gpio.h"
#include "driver/pulse_cnt.h"
#endif

#include "board.h"
#include "buzzer.h"
#include "config.h"
#include "display.h"
#include "gfx.h"
#include "input.h"
#include "motor.h"
#include "ui.h"

// The Raspberry talks to the board over the chip's own USB port. Without "USB CDC On Boot" Serial is
// UART0, on GPIO 43 / 44: the screen's SCL / SDA. The screen and the link would both be dead with no
// word why, so such a build stops here instead.
#if !ARDUINO_USB_CDC_ON_BOOT
#ifdef CONFIG_IDF_TARGET_ESP32C3
#error "Arduino IDE: Tools -> USB CDC On Boot -> Enabled (arduino-cli: --fqbn esp32:esp32:esp32c3:CDCOnBoot=cdc,FlashMode=dio)"
#else
#error "Arduino IDE: Tools -> USB CDC On Boot -> Enabled (arduino-cli: --fqbn esp32:esp32:esp32s3:CDCOnBoot=cdc)"
#endif
#endif

// the UI runs in loop(); give it room (default is 8 KB)
SET_LOOP_TASK_STACK_SIZE(16 * 1024);

static Preferences prefs;
static bool haveScreen = false;
static Board board;
static char boardSig[96];  // the wiring in use, for the PINS answer
static char tftBoot[128];  // readable even if USB connected after the startup log

// which wiring to use (see board.h): your own build sets it, a release keeps what the board saved
static Board loadBoard() {
  Board mine = board_compiled(), saved;
  bool have = prefs.getBytesLength("board") == sizeof(Board) && prefs.getBytes("board", &saved, sizeof saved) == sizeof saved;
#ifdef SPIN_RELEASE
  if (have) return saved;
#endif
  if (!have || memcmp(&saved, &mine, sizeof mine) != 0) prefs.putBytes("board", &mine, sizeof mine);
  return mine;
}

static uint32_t buzzerPins(const Board& b) {
  uint32_t m = 0;
#ifdef CONFIG_IDF_TARGET_ESP32C3
  // ESP32-C3 SuperMini exposed GPIOs excluding strapping (2, 8, 9), flash (11..17), and USB (18, 19).
  const uint8_t ok[] = {0, 1, 3, 4, 5, 6, 7, 10, 20, 21};
  for (uint8_t p : ok) m |= 1u << p;
#else
  // GPIOs a buzzer may go on: 1..18 and 21 (on the Super Mini: 1..13), not in the wiring.
  // Never 0, 3, 45, 46 (they decide how the chip starts), 19 / 20 (USB), 26..37 (flash, PSRAM).
  for (int p = 1; p <= 21; p++)
    if (p != 3 && p != 19 && p != 20) m |= 1u << p;
#endif
  const uint8_t used[] = {b.tftScl, b.tftSda, b.tftRes, b.tftDc, b.tftCs, b.tftBlk, b.joyX, b.joyY, b.joySw,
                          b.step, b.dir, b.en};
  for (uint8_t p : used)
    if (p < 32) m &= ~(1u << p);
  return m;
}

static MotorConfig toMotor(const Settings& s) {
  return MotorConfig{s.stepsRev, s.micro, s.gear, s.accel, s.dirInv != 0};
}
// The Pi is on the USB cable.
// A line and its "\n" into b. A line too long for b is cut, but it always ends with "\n": without
// it the Raspberry would read it glued to the next line.
static int lineOut(char* b, size_t size, const char* line) {
  int n = snprintf(b, size - 1, "%s", line);
  if (n < 0) n = 0;
  if (n > (int)size - 2) n = (int)size - 2;
  b[n++] = '\n';
  b[n] = 0;
  return n;
}
static char rxBuf[160];  // = Line::s: a longer line is dropped, never cut
static int rxN = 0;
static bool rxJunk = false;  // this line had bytes no Pi sends: dropped

// One line at a time, whole, from the serial task only (so lines never interleave).
//
// On the chip's own USB port (HWCDC) a line goes straight into the 64-byte USB buffer here. The
// core's Serial.write() hands it to an interrupt that copies chunks into that buffer without
// checking how much fitted: when the buffer had not been picked up yet, the rest of the line was
// lost. SpinPi saw a quarter of the PONGs as "PONG SpinScreOK", and an "EV UPDATE" cut the same way
// was a press on the screen that did nothing. Here every byte waits for room instead.
#if ARDUINO_USB_MODE && ARDUINO_USB_CDC_ON_BOOT
#include "hal/usb_serial_jtag_ll.h"
static bool usbStalled = false;  // nobody picks the lines up (SpinPi stopped): drop them, do not wait

static void sendLine(const char* line) {
  char b[160];
  int n = lineOut(b, sizeof b, line);
  const uint8_t* p = (const uint8_t*)b;
  if (usbStalled && !usb_serial_jtag_ll_txfifo_writable()) return;  // a whole line, not a cut one
  uint32_t t0 = micros();
  while (n > 0) {
    if (usb_serial_jtag_ll_txfifo_writable()) {
      uint32_t w = usb_serial_jtag_ll_write_txfifo(p, n);
      usb_serial_jtag_ll_txfifo_flush();  // send it now (one USB packet)
      p += w;
      n -= (int)w;
      usbStalled = false;
      t0 = micros();
    } else if (micros() - t0 > 20000) {  // the computer takes a packet every 1 ms when it reads
      usbStalled = true;
      return;
    } else {
      delayMicroseconds(20);
    }
  }
}
#else
static void sendLine(const char* line) {
  char b[160];
  int n = lineOut(b, sizeof b, line);
  Serial.write((const uint8_t*)b, n);
}
#endif
// Lines from the UI go out through the serial task. A USB write can block for ~100 ms when the
// computer at the other end is not reading (port not opened); in the UI loop that froze the
// screen and made Spinny jump. Queued, the UI never waits: if nobody reads, lines are dropped.
static QueueHandle_t txq;
struct Line;
static void hSend(const char* line);
static void hSpin(bool on, float rpm) { motor_set(on, rpm); }
static bool backlightOk = false;
static void hBright(int pct) { backlightOk = display_backlight(pct); }
// Settings go to flash only while the motor stands still. A flash write stops the chip's cache,
// and with it the step interrupt (it is not in IRAM in the Arduino core): a turning vial jerked.
// A change made while it turns is kept here and written as soon as it stops.
static Settings pendingSave;
static bool savePending = false;
static void writeSettings(const Settings& s) {
  prefs.putFloat("rpm", s.rpm);
  prefs.putUChar("lang", s.lang);
  prefs.putUChar("bright", s.bright);
  prefs.putUShort("micro", s.micro);
  prefs.putUShort("steps", s.stepsRev);
  prefs.putFloat("accel", s.accel);
  prefs.putUChar("dir", s.dirInv);
  prefs.putFloat("gear", s.gear);
  prefs.putUChar("home", s.home);
  prefs.putUChar("axoColor", s.axoColor);
  prefs.putUChar("sleep", s.sleepMin);
  prefs.putUChar("wizard", s.wizard);
  prefs.putUChar("theme", s.theme);
  prefs.putUChar("sound", s.sound);
  prefs.putUChar("clicks", s.clicks);
  prefs.putUChar("buzz", s.buzzPin < 0 ? 255 : s.buzzPin);
}
static void hSave(const Settings& s) {  // from the UI loop only
  pendingSave = s;
  savePending = motor_rpm() != 0;
  if (!savePending) writeSettings(s);
}
static float hRpm() { return motor_rpm(); }
static double hAngle() { return motor_angle(); }
static void hCfg(const Settings& s) { motor_config(toMotor(s)); }
static void hZero() { motor_zero(); }
static void hMove(double deg, float rpm) { motor_move(deg, rpm); }

// ---- the Pi link runs in its own task so angle queries are answered within ~1 ms,
//      even while a frame is being drawn. Everything else is handed to the UI loop.
static QueueHandle_t lines;
static volatile uint32_t linesDropped = 0;  // lines lost because the UI did not drain in time
struct Line { char s[160]; };
static void hSend(const char* line) {
  Line l;
  strncpy(l.s, line, sizeof l.s);
  l.s[sizeof l.s - 1] = 0;
  if (txq) xQueueSend(txq, &l, 0);
}

#if defined(SPIN_MOTOR_DIAG) && SOC_PCNT_SUPPORTED
// Read the GPIO pads independently of the motion planner. No shaft feedback.
static pcnt_unit_handle_t stepCounter;
static esp_err_t probeStatus;
static esp_err_t startMotorProbe() {
  pcnt_unit_config_t unit = {};
  unit.low_limit = -30000;
  unit.high_limit = 30000;
  unit.flags.accum_count = 1;
  esp_err_t err = pcnt_new_unit(&unit, &stepCounter);
  if (err != ESP_OK) return err;
  pcnt_chan_config_t input = {};
  input.edge_gpio_num = board.step;
  input.level_gpio_num = -1;
  pcnt_channel_handle_t channel;
  // IDF 5.5 preserves the output already configured by motor_init.
  err = pcnt_new_channel(stepCounter, &input, &channel);
  if (err != ESP_OK) return err;
  err = pcnt_channel_set_edge_action(channel, PCNT_CHANNEL_EDGE_ACTION_INCREASE, PCNT_CHANNEL_EDGE_ACTION_HOLD);
  if (err != ESP_OK) return err;
  err = pcnt_unit_add_watch_point(stepCounter, unit.high_limit);
  if (err != ESP_OK) return err;
  err = pcnt_unit_enable(stepCounter);
  if (err != ESP_OK) return err;
  err = pcnt_unit_clear_count(stepCounter);
  if (err != ESP_OK) return err;
  err = gpio_input_enable((gpio_num_t)board.en);
  if (err != ESP_OK) return err;
  err = gpio_input_enable((gpio_num_t)board.dir);
  if (err != ESP_OK) return err;
  return pcnt_unit_start(stepCounter);
}

static void reportMotorProbe() {
  int edges = 0;
  esp_err_t err = probeStatus;
  if (err == ESP_OK) err = pcnt_unit_get_count(stepCounter, &edges);
  char out[128];
  if (err != ESP_OK) {
    snprintf(out, sizeof out, "ERR MOTORIO %s", esp_err_to_name(err));
  } else {
    snprintf(out, sizeof out, "MOTORIO us=%lld edges=%d en=%d dir=%d",
             (long long)esp_timer_get_time(), edges, gpio_get_level((gpio_num_t)board.en),
             gpio_get_level((gpio_num_t)board.dir));
#ifdef SPIN_SHORT_STEP
    strlcat(out, " short_step=1", sizeof out);
#endif
  }
  sendLine(out);
}
#endif

// a whole line from the Pi: answer the time-critical ones here, queue the rest for the UI
static void handleLine(const char* buf) {
#if defined(SPIN_MOTOR_DIAG) && SOC_PCNT_SUPPORTED
  if (!strcmp(buf, "MOTORIO")) {
    reportMotorProbe();
    return;
  }
#endif
  if (!strcmp(buf, "TFT")) {
    sendLine(tftBoot);
    return;
  }
  if (!haveScreen) {  // no UI to hand the rest to: say why
    if (!strcmp(buf, "PING")) sendLine("PONG SpinScreen " FW_VERSION);  // (SpinPi reads the version as the last word)
    else sendLine("ERR no screen: check the screen's wires (config.h)");
    return;
  }
  if (!strcmp(buf, "POS")) {  // time-critical: answer right here
    char out[64];
    snprintf(out, sizeof out, "POS %.4f %.4f %d", motor_angle(), (double)motor_rpm(), motor_at_speed() ? 1 : 0);
    sendLine(out);
    return;
  } else if (!strcmp(buf, "ZERO")) {
    motor_zero();
    sendLine("ZEROED");
    return;
  } else if (!strcmp(buf, "ENC") || !strcmp(buf, "JOY")) {  // encoder state, for wiring checks
    char out[200];
    input_debug(out, sizeof out);
    sendLine(out);
    return;
  } else if (!strncmp(buf, "SETANGLE ", 9)) {
    motor_set_angle(atof(buf + 9));
    sendLine("ANGLE");
    return;
  }
  Line l;
  strncpy(l.s, buf, sizeof l.s);
  l.s[sizeof l.s - 1] = 0;
  // A file list (FL BEGIN, up to 32 files, FL END) comes in one burst, faster than the UI takes
  // lines while it draws a frame. Wait for room rather than drop a line: the UI empties the
  // queue at least once a frame, and POS (the time-critical one) was answered above already.
  if (xQueueSend(lines, &l, pdMS_TO_TICKS(40)) != pdTRUE) {
    linesDropped++;
    sendLine("ERR screen busy: line dropped");
  }
}

static void serialTask(void*) {
  for (;;) {
    Line out;
    while (xQueueReceive(txq, &out, 0) == pdTRUE) sendLine(out.s);
    while (Serial.available()) {
      uint8_t ch = (uint8_t)Serial.read();
      if (ch == '\r') continue;
      if (ch != '\n') {
        if (ch < 0x20 && ch != '\t') rxJunk = true;
        if (rxN < (int)sizeof(rxBuf) - 1) rxBuf[rxN++] = (char)ch;
        else rxJunk = true;  // too long for the buffer: never run a cut-off command
        continue;
      }
      rxBuf[rxN] = 0;
      bool ok = !rxJunk && rxN > 0;
      rxN = 0;
      rxJunk = false;
      if (ok) handleLine(rxBuf);
    }
    vTaskDelay(1);
  }
}

void setup() {
  Serial.begin(SERIAL_BAUD);
  prefs.begin("spinscreen", false);
  Settings s;
  s.rpm = prefs.getFloat("rpm", RPM_DEFAULT);
  s.lang = prefs.getUChar("lang", 0);
  s.bright = prefs.getUChar("bright", 80);
  s.micro = prefs.getUShort("micro", MOTOR_MICROSTEPS);
#if defined(SPIN_MS_PINS_OFF) && !defined(SPIN_RELEASE)
  // Local build for a standalone TMC2209 with MS1/MS2 low. Apply once,
  // then keep any subsequent changes made in the motor menu.
  if (!prefs.getBool("msOffApplied", false)) {
    s.micro = 8;
    if (prefs.putUShort("micro", s.micro) == sizeof(uint16_t)) prefs.putBool("msOffApplied", true);
  }
#endif
  s.stepsRev = prefs.getUShort("steps", MOTOR_STEPS_PER_REV);
  s.accel = prefs.getFloat("accel", MOTOR_ACCEL_RPM_S);
  s.dirInv = prefs.getUChar("dir", 0);
  s.gear = prefs.getFloat("gear", MOTOR_GEAR);
  s.home = HOME_CARD;  // Axolotl/Spinny disabled: always use Card home
  s.axoColor = prefs.getUChar("axoColor", 0);
  s.sleepMin = prefs.getUChar("sleep", 5);
  // setup wizard disabled: always boot straight to the main menu
  s.wizard = 1;
  s.theme = prefs.getUChar("theme", 0);
  s.sound = prefs.getUChar("sound", SOUND_QUIET);
  s.clicks = prefs.getUChar("clicks", 0);
  int buzz = prefs.getUChar("buzz", PIN_BUZZER < 0 ? 255 : PIN_BUZZER);
  // flash can hold anything after a bad write or an older firmware: bring every value into range
  if (!(s.rpm >= RPM_MIN && s.rpm <= RPM_MAX)) s.rpm = RPM_DEFAULT;
  if (s.lang > 1) s.lang = 0;
  if (s.bright < 10 || s.bright > 100) s.bright = 80;
  // TMC2209 on STEP/DIR (MS1 / MS2 jumpers) knows 1/8, 1/16, 1/32 and 1/64 only
  if (s.micro != 8 && s.micro != 16 && s.micro != 32 && s.micro != 64) s.micro = MOTOR_MICROSTEPS;
  if (s.stepsRev != 200 && s.stepsRev != 400) s.stepsRev = MOTOR_STEPS_PER_REV;
  if (!(s.accel >= 1 && s.accel <= 60)) s.accel = MOTOR_ACCEL_RPM_S;
  if (!(s.gear >= 0.1f && s.gear <= 50.f)) s.gear = MOTOR_GEAR;
  s.dirInv = s.dirInv ? 1 : 0;
  if (s.axoColor > 5) s.axoColor = 0;
  if (s.sleepMin != 0 && s.sleepMin != 1 && s.sleepMin != 5 && s.sleepMin != 15 && s.sleepMin != 30) s.sleepMin = 5;
  s.wizard = s.wizard ? 1 : 0;
  s.theme = s.theme ? 1 : 0;
  if (s.sound > SOUND_LOUD) s.sound = SOUND_QUIET;
  s.clicks = s.clicks ? 1 : 0;

  board = loadBoard();
  board_sig(board, boardSig, sizeof boardSig);
  // the buzzer only on a pin nothing else uses (a wiring changed since: no buzzer, rather than
  // a tone on the motor driver's pins)
  uint32_t freePins = buzzerPins(board);
  s.buzzPin = (buzz < 32 && (freePins & (1u << buzz))) ? buzz : -1;
  buzzer_init();
  buzzer_pin(s.buzzPin);
  motor_init(toMotor(s), board.step, board.dir, board.en == 255 ? -1 : board.en);
#if defined(SPIN_MOTOR_DIAG) && SOC_PCNT_SUPPORTED
  probeStatus = startMotorProbe();
#endif
  input_init(board);
  lines = xQueueCreate(48, sizeof(Line));
  txq = xQueueCreate(24, sizeof(Line));
  haveScreen = display_init(board);
  if (haveScreen) {
    UiHal hal{hSend, hSpin, hBright, hSave, hRpm, hAngle, hCfg, hZero, hMove, boardSig, buzzer_play, buzzer_pin, freePins};
    ui_init(hal, s, millis());
  }
  // SPI is write-only. Report the actual board settings and local PWM status, not panel detection.
  snprintf(tftBoot, sizeof tftBoot, "TFT boot SCL=%u SDA=%u RES=%u DC=%u CS=%u BLK=%d SPI=%uMHz mode=%u brightness=%u%% PWM=%s",
           board.tftScl, board.tftSda, board.tftRes, board.tftDc, board.tftCs,
           board.tftBlk == 255 ? -1 : board.tftBlk,
           board.spiMhz, board.spiMode, s.bright, !haveScreen ? "off" : backlightOk ? "ok" : "failed");
#ifdef TFT_ILI9341
  hSend(haveScreen ? "READY SpinScreen " FW_VERSION " ili9341_240x320 320x240 encoder"
                   : "READY SpinScreen " FW_VERSION " ili9341_240x320 320x240 encoder noscreen");
#else
  hSend(haveScreen ? "READY SpinScreen " FW_VERSION " st7789_240x320 320x240 encoder"
                   : "READY SpinScreen " FW_VERSION " st7789_240x320 320x240 encoder noscreen");
#endif
  hSend(tftBoot);
  // the serial task runs either way: without a screen the Pi still hears why
  xTaskCreatePinnedToCore(serialTask, "serial", 6144, nullptr, 5, nullptr, 0);
}

void loop() {
  if (!haveScreen) {  // no RAM, or the SPI did not start: keep saying so
    static uint32_t lastSay = 0;
    if (millis() - lastSay > 3000) {
      lastSay = millis();
      hSend("ERR display init failed: check the screen's wires (config.h)");
    }
    delay(20);
    return;
  }
  if (savePending && motor_rpm() == 0) {  // the motor has stopped: the settings changed meanwhile
    savePending = false;
    writeSettings(pendingSave);
  }
  Line l;
  while (xQueueReceive(lines, &l, 0) == pdTRUE) ui_line(l.s, millis());
  bool pressed = false;
  for (Key k; (k = input_poll(millis())) != K_NONE;) {
    ui_key(k, millis());
    pressed = true;
  }

  // Frame pacing on an exact microsecond grid: every frame is the same distance apart, and the
  // animation time is the planned frame time, so motion is perfectly even (millisecond pacing
  // alternates 16 and 17 ms, which the eye sees as a slight shimmer).
  //  * the UI asks for 60 fps, or 30 when the screen is completely still;
  //  * if this board cannot draw a frame in time, it settles on a steady 30 fps instead of
  //    stuttering between the two (and goes back to 60 when frames are cheap again).
  static uint64_t nextUs = 0;
  static int wantFps = 60, capFps = 60;
  static float workMs = 8;
  uint64_t t = esp_timer_get_time();
  if (nextUs == 0) nextUs = t;
  if (pressed && nextUs > t + 16667) nextUs = t;  // calm 30 fps: answer a key press right away
  if (t < nextUs) {
    uint32_t left = (uint32_t)(nextUs - t);
    if (left > 1500) {  // plenty of time: let the CPU sleep a tick
      delay(1);
      return;
    }
    delayMicroseconds(left);
    t = nextUs;
  }
#ifdef CONFIG_IDF_TARGET_ESP32C3
  else {
    taskYIELD();  // single-core C3: let serialTask run without burning a 1 ms tick
  }
#endif
  int fps = wantFps < capFps ? wantFps : capFps;
  uint32_t period = 1000000u / fps;
  uint64_t frameT = nextUs;
  if (t > nextUs + period) frameT = t;  // fell far behind (e.g. flash write): start a new grid
  nextUs = frameT + period;

  uint32_t t0 = micros();
  Canvas c(display_width(), display_height(), display_buffer());
  wantFps = ui_frame(c, (uint32_t)(frameT / 1000), (frameT % 1000) / 1000.f);
  uint32_t t1 = micros();
  uint32_t bytes = display_push();
  uint32_t t2 = micros();
  workMs += ((t2 - t0) / 1000.f - workMs) * 0.05f;
  // 60 needs the work done in 16.7 ms. The way back to 60 is close enough that a page slide
  // (a short burst of heavy frames) does not leave a 320x240 screen stuck at 30 for good.
#ifdef CONFIG_IDF_TARGET_ESP32C3
  if (capFps == 60 && workMs > 18.f) capFps = 30;
  else if (capFps == 30 && workMs < 15.f) capFps = 60;
#else
  if (capFps == 60 && workMs > 16.f) capFps = 30;
  else if (capFps == 30 && workMs < 14.f) capFps = 60;
#endif
  ui_stats((t2 - t0) / 1000.f, bytes / 1024.f, (t1 - t0) / 1000.f, capFps);
}
