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

struct DialButton {
  static constexpr uint32_t DEBOUNCE_MS = 25;
  static constexpr uint32_t HOLD_MS = 800;
  static constexpr uint32_t DOUBLE_MS = 280;

  bool raw = false, down = false, fired = false, pendingClick = false;
  uint32_t changed = 0, start = 0, released = 0;
  enum Event { NONE, CLICK, BACK };

  Event poll(bool pressed, uint32_t now) {
    if (pressed != raw) { raw = pressed; changed = now; }
    if (raw != down && now - changed >= DEBOUNCE_MS) {
      down = raw;
      if (down) {
        start = changed;
        if (pendingClick) {
          pendingClick = false;
          fired = true;
          return BACK;
        }
        fired = false;
      } else if (!fired) {
        if (changed - start >= HOLD_MS) return BACK;
        pendingClick = true;
        released = now;
      }
    }
    if (down && raw && !fired && now - start >= HOLD_MS) {
      fired = true;
      return BACK;
    }
    if (!down && !raw && pendingClick && now - released >= DOUBLE_MS) {
      pendingClick = false;
      return CLICK;
    }
    return NONE;
  }
};
