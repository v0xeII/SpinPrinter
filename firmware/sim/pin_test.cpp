// The same boot decision used by the board, including updates from older releases.
#include "board.h"

#include <cassert>
#include <cstring>

int main() {
  const Board fresh = board_for_boot(nullptr);
  char sig[96];
  board_sig(fresh, sig, sizeof sig);
#ifdef SPIN_RIBBON
  assert(!strcmp(sig, "9,8,6,7,5,-1,1,40,0,0,1,2,3,4,0,0,0,0,10,21"));
#else
  assert(!strcmp(sig, "5,6,7,8,9,-1,1,40,0,0,1,0,1,3,0,0,0,4,10,21"));
#endif
  assert(board_can_apply_profile(fresh));

  Board saved = fresh;
  saved.rotation = 3;
  saved.spiMhz = 20;
  saved.en = 255;
  [[maybe_unused]] const Board expected = saved;
  // Upgrade from the other layout, then reboot with the saved profile.
  const bool toRibbon = fresh.tftCs == 5;
  saved.joyX = toRibbon ? 0 : 2;
  saved.joyY = toRibbon ? 1 : 3;
  saved.joySw = toRibbon ? 3 : 4;
  saved.step = toRibbon ? 4 : 0;
  saved.tftScl = toRibbon ? 5 : 9;
  saved.tftSda = toRibbon ? 6 : 8;
  saved.tftRes = toRibbon ? 7 : 6;
  saved.tftDc = toRibbon ? 8 : 7;
  saved.tftCs = toRibbon ? 9 : 5;
  assert(board_can_apply_profile(saved));
  Board got = board_for_boot(&saved);
#if defined(SPIN_RIBBON) || defined(SPIN_STANDARD)
  assert(!strcmp(SPIN_BUILD, "profile"));
  assert(!memcmp(&got, &expected, sizeof got));
#elif defined(SPIN_RELEASE)
  assert(!strcmp(SPIN_BUILD, "release"));
  assert(!memcmp(&got, &saved, sizeof got));
#else
  assert(!memcmp(&got, &fresh, sizeof got));
#endif
  Board again = board_for_boot(&got);
  assert(!memcmp(&got, &again, sizeof got));
  for (int i = 0; i < 7; ++i) {
    Board custom = saved;
    if (i == 0) custom.tftScl = 2;
    if (i == 1) custom.step = 5;
    if (i == 2) custom.tftDc = custom.tftCs;
    if (i == 3) custom.dir = 0;
    if (i == 4) custom.en = 2;
    if (i == 5) custom.tftBlk = 1;
    if (i == 6) custom.joyX = custom.step;
    assert(!board_can_apply_profile(custom));
#ifdef SPIN_RELEASE
    got = board_for_boot(&custom);
    assert(!memcmp(&got, &custom, sizeof got));
#endif
  }
  puts(sig);
}
