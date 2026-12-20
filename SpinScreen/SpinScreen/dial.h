#pragma once
#include <stdint.h>

struct Dial {
  uint8_t prev = 0;
  int phase = 0;

  int edge(uint8_t ab, int edges) {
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
  bool raw = false, down = false, fired = false;
  uint32_t changed = 0, start = 0;
  enum Event { NONE, CLICK, BACK };

  Event poll(bool pressed, uint32_t now) {
    if (pressed != raw) { raw = pressed; changed = now; }
    if (raw != down && now - changed >= 25) {
      down = raw;
      if (down) { start = changed; fired = false; }
      else if (!fired) return changed - start >= 800 ? BACK : CLICK;
    }
    if (down && raw && !fired && now - start >= 800) {
      fired = true;
      return BACK;
    }
    return NONE;
  }
};
