// Receiver for one sampled projection at a time. Every response is bound to
// a request, so late lines from another angle or file can never complete it.
#pragma once

#include <stdint.h>
#include <stdio.h>
#include <string.h>

struct ProjectionView {
  static constexpr int W = 96, H = 60, CHUNKS = W * H / 128, LIMIT = 36;
  uint8_t data[2][W * H / 2];
  int visible = 0, shown = -1, sample = 0, count = 0, total = 0;
  int ticket = 0, next = -1, left = -1, right = -1, pendingLeft, pendingRight;
  int outside = 0, pendingOutside = 0;
  float due = 0;
  enum { QUEUED, LOADING, READY, FAILED } state = READY;

  void select(int i, float t) {
    int slots = count + (count > 1);  // one detent left of the first frame shows the sweep
    sample = (i + slots) % slots;
    ticket = ticket >= 2000000000 ? 1 : ticket + 1;
    state = shown == sample ? READY : QUEUED;
    next = -1;
    pendingOutside = 0;
    due = t;
  }
  bool peak() const { return sample == count; }
  bool warning() const { return outside && state == READY; }
  void open(int frames, float t) {
    total = frames;
    count = frames < LIMIT ? frames : LIMIT;
    shown = -1;
    outside = 0;
    select(0, t);
  }
  bool request(float now) {
    if (state == LOADING && now > due) state = FAILED;
    if (state != QUEUED || now < due) return false;
    state = LOADING;
    due = now + 28;
    return true;
  }
  static int digit(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    return -1;
  }
  void receive(const char* line) {
    int id, step, n = 0;
    if (state != LOADING || sscanf(line, "%d %n", &id, &n) != 1 || id != ticket) return;
    line += n;
    if (!strcmp(line, "ERROR")) { state = FAILED; return; }
    if (!strcmp(line, "END")) {
      if (next != CHUNKS) { state = FAILED; return; }
      visible ^= 1;
      shown = sample;
      left = pendingLeft;
      right = pendingRight;
      outside = pendingOutside;
      state = READY;
      return;
    }
    char extra;
    if (next < 0 && (sscanf(line, "BEGIN %d %d%c", &pendingLeft, &pendingRight, &extra) == 2 ||
        (sscanf(line, "BEGIN %d %d %d%c", &pendingLeft, &pendingRight, &pendingOutside, &extra) == 3 &&
         pendingOutside >= 0 && pendingOutside <= 3))) {
      next = 0;
      if (!(pendingLeft >= 0 && pendingLeft < pendingRight && pendingRight <= W * 2)) {
        pendingLeft = pendingRight = -1;
        pendingOutside = 0;
      }
      return;
    }
    if (next < 0 || next >= CHUNKS || sscanf(line, "%d %n", &step, &n) != 1 || step != next ||
        strlen(line + n) != 128) {
      state = FAILED;
      return;
    }
    for (int i = 0; i < 64; ++i) {
      int a = digit(line[n + 2 * i]), b = digit(line[n + 2 * i + 1]);
      if (a < 0 || b < 0) { state = FAILED; return; }
      data[visible ^ 1][next * 64 + i] = (uint8_t)((a << 4) + b);
    }
    ++next;
  }
};
