#pragma once
#include <stdint.h>

#ifdef ARDUINO
#include <esp_attr.h>
#endif
#ifndef IRAM_ATTR
#define IRAM_ATTR
#endif

struct Dial {
  uint8_t prev = 0;
  int phase = 0;

  int IRAM_ATTR edge(uint8_t ab, int edges) {
    // A leads B clockwise. Contact bounce cancels on the reverse edge.
    int old = prev;
    prev = ab;
    if (old == ab) return 0;
    if ((old ^ ab) == 3) { phase = 0; return 0; }
    phase += ((old >> 1) ^ (ab & 1)) ? -1 : 1;
    if (phase > -edges && phase < edges) return 0;
    int step = phase > 0 ? 1 : -1;
    phase = 0;
    return step;
  }
};

// Shared by the GPIO interrupts and the UI loop under the same lock.
// Queue completed detents in order, even during a long SPI transfer.
struct DialInput {
  enum Event : uint8_t { NONE, UP, DOWN, CLICK, BACK };
  static constexpr uint32_t DEBOUNCE_US = 20000;
  static constexpr uint32_t HOLD_US = 800000;
  static constexpr uint32_t DOUBLE_US = 320000;
  static constexpr unsigned CAPACITY = 64;

  void begin(bool pressed) {
    raw = down = fired = pressed;  // holding the button at boot does nothing
    pendingClick = guard = false;
    head = count = delivered = staged = 0;
  }

  // The default preserves double-click Back. In immediate mode never let
  // the second half of a habitual double-click activate the next screen.
  void setImmediate(bool on) { immediate = on; }
  bool pressed() const { return (down && !fired) || pendingClick; }

  void IRAM_ATTR button(bool pressed, uint32_t us) {
    // Settle the previous level before replacing it. A whole click may
    // arrive between two calls from the UI.
    advance(us);
    if (pressed != raw) {
      if (pressed) staged = 0;  // short release pulse while still pushing
      raw = pressed;
      changed = us;
    }
  }

  void IRAM_ATTR turn(int delta, uint32_t us) {
    if (!delta) return;
    advance(us);
    if (raw) return;  // suppress movement while pushing the knob
    // Keep turns during release debounce out of poll's reach. Leave room
    // for the click before them. If the switch bounces closed, discard both.
    if (down) {
      unsigned slot = count + !fired + staged;
      if (slot < CAPACITY) {
        events[(head + slot) % CAPACITY] = delta > 0 ? DOWN : UP;
        ++staged;
      }
      return;
    }
    if (pendingClick) click();
    guard = false;  // intentionally selected another item
    push(delta > 0 ? DOWN : UP);
  }

  Event poll(bool pressed, uint32_t us) {
    button(pressed, us);  // also recover a missed switch interrupt
    // Give the display a turn even if new interrupts keep refilling the queue.
    if (!count || delivered == CAPACITY) {
      delivered = 0;
      return NONE;
    }
    Event event = events[head];
    head = (head + 1) % CAPACITY;
    --count;
    ++delivered;
    return event;
  }

 private:
  Event events[CAPACITY] = {};
  uint8_t head = 0, count = 0, delivered = 0, staged = 0;
  bool raw = false, down = false, fired = false, pendingClick = false;
  bool immediate = false, guard = false;
  uint32_t changed = 0, start = 0, released = 0;

  void IRAM_ATTR push(Event event) {
    if (count == CAPACITY) return;
    events[(head + count) % CAPACITY] = event;
    ++count;
  }
  void IRAM_ATTR click() {
    pendingClick = false;
    push(CLICK);
  }
  void IRAM_ATTR release() {
    down = false;
    pendingClick = !fired;
    released = changed;
    if (pendingClick && (immediate || staged)) {
      click();
      guard = !staged;
    }
    count += staged;
    staged = 0;
  }
  void IRAM_ATTR advance(uint32_t us) {
    if (raw != down && us - changed >= DEBOUNCE_US) {
      if (raw) {
        down = true;
        start = changed;
        fired = pendingClick || guard;
        guard = false;
        if (pendingClick) push(BACK);
        pendingClick = false;
      } else {
        release();
      }
    }
    if (down && raw && !fired && us - start >= HOLD_US) {
      fired = true;
      push(BACK);
    }
    if (!down && !raw && us - released >= DOUBLE_US) {
      if (pendingClick) click();
      guard = false;
    }
  }
};
