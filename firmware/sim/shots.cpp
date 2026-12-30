// Screenshots of every screen at one size, drawn by the real UI (ui.cpp) with a scripted user and
// a fake Pi. Writes one PPM per screen into a folder; dev/make_shots.py puts them on one sheet.
//   ./shots [en] [light] out/
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <string>
#include <vector>

#include "config.h"
#include "gfx.h"
#include "ui.h"

static const int W = 320, H = 240;
static int nowMs = 0, shotN = 0;
static std::string dir = ".";
static std::vector<uint16_t> fb;
static float curRpm = 0, tgtRpm = 0;
static double angle = 0;
static std::vector<std::string> pending;  // lines from the fake Pi, delivered on the next frame

static void hSend(const char* l) {
  if (!strcmp(l, "EV RECENT")) {
    pending.push_back("FL BEGIN 3 0 3 5 1 3 0 102 1");
    pending.push_back("FL REC 0 14 29.12 2 6 3.8000 104 3 94.7 0 360 360");
    pending.push_back("FL 0 4.00 1 6.00 4.0 15.000 1 Решётка.spin");
    pending.push_back("FL SPEED 0 10.0000");
    pending.push_back("FL FIT 0 1");
    pending.push_back("FL VIEWS 0 720");
    pending.push_back("FL REC 1 13 27.12 1 4 3.7400 90 2 64.2 1 358 360");
    pending.push_back("FL 1 0 0 -1 -1 0 0 Корпус 3.spin");
    pending.push_back("FL REC 2 12 23.12 0 8 4 100 0 120 4");
    pending.push_back("FL 2 0 0 -1 -1 0 0 Винт M6.spin");
    pending.push_back("FL EXPOSURE 100");
    pending.push_back("FL END 102");
  } else if (!strncmp(l, "EV VIEW ", 8)) {
    int page, row, id, n;
    bool peak = strstr(l, " peak") != nullptr;
    if (sscanf(l + 8, "%d %d %d %d", &page, &row, &id, &n) != (peak ? 3 : 4)) return;
    if (peak) n = 1;
    std::string prefix = "VIEW " + std::to_string(id) + " ";
    pending.push_back(prefix + (peak ? "BEGIN 79 129 1" : "BEGIN 63 129"));
    for (int chunk = 0; chunk < 45; chunk++) {
      std::string line = prefix + std::to_string(chunk) + " ";
      for (int i = 0; i < 128; i++) {
        int p = chunk * 128 + i, y = p / 96 - 30, x = p % 96 - 48;
        int level = (abs(y) > 16 || abs(x) > 14) ? 0 : (x * x + y * y + n * (x + 16)) % 18;
        line += "0123456789abcdffff"[level];
      }
      pending.push_back(line);
    }
    pending.push_back(prefix + "END");
  } else if (!strcmp(l, "EV LIST 0")) {
    pending.push_back("FL BEGIN 3 0 3 5 1 3 0 101 0");
    pending.push_back("FL 0 4.00 1 6.40 4.0 15.000 1 Решётка.spin");
    pending.push_back("FL SPEED 0 10.0000");
    pending.push_back("FL FIT 0 1");
    pending.push_back("FL VIEWS 0 720");
    pending.push_back("FL 1 4.00 0 5.35 6.0 15.000 1 lattice_cube_1280x800.mp4");
    pending.push_back("FL SPEED 1 10.0000");
    pending.push_back("FL FIT 1 2");
    pending.push_back("FL 2 9.00 1 -1 -1 6.667 0 opencal_thinker_9rpm.mp4");
    pending.push_back("FL SPEED 2 10.0000");
    pending.push_back("FL EXPOSURE 100");
    pending.push_back("FL END 101");
  } else if (!strcmp(l, "EV EXPOSURE GET")) pending.push_back("EXPOSURE 100");
  else if (!strncmp(l, "EV EXPOSURE SET ", 16)) pending.push_back(std::string("EXPOSURE SAVED ") + (l + 16));
  else if (!strncmp(l, "EV OPTICS START ", 16)) pending.push_back(l + 3);
  else if (!strcmp(l, "EV OPTICS STOP")) pending.push_back("OPTICS END");
  else if (!strcmp(l, "EV FIT START")) {
    pending.push_back("FIT 1280 440 840");
    pending.push_back("VIAL 1280 395 885 28.12 14:31");
    pending.push_back("VIAL 1280 208 798 21.12 10:14");
    pending.push_back("VIAL 1280 604 924 18.12 20:03");
  }
  else if (!strcmp(l, "EV FIT CANCEL")) pending.push_back("FIT END");
  else if (!strncmp(l, "EV WIFI SCAN", 12)) {
    pending.push_back("WIFI BEGIN");
    pending.push_back("WIFI AP 0 95 1 1 Workshop");
    pending.push_back("WIFI AP 1 83 1 0 Studio");
    pending.push_back("WIFI AP 2 65 0 0 Guest");
    pending.push_back("WIFI AP 3 48 3 0 Home");
    pending.push_back("WIFI END");
  }
}
static void hSpin(bool o, float r) { tgtRpm = o ? r : 0; }
static void hBright(int) {}
static void hSave(const Settings&) {}
static float hRpm() { return curRpm; }
static double hAngle() { return angle; }
static void hCfg(const Settings&) {}
static void hZero() { angle = 0; }
static void hMove(double, float rpm) { tgtRpm = rpm; }
static void hBeep(int snd, int level) { fprintf(stderr, "beep %d at %d\n", snd, level); }
static void hBuzzer(int pin) { fprintf(stderr, "buzzer on pin %d\n", pin); }
// a Super Mini with the stock wiring: 8, 9, 10 left over (+ the pins it does not break out)
static const uint32_t FREE = (1u << 8) | (1u << 9) | (1u << 10) | (1u << 14) | (1u << 15) | (1u << 16);

