#include "../SpinScreen/step_clock.h"
#include <assert.h>
#include <stdio.h>

static uint64_t period(double hz) {
  return hz < 1 ? 0 : uint64_t(5000000.0 * 65536.0 / hz);
}

int main() {
  const double rates[] = {1, 1.6, 1600.0 / 60, 3200.0 / 60, 6400.0 / 60, 12800.0 / 60, 80000};
  for (double hz : rates) {
    StepClock clock;
    uint32_t ticks;
    int edges = 0;
    for (uint64_t t = 0; t < 30000000; t += ticks) {
      edges += clock.advance(period(hz), ticks);
      assert(ticks >= 62 && ticks <= 20000);
    }
    assert(edges >= 6 * hz - 1 && edges <= 6 * hz + 1);
    assert(!clock.advance(0, ticks) && ticks == 2000);
    assert(!clock.advance(period(hz), ticks));
  }
  for (int micro = 8; micro <= 16; micro *= 2) {
    StepClock clock;
    uint32_t ticks;
    int edges = 0;
    unsigned first = 0;
    for (unsigned t = 0; t < 3000000; t += ticks) {
      double rpm = (1 + t / 50000) * 0.03; // 6 rpm/s, update every 5 ms
      if (clock.advance(period(rpm * 200 * micro / 60), ticks)) {
        if (!edges) first = t;
        ++edges;
      }
    }
    printf("1/%d: first STEP %.2f ms, %d rising edges in 300 ms\n", micro, first / 10000., (edges + 1) / 2);
    // Integrated steps at 300 ms: 0.5 * 6 * 0.3^2 * 200 * micro / 60.
    assert(first > 0 && first < 1000000);
    assert(edges >= 1.8 * micro - 2 && edges <= 1.8 * micro + 2);
  }
}
