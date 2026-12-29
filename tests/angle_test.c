// Run the actual projector loop against an ideal 60 Hz clock. Encode each frame
// number in two grayscale pixels and count only what reached the output.
#define main projector_main
#include "../projector/player.c"
#undef main
#include <assert.h>

Out* out_null_open(int w, int h, double hz) { return NULL; }
Out* out_sdl_open(int w, int h, int fullscreen) { return NULL; }
Out* out_drm_open(int w, int h, const char* card) { return NULL; }

static uint32_t buf[2];
static int exposure[360], first, late_at, output_count;
static int64_t instant = 1000000000;
int64_t now_ns(void) { return instant; }
static uint32_t* get_buf(Out* o) { return buf; }
static int output(Out* o, int64_t* shown) {
  // Delay one flip by a refresh. The previously displayed image stays on.
  instant += 16666667 * (1 + (++output_count == late_at));
  S.m.rx = *shown = instant;
  if (S.mode == M_BLACK) S.quit = 1;
  else {
    int idx = buf[0] + 256 * buf[1];
    assert(idx >= 0 && idx < 360);
    if (first < 0) first = idx;
    exposure[idx]++;
  }
  return 0;
}

static int capture(double speed, double angle, double turns, int reverse, double phase) {
  Out out = {.name="capture", .hz=60, .pitch=8, .nbuf=1, .w=2, .h=1, .flip=output, .back_ptr=get_buf};
  memset(exposure, 0, sizeof exposure);
  first = -1;
  output_count = 0;
  S.quit = 0;
  S.mode = M_ARMED;
  S.turns = turns;
  S.reverse = reverse;
  S.phase = phase;
  S.m = (Model){.have=1, .a=angle, .t=instant+16666667, .dir=1, .rate=speed*6, .rx=instant};
  run(&out);
  late_at = 0;
  return first;
}

static int unique_frames(void) {
  int n = 0;
  for (int i = 0; i < 360; ++i) n += exposure[i] > 0;
  return n;
}

int main(void) {
  proj_w = 2;
  proj_h = 1;
  for (int i = 0; i < 256; i++) lut[i] = i;
  S.fr = calloc(1, sizeof(Frames));
  S.fr->w = 2;
  S.fr->h = 1;
  for (int i = 0; i < 360; i++) {
    uint8_t pixel[2] = {i % 256, i / 256};
    frame_add(S.fr, pixel);
  }

  for (int reverse = 0; reverse < 2; reverse++) {
    // At the refresh limit a single rounding error misses an entire
    // projection. Count actual buffer flips, then check every exact boundary.
    assert(capture(10, reverse ? -13 : 13, 1, reverse, 0) == 13);
    for (int i = 0; i < 360; i++) assert(exposure[i] == 1);
    late_at = 50;
    capture(10, .07, 1, reverse, 0);
    assert(unique_frames() == 359);
    late_at = 50;
    capture(10, .07, 2, reverse, 0);
    assert(unique_frames() == 360);  // the next turn filled the gap
    late_at = 50;
    capture(5, .07, 1, reverse, 0);
    assert(unique_frames() == 360);  // enough headroom in a single turn
    const int counts[] = {7, 360, 600, 720, 750, 1200, 1440, 1600, 2000, 3600};
    for (int k = 0; k < (int)(sizeof counts / sizeof counts[0]); ++k) {
      int n = counts[k], sign = reverse ? -1 : 1;
      double phase = 23.625;
      for (int i = 0; i <= n; ++i) {
        double a = phase + sign * i * 360.0 / n;
        assert(frame_index(a, n, reverse, phase) == i % n);
        assert(frame_index(a + 360.0 * 99999, n, reverse, phase) == i % n);
        assert(frame_index(a - 360.0 * 99999, n, reverse, phase) == i % n);
        assert(frame_index(a - sign * .00004, n, reverse, phase) == i % n);
        assert(frame_index(a - sign * .00006, n, reverse, phase) == (i + n - 1) % n);
        assert(frame_index(a + sign * .00006, n, reverse, phase) == i % n);
      }
    }
    assert(capture(5, 30, 1, reverse, 30) == 0);
    assert(capture(5, 390, 1, reverse, 30) == 0);
    assert(capture(5, 31.25, 1, reverse, 30) == (reverse ? 358 : 1));
    assert(capture(5, 29.75, 1, reverse, 30) == (reverse ? 0 : 359));
  }
  capture(5, 0.07, 5, 0, 0);
  for (int i = 0; i < 360; i++) assert(exposure[i] == 10);
  capture(10, 0.07, 2, 0, 0);
  for (int i = 0; i < 360; i++) assert(exposure[i] == 2);

  // The controller must refuse this plan. No missed vsync is needed to lose frames.
  capture(10 * 2 / 1.8, 0.07, 2, 0, 0);
  int unseen = 0;
  for (int i = 0; i < 360; i++) unseen += exposure[i] == 0;
  assert(unseen == 36);
  frames_free(S.fr);
  puts("Angular frame selection OK");
  return 0;
}