static Canvas* cv;
static bool strips = false;
static uint16_t strip[320 * 80];
static void frames(int ms) {  // run the UI at 60 fps for this long
  for (int end = nowMs + ms; nowMs < end; nowMs += 16) {
    for (auto& l : pending) ui_line(l.c_str(), nowMs);
    pending.clear();
    if (nowMs % 1000 < 16) ui_line("PING", nowMs);
    curRpm += (tgtRpm - curRpm) * 0.05f;
    angle += curRpm * 6.0 * 0.016;
    if (strips) {
      Canvas part(W, H, strip);
      ui_frame(part, nowMs, 0, 80, [](int y) { memcpy(fb.data() + W * y, strip, sizeof strip); });
    } else ui_frame(*cv, nowMs);
  }
}
static void key(Key k, int wait = 450) { ui_key(k, nowMs); frames(wait); }
static void line(const char* l) { ui_line(l, nowMs); }
// a lattice cube, as the controller sends the silhouette of a .spin preview (SHAPE lines, 8 rows a line)
static void sendShape() {
  const int W = 56, H = 56, BPR = 7;
  uint8_t bits[H * BPR] = {};
  for (int y = 6; y < 50; y++)
    for (int x = 6; x < 50; x++) {
      int u = (x - 6) % 15, v = (y - 6) % 15;
      bool bar = u < 4 || v < 4 || x >= 46 || y >= 46;
      if (bar) bits[y * BPR + x / 8] |= 0x80 >> (x % 8);
    }
  char b[160];
  snprintf(b, sizeof b, "SHAPE BEGIN %d %d", W, H);
  line(b);
  for (int y0 = 0; y0 < H; y0 += 8) {
    int n = snprintf(b, sizeof b, "SHAPE %d ", y0);
    for (int i = y0 * BPR; i < (y0 + 8) * BPR && i < H * BPR; i++) n += snprintf(b + n, sizeof b - n, "%02X", bits[i]);
    line(b);
  }
  line("SHAPE END");
}
static void shot(const char* name) {
  char fn[512];
  snprintf(fn, sizeof fn, "%s/%02d_%s.ppm", dir.c_str(), shotN++, name);
  FILE* f = fopen(fn, "wb");
  if (!f) { perror(fn); exit(1); }
  fprintf(f, "P6 %d %d 255\n", W, H);
  for (auto p : fb) {
    fputc((p >> 11) << 3 | (p >> 13), f);
    fputc(((p >> 5) & 63) << 2 | ((p >> 9) & 3), f);
    fputc((p & 31) << 3 | ((p >> 2) & 7), f);
  }
  fclose(f);
}

