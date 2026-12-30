// setup() and loop() live here (not in the .ino) so the Arduino IDE needs no code generation.
#include <Arduino.h>
#include <Preferences.h>
#include <esp_timer.h>

#include "board.h"
#include "buzzer.h"
#include "config.h"
#include "display.h"
#include "gfx.h"
#include "input.h"
#include "motor.h"
#include "ui.h"
#include "usb_identity.h"
#include "usb_tx.h"
#include "station.h"
#include "setup_portal.h"
#include "web_link.h"

// The Raspberry talks to the board over the chip's own USB Serial/JTAG port.
#if !ARDUINO_USB_CDC_ON_BOOT
#error "Arduino IDE: Tools -> USB CDC On Boot -> Enabled (arduino-cli: --fqbn esp32:esp32:esp32c3:CDCOnBoot=cdc,FlashMode=dio)"
#endif

// the UI runs in loop(); give it room (default is 8 KB)
SET_LOOP_TASK_STACK_SIZE(16 * 1024);

static Preferences prefs;
static bool haveScreen = false;
static bool wiringSaved = false;
static Board board;
static char boardSig[96];  // the wiring in use, for the PINS answer
static char tftBoot[128];  // readable even if USB connected after the startup log

// which wiring to use (see board.h): your own build sets it, a release keeps what the board saved
static Board loadBoard() {
  Board saved;
  bool have = prefs.getBytesLength("board") == sizeof(Board) && prefs.getBytes("board", &saved, sizeof saved) == sizeof saved;
  Board mine = board_for_boot(have ? &saved : nullptr);
  wiringSaved = (have && !memcmp(&saved, &mine, sizeof mine)) || prefs.putBytes("board", &mine, sizeof mine) == sizeof mine;
  if (!wiringSaved) Serial.println("ERR wiring not saved");
  return mine;
}

static uint32_t buzzerPins(const Board& b) {
  uint32_t m = 0;
  // ESP32-C3 SuperMini exposed GPIOs excluding strapping (2, 8, 9), flash (11..17), and USB (18, 19).
  const uint8_t ok[] = {0, 1, 3, 4, 5, 6, 7, 10, 20, 21};
  for (uint8_t p : ok) m |= 1u << p;
  const uint8_t used[] = {b.tftScl, b.tftSda, b.tftRes, b.tftDc, b.tftCs, b.tftBlk, b.joyX, b.joyY, b.joySw,
                          b.step, b.dir, b.en};
  for (uint8_t p : used)
    if (p < 32) m &= ~(1u << p);
  return m;
}

static MotorConfig toMotor(const Settings& s) {
  return MotorConfig{s.stepsRev, s.micro, s.gear, s.accel, s.dirInv != 0};
}
static char rxBuf[160];  // = Line::s: a longer line is dropped, never cut
static int rxN = 0;
static bool rxJunk = false;  // this line had bytes no Pi sends: dropped

static PrinterWeb printerWeb(sendLine);
bool portal_forward(int fd, const char* data, size_t length) {
  return printerWeb.forward(fd, data, length);
}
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
  prefs.putBool("reverseDial", s.reverseDial);
  prefs.putBool("immediate", s.immediate);
}
static void hSave(const Settings& s) {  // from the UI loop only
  input_config(s);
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
  if (queueStop(line)) return;
  Line l;
  strncpy(l.s, line, sizeof l.s);
  l.s[sizeof l.s - 1] = 0;
  if (txq) xQueueSend(txq, &l, 0);
}

// a whole line from the Pi: answer the time-critical ones here, queue the rest for the UI
static void handleLine(const char* buf) {
  if (!strncmp(buf, "WEB ", 4)) { printerWeb.receive(buf, millis()); return; }
  if (!strcmp(buf, "TFT")) {
    sendLine(tftBoot);
    return;
  }
  // A release can preserve custom pins only if this exact map reached NVS.
  if ((!wiringSaved || !haveScreen) && !strcmp(buf, "PINS")) {
    char line[120];
    snprintf(line, sizeof line, "SPINPINS %s%s", boardSig, wiringSaved ? " nvs" : "");
    sendLine(line);
    sendLine("SPINBUILD " SPIN_BUILD);
    return;
  }
  if (!haveScreen) {  // no UI to hand the rest to: say why
    if (!strcmp(buf, "PING")) sendLine(USB_PONG FW_VERSION);  // (the controller reads the version as the last word)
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
    pollStop();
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
    const auto link = station_link();
    printerWeb.tick(millis(), link != LinkMode::Offline, motor_rpm() > 0 || motor_moving(),
                    link == LinkMode::AccessPoint ? 0 : 80);
    vTaskDelay(1);
  }
}

