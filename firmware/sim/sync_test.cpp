#include "panel_sync.h"
#include "menu_motion.h"

#include <cassert>
#include <cmath>
#include <cstdio>
#include <initializer_list>

static void checkMotion() {
  assert(menuProgress(-1) == 0 && menuProgress(.18f) == 1);
  assert(menuProgress(.033f) < .1f && menuProgress(.09f) == .5f);
  float prev = 0;
  for (int i = 0; i <= 200; ++i) {
    float p = menuProgress(i / 1000.f);
    assert(p >= prev && p <= 1);
    prev = p;
  }
  // Compare identical wall times at 30 Hz, 60 Hz and irregular intervals.
  MenuAxis a, b, c;
  a.target = b.target = c.target = 30;
  for (int i = 0; i < 10; ++i) {
    a.step(1.f / 30, MenuAxis::damping(1.f / 30));
    for (int j = 0; j < 2; ++j) b.step(1.f / 60, MenuAxis::damping(1.f / 60));
    c.step(.006f, MenuAxis::damping(.006f));
    c.step(1.f / 30 - .006f, MenuAxis::damping(1.f / 30 - .006f));
    assert(fabsf(a.v - b.v) < .021f && fabsf(a.v - c.v) < .021f);
  }
  assert(a.v == 30 && b.v == 30 && c.v == 30);
  MenuAxis cursor, scroll;
  cursor.snap(150);
  cursor.target += 30;
  scroll.target += 30;
  for (int i = 0; i < 24; ++i) {
    if (i == 2) { cursor.target -= 60; scroll.target -= 60; }
    float old = cursor.v;
    cursor.step(.016f, MenuAxis::damping(.016f));
    scroll.step(.016f, MenuAxis::damping(.016f));
    assert(fabsf(cursor.v - scroll.v - 150) < .001f);
    assert(i < 2 ? cursor.v > old : cursor.v <= old && cursor.v >= 120);
  }
  assert(cursor.v == 120);
}

int main() {
  assert(panelCanListen(0, 2, 20));
  assert(!panelCanListen(0, 2, 1));
  assert(!panelCanListen(0, 0, 20));
  assert(!panelCanListen(4, 2, -1));
  PanelEdges e;
  uint32_t t = UINT32_MAX - 11000;
  assert(!e.edge(t));
  assert(!e.edge(t += 14300));
  assert(e.edge(t += 14200));
  assert(e.period == 14250);
  assert(!e.edge(t += 1300) && !e.edge(t += 43000));
  assert(!e.edge(t += 9500) && !e.edge(t += 19200));

  for (int offset : {8, 15, 16, 7}) {
    ScanProbe scan;
    bool found = false;
    for (unsigned i = 0; i < 140; ++i) {
      uint32_t line = (i % 40) * 8;
      uint32_t raw = (line << offset) | ((1u << offset) - 1);
      assert(panelScanLine(raw, offset) == (int)line);
      if (scan.sample(panelScanLine(raw, offset), i * 360)) found = true;
    }
    assert(found && scan.edges.period == 14400);
  }
  ScanProbe floating, stuck, noisy;
  for (unsigned i = 0; i < 1000; ++i) {
    assert(!floating.sample(1023, i * 400));
    assert(!stuck.sample(0, i * 400));
    assert(!noisy.sample(i % 2 ? 319 : 1, i * 400));
  }
  PanelClock clock;
  clock.shift = PanelClock::TE;
  clock.period = 16000;
  clock.finish(true, UINT32_MAX - 399, 100);
  assert(clock.waitUs == 500 && clock.edgeUs == 100);
  assert(clock.nextDelay(4100, false, 2000) == 10000);
  assert(clock.nextDelay(4100, true, 2000) == 26000);
  assert(clock.nextDelay(37100, false, 2000) == 9000);
  for (int i = 0; i < 2; ++i) clock.finish(false, 0, 17000);
  assert(clock.period);
  clock.finish(true, 32000, 32500);
  assert(!clock.misses);
  for (int i = 0; i < 3; ++i) clock.finish(false, 0, 17000);
  assert(clock.shift == PanelClock::OFF && !clock.period);
  checkMotion();
  puts("LCD sync detection, loss, rollover, frame pacing and menu motion OK");
}
