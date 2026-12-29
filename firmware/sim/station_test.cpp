// Exercise the board's real state machine with a deterministic clock and radio.
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

using String = std::string;
using arduino_event_id_t = int;
struct arduino_event_info_t { struct { int reason; } wifi_sta_disconnected; };
enum wifi_auth_mode_t { WIFI_AUTH_OPEN, WIFI_AUTH_WPA2_PSK, WIFI_AUTH_WPA_WPA2_PSK,
                        WIFI_AUTH_WPA2_WPA3_PSK, WIFI_AUTH_WPA3_PSK };
enum { WIFI_STA, ARDUINO_EVENT_WIFI_STA_DISCONNECTED, WIFI_REASON_ASSOC_LEAVE, WIFI_REASON_AUTH_FAIL,
       WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT, WIFI_REASON_HANDSHAKE_TIMEOUT, WIFI_REASON_NO_AP_FOUND,
       WIFI_SCAN_RUNNING = -1 };
static int constrain(int n, int lo, int hi) { return std::clamp(n, lo, hi); }
static uint32_t clockMs, step;
uint32_t millis() { auto t = clockMs; clockMs += step; return t; }
static unsigned esp_random() { return 7; }
static struct { uint64_t getEfuseMac() { return 0; } } ESP;
static const String ssid = "Сеть + " + String(21, 's');  // 32 UTF-8 bytes
static const String key(64, 'a');
static struct {
  bool connected = false, client = false;
  String name, password;
  int joins = 0;
  wifi_auth_mode_t minimum{};
  struct Address {
    uint32_t value = 0;
    operator uint32_t() const { return value; }
    String toString() { return "192.0.2.1"; }
  } ip;
  void persistent(bool) {}
  void setAutoReconnect(bool) {}
  bool mode(int) { return true; }
  void onEvent(void (*)(int, arduino_event_info_t), int) {}
  void setMinSecurity(wifi_auth_mode_t mode) { minimum = mode; }
  void begin(const char* network, const char* secret) {
    ++joins;
    name = network;
    password = secret ? secret : "";
  }
  bool isConnected() { return connected; }
  void disconnectAsync() { connected = false; ip.value = 0; }
  Address localIP() { return ip; }
  String SSID() { return name; }
  bool crowded = false;
  String SSID(int i) {
    if (crowded) return i >= 24 ? ssid : ("Lab" + std::to_string(i));
    return i == 0 ? ssid : "Guest";
  }
  int RSSI(int) { return -50; }
  wifi_auth_mode_t encryptionType(int i) { return i == 1 ? WIFI_AUTH_OPEN : WIFI_AUTH_WPA2_PSK; }
  int scanNetworks(bool, bool, bool, int) { return WIFI_SCAN_RUNNING; }
  int scanComplete() { return 3; }
  void scanDelete() {}
  bool softAP(const char*, const char*, int, bool, int) { return true; }
  bool softAPdisconnect(bool) { client = false; return true; }
  int softAPgetStationNum() { return client; }
} WiFi;
static unsigned writes;
struct Preferences {
  bool begin(const char*, bool) { return true; }
  size_t getBytesLength(const char*) { return 0; }
  size_t getBytes(const char*, void*, size_t) { return 0; }
  size_t putBytes(const char*, const void*, size_t size) { ++writes; return size; }
  void end() {}
};

#define SPIN_STATION_TEST
#include "../board/station.cpp"

static bool idle = true, pi, web, submit;
static std::vector<String> replies;
static String result;
static int redraws;
bool ui_radio_idle() { return idle; }
bool ui_pi_address() { return pi; }
void ui_access_point(const char*, const char*, bool) { ++redraws; }
void ui_station(const char*, const char*, bool online) { web = online; }
void ui_portal_status(const char* status) { result = status; }
void ui_radio_reply(const char* reply) { replies.emplace_back(reply); }
void portal_tick(bool enabled, bool ready, const char*, const char*, bool, const char*, unsigned) {
  if (!enabled || !submit) return;
  ++clockMs;  // handling the HTTP request crossed a millisecond boundary
  assert(ready && portal_join(ssid.c_str(), 1, key.c_str()));
  submit = false;
}
static void tick(uint32_t t, bool available = true, unsigned advance = 0) {
  clockMs = t;
  step = advance;
  station_tick(available);
  step = 0;
}

