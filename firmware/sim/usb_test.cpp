// Simulate the ESP32-C3's single 64-byte USB FIFO and a host that pauses reads.
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <string>

static std::string wire;
static uint32_t clockMs, clockUs;
static int slots;
static bool stalledWrite;
static uint32_t millis() { return clockMs; }
static uint32_t micros() { return clockUs; }
static void delayMicroseconds(unsigned n) { clockUs += n; }
static bool usb_serial_jtag_ll_txfifo_writable() { return slots > 0; }
static unsigned usb_serial_jtag_ll_write_txfifo(const uint8_t* p, int n) {
  if (stalledWrite) return 0;
  assert(slots > 0);
  --slots;
  n = std::min(n, 64);
  wire.append((const char*)p, n);
  return n;
}
static void usb_serial_jtag_ll_txfifo_flush() {}

#include "usb_tx.h"

int main() {
  std::string frame = "WEB 1 1 " + std::string(96, 'a');
  slots = 1;
  sendLine(frame.c_str());
  assert(wire == frame.substr(0, 64) && clockUs <= 20020);
  auto elapsed = clockUs;
  assert(queueStop("EV STOP") && !queueStop("EV LIST"));
  for (clockMs = 0; clockMs < 120; ++clockMs) {
    pollStop();
    sendLine("WEB?");
  }
  assert(clockUs == elapsed);  // no repeated blocking when the host stops
  slots = 8;
  pollStop();
  pollStop();
  sendLine("PONG");
  assert(wire == frame.substr(0, 64) + "!\nEV STOP\nPONG\n");
  wire.clear();
  sendLine(frame.c_str());
  assert(wire == frame + "\n");

  wire.clear();
  stalledWrite = true;
  assert(queueStop("EV STOP"));
  pollStop();
  stalledWrite = false;
  clockMs += 1100;
  pollStop();
  assert(wire.empty());  // never replay an expired command
  clockMs = UINT32_MAX - 999;
  assert(queueStop("EV STOP"));
  clockMs = 0;
  pollStop();
  assert(wire == "EV STOP\n");
}
