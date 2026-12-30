#pragma once
#include <stdint.h>

#include "board.h"
#include "panel_sync.h"

// Starts the ILI9341 on the board's pins (board.h). false: no RAM or the SPI did not start.
bool display_init(const Board& b, int syncPin);
const PanelClock& display_clock();
const char* display_sync_name();
int display_width();   // 320 (landscape, config.h TFT_ROTATION)
int display_height();
constexpr int DISPLAY_ROWS = 80;  // 3 strips in landscape, 4 in portrait
uint16_t* display_buffer();
// Call once per UI tick, including when the panel keeps its image.
bool display_refresh_due();
// Send the frame. Only the parts that changed since the last frame go over SPI.
// Returns the number of bytes sent (for the stats on the About screen).
uint32_t display_push(int y);
bool display_backlight(int pct);  // false if PWM setup or duty update failed
