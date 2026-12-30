// Resource failures with no child process, signals, physical output or motor.
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <signal.h>
#include <stdlib.h>
#include <unistd.h>

static int fail_after = -1;
static int exhausted(void) {
  if (fail_after < 0) return 0;
  if (fail_after-- != 0) return 0;
  errno = ENOMEM;
  return 1;
}
static void* try_malloc(size_t n) { return exhausted() ? NULL : malloc(n); }
static void* try_calloc(size_t count, size_t n) { return exhausted() ? NULL : calloc(count, n); }
static void* try_realloc(void* ptr, size_t n) { return exhausted() ? NULL : realloc(ptr, n); }
static pid_t unavailable(void) { errno = EAGAIN; return -1; }
static int no_signals(pid_t pid, int sig) { assert(0 && "no child was created"); return -1; }
#define fork unavailable
#define kill no_signals
#define malloc try_malloc
#define calloc try_calloc
#define realloc try_realloc
#define main projector_main
#include "../projector/player.c"
#undef main
#undef malloc
#undef calloc
#undef realloc
#undef fork
#undef kill

Out* out_null_open(int w, int h, double hz) { return NULL; }
Out* out_sdl_open(int w, int h, int fullscreen) { return NULL; }
Out* out_drm_open(int w, int h, const char* card) { return NULL; }
int64_t now_ns(void) { return 1000000000; }

static uint32_t pixels[2];
static int flips, stop_on_fill;
static uint32_t* get_buf(Out* o) {
  if (stop_on_fill) {
    stop_on_fill = 0;
    char stop[] = "STOP";
    command(stop);
  }
  return pixels;
}
static int dark(Out* o, int64_t* shown) {
  assert(S.mode == M_BLACK && !pixels[0] && !pixels[1]);
  *shown = now_ns() + 16666667;
  ++flips;
  S.quit = 1;
  return 0;
}

static void expect_dark(int failure) {
  Out out = {.name="fail", .hz=60, .pitch=8, .nbuf=1, .w=2, .h=1, .flip=dark, .back_ptr=get_buf};
  S.quit = 0;
  S.mode = M_ARMED;
  S.turns = 1;
  S.m = (Model){.have=1, .dir=1, .rate=30, .rx=now_ns(), .t=now_ns()};
  flips = 0;
  fail_after = failure;
  run(&out);
  assert(flips == 1);
}

int main(void) {
  char err[100];
  assert(!decode("unused", 1, 2, 1, 0, NULL, err, sizeof err, NULL));
  assert(strstr(err, "ffmpeg"));
  uint8_t sample[] = {99, 200}, back[2];
  proj_w = 2; proj_h = 1;
  for (int k = 0; k < 4; ++k) {
    // At the next block boundary even a failed second realloc must leave
    // all previous frames readable and freeable.
    Frames* f = calloc(1, sizeof *f);
    f->w = 2; f->h = 1;
    for (int i = 0; i < 64; ++i) assert(!frame_add(f, sample));
    fail_after = k;
    assert(frame_add(f, sample) && f->n == 64);
    assert(!frame_unpack(f, 63, back) && !memcmp(back, sample, 2));
    assert(!frame_add(f, sample) && f->n == 65);
    frames_free(f);
  }
  char invalid[][64] = {"A nan 5 1", "A 0 inf 1", "A 0 5 1 nan", "A 0 5 -1"};
  for (int i = 0; i < 4; ++i) {
    command(invalid[i]);
    assert(!S.m.have);
  }
  char load[] = "LOAD 1 unused";
  fail_after = 0;
  command(load);
  assert(!S.loading && !S.fr);
  S.mode = M_IMAGE;
  char missing[] = "IMAGE ";
  command(missing);
  assert(S.mode == M_BLACK);
  S.fr = calloc(1, sizeof *S.fr);
  S.fr->w = 2; S.fr->h = 1;
  assert(!frame_add(S.fr, sample));
  S.load_ready = 1;
  S.m = (Model){.have=1, .dir=1, .rate=0, .rx=now_ns(), .t=now_ns()};
  char arm[] = "ARM 1";
  command(arm);
  assert(S.mode == M_BLACK);  // a fresh position from a stationary motor cannot start exposure
  expect_dark(0);
  expect_dark(1);
  lut[sample[0]] = lut[sample[1]] = 0xffffffff;
  stop_on_fill = 1;
  expect_dark(-1);  // STOP received during unpacking must cancel the pending bright flip
  S.fr->len[0] = 0;  // failed decompression must abort the run
  expect_dark(-1);
  frames_free(S.fr);
  puts("Projector failures leave the output dark");
  return 0;
}
