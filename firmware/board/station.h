#pragma once
#include <stdint.h>

void station_scan();
void station_join(const char* ssid, int mode, const char* password);
void station_tick(bool webReady);
bool station_online();
