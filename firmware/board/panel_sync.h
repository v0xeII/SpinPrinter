#pragma once
#include <stdint.h>

constexpr int PANEL_SYNC_PIN = 1;
static inline bool panelCanListen(uint8_t step, uint32_t unused, int buzzer) {
  return step == 0 && (unused & (1u << PANEL_SYNC_PIN)) && buzzer != PANEL_SYNC_PIN;
}

// Accept a sync source only after two consistent LCD refresh intervals.
// Unsigned deltas keep the checks valid across micros() rollover.
struct PanelEdges {
  uint32_t last = 0, period = 0;
  unsigned count = 0;
  bool edge(uint32_t us) {
    uint32_t dt = us - last;
    last = us;
    if (!count++ || dt < 9000 || dt > 24000) {
      count = 1;
      return false;
    }
    if (count > 2 && dt * 10 >= period * 9 && dt * 10 <= period * 11) {
      period = (dt + period) / 2;
      return true;
    }
    count = 2;
    period = dt;
    return false;
  }
};

// GET_SCANLINE (45h) returns a 10-bit line number. Modules vary in the
// number of leading dummy clocks. Check motion and wrap, not an ID byte.
struct ScanProbe {
  PanelEdges edges;
  int prev = -1, rises = 0;
  bool sample(int line, uint32_t us) {
    if (line > 399 || (prev >= 0 && line > prev + 80)) {
      *this = {};
      return false;
    }
    bool locked = false;
    if (line < prev) {
      if (prev >= 285 && line <= 60 && rises >= 8) locked = edges.edge(us);
      else edges = {};
      rises = 0;
    } else if (line > prev) ++rises;
    prev = line;
    return locked;
  }
};

static inline int panelScanLine(uint32_t data, unsigned shift) {
  return (data >> shift) & 1023;
}

struct PanelClock {
  enum { OFF = -2, TE = -1 };
  int shift = OFF;
  uint32_t period = 0, waitUs = 0, edgeUs = 0;
  int misses = 0;
  // Start drawing before the next refresh, allowing for the first strip.
  // A full repaint may take several refreshes. Never catch up in a burst.
  uint32_t nextDelay(uint32_t now, bool halfRate, uint32_t lead) const {
    if (!period) return 0;
    uint32_t age = now - edgeUs;
    uint32_t ahead = halfRate ? 2 * period : period;
    if (ahead < age + lead) ahead += ((age + lead - ahead + period - 1) / period) * period;
    return ahead - age - lead;
  }
  void finish(bool seen, uint32_t start, uint32_t end) {
    waitUs = end - start;
    if (seen) {
      edgeUs = end;
      misses = 0;
    } else if (++misses >= 3) {
      shift = OFF;
      period = 0;
    }
  }
};
