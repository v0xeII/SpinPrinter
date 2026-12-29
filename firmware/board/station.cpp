// Only a DHCP-confirmed profile replaces the last good one. An on-screen network
// selection can also connect the Pi over USB after matching its independent scan.
#ifdef ARDUINO
#include <Arduino.h>
#include <WiFi.h>
#include <Preferences.h>
#include <esp_random.h>
#endif
#if defined(ARDUINO) || defined(SPIN_STATION_TEST)
#include <atomic>
#include "setup_portal.h"
#include "ui.h"
#include "usb_identity.h"
#include "wifi_menu.h"
#include "station.h"

namespace {
struct Profile {
  char name[33];
  char key[65];
  uint8_t mode;
};
Profile saved{}, attempt{};
enum Phase { IDLE, START_SCAN, SCAN, START_JOIN, JOIN, RESTORE };
Phase phase = IDLE;
uint32_t started, retryAt, checkAt, nextSave;
bool initialized, loaded, storePending;
std::atomic<LinkMode> linkMode{LinkMode::Offline};
const char* portalState = "idle";
std::atomic<int> reason{0};
bool apRunning, portalAttempt, apClient;
char apName[20], apKey[13], formToken[17];
uint32_t offlineSince, nextAP, stopAfter;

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
  WiFi.setMinSecurity(!p.mode ? WIFI_AUTH_OPEN : p.mode == 3 ? WIFI_AUTH_WPA3_PSK : WIFI_AUTH_WPA2_PSK);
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
    if (n == WifiMenu::MAX_AP) {
      // A low-signal active network must remain selectable for a Pi retry.
      if (name != active) continue;
      --n;
    }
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
    snprintf(line, sizeof line, "AP %d %d %d %d %.32s", i, list[i].strength, list[i].mode, list[i].active, list[i].name);
    ui_radio_reply(line);
  }
  ui_radio_reply("END");
}

void randomString(char* out, size_t n) {
  const char alphabet[] = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  for (size_t i = 0; i < n; ++i) out[i] = alphabet[esp_random() & 31];
  out[n] = 0;
}

void updateAccessPoint(uint32_t t, bool up) {
  const bool needed = !up && !ui_pi_address();
  if (!needed) offlineSince = t;
  if (apRunning && !needed && !portalAttempt && ui_radio_idle() && (int32_t)(t - stopAfter) >= 0) {
    portal_tick(false, false, "192.168.4.1", formToken, false);
    if (!WiFi.softAPdisconnect(true)) return;
    apRunning = apClient = false;
    memset(apKey, 0, sizeof apKey);
    memset(formToken, 0, sizeof formToken);
    ui_access_point("", "", false);
  }
  if (!apRunning && needed && phase == IDLE && ui_radio_idle() &&
      t - offlineSince >= (saved.name[0] ? 10000u : 3000u) && (int32_t)(t - nextAP) >= 0) {
    nextAP = t + 15000;
    if (!enable()) return;
    // The radio is on before esp_random is used. Never reuse a previous setup key.
    snprintf(apName, sizeof apName, "Spin-%06X", (unsigned)(ESP.getEfuseMac() >> 24) & 0xFFFFFF);
    randomString(apKey, 12);
    randomString(formToken, 16);
    portalState = "idle";
    apRunning = WiFi.softAP(apName, apKey, 1, false, 3);
    if (!apRunning) WiFi.softAPdisconnect(true);
    else ui_access_point(apName, apKey, false);
  }
  if (apRunning) {
    bool client = WiFi.softAPgetStationNum() != 0;
    if (client != apClient) {
      apClient = client;
      ui_access_point(apName, apKey, apClient);
    }
    // The router can disappear during the grace period after DHCP. Unlock
    // the phone's form again instead of reporting "connected" indefinitely.
    if (!up && !strcmp(portalState, "connected")) portalState = "failed";
  }
}

void forgetAttempt() {
  volatile uint8_t* bytes = (volatile uint8_t*)&attempt;
  for (size_t i = 0; i < sizeof attempt; ++i) bytes[i] = 0;
}
}  // namespace

LinkMode station_link() { return linkMode.load(); }

void station_scan() {
  if (!enable()) { ui_radio_reply("ERROR UNAVAILABLE"); return; }
  if (phase == START_SCAN || phase == SCAN) return;  // Back and re-enter while a scan is in flight.
  if (phase == START_JOIN || phase == JOIN) { ui_radio_reply("ERROR BUSY"); return; }
  if (phase == RESTORE) WiFi.disconnectAsync();
  // Let an interrupted background association leave the radio before scanning.
  phase = START_SCAN;
  started = millis();
  retryAt = started + 30000;
}

void station_join(const char* ssid, int mode, const char* password) {
  if (phase == START_SCAN || phase == SCAN || phase == START_JOIN || phase == JOIN) { ui_radio_reply("ERROR BUSY"); return; }
  if (!enable()) { ui_radio_reply("ERROR UNAVAILABLE"); return; }
  bool switching = phase == RESTORE || WiFi.isConnected();
  if (switching) WiFi.disconnectAsync();
  snprintf(attempt.name, sizeof attempt.name, "%s", ssid);
  snprintf(attempt.key, sizeof attempt.key, "%s", password);
  attempt.mode = mode;
  if (portalAttempt || switching) {
    // Let the phone receive the reply, or the previous association stop.
    started = millis();
    phase = START_JOIN;
  } else connectProfile(attempt, JOIN);
}

