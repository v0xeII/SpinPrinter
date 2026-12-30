// Calibrated printing. Both intervals are half-open in projector pixels.
// The source span is the entire vial, including the black around the part.
// Never derive the scale from the part's changing silhouette.
#pragma once
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
  int w, h;                      // output mode at the time of calibration
  int sw, sh, source_x, source;   // encoded canvas, first vial column, vial width
  int x, width;                   // saved left edge and distance between edges
} VialFit;

static int fit_valid(const VialFit* f, int w, int h) {
  return f->w == w && f->h == h && w > 0 && h > 0 && w <= 8192 && h <= 8192 &&
         f->sw > 0 && f->sw <= 8192 && f->sh > 0 && f->sh <= 8192 &&
         f->source >= 20 && f->source <= f->sw && f->source_x >= 0 && f->source_x <= f->sw - f->source &&
         f->width >= 20 && f->width <= w && f->x >= 0 && f->x <= w - f->width;
}

// Precompute separable resampling weights once per movie. Shrinking integrates
// the full footprint of a pixel. Enlargement interpolates between pixel centres.
// An empty span is black padding. x and y use exactly the same magnification.
typedef struct {
  int lo, hi, first, last;
} Span;

typedef struct {
  VialFit f;
  Span *columns, *rows;
  uint8_t* strip;
  int top, bottom;  // source rows which would be entirely outside the output
} FitMap;

// Coordinates in units of 1/(2*to) source pixels. The two axes share the
// denominator 2*from (area) or 2*to (linear). No cumulative rounding drift.
static Span fit_span(int i, int in, int out, int from, int to) {
  int unit = 2 * to;
  int a = (2 * i - out) * from + in * to;
  int b = a + 2 * from;
  if (b <= 0 || a >= in * unit) return (Span){0};
  if (to > from) {
    int t = a + from - to;
    if (t <= 0) return (Span){0, 0, unit, 0};
    if (t >= (in - 1) * unit) return (Span){in-1, in-1, unit, 0};
    int j = t / unit, r = t % unit;
    return (Span){j, j+1, unit-r, r};
  }
  if (a < 0) a = 0;
  if (b > in * unit) b = in * unit;
  int l = a / unit, r = (b - 1) / unit;
  if (l == r) return (Span){l, r, b-a, 0};
  return (Span){l, r, (l+1)*unit-a, b-r*unit};
}

static int fit_init(FitMap* map, const VialFit* f) {
  map->f = *f;
  map->columns = malloc(f->width * sizeof(Span));
  map->rows = malloc(f->h * sizeof(Span));
  map->strip = malloc((size_t)f->width * f->sh);
  if (!map->columns || !map->rows || !map->strip) return -1;
  for (int x = 0; x < f->width; x++)
    map->columns[x] = fit_span(x, f->source, f->width, f->source, f->width);
  map->top = f->sh;
  map->bottom = 0;
  for (int y = 0; y < f->h; y++) {
    Span s = fit_span(y, f->sh, f->h, f->source, f->width);
    map->rows[y] = s;
    if (s.first > 0) {
      if (s.lo < map->top) map->top = s.lo;
      int end = (s.last ? s.hi : s.lo) + 1;
      if (end > map->bottom) map->bottom = end;
    }
  }
  return 0;
}

static void fit_free(FitMap* m) {
  free(m->columns);
  free(m->rows);
  free(m->strip);
}

static inline uint8_t fit_sample(const uint8_t* p, int step, Span s, int full, int divisor) {
  int sum = p[s.lo * step] * s.first;
  if (s.last) sum += p[s.hi * step] * s.last;
  for (int j = s.lo + 1; j < s.hi; j++) sum += p[j * step] * full;
  return (uint8_t)((sum + divisor / 2) / divisor);
}

// Ignore low-level codec noise only when deciding whether to refuse a job.
// Outside the saved interval the actual output is always exactly zero.
static int has_light(const uint8_t* p, int size) {
  for (int i = 0; i < size; i++) if (p[i] > 8) return 1;
  return 0;
}

static const char* fit_frame(FitMap* m, const uint8_t* src, uint8_t* dst) {
  const VialFit* f = &m->f;
  int full = 2 * f->width, divisor = f->source > f->width ? 2 * f->source : full;
  int end = f->source_x + f->source;
  for (int y = 0; y < f->sh; y++) {
    const uint8_t* row = src + y * f->sw;
    if (has_light(row, f->source_x) || has_light(row + end, f->sw - end))
      return "Свет за краями колбы. Пересчитай свет в SpinSlicer";
    if (y < m->top || y >= m->bottom) {
      if (has_light(row + f->source_x, f->source))
        return "Не хватает высоты кадра. Пересчитай свет в SpinSlicer";
      continue;
    }
    uint8_t* strip = m->strip + y * f->width;
    if (f->width == f->source) memcpy(strip, row + f->source_x, f->width);
    else for (int x = 0; x < f->width; x++)
      strip[x] = fit_sample(row + f->source_x, 1, m->columns[x], full, divisor);
  }
  memset(dst, 0, (size_t)f->w * f->h);
  for (int y = 0; y < f->h; y++) {
    Span s = m->rows[y];
    if (!s.first) continue;
    uint8_t* pixels = dst + y * f->w + f->x;
    if (s.first == divisor) memcpy(pixels, m->strip + s.lo * f->width, f->width);
    else for (int x = 0; x < f->width; x++)
      pixels[x] = fit_sample(m->strip + x, f->width, s, full, divisor);
  }
  return NULL;
}
