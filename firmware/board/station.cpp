// Wi-Fi credentials stay on the ESP. Only a DHCP-confirmed profile replaces the last good one.
#ifdef ARDUINO
#include <Arduino.h>
#include <WiFi.h>
#include <Preferences.h>
#include <atomic>
#include "ui.h"
#include "wifi_menu.h"
#include "station.h"

namespace {
struct Profile {
  char name[33];
  char key[65];
  uint8_t mode;
};
Profile saved{}, attempt{};
enum Phase { IDLE, START_SCAN, SCAN, JOIN, RESTORE };
Phase phase = IDLE;
uint32_t started, retryAt, checkAt, nextSave;
bool initialized, loaded, storePending;
std::atomic<bool> online{false};
std::atomic<int> reason{0};

bool enable() {
  if (initialized) return true;
  WiFi.persistent(false);
  WiFi.setAutoReconnect(false);
  if (!WiFi.mode(WIFI_STA)) return false;
  WiFi.onEvent([](arduino_event_id_t, arduino_event_info_t info) {
    reason.store(info.wifi_sta_disconnected.reason);
  }, ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
  initialized = true;
  return true;
}

void connectProfile(const Profile& p, Phase action) {
  phase = action;
  started = millis();
  reason.store(0);
  WiFi.setMinSecurity(p.mode == 3 ? WIFI_AUTH_WPA3_PSK : WIFI_AUTH_WPA2_PSK);
  WiFi.begin(p.name, p.mode ? p.key : nullptr);
}

int security(wifi_auth_mode_t a) {
  if (a == WIFI_AUTH_OPEN) return 0;
  if (a == WIFI_AUTH_WPA2_PSK || a == WIFI_AUTH_WPA_WPA2_PSK || a == WIFI_AUTH_WPA2_WPA3_PSK) return 1;
  if (a == WIFI_AUTH_WPA3_PSK) return 3;
  return 2;
}

void finishScan(int count) {
  phase = IDLE;
  if (count < 0) {
    WiFi.scanDelete();
    ui_radio_reply("ERROR FAILED");
    return;
  }
  String active = WiFi.isConnected() ? WiFi.SSID() : String();
  WifiMenu::Network list[WifiMenu::MAX_AP]{};
  int n = 0;
  for (int i = 0; i < count && i < 255; ++i) {
    String name = WiFi.SSID(i);
    if (!name.length() || name.length() > 32 || strpbrk(name.c_str(), "\r\n\t")) continue;
    int mode = security(WiFi.encryptionType(i));
    int j = 0;
    while (j < n && name != list[j].name) ++j;
    if (j < n) {
      // Never downgrade two same-name APs to an open network.
      int other = list[j].mode;
      if (mode != other) list[j].mode = ((mode == 1 && other == 3) || (mode == 3 && other == 1)) ? 1 : 2;
      continue;
    }
    if (n == WifiMenu::MAX_AP) continue;
    auto& ap = list[n++];
    strcpy(ap.name, name.c_str());
    ap.strength = constrain(2 * (WiFi.RSSI(i) + 100), 0, 100);
    ap.mode = mode;
    ap.active = active == name;
  }
  WiFi.scanDelete();
  ui_radio_reply("BEGIN");
  for (int i = 0; i < n; ++i) {
    char line[80];
    snprintf(line, sizeof line, "AP %d %d %d %d %s", i, list[i].strength, list[i].mode, list[i].active, list[i].name);
    ui_radio_reply(line);
  }
  ui_radio_reply("END");
}

void forgetAttempt() {
  volatile uint8_t* bytes = (volatile uint8_t*)&attempt;
  for (size_t i = 0; i < sizeof attempt; ++i) bytes[i] = 0;
}
}  // namespace

bool station_online() { return online.load(); }

void station_scan() {
  if (!enable()) { ui_radio_reply("ERROR UNAVAILABLE"); return; }
  if (phase == START_SCAN || phase == SCAN) return;  // Back and re-enter while a scan is in flight.
  if (phase == JOIN) { ui_radio_reply("ERROR BUSY"); return; }
  if (phase == RESTORE) WiFi.disconnectAsync();
  // Let an interrupted background association leave the radio before scanning.
  phase = START_SCAN;
  started = millis();
  retryAt = started + 30000;
}

void station_join(const char* ssid, int mode, const char* password) {
  if (phase == START_SCAN || phase == SCAN || phase == JOIN) { ui_radio_reply("ERROR BUSY"); return; }
  if (!enable()) { ui_radio_reply("ERROR UNAVAILABLE"); return; }
  if (phase == RESTORE) WiFi.disconnectAsync();
  snprintf(attempt.name, sizeof attempt.name, "%s", ssid);
  snprintf(attempt.key, sizeof attempt.key, "%s", password);
  attempt.mode = mode;
  connectProfile(attempt, JOIN);
}

void station_tick(bool webReady) {
  uint32_t t = millis();
  if ((int32_t)(t - checkAt) < 0) return;
  checkAt = t + 125;
  if (!loaded) {
    Preferences nvs;
    if (nvs.begin("spinscreen", true)) {
      if (nvs.getBytesLength("station") != sizeof saved ||
          nvs.getBytes("station", &saved, sizeof saved) != sizeof saved ||
          saved.name[32] || saved.key[64] || (saved.mode != 0 && saved.mode != 1 && saved.mode != 3))
        saved = {};
      nvs.end();
    }
    loaded = true;
  }
  if (phase == START_SCAN && t - started >= 250) {
    phase = SCAN;
    int n = WiFi.scanNetworks(true, false, false, 220);
    if (n != WIFI_SCAN_RUNNING) finishScan(n);
  } else if (phase == SCAN) {
    int n = WiFi.scanComplete();
    if (n != WIFI_SCAN_RUNNING || t - started > 16000) finishScan(n);
  }
  bool up = initialized && WiFi.isConnected() && (uint32_t)WiFi.localIP() != 0;
  if (phase == JOIN || phase == RESTORE) {
    const bool manual = phase == JOIN;
    const auto& wanted = manual ? attempt : saved;
    int error = reason.load();
    if (up && WiFi.SSID() == wanted.name) {
      phase = IDLE;
      if (manual) {
        saved = attempt;
        storePending = true;
        nextSave = t;
        forgetAttempt();
        ui_radio_reply("OK ESP32");
      }
    } else if (t - started > 22000 || (error && error != WIFI_REASON_ASSOC_LEAVE && t - started > 6500)) {
      WiFi.disconnectAsync();
      phase = IDLE;
      retryAt = t + (manual ? 1500 : 30000);
      if (manual) {
        forgetAttempt();
        const bool auth = error == WIFI_REASON_AUTH_FAIL || error == WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT ||
                          error == WIFI_REASON_HANDSHAKE_TIMEOUT;
        ui_radio_reply(auth ? "ERROR AUTH" : error == WIFI_REASON_NO_AP_FOUND ? "ERROR STALE" : "ERROR TIMEOUT");
      }
    }
  }
  if (phase == IDLE && !up && saved.name[0] && (int32_t)(t - retryAt) >= 0 && ui_radio_idle()) {
    retryAt = t + 30000;
    if (enable()) connectProfile(saved, RESTORE);
  }
  if (storePending && ui_radio_idle() && (int32_t)(t - nextSave) >= 0) {
    nextSave = t + 30000;
    Preferences nvs;
    if (nvs.begin("spinscreen", false)) {
      storePending = nvs.putBytes("station", &saved, sizeof saved) != sizeof saved;
      nvs.end();
    }
  }
  online.store(up);
  static uint32_t lastIp;
  static bool lastWeb;
  uint32_t ip = up ? (uint32_t)WiFi.localIP() : 0;
  bool web = up && webReady;
  if (ip != lastIp || web != lastWeb || (up && storePending)) {
    lastIp = ip;
    lastWeb = web;
    ui_station(up ? WiFi.SSID().c_str() : "", up ? WiFi.localIP().toString().c_str() : "", web);
  }
}
#endif