void setup() {
  Serial.setRxBufferSize(2048);
  Serial.begin(SERIAL_BAUD);
  prefs.begin(BOARD_NVS, false);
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
  // Keep the previous settings across firmware changes. The UI always uses the print card.
  s.home = prefs.getUChar("home", HOME_CARD);
  s.axoColor = prefs.getUChar("axoColor", 0);
  s.sleepMin = prefs.getUChar("sleep", 5);
  // setup wizard disabled: always boot straight to the main menu
  s.wizard = 1;
  s.theme = prefs.getUChar("theme", 0);
  s.sound = prefs.getUChar("sound", SOUND_QUIET);
  s.clicks = prefs.getUChar("clicks", 0);
  s.reverseDial = prefs.getBool("reverseDial", false);
  s.immediate = prefs.getBool("immediate", false);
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
  bool listen = panelCanListen(board.step, freePins, s.buzzPin);
  if (listen) freePins &= ~(1u << PANEL_SYNC_PIN);
  portal_board(board, s.buzzPin);
  buzzer_init();
  buzzer_pin(s.buzzPin);
  motor_init(toMotor(s), board.step, board.dir, board.en == 255 ? -1 : board.en);
  input_config(s);
  input_init(board);
  lines = xQueueCreate(48, sizeof(Line));
  txq = xQueueCreate(24, sizeof(Line));
  haveScreen = display_init(board, listen ? PANEL_SYNC_PIN : -1);
  if (haveScreen) {
    UiHal hal{hSend, hSpin, hBright, hSave, hRpm, hAngle, hCfg, hZero, hMove, boardSig, buzzer_play, buzzer_pin, freePins, motor_moving};
    hal.scanWifi = station_scan;
    hal.joinWifi = station_join;
    hal.shareWifi = station_share;
    hal.pressed = input_pressed;
    hal.board = &board;
    ui_init(hal, s, millis());
  }
  snprintf(tftBoot, sizeof tftBoot, "TFT boot SCL=%u SDA=%u RES=%u DC=%u CS=%u BLK=%d SPI=%uMHz mode=%u brightness=%u%% PWM=%s sync=%s",
           board.tftScl, board.tftSda, board.tftRes, board.tftDc, board.tftCs,
           board.tftBlk == 255 ? -1 : board.tftBlk,
           board.spiMhz, board.spiMode, s.bright, !haveScreen ? "off" : backlightOk ? "ok" : "failed", display_sync_name());
  hSend(haveScreen ? USB_GREETING FW_VERSION " ili9341_240x320 320x240 encoder"
                   : USB_GREETING FW_VERSION " ili9341_240x320 320x240 encoder noscreen");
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
  station_tick(printerWeb.available());
  bool pressed = false;
  for (Key k; (k = input_poll(millis())) != K_NONE;) {
    ui_key(k, millis());
    pressed = true;
  }

  // Full rate while moving, half rate when still or under sustained load.
  // Use the physical refresh period when available, otherwise a 60 Hz timer.
  static uint64_t nextUs = 0;
  static int wantFps = 60, capFps = 60;
  static float workMs = 8;
  const PanelClock& panel = display_clock();
  uint32_t baseUs = panel.period ? panel.period : 16667u;
  uint64_t t = esp_timer_get_time();
  if (nextUs == 0) nextUs = t;
  if (pressed && nextUs > t + baseUs) nextUs = t;
  if (t < nextUs) {
    uint32_t left = (uint32_t)(nextUs - t);
    if (left > 1500) {  // plenty of time: let the CPU sleep a tick
      delay(1);
      return;
    }
    delayMicroseconds(left);
    t = nextUs;
  } else {
    taskYIELD();  // single-core C3: let serialTask run without burning a 1 ms tick
  }
  int fps = wantFps < capFps ? wantFps : capFps;
  uint32_t period = fps == 30 ? baseUs * 2 : baseUs;
  uint64_t frameT = nextUs;
  if (t > nextUs + 3000) frameT = t;
  nextUs = frameT + period;

  uint32_t t0 = micros();
  Canvas c(display_width(), display_height(), display_buffer());
  static uint32_t bytes, pushTime, firstUs, startUs;
  static bool painted;
  startUs = t0;
  painted = false;
  firstUs = bytes = pushTime = 0;
  wantFps = ui_frame(c, (uint32_t)(frameT / 1000), (frameT % 1000) / 1000.f, DISPLAY_ROWS, [](int y) {
    painted = true;
    uint32_t t = micros();
    bytes += display_push(y);
    if (!firstUs && display_clock().waitUs) firstUs = t - startUs;
    pushTime += micros() - t;
  }, !display_refresh_due());
  if (!painted) return;  // only real draws count towards the 30/60 fps cap
  uint32_t t2 = micros();
  // DMA and drawing overlap. Waiting for the scan boundary is idle time.
  uint32_t busy = t2 - t0 - panel.waitUs;
  uint32_t wire = bytes * 8 / board.spiMhz;
  workMs += ((wire > busy ? wire : busy) / 1000.f - workMs) * 0.08f;
  if (capFps == 60 && workMs > baseUs * .00105f) capFps = 30;
  else if (capFps == 30 && workMs < baseUs * .00085f) capFps = 60;
  if (panel.period && panel.waitUs && !panel.misses) {
    uint32_t lead = firstUs + 1000;
    if (lead > baseUs / 2) lead = baseUs / 2;
    nextUs = esp_timer_get_time() + panel.nextDelay(t2, capFps == 30 || wantFps == 30, lead);
  }
  ui_stats((t2 - t0) / 1000.f, bytes / 1024.f, (t2 - t0 - pushTime) / 1000.f, capFps);
}
