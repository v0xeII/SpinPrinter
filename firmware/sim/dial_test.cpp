#include "../board/dial.h"
#include <cassert>
#include <initializer_list>
int main() {
  Dial d;
  d.prev = 3;
  for (int v : {1,3,1,0,2}) assert(!d.edge(v,4));
  assert(d.edge(3,4)==1);
  for (int v : {2,0,1}) assert(!d.edge(v,4));
  assert(d.edge(3,4)==-1);
  assert(!d.edge(0,4) && !d.edge(2,2) && d.edge(3,2)==1);

  using Input = DialInput;
  Input b;
  // Four detents during an SPI transfer. A reversal must not cancel the
  // previous detent (the selection might already have hit a menu boundary).
  for (int v : {1,0,2,3, 1,0,2,3, 1,0,2,3, 2,0,1,3}) b.turn(d.edge(v,4), 5000);
  for (auto k : {Input::DOWN, Input::DOWN, Input::DOWN, Input::UP, Input::NONE})
    assert(b.poll(false, 16000) == k);
  b.turn(1, 20000);
  assert(b.poll(false, 21000) == Input::DOWN);
  assert(!b.poll(false, 21000));

  // Contact chatter and a single click, including the double-click window.
  b.button(true, 100000);
  b.button(false, 110000);
  b.button(true, 115000);
  b.button(false, 200000);
  assert(!b.poll(false, 519999));
  assert(b.poll(false, 520000) == Input::CLICK);
  assert(!b.poll(false, 520000));

  // Turn before OK: first select the row, then activate it once.
  b.turn(-1, 600000);
  b.button(true, 603000);
  b.button(false, 640000);
  assert(b.poll(false, 650000) == Input::UP);
  assert(!b.poll(false, 650000));
  assert(b.poll(false, 960000) == Input::CLICK);
  assert(!b.poll(false, 960000));

  // Click, then turn: open the editor immediately and apply both detents.
  b.button(true, 1000000);
  b.button(false, 1050000);
  b.turn(1, 1055000);
  b.turn(-1, 1060000);
  for (auto k : {Input::CLICK, Input::DOWN, Input::UP, Input::NONE})
    assert(b.poll(false, 1070000) == k);
  assert(!b.poll(false, 1500000));

  // A contact can bounce open while the knob is held down. A detent
  // during that pulse must neither click nor select a different row.
  Input noisy;
  for (bool immediate : {false, true}) {
    noisy.begin(false);
    noisy.setImmediate(immediate);
    noisy.button(true, 100000);
    noisy.button(false, 300000);
    noisy.turn(1, 305000);
    assert(!noisy.poll(false, 310000));
    noisy.button(true, 312000);
    assert(noisy.poll(true, 900000) == Input::BACK);
    noisy.button(false, 950000);
    assert(!noisy.poll(false, 1300000));
    // A real release keeps the click and both detents, even when the
    // UI consumes older events before the release has settled.
    noisy.turn(-1, 1400000);
    noisy.button(true, 1450000);
    noisy.button(false, 1500000);
    noisy.turn(1, 1503000);
    assert(noisy.poll(false, 1504000) == Input::UP);
    noisy.turn(-1, 1510000);
    assert(!noisy.poll(false, 1519999));
    for (auto k : {Input::CLICK, Input::DOWN, Input::UP, Input::NONE})
      assert(noisy.poll(false, 1520000) == k);
  }

  // Double click entirely between polls. It must not also send OK.
  b.button(true, 1600000);
  b.button(false, 1660000);
  b.button(true, 1800000);
  b.button(false, 1860000);
  assert(b.poll(false, 1900000) == Input::BACK);
  assert(!b.poll(false, 2300000));

  // Two separate clicks remain separate even if the UI was blocked.
  b.button(true, 2400000);
  b.button(false, 2450000);
  b.button(true, 2800000);
  b.button(false, 2850000);
  assert(b.poll(false, 3200000) == Input::CLICK);
  assert(b.poll(false, 3200000) == Input::CLICK);
  assert(!b.poll(false, 3200000));

  // Hold through the microsecond clock wrap. A held button never repeats.
  uint32_t t = UINT32_MAX - 200000;
  b.button(true, t);
  b.turn(1, t + 300000);
  assert(!b.poll(true, t + 799999));
  assert(b.poll(true, t + 800000) == Input::BACK);
  assert(!b.poll(true, t + 2000000));
  assert(!b.poll(false, t + 2100000));
  assert(!b.poll(false, t + 2500000));
  b.begin(true);
  assert(!b.poll(true, 3000000));
  assert(!b.poll(false, 3100000));
  assert(!b.poll(false, 3600000));

  // The main loop drains until NONE. A stream of interrupts cannot pin it.
  for (unsigned i = 0; i < Input::CAPACITY; ++i) {
    b.turn(1, 4000000 + i);
    assert(b.poll(false, 4000000 + i) == Input::DOWN);
  }
  b.turn(-1, 4100000);
  assert(!b.poll(false, 4100000));
  assert(b.poll(false, 4100000) == Input::UP);
  assert(!b.poll(false, 4100000));

  b.begin(false);
  b.setImmediate(true);
  b.button(true, 5000000);
  assert(!b.poll(true, 5030000) && b.pressed());
  b.button(false, 5100000);
  assert(!b.poll(false, 5119999));
  assert(b.poll(false, 5120000) == Input::CLICK && !b.pressed());
  b.button(true, 5150000);
  b.button(false, 5200000);
  assert(!b.poll(false, 5600000));  // a double tap cannot start a second action
  b.button(true, 5700000);
  assert(b.poll(true, 6500000) == Input::BACK);
  assert(!b.poll(false, 6550000));
  b.button(true, 6700000);
  b.button(false, 6750000);
  b.turn(1, 6755000);
  b.button(true, 6800000);
  b.button(false, 6850000);
  for (auto k : {Input::CLICK, Input::DOWN, Input::CLICK, Input::NONE})
    assert(b.poll(false, 6900000) == k);
  // A fresh click across the microsecond wrap is accepted after the guard.
  b.button(true, UINT32_MAX - 100000);
  b.button(false, UINT32_MAX - 40000);
  assert(b.poll(false, UINT32_MAX - 10000) == Input::CLICK);
  b.button(true, 300000);
  b.button(false, 330000);
  assert(b.poll(false, 360000) == Input::CLICK);
}
