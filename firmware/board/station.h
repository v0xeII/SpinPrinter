#pragma once
#include <stdint.h>

void station_scan();
void station_join(const char* ssid, int mode, const char* password);
void station_tick(bool webReady);
enum class LinkMode { Offline, Network, AccessPoint };
LinkMode station_link();
bool station_share(const char* ssid, int mode, char* key);
