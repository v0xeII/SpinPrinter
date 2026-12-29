// A local draft in projector coordinates. Pixel counts are never shown as
// settings. Keep the two end points exact, including odd widths, until SAVE.
#pragma once

#include <string.h>

struct VialFit {
  enum Control { LEFT_EDGE, RIGHT_EDGE, WIDTH, SHIFT, RECALL, SAVE, COUNT };
  struct Bounds { int left, right; };
  struct Entry { Bounds bounds; char date[12]; };
  static constexpr int MIN_PREVIEW = 20;
  static constexpr int HISTORY = 3;

  int width = 0, left = 0, right = 0, sel = 0;
  bool dirty = false, saving = false, recalling = false;
  float sent = -1;
  int choices = 1, pick = 0;
  Bounds before = {};
  Entry items[HISTORY + 1] = {};  // the opening position always occupies row 0

  bool begin(int w, int l, int r) {
    if (w < MIN_PREVIEW || w > 16384 || l < 0 || r < MIN_PREVIEW || r > w || l > r - MIN_PREVIEW) return false;
    *this = VialFit{};
    width = w;
    left = l;
    right = r;
    items[0].bounds = {l, r};
    return true;
  }
  void remember(int w, int l, int r, const char* date) {
    if (w != width || choices > HISTORY || l < 0 || r > w || r < 128 || l > r - 128 || r - l > 3840) return;
    if (strlen(date) != 11) return;
    for (int i = 0; i < 11; ++i) {
      char separator = i == 2 ? '.' : i == 5 ? ' ' : i == 8 ? ':' : 0;
      if (separator ? date[i] != separator : date[i] < '0' || date[i] > '9') return;
    }
    for (int i = 0; i < choices; ++i)
      if (items[i].bounds.left == l && items[i].bounds.right == r) return;
    items[choices].bounds = {l, r};
    memcpy(items[choices++].date, date, 12);
  }
  void set(Bounds b) {
    if (b.left == left && b.right == right) return;
    left = b.left;
    right = b.right;
    dirty = true;
  }
  void step(int move) {
    auto limit = [](int v, int lo, int hi) { return v < lo ? lo : v > hi ? hi : v; };
    switch (sel) {
      case LEFT_EDGE:
        set({limit(left + move, 0, right - MIN_PREVIEW), right});
        break;
      case RIGHT_EDGE:
        set({left, limit(right + move, left + MIN_PREVIEW, width)});
        break;
      case WIDTH: {
        // One step moves both rails. Stop at the first wall to keep the axis fixed.
        int maxGrow = left < width - right ? left : width - right;
        int grow = limit(move, -(right - left - MIN_PREVIEW) / 2, maxGrow);
        set({left - grow, right + grow});
        break;
      }
      case SHIFT: {
        int shift = limit(move, -left, width - right);
        set({left + shift, right + shift});
        break;
      }
    }
  }
};
