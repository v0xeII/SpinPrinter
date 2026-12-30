// Same UI, 80-row buffer, dirty tiles and periodic repair as the ESP32.
// The clock here is synthetic. Draw counts and pixel traffic are comparable,
// PC CPU time only serves as a local regression indicator.
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <vector>

#include "config.h"
#include "dirty.h"
#include "gfx.h"
#include "ui.h"

static constexpr int W = 320, H = 240, ROWS = 80;
static std::vector<uint16_t> strip(W * ROWS), panel(W * H);
static std::vector<uint32_t> hashes(dirtyTileCount(W, H));
static BandRefresh refresh;
static int stamp, stop = -1, draws, payload;
static bool trace, pressed;
static float rpm;
static void spin(bool on, float speed) {
  if (!on && rpm > 0) stop = stamp;
  rpm = on ? speed : 0;
}
static void flush(int y) {
  if (!y) draws++;
  DirtyRect r[24];
  int n = dirtyTiles(strip.data(), W, ROWS, hashes.data() + dirtyTileCount(W, y), r, 24);
  if (draws == 1) { n = 1; r[0] = {0, 0, W, ROWS}; }
  else refresh.append(r, n, 24, y, ROWS, W, H);
  for (int i = 0; i < n; ++i) {
    auto rect = r[i];
    payload += rect.w * rect.h * 2;
    if (!trace) continue;
    for (int k = rect.y; k < rect.y + rect.h; ++k)
      memcpy(panel.data() + W * (y + k) + rect.x, strip.data() + k * W + rect.x, rect.w * 2);
  }
  if (trace) {
    // Lossless trace of changed rows. A skipped draw produces no rows.
    static std::vector<uint16_t> previous(W * H);
    for (int k = y; k < y + ROWS; ++k) {
      auto row = panel.data() + k * W, old = previous.data() + k * W;
      if (!memcmp(row, old, W * 2)) continue;
      fwrite(&stamp, sizeof stamp, 1, stdout);
      fwrite(&k, sizeof k, 1, stdout);
      fwrite(row, 2, W, stdout);
      memcpy(old, row, W * 2);
    }
  }
}

struct Window {
  const char* name;
  int start, end;
  int ticks = 0, paints = 0, bytes = 0;
  long long filled = 0;
  double cpu = 0;
};
int main(int argc, char** argv) {
  bool full = false;
  for (int i = 1; i < argc; ++i) {
    if (!strcmp(argv[i], "--full")) full = true;
    else if (!strcmp(argv[i], "--trace")) trace = true;
    else return 2;
  }
  Canvas c(W, H, strip.data());
  UiHal hal{[](const char*) {}, spin, [](int) {}, [](const Settings&) {}, [] { return rpm; },
            [] { return 0.; }, [](const Settings&) {}, [] {}, [](double, float) {}};
#ifndef BASELINE_UI
  hal.pressed = [] { return pressed; };
#endif
  Settings s{4.0f, 0, 80, 16, 200, 6.f, 0, 1.0f, 0, 0, 0};
  ui_init(hal, s, 0);
  ui_station("Workshop", "192.168.1.54", true);
  ui_line("SYS ip=192.168.1.42 wifi=72 temp=48 hdmi=1 ver=0.8.14 ui=2", 0);
  Window windows[] = {{"home idle", 6000, 16000}, {"dial moving", 16000, 19200},
                      {"connection", 21200, 25200}, {"printing", 32500, 39000},
                      {"open menu", 28500, 28800}, {"back home", 29200, 29500}};
  int rate = 60;
  long nextUs = 0;
  for (int ms = 0; ms < 45500; ++ms) {
    if (ms % 1000 == 0 && (ms <= 39000 || ms >= 44000)) ui_line("PING", ms);
    bool key = false;
    auto press = [&](Key k) { ui_key(k, ms); key = true; };
    if (ms >= 16000 && ms < 19200 && ms % 200 == 0) press(ms % 400 ? K_UP : K_DOWN);
    if (ms == 19200) press(K_DOWN);
    if (ms == 19500) press(K_OK);
    if (ms == 25200) ui_station("", "", false);
    if (ms == 26000) ui_access_point("Spin-1234", "123456789012", false);
    if (ms == 26700) ui_access_point("Spin-1234", "123456789012", true);
    if (ms == 27400) ui_access_point("", "", false);
    if (ms == 28000) press(K_BACK);
    if (ms == 28220) press(K_DOWN);  // Connection -> Settings
    if (ms == 28400) ui_station("Workshop", "192.168.1.54", true);
    if (ms == 28500) press(K_OK);
    if (ms == 29200) press(K_BACK);
    if (ms == 30000) {
      ui_line("FILE lattice_cube.spin", ms);
      ui_line("RPM 4", ms);
      ui_line("SPIN 1", ms);
      ui_line("STATE PRINT", ms);
      ui_line("TURNS 6 90.00 100 3 360 4", ms);
    }
    if (ms >= 30500 && ms <= 39000 && ms % 250 == 0) {
      char line[52];
      snprintf(line, sizeof line, "PROG %.1f %d 2", (ms - 30000) / 900., 90 - (ms - 30000) / 1000);
      ui_line(line, ms);
      ui_line("SYNC 2", ms);
    }
    pressed = (ms >= 26210 && ms < 26350) || (ms >= 33920 && ms < 34090);
    long t = ms * 1000L;
    if (key && nextUs > t + 16667) nextUs = t;
    if (nextUs >= t + 1000) continue;
    long frameT = nextUs;
    nextUs += 1000000 / rate;
    stamp = frameT / 1000;
    int before = draws;
    payload = 0;
    gstats = GfxStats();
    bool due = refresh.due();
    clock_t start = clock();
#ifdef BASELINE_UI
    (void)due; (void)full;
    rate = ui_frame(c, stamp, frameT % 1000 / 1000.f, ROWS, flush);
#else
    rate = ui_frame(c, stamp, frameT % 1000 / 1000.f, ROWS, flush, !full && !due);
#endif
    double cpu = (double)(clock() - start) / CLOCKS_PER_SEC;
    for (auto& w : windows) if (stamp >= w.start && stamp < w.end) {
      w.ticks++;
      w.paints += draws - before;
      w.bytes += payload;
      w.filled += gstats.fill;
      w.cpu += cpu;
    }
  }
  // With the final packet at 39 s, the display must stop the motor on the
  // first control tick after the heartbeat timeout, even on a retained frame.
  assert(stop >= 39000 + PI_TIMEOUT_MS && stop <= 39000 + PI_TIMEOUT_MS + 34);
#ifndef BASELINE_UI
  if (!full) {
    assert(windows[0].ticks <= 301 && windows[0].ticks >= 299);
    assert(windows[0].paints <= windows[0].ticks / 5 && windows[0].paints >= windows[0].ticks / 8);
    assert(windows[1].paints == windows[1].ticks);
    assert(windows[3].paints < windows[3].ticks / 2);
  }
#endif
  if (trace) return ferror(stdout) ? 1 : 0;
  printf("%dx%d, %d rows per strip. Link-loss stop at %d ms.\n", W, H, ROWS, stop);
  for (auto& w : windows) {
    double seconds = (w.end - w.start) / 1000.;
    printf("  %-12s  %4.1f ticks/s   %4.1f draws/s   %5.2f M fill px/s  %6.1f KiB/s  PC %5.2f ms/s\n",
           w.name, w.ticks / seconds, w.paints / seconds, w.filled / seconds / 1e6,
           w.bytes / seconds / 1024, w.cpu * 1000 / seconds);
  }
}
