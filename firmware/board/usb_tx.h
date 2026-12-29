#pragma once
#include <atomic>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

// The Pi is on the USB cable.
// A line and its "\n" into b. A line too long for b is cut, but it always ends with "\n": without
// it the Raspberry would read it glued to the next line.
static int lineOut(char* b, size_t size, const char* line) {
  int n = snprintf(b, size - 1, "%s", line);
  if (n < 0) n = 0;
  if (n > (int)size - 2) n = (int)size - 2;
  b[n++] = '\n';
  b[n] = 0;
  return n;
}

// One line at a time, whole, from the serial task only (so lines never interleave).
//
// On the chip's own USB port (HWCDC) a line goes straight into the 64-byte USB buffer here. The
// core's Serial.write() hands it to an interrupt that copies chunks into that buffer without
// checking how much fitted: when the buffer had not been picked up yet, the rest of the line was
// lost. The controller saw a quarter of the PONGs as "PONG ...OK", and an "EV UPDATE" cut the same way
// was a press on the screen that did nothing. Here every byte waits for room instead.
#if !defined(ARDUINO) || (ARDUINO_USB_MODE && ARDUINO_USB_CDC_ON_BOOT)
#ifdef ARDUINO
#include "hal/usb_serial_jtag_ll.h"
#endif
static bool usbStalled = false;  // nobody picks the lines up (the controller stopped): drop them, do not wait

static void sendLine(const char* line) {
  static char b[814];
  static bool partial;
  if (usbStalled && !usb_serial_jtag_ll_txfifo_writable()) return;  // a whole line, not a cut one
  // If the host stopped reading between packets, invalidate the truncated
  // hex payload and end its line before sending the next event (e.g. STOP).
  int n = lineOut(b + 2, sizeof b - 2, line);
  const uint8_t* p = (const uint8_t*)b + 2;
  if (partial) {
    b[0] = '!';
    b[1] = '\n';
    p -= 2;
    n += 2;
  }
  uint32_t t0 = micros();
  while (n > 0) {
    if (usb_serial_jtag_ll_txfifo_writable()) {
      uint32_t w = usb_serial_jtag_ll_write_txfifo(p, n);
      if (!w) break;
      usb_serial_jtag_ll_txfifo_flush();  // send it now (one USB packet)
      p += w;
      n -= (int)w;
      t0 = micros();
    } else if (micros() - t0 > 20000) {  // the computer takes a packet every 1 ms when it reads
      break;
    } else {
      delayMicroseconds(20);
    }
  }
  usbStalled = n > 0;
  partial = usbStalled && (partial || p > (const uint8_t*)b + 2);
}

// STOP has its own slot. A blocked USB host must not hold up the serial task
// or let a full UI queue swallow the confirmed stop. Never replay it after
// a long disconnect. Only the serial task writes the hardware FIFO.
static std::atomic<uint32_t> stopDeadline{0};
static bool queueStop(const char* line) {
  if (strcmp(line, "EV STOP")) return false;
  stopDeadline.store((millis() + 1000u) | 1u);  // reserve zero for no request
  return true;
}

static void pollStop() {
  uint32_t deadline = stopDeadline.load();
  if (!deadline) return;
  if ((int32_t)(millis() - deadline) < 0) {
    if (!usb_serial_jtag_ll_txfifo_writable()) return;
    sendLine("EV STOP");
    if (usbStalled) return;
  }
  stopDeadline.store(0);
}
#else
static bool queueStop(const char*) { return false; }
static void pollStop() {}
static void sendLine(const char* line) {
  static char b[812];
  int n = lineOut(b, sizeof b, line);
  Serial.write((const uint8_t*)b, n);
}
#endif