int main() {
  assert(ssid.size() == 32);
  tick(0);
  tick(3000, false);
  assert(station_link() == LinkMode::AccessPoint && redraws == 1);
  WiFi.client = submit = true;
  tick(3200);
  tick(3800);
  assert(result == "JOIN" && !WiFi.joins && redraws == 2);
  tick(4000, true, 1);  // connectProfile reads a later clock than station_tick
  assert(phase == JOIN && WiFi.joins == 1 && WiFi.name == ssid && WiFi.password == key);
  WiFi.connected = true;
  tick(4200);
  assert(!writes && result == "JOIN");  // association alone is not DHCP
  WiFi.ip.value = 1;
  tick(4400);
  assert(writes == 1 && result == "OK" && !web && apRunning);
  WiFi.disconnectAsync();
  tick(4600);
  assert(!strcmp(portalState, "failed") && apRunning);
  submit = true;
  tick(4800);
  tick(5600);
  pi = true;
  tick(7600);
  assert(apRunning && phase == JOIN);  // another route appeared during a phone join
  WiFi.connected = true;
  WiFi.ip.value = 1;
  tick(7800);
  tick(10800);
  assert(station_link() == LinkMode::Network && !web);  // old AP listener
  tick(11000);
  assert(web);
  tick(11200, false);
  assert(!web && station_link() == LinkMode::Network);
  tick(11400);
  char shared[65];
  assert(web && station_share(ssid.c_str(), 1, shared) && shared == key);
  assert(!station_share(ssid.c_str(), 3, shared));
  WiFi.disconnectAsync();
  idle = false;
  tick(12000);
  assert(phase == IDLE && station_link() == LinkMode::Offline);
  idle = true;
  tick(12200);
  assert(phase == RESTORE && WiFi.name == ssid);
  WiFi.connected = true;
  WiFi.ip.value = 1;
  tick(12400);
  WiFi.disconnectAsync();
  tick(14500);
  assert(phase == RESTORE);  // no stale 30-second backoff after successful DHCP
  station_join("Open", 0, "");
  assert(phase == START_JOIN);
  tick(14800);
  assert(phase == JOIN && WiFi.minimum == WIFI_AUTH_OPEN && WiFi.password.empty());
  reason.store(WIFI_REASON_NO_AP_FOUND);
  tick(21500);
  assert(replies.back() == "ERROR STALE" && saved.name == ssid);
  tick(23200);
  assert(phase == RESTORE && WiFi.name == ssid && WiFi.password == key);
  station_scan();
  tick(23500);
  tick(23700);
  assert(replies[1] == "BEGIN" && replies[2] == "AP 0 100 1 0 " + ssid);
  assert(replies[3] == "AP 1 100 2 0 Guest" && replies[4] == "END");
  WifiMenu menu{};
  menu.receiving = true;
  menu.addNetwork(replies[2].c_str() + 3);
  assert(menu.count == 1 && menu.networks[0].name == ssid);
  menu.length = key.copy(menu.password, sizeof menu.password - 1);
  assert(menu.valid());
  menu.join(0, ui_radio_reply, nullptr);
  String command = "EV WIFI JOIN 0 ";
  for (size_t i = 0; i < key.size(); ++i) command += "61";
  assert(replies.back() == command && !menu.length && !*menu.password);
  replies.clear();
  WiFi.crowded = WiFi.connected = true;
  WiFi.name = ssid;
  finishScan(26);
  assert(replies.size() == 18 && replies[16] == "AP 15 100 1 1 " + ssid);
  assert(!station_share("Different", 1, shared));
  assert(!station_share(ssid.c_str(), 0, shared));
}