bool station_share(const char* ssid, int mode, char* key) {
  // The chosen ESP profile must still match the Pi's network and security mode.
  if (!initialized || phase != IDLE || !WiFi.isConnected() || WiFi.SSID() != ssid ||
      strcmp(saved.name, ssid) || mode != saved.mode) return false;
  strcpy(key, saved.key);
  return true;
}

bool portal_join(const char* ssid, int mode, const char* password) {
  if (!apRunning || phase != IDLE || !ui_radio_idle() || WiFi.isConnected()) return false;
  stopAfter = millis() + 2500;
  portalAttempt = true;
  portalState = "joining";
  station_join(ssid, mode, password);
  ui_portal_status("JOIN");
  return true;
}

void station_tick(bool webReady) {
  uint32_t t = millis();
  static uint32_t pollAt;
  if (apRunning && (int32_t)(t - pollAt) >= 0) {
    pollAt = t + 12;
    portal_tick(true, phase == IDLE && ui_radio_idle() && !WiFi.isConnected(),
                "192.168.4.1", formToken, webReady, portalState);
    // A submitted form can have set started after the tick's first millis().
    t = millis();
  }
  if ((int32_t)(t - checkAt) < 0) return;
  checkAt = t + 125;
  if (!loaded) {
    Preferences nvs;
    if (nvs.begin(BOARD_NVS, true)) {
      if (nvs.getBytesLength("station") != sizeof saved ||
          nvs.getBytes("station", &saved, sizeof saved) != sizeof saved ||
          saved.name[32] || saved.key[64] || (saved.mode != 0 && saved.mode != 1 && saved.mode != 3))
        saved = {};
      nvs.end();
    }
    loaded = true;
  }
  if (phase == START_JOIN && t - started >= (portalAttempt ? 750u : 250u)) {
    if (ui_radio_idle()) {
      connectProfile(attempt, JOIN);
      return;  // the new started can be newer than t
    }
    forgetAttempt();
    phase = IDLE;
    if (portalAttempt) {
      portalAttempt = false;
      portalState = "failed";
      ui_portal_status("ERROR BUSY");
    } else ui_radio_reply("ERROR BUSY");
  } else if (phase == START_SCAN && t - started >= 250) {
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
      retryAt = t + 1500;
      if (manual) {
        saved = attempt;
        storePending = true;
        nextSave = t;
        forgetAttempt();
        if (portalAttempt) {
          portalState = "connected";
          stopAfter = t + 3000;
          ui_portal_status("OK");
        }
        else ui_radio_reply("OK ESP32");
        portalAttempt = false;
      }
    } else if (t - started > 22000 || (error && error != WIFI_REASON_ASSOC_LEAVE && t - started > 6500)) {
      WiFi.disconnectAsync();
      phase = IDLE;
      retryAt = t + (manual ? 1500 : 30000);
      if (manual) {
        forgetAttempt();
        const bool auth = error == WIFI_REASON_AUTH_FAIL || error == WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT ||
                          error == WIFI_REASON_HANDSHAKE_TIMEOUT;
        const char* message = auth ? "ERROR AUTH" : error == WIFI_REASON_NO_AP_FOUND ? "ERROR STALE" : "ERROR TIMEOUT";
        if (portalAttempt) {
          portalState = auth ? "auth" : error == WIFI_REASON_NO_AP_FOUND ? "not_found" : "failed";
          ui_portal_status(message);
        }
        else ui_radio_reply(message);
        portalAttempt = false;
      }
    }
  }
  if (phase == IDLE && !up && saved.name[0] && (int32_t)(t - retryAt) >= 0 && ui_radio_idle()
      && !(apRunning && WiFi.softAPgetStationNum())) {
    retryAt = t + 30000;
    if (enable()) connectProfile(saved, RESTORE);
  }
  if (storePending && ui_radio_idle() && (int32_t)(t - nextSave) >= 0) {
    nextSave = t + 30000;
    Preferences nvs;
    if (nvs.begin(BOARD_NVS, false)) {
      storePending = nvs.putBytes("station", &saved, sizeof saved) != sizeof saved;
      nvs.end();
    }
  }
  updateAccessPoint(t, up);
  LinkMode mode = apRunning ? LinkMode::AccessPoint : up ? LinkMode::Network : LinkMode::Offline;
  bool web = mode == LinkMode::Network && station_link() == mode && webReady;
  linkMode.store(mode);
  static uint32_t lastIp;
  static bool lastWeb;
  uint32_t ip = up ? (uint32_t)WiFi.localIP() : 0;
  static char lastName[33];
  if (ip != lastIp || web != lastWeb || (up && strcmp(lastName, saved.name))) {
    snprintf(lastName, sizeof lastName, "%s", up ? saved.name : "");
    lastIp = ip;
    lastWeb = web;
    ui_station(up ? WiFi.SSID().c_str() : "", up ? WiFi.localIP().toString().c_str() : "", web);
  }
}
#endif
