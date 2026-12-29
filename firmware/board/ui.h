// Printer UI: screens, menus, animations. Portable (ESP32 + PC simulator).
#pragma once
#include <stdint.h>

#include "gfx.h"

enum Home { HOME_CARD, HOME_AXO, HOME_COUNT };

enum Key { K_NONE, K_UP, K_DOWN, K_OK, K_BACK };

struct Settings {
  float rpm;      // vial speed
  int lang;       // 0 = русский, 1 = English
  int bright;     // 10..100 %
  int micro;      // driver microsteps
  int stepsRev;   // motor full steps per revolution
  float accel;    // rpm per second
  int dirInv;     // 1 = counter-clockwise
  float gear;     // motor turns per vial turn
  int home;       // legacy NVS fields, ignored by the current UI
  int axoColor;
  int sleepMin = 5;  // backlight off after this many idle minutes (0 = never)
  int wizard = 1;    // retained for older settings
  int theme = 0;     // 0 = dark, 1 = light
  int sound = 1;     // buzzer.h SOUND_OFF / SOUND_QUIET / SOUND_LOUD
  int clicks = 0;    // 1 = a soft tick on every button
  int buzzPin = -1;  // the buzzer's GPIO, -1 = none
  bool reverseDial = false;  // relative to the installed wiring
  bool immediate = false;    // single click on release, hold for Back
};

// What the UI needs from the hardware. main.cpp fills this in; the simulator fakes it.
struct Board;
struct UiHal {
  void (*send)(const char* line);          // one line to the Raspberry Pi
  void (*spin)(bool on, float rpm);        // motor on/off + target speed
  void (*brightness)(int pct);             // backlight
  void (*save)(const Settings& s);         // persist settings
  float (*motorRpm)();                     // current (ramping) speed
  double (*motorAngle)();                  // vial angle, degrees
  void (*motorConfig)(const Settings& s);  // steps / microsteps / ramp / direction changed
  void (*motorZero)();
  void (*motorMove)(double deg, float rpm);  // exact turn ("1 оборот" test)
  const char* wiring = nullptr;  // the wiring in use ("43,44,..."), kept in the board's flash (board.h)
  void (*beep)(int sound, int level) = nullptr;  // buzzer.h; nullptr = no buzzer support
  void (*buzzer)(int pin) = nullptr;             // the buzzer moved to this pin (-1 = none)
  uint32_t freePins = 0;  // bit n = GPIO n is free for the buzzer (not in the wiring, not USB or strapping)
  bool (*motorMoving)() = nullptr;  // exact move in progress, including the delay before the first step
  void (*scanWifi)() = nullptr;
  void (*joinWifi)(const char* ssid, int mode, const char* password) = nullptr;
  bool (*shareWifi)(const char* ssid, int mode, char* key) = nullptr;
  bool (*pressed)() = nullptr;  // physical press or click awaiting double-click
  const Board* board = nullptr;  // GPIO mapping selected at boot
};

// Local radio events must never count as a Raspberry Pi heartbeat.
void ui_radio_reply(const char* line);
void ui_station(const char* ssid, const char* address, bool web);
bool ui_radio_idle();
bool ui_pi_address();
void ui_access_point(const char* ssid, const char* key, bool client);
void ui_portal_status(const char* reply);
void ui_init(const UiHal& hal, const Settings& s, uint32_t nowMs);
void ui_key(Key k, uint32_t nowMs);
#ifndef ARDUINO
bool ui_back_hit(int x, int y);  // simulator mouse, in display pixels
#endif
void ui_line(const char* line, uint32_t nowMs);  // a text line received from the Pi
// draw one frame; returns the frame rate it wants next (60 or 30). subMs: fraction of a millisecond,
// for even motion. The screen is 320x240 (config.h).
// A persistent display may keep a settled image. Timers, input and link checks
// always run. Force a draw for screenshots and periodic panel refreshes.
int ui_frame(Canvas& c, uint32_t nowMs, float subMs = 0, int stripRows = 0, void (*flush)(int) = nullptr,
             bool canRetain = false);
void ui_stats(float frameMs, float kbPerFrame, float drawMs = -1, int capFps = 0);  // STATS over USB
