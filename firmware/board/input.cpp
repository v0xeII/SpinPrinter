#ifdef ARDUINO
#include <Arduino.h>
#include <esp_timer.h>
#include "input.h"
#include "dial.h"
#include "soc/gpio_reg.h"

static_assert(ENC_EDGES == 2 || ENC_EDGES == 4 || ENC_EDGES == 8, "Use 2, 4, or 8 transitions per step");
static DRAM_ATTR int clkPin, dtPin, swPin;
static DRAM_ATTR Dial dial;
static DRAM_ATTR DialInput input;
static DRAM_ATTR bool reverseDial;
static portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;

static inline bool IRAM_ATTR readButton() {
  return ((REG_READ(GPIO_IN_REG) >> swPin) & 1u) == 0;
}

static inline uint8_t IRAM_ATTR readAB() {
  uint32_t pins = REG_READ(GPIO_IN_REG);
  return (((pins >> clkPin) & 1u) << 1) | ((pins >> dtPin) & 1u);
}

// Capture edges even while a frame is being transferred to the display.
static void IRAM_ATTR onEdge() {
  portENTER_CRITICAL_ISR(&mux);
  int delta = dial.edge(readAB(), ENC_EDGES);
  if (reverseDial) delta = -delta;
  if (delta) input.turn(delta, (uint32_t)esp_timer_get_time());
  portEXIT_CRITICAL_ISR(&mux);
}

// Capture fast button clicks/double-clicks between display frames.
static void IRAM_ATTR onSwEdge() {
  portENTER_CRITICAL_ISR(&mux);
  input.button(readButton(), (uint32_t)esp_timer_get_time());
  portEXIT_CRITICAL_ISR(&mux);
}

void input_config(const Settings& s) {
  portENTER_CRITICAL(&mux);
  reverseDial = bool(ENC_REVERSE) != s.reverseDial;
  input.setImmediate(s.immediate);
  portEXIT_CRITICAL(&mux);
}

bool input_pressed() {
  portENTER_CRITICAL(&mux);
  bool pressed = input.pressed();
  portEXIT_CRITICAL(&mux);
  return pressed;
}

void input_init(const Board& b) {
  clkPin = b.joyX;
  dtPin = b.joyY;
  swPin = b.joySw;
  pinMode(clkPin, INPUT_PULLUP);
  pinMode(dtPin, INPUT_PULLUP);
  pinMode(swPin, INPUT_PULLUP);
  dial.prev = readAB();
  input.begin(readButton());
  attachInterrupt(digitalPinToInterrupt(clkPin), onEdge, CHANGE);
  attachInterrupt(digitalPinToInterrupt(dtPin), onEdge, CHANGE);
  attachInterrupt(digitalPinToInterrupt(swPin), onSwEdge, CHANGE);
}

Key input_poll(uint32_t) {
  portENTER_CRITICAL(&mux);
  DialInput::Event event = input.poll(readButton(), (uint32_t)esp_timer_get_time());
  portEXIT_CRITICAL(&mux);
  switch (event) {
    case DialInput::UP: return K_UP;
    case DialInput::DOWN: return K_DOWN;
    case DialInput::CLICK: return K_OK;
    case DialInput::BACK: return K_BACK;
    default: return K_NONE;
  }
}

void input_debug(char* out, int n) {
  snprintf(out, n, "ENC CLK%d=%d DT%d=%d SW%d=%d", clkPin, digitalRead(clkPin),
           dtPin, digitalRead(dtPin), swPin, digitalRead(swPin));
}
#endif
