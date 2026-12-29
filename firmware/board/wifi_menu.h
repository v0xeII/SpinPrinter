// The dial selects one network. ESP32 and Pi independently verify it before joining.
#pragma once

#include <stdint.h>
#include <stdio.h>
#include <string.h>

struct WifiMenu {
  enum Stage { SCANNING, NETWORKS, PASSWORD, OPEN_NETWORK, JOINING, FAILED };
  struct Network {
    char name[33];
    int id, strength, mode;
    bool active;
  };
  static constexpr int MAX_AP = 16;
  Network networks[MAX_AP];
  Stage stage;
  int count, selected, key;
  bool upper, symbols, receiving;
  float started;
  char password[65];
  int length;

  void clearPassword() {
    volatile char* bytes = password;
    for (unsigned i = 0; i < sizeof password; ++i) bytes[i] = 0;
    length = key = 0;
    upper = symbols = false;
  }

  void scan(float t) {
    clearPassword();
    count = selected = 0;
    stage = SCANNING;
    started = t;
    receiving = false;
  }

  void addNetwork(const char* args) {
    if (!receiving || count == MAX_AP) return;
    Network ap = {};
    int active, used = 0;
    if (sscanf(args, "%d %d %d %d%n", &ap.id, &ap.strength, &ap.mode, &active, &used) != 4 ||
        args[used] != ' ' || ap.id < 0 || ap.id >= MAX_AP || ap.mode < 0 || ap.mode > 3 ||
        ap.strength < 0 || ap.strength > 100) return;
    const char* name = args + used + 1;
    if (!name[0] || strlen(name) >= sizeof ap.name) return;
    for (int i = 0; i < count; ++i) if (networks[i].id == ap.id) return;
    strcpy(ap.name, name);
    ap.active = active != 0;
    networks[count++] = ap;
  }

  const char* keys() const {
    if (symbols) return "!@#$%^&*()[]{}<>/\\|~+=-_:;.,?'\"` ";
    return upper ? "1234567890ABCDEFGHIJKLMNOPQRSTUVWXYZ.-_ " : "1234567890abcdefghijklmnopqrstuvwxyz.-_ ";
  }

  bool valid() const {
    if (stage == OPEN_NETWORK) return true;
    if (networks[selected].mode == 3) return length >= 1 && length <= 63;  // WPA3 SAE
    if (length == 64) return strspn(password, "0123456789abcdefABCDEF") == 64;
    return length >= 8 && length <= 63;
  }

  bool typeKey() {
    const char* chars = keys();
    int n = (int)strlen(chars);
    if (key < n) {
      if (length < 64) {
        password[length++] = chars[key];
        password[length] = 0;
      }
    } else if (key == n) {
      if (!symbols) upper = !upper;
      symbols = false;
      key = 10;
    } else if (key == n + 1) {
      symbols = !symbols;
      key = 0;
    } else if (key == n + 2) {
      if (length) password[--length] = 0;
    } else return valid();
    return false;
  }

  static int appendHex(char* dest, const char* data, int length) {
    static const char digits[] = "0123456789abcdef";
    for (int i = 0; i < length; ++i) {
      uint8_t c = data[i];
      *dest++ = digits[c >> 4];
      *dest++ = digits[c & 15];
    }
    *dest = 0;
    return 2 * length;
  }

  void join(float t, void (*send)(const char*), void (*station)(const char*, int, const char*)) {
    stage = JOINING;
    started = t;
    if (station) {
      auto& ap = networks[selected];
      station(ap.name, ap.mode, password);
      clearPassword();
      return;
    }
    // Whitespace and punctuation cannot break up a serial line. The hex encoding
    // is reversible so the entire command must be excluded from diagnostic logs.
    char cmd[152];
    int pos = snprintf(cmd, sizeof cmd, "EV WIFI JOIN %d ", networks[selected].id);
    if (!length) cmd[pos++] = '-';
    else pos += appendHex(cmd + pos, password, length);
    cmd[pos] = 0;
    clearPassword();
    send(cmd);
    volatile char* bytes = cmd;
    while (pos > 0) bytes[--pos] = 0;
  }
};
