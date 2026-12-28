// The board's wiring (pins, screen and joystick settings) as values, not only as config.h macros.
//
// The board keeps its wiring in its own flash (NVS, key "board"). Which wiring is used at start:
//  * your own build (Arduino IDE, arduino-cli): the pins in config.h. They are also saved, so the
//    board remembers them;
//  * a release build (made by GitHub, -DSPIN_RELEASE=1): the wiring the board has saved. So a
//    release can go onto any board over the air from the Raspberry and keep its pins. A board that
//    has saved nothing yet (a new one) takes the release's config.h;
//  * the two explicit USB pin profiles set the display, rotary encoder and STEP pins together.
#pragma once
#include <stdint.h>
#include <stdio.h>

#include "config.h"

struct Board {
  uint8_t tftScl, tftSda, tftRes, tftDc, tftCs, tftBlk;
  uint8_t rotation, spiMhz, spiMode, invert, bgr;
  uint8_t joyX, joyY, joySw, swapXY, invY, invX;
  uint8_t step, dir, en;
};

static inline Board board_compiled() {
  return Board{PIN_TFT_SCL, PIN_TFT_SDA, PIN_TFT_RES, PIN_TFT_DC, PIN_TFT_CS,
               (uint8_t)(PIN_TFT_BLK < 0 ? 255 : PIN_TFT_BLK),
               TFT_ROTATION, TFT_SPI_MHZ, TFT_SPI_MODE, TFT_INVERT, TFT_BGR,
               PIN_JOY_X, PIN_JOY_Y, PIN_JOY_SW, JOY_SWAP_XY, JOY_INVERT_Y, JOY_INVERT_X,
               PIN_STEP, PIN_DIR, (uint8_t)(PIN_EN < 0 ? 255 : PIN_EN)};
}

// Keep custom wiring if a profile would take over a pin used by another output.
static inline bool board_can_apply_profile(const Board& b) {
  const uint8_t pins[] = {b.tftScl, b.tftSda, b.tftRes, b.tftDc, b.tftCs};
  unsigned mask = 0;
  for (uint8_t p : pins) {
    if (p < 5 || p > 9) return false;
    mask |= 1u << p;
  }
  if (mask != 0x3e0) return false;
  const uint8_t controls[] = {b.joyX, b.joyY, b.joySw, b.step};
  for (uint8_t p : controls) {
    if (p > 4 || (mask & (1u << p))) return false;
    mask |= 1u << p;
  }
  return b.tftBlk > 9 && b.dir > 9 && b.en > 9;
}

static inline Board board_for_boot(const Board* saved) {
  Board desired = board_compiled();
#ifdef SPIN_RELEASE
  if (saved) {
#if defined(SPIN_RIBBON) || defined(SPIN_STANDARD)
    if (board_can_apply_profile(*saved)) {
      Board b = *saved;
      b.tftScl = desired.tftScl;
      b.tftSda = desired.tftSda;
      b.tftRes = desired.tftRes;
      b.tftDc = desired.tftDc;
      b.tftCs = desired.tftCs;
      b.joyX = desired.joyX;
      b.joyY = desired.joyY;
      b.joySw = desired.joySw;
      b.step = desired.step;
      return b;
    }
#endif
    return *saved;
  }
#endif
  return desired;
}

// "43,44,1,..." in the order of PIN_SIG in ui.cpp (the Raspberry compares the two)
static inline void board_sig(const Board& b, char* out, size_t n) {
  snprintf(out, n, "%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d", b.tftScl, b.tftSda, b.tftRes,
           b.tftDc, b.tftCs, b.tftBlk == 255 ? -1 : b.tftBlk, b.rotation, b.spiMhz, b.spiMode, b.invert, b.bgr,
           b.joyX, b.joyY, b.joySw, b.swapXY, b.invY, b.invX, b.step, b.dir, b.en == 255 ? -1 : b.en);
}

#if defined(SPIN_RIBBON) || defined(SPIN_STANDARD)
// An explicit pin override must never be treated as a universal OTA update.
#define SPIN_BUILD "profile"
#elif defined(SPIN_RELEASE)
#define SPIN_BUILD "release"
#else
#define SPIN_BUILD "local"
#endif
