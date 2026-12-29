#pragma once
#include <stdint.h>

#include "ui.h"

#include "board.h"

void input_init(const Board& b);  // the encoder on the board's pins (board.h)
void input_config(const Settings& s);
bool input_pressed();
Key input_poll(uint32_t nowMs);  // call often; returns K_NONE when nothing happened
void input_debug(char* out, int n);  // one line for the "ENC" serial command (encoder state)
