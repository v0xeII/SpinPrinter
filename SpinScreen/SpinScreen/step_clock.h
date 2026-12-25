#pragma once
#include <stdint.h>

// 10 MHz timer, half-periods in 16.16 ticks. At 1 Hz a single half-period
// spans 100 ramp updates. Divide long halves into equal slices so the next
// alarm can follow the ramp without emitting extra STEP edges.
struct StepClock {
  static constexpr uint32_t HALF = 256;
  uint32_t phase = 0;
  uint32_t fraction = 0;

  inline __attribute__((always_inline)) bool advance(uint64_t half, uint32_t& ticks) {
    if (!half) {
      phase = fraction = 0;
      ticks = 2000;  // 200 us idle poll
      return false;
    }
    // Account for the slice that just elapsed. Wait half a period on
    // startup, so the enable and direction outputs settle before STEP.
    bool edge = phase >= HALF;
    if (edge) phase -= HALF;
    uint32_t slice = HALF;
    while (half > (20000ULL << 16) && slice > 1) {
      half >>= 1;
      slice >>= 1;
    }
    phase += slice;
    fraction += uint32_t(half) & 0xffff;
    ticks = uint32_t(half >> 16) + (fraction >> 16);
    fraction &= 0xffff;
    return edge;
  }
};
