#pragma once
#include <stddef.h>
#include <stdint.h>

// Set at boot, from the same NVS-selected Board as the encoder and motor.
struct Board;
void portal_board(const Board& board, int buzzer);

// The AP serves the shared web UI and handles Wi-Fi locally, even with no USB link.
void portal_tick(bool enabled, bool idle, const char* ip, const char* token, bool web,
                 const char* state = "idle", unsigned port = 80);
bool portal_join(const char* ssid, int mode, const char* password);
// On success, ownership of the socket passes to the serial task.
bool portal_forward(int fd, const char* data, size_t length);
