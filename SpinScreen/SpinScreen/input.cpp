#ifdef ARDUINO
#include "input.h"
#include "dial.h"
#include <Arduino.h>

static_assert(ENC_EDGES == 2 || ENC_EDGES == 4, "Use 2 or 4 transitions per detent");
static int clkPin, dtPin, swPin;
static Dial dial;
static DialButton button;
static portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;
static volatile int pending = 0;

static uint8_t readAB() {
  return (digitalRead(clkPin) << 1) | digitalRead(dtPin);
}

// Capture edges even while a frame is being transferred to the display.
static void onEdge() {
  portENTER_CRITICAL_ISR(&mux);
  int delta = dial.edge(readAB(), ENC_EDGES);
  if (ENC_REVERSE) delta = -delta;
  if (pending + delta >= -32 && pending + delta <= 32) pending = pending + delta;
  portEXIT_CRITICAL_ISR(&mux);
}

void input_init(const Board& b) {
  clkPin = b.joyX;
  dtPin = b.joyY;
  swPin = b.joySw;
  pinMode(clkPin, INPUT_PULLUP);
  pinMode(dtPin, INPUT_PULLUP);
  pinMode(swPin, INPUT_PULLUP);
  dial.prev = readAB();
  attachInterrupt(digitalPinToInterrupt(clkPin), onEdge, CHANGE);
  attachInterrupt(digitalPinToInterrupt(dtPin), onEdge, CHANGE);
}

Key input_poll(uint32_t now) {
  DialButton::Event event = button.poll(digitalRead(swPin) == LOW, now);
  portENTER_CRITICAL(&mux);
  int step = (pending > 0) - (pending < 0);
  pending = pending - step;
  if (button.raw || button.down || event != DialButton::NONE) {
    pending = 0;
    step = 0;
  }
  portEXIT_CRITICAL(&mux);
  if (event == DialButton::BACK) return K_BACK;
  if (event == DialButton::CLICK) return K_OK;
  return step > 0 ? K_DOWN : step < 0 ? K_UP : K_NONE;
}

void input_debug(char* out, int n) {
  snprintf(out, n, "ENC CLK%d=%d DT%d=%d SW%d=%d", clkPin, digitalRead(clkPin),
           dtPin, digitalRead(dtPin), swPin, digitalRead(swPin));
}
#endif