int main(int argc, char** argv) {
  bool en = false, light = false;
  for (int i = 1; i < argc; i++) {
    if (!strcmp(argv[i], "en")) en = true;
    else if (!strcmp(argv[i], "light")) light = true;
    else if (!strcmp(argv[i], "strips")) strips = true;
    else dir = argv[i];
  }
  fb.assign(W * H, 0);
  Canvas c(W, H, fb.data());
  cv = &c;
  UiHal hal{hSend, hSpin, hBright, hSave, hRpm, hAngle, hCfg, hZero, hMove, nullptr, hBeep, hBuzzer, FREE};
  Settings s{4.0f, en ? 1 : 0, 80, 16, 200, 6.f, 0, 1.0f, HOME_CARD, 0};
  s.theme = light ? 1 : 0;
  s.buzzPin = 20;
  hal.scanWifi = [] {
    ui_radio_reply("BEGIN");
    ui_radio_reply("AP 0 95 1 1 Workshop");
    ui_radio_reply("AP 1 83 1 0 Studio");
    ui_radio_reply("AP 2 65 0 0 Guest");
    ui_radio_reply("AP 3 48 3 0 Home");
    ui_radio_reply("END");
  };
  hal.joinWifi = [](const char*, int, const char*) {};
  hal.shareWifi = [](const char*, int, char*) { return false; };
  ui_init(hal, s, 0);
  ui_station("Workshop", "192.168.1.54", true);
  line("URL http://192.168.1.42");
  line("HOST spinprinter.local");
  line("NET Workshop");
  line("SYS ip=192.168.1.42 wifi=72 temp=48.3 sd=12.4 usb=7.1 prints=14 proj=3.2 hdmi=1 ver=" FW_VERSION " ui=2 wscan=1");
  frames(1300);
  shot("boot");
  frames(3500);
  shot("main");
  key(K_DOWN, 700);
  shot("main_row");
  key(K_UP);
  key(K_OK, 1200);  // Печать -> the videos
  shot("files");
  key(K_DOWN);
  key(K_OK, 900);  // -> setup
  shot("setup");
  key(K_DOWN);  // Back
  key(K_DOWN);
  key(K_OK);
  key(K_DOWN);
  shot("speed");
  key(K_BACK);
  key(K_UP);  // Back
  key(K_UP);
  key(K_UP);
  key(K_UP);
  key(K_OK, 700);  // edit exposure
  for (int i = 0; i < 4; i++) key(K_UP, 120);
  frames(500);
  shot("edit");
  key(K_OK);
  key(K_DOWN);
  key(K_DOWN, 700);
  sendShape();
  line("FILE lattice_cube_1280x800.mp4");
  line("RPM 4");
  line("SPIN 1");
  line("STATE PRINT");
  line("TURNS 6 90.00 100 3 360 4");
  frames(300);
  line("WAIT 272 warm");
  frames(700);
  shot("print_wait");
  line("PROG 42 51 3");
  line("SYNC 3");
  frames(1500);
  shot("print");
  line("STATE DONE");
  line("SPIN 0");
  frames(1800);
  shot("done");
  key(K_OK, 1200);
  key(K_DOWN);
  key(K_OK, 1000);  // Подключение
  shot("connect");
  ui_station("", "", false);
  line("URL http://127.0.0.1");
  ui_access_point("Spin-AB0123", "ABCDEF234567", false);
  frames(600);
  shot("ap_join");
  ui_access_point("Spin-AB0123", "ABCDEF234567", true);
  frames(600);
  shot("ap_web");
  ui_access_point("", "", false);
  line("URL http://192.168.1.42");
  ui_station("Workshop", "192.168.1.54", true);
  frames(600);
  key(K_OK, 900);
  key(K_DOWN);
  shot("wifi");
  key(K_OK);
  for (int i = 0; i < 8; ++i) { key(K_OK, 80); key(K_DOWN, 80); }
  shot("password");
  key(K_UP);
  for (int i = 0; i < 11; ++i) key(K_UP, 80);
  key(K_OK);
  shot("symbols");
  key(K_BACK);
  key(K_BACK);
  key(K_BACK, 900);
  key(K_DOWN);
  key(K_OK, 900);  // Настройки
  shot("settings");
  key(K_UP, 500);
  shot("back");
  key(K_DOWN);
  key(K_OK, 900);  // Мотор (rotation + the motor's settings)
  key(K_OK, 1500);  // Вращение: вкл
  shot("motor");
  key(K_OK);  // off again
  key(K_DOWN);
  key(K_OK, 800);  // edit the speed
  shot("edit_speed");
  key(K_OK);
  key(K_BACK, 900);  // back to the groups (on Мотор)
  key(K_DOWN, 200);
  key(K_OK, 1000);
  shot("projector");
  key(K_UP); key(K_UP);  // Back -> Exposure
  key(K_OK, 600);
  for (int i = 0; i < 5; ++i) key(K_DOWN, 150);
  frames(600);
  shot("exposure");
  key(K_BACK, 600);
  key(K_DOWN); key(K_DOWN);  // Back -> Focus
  key(K_OK, 750);
  shot("focus");
  key(K_OK);
  key(K_DOWN);
  key(K_OK, 750);
  shot("fit");
  key(K_OK);
  for (int i = 0; i < 10; ++i) key(K_UP, 80);
  shot("edge");
  key(K_OK);
  key(K_DOWN); key(K_OK);
  for (int i = 0; i < 10; ++i) key(K_DOWN, 80);
  shot("right_edge");
  key(K_OK); key(K_DOWN); key(K_OK); key(K_DOWN);
  shot("fit_memory");
  key(K_OK); key(K_DOWN);
  shot("fit_save");
  key(K_BACK);
  key(K_DOWN);
  key(K_OK, 750);
  shot("collimation");
  key(K_BACK);
  key(K_DOWN);
  key(K_OK, 750);
  shot("runout");
  key(K_OK, 1800);
  shot("runout_turn");
  key(K_BACK);
  key(K_BACK, 900);
  key(K_DOWN, 200);
  key(K_OK, 1000);  // Экран: the theme on top
  shot("display");
  key(K_BACK, 900);
  key(K_DOWN, 200);
  key(K_OK, 1000);  // Звук
  shot("sound");
  key(K_BACK, 900);
  key(K_DOWN, 200);
  key(K_OK, 1200);  // Система: the printer's facts + the buttons (the pill starts on "Проверить обновления")
  shot("system");
  key(K_OK, 300);  // -> EV UPDCHECK; the Raspberry answers from GitHub
  line("UPD STEP Скачиваю прошивку 0.9.1…");
  frames(600);
  shot("update_checking");
  line("UPD AVAIL 0.9.1");
  frames(900);
  shot("update_avail");
  key(K_OK, 700);  // Обновить до 0.9.1 -> Точно?
  shot("confirm");
  key(K_OK, 300);  // -> EV UPDATE: first the board's firmware, then the Raspberry itself
  line("FWUP");
  frames(800);
  shot("fw_update");
  line("FWUP END");
  line("UPD RUN pi");
  frames(800);
  shot("pi_update");
  line("UPD IDLE");
  frames(400);
  // a print sent from SpinSlicer: the yes on the printer
  sendShape();
  line("ASK 6 214 lattice_cube.spin");
  line("ASKW файл нарезан для другого принтера");
  frames(900);
  shot("ask");
  // on the print screen one ← only asks, the second stops
  key(K_OK, 900);
  line("STATE PRINT");
  line("TURNS 6");
  line("PROG 10 190");
  frames(900);
  key(K_BACK, 600);
  shot("print_stop_ask");
  // an error has a screen of its own until a button
  frames(3000);
  line("STATE ERROR Видео рассчитано на другое направление вращения. Нужен режим angle");
  frames(900);
  shot("error");
  line("FILE Решётка.spin");
  line("TURNS 6 90.00 100 3 360 4");
  line("STATE PRINT");
  line("PROG 42 51 3");
  frames(550);
  key(K_OK);
  shot("detail");
  key(K_UP);
  line("PROG 67.8 7614 5");
  frames(500);
  shot("long_print");
  line("STATE IDLE");
  frames(700);
  key(K_DOWN);
  key(K_DOWN);
  key(K_DOWN);
  shot("history_home");
  key(K_OK, 700);
  shot("history");
  key(K_OK);
  shot("record");
  key(K_OK);
  shot("restored");
  key(K_BACK);
  key(K_BACK);
  key(K_DOWN);
  key(K_OK);
  shot("missing");
  key(K_BACK);
  key(K_UP);
  key(K_OK);
  key(K_OK);
  key(K_UP);
  shot("frames_button");
  key(K_OK, 900);
  shot("frames");
  key(K_DOWN, 600);
  shot("frames_2");
  key(K_UP, 600);
  key(K_UP, 600);
  shot("sweep");
  key(K_BACK);
  key(K_BACK);
  key(K_BACK);
  key(K_BACK);
  key(K_UP);
  key(K_OK);
  for (int i = 0; i < 4; i++) key(K_DOWN);
  key(K_OK);
  key(K_DOWN);
  key(K_OK, 700);
  shot("pins");
  key(K_BACK);
  key(K_DOWN);
  key(K_OK, 700);
  shot("reboot");
  key(K_OK);
  key(K_DOWN);
  key(K_OK, 700);
  shot("off");
  key(K_OK);
  line("TURNS 2 30 100 0 360 4");
  line("STATE PRINT");
  line("STATE DONE 15 358 360");
  frames(900);
  shot("incomplete");
  line("FILE Helix.spin");
  line("TURNS 6 214 100 0 1200 1.6822");
  line("RPM 1.6822");
  line("SPIN 1");
  line("STATE PRINT");
  line("WAIT 0 frames 390");
  frames(900);
  shot("preparing");
  line("STATE ERROR ESP32 не передаёт угол колбы");
  frames(900);
  shot("angle_loss");
  return 0;
}
