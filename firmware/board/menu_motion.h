#pragma once
#include <math.h>

// The list and the selection use the same critically damped response. A
// simultaneous one-row scroll and detent must leave the highlight stationary.
// The closed form also works for uneven intervals between SPI transfers.
struct MenuAxis {
  float v = 0, target = 0, vel = 0;
  void snap(float x) { v = target = x; vel = 0; }
  void step(float dt, float decay) {
    constexpr float omega = 34.f;
    float error = v - target;
    if (error == 0) { vel = 0; return; }
    // A quick change of direction must not spend a frame travelling away.
    if (vel * error > 0) vel = 0;
    float a = vel + omega * error;
    if (a * error < 0) a = 0;  // stop at the new nearer row, without overshoot
    float next = (error + a * dt) * decay;
    v = target + next;
    vel = (a - omega * (error + a * dt)) * decay;
    if (fabsf(next) < .02f) snap(target);
  }
  static float damping(float dt) { return expf(-34.f * dt); }
};

// Stable text and a short focus reveal instead of sliding two pages across
// each other. Absolute time makes the duration independent of the frame rate.
static inline float menuProgress(float elapsed) {
  if (elapsed <= 0) return 0;
  if (elapsed >= .18f) return 1;
  float t = elapsed / .18f;
  return t * t * (3.f - 2.f * t);
}
