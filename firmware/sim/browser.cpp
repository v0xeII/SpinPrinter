// A headless board for an offline comparison page. Build a fresh instance for
// each scenario, so even function-local state in the original UI is reset.
// There is deliberately no USB, network, filesystem or firmware updater.
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "ui.h"

#define EXPORT(name) extern "C" __attribute__((export_name(#name)))

namespace {
alignas(4) uint16_t pixels[320 * 240];
char rx[384], tx[16][256];
int head, count;
uint32_t ms;
float rpm, target;
double angle, remaining;
bool autoMove;
Settings prefs;

// Older snapshots have no configurable encoder direction.
template <typename T>
auto reversed(const T& s, int) -> decltype(s.reverseDial) { return s.reverseDial; }
bool reversed(const Settings&, long) { return false; }

void sendLine(const char* line) {
  if (count < 16) snprintf(tx[(head + count++) & 15], sizeof tx[0], "%s", line);
}
void turn(bool on, float speed) {
  autoMove = false;
  target = on ? speed : 0;
}
void move(double degrees, float speed) {
  autoMove = true;
  remaining = degrees;
  target = speed;
}
const char* networks[] = {"Workshop", "Studio", "Guest", "Home"};
const int modes[] = {1, 1, 0, 3};
int selected = 0;
void scan() {
  ui_radio_reply("BEGIN");
  char line[52];
  for (int i = 0; i < 4; ++i) {
    snprintf(line, sizeof line, "AP %d %d %d %d %s", i, 94 - 15 * i, modes[i], selected == i, networks[i]);
    ui_radio_reply(line);
  }
  ui_radio_reply("END");
}
void join(const char* ssid, int, const char*) {
  // Ignore any entered characters, including the sample password.
  for (int i = 0; i < 4; ++i) if (!strcmp(ssid, networks[i])) selected = i;
  ui_access_point("", "", false);
  ui_station(ssid, "192.168.1.54", true);
  ui_radio_reply("OK 192.168.1.54");
}
bool share(const char* ssid, int mode, char* key) {
  if (selected < 0 || strcmp(networks[selected], ssid) || mode != modes[selected]) return false;
  strcpy(key, mode ? "example1" : "");  // never forward characters typed into the demo
  return true;
}
}

EXPORT(init) void init(int light, int english) {
  UiHal hal{sendLine, turn, [](int) {}, [](const Settings& v) { prefs = v; },
            [] { return rpm; }, [] { return angle; }, [](const Settings&) {},
            [] { angle = 0; }, move};
  hal.motorMoving = [] { return autoMove; };
  hal.scanWifi = scan;
  hal.joinWifi = join;
  hal.shareWifi = share;
  prefs = {4.f, english, 80, 16, 200, 6.f, 0, 1.f, HOME_CARD, 0};
  prefs.theme = light;
  prefs.buzzPin = 20;
  prefs.sleepMin = 0;
  ui_init(hal, prefs, 0);
}

EXPORT(radio) void radio(int stage) {
  selected = stage == 0 ? 0 : -1;
  ui_station(stage == 0 ? "Workshop" : "", stage == 0 ? "192.168.1.54" : "", stage == 0);
  ui_access_point(stage == 0 ? "" : "Spin-AB0123", stage == 0 ? "" : "ABCDEF234567", stage == 2);
}

EXPORT(input) char* input() { return rx; }
EXPORT(receive) void receive() { ui_line(rx, ms); }
EXPORT(readLine) const char* readLine() {
  if (!count) return nullptr;
  --count;
  const char* data = tx[head];
  head = (head + 1) & 15;
  return data;
}
EXPORT(press) void press(int key) {
  if ((key == K_UP || key == K_DOWN) && reversed(prefs, 0)) key = key == K_UP ? K_DOWN : K_UP;
  if (key >= K_UP && key <= K_BACK) ui_key((Key)key, ms);
}
EXPORT(backHit) bool backHit(int x, int y) { return ui_back_hit(x, y); }

EXPORT(frame) uint16_t* frame(unsigned dt) {
  ms += dt;
  const float step = dt * .001f;
  rpm += clampf(target - rpm, -6.f * step, 6.f * step);
  double delta = rpm * 6 * step;
  if (autoMove && remaining <= delta) {
    delta = remaining;
    autoMove = false;
    target = rpm = 0;
  }
  remaining -= delta;
  angle += delta;
  Canvas c(320, 240, pixels);
  ui_frame(c, ms);
  return pixels;
}
