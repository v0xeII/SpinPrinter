// ============================================================
//  SpinScreen config: железо принтера.
//    плата    ESP32-C3 SuperMini
//    экран    ILI9341 2.8" 240x320 (SPI, LED -> 3V3)
//    ручка    5-пиновый энкодер (CLK / DT / SW, VCC -> 3V3)
//    мотор    шаговый, драйвер TMC2209 (STEP / DIR / EN)
//    пищалка  пассивная на GPIO 20
//    с Pi     USB-кабель
//  Номера пинов = номера GPIO, подписанные на плате.
// ============================================================
#pragma once

#define FW_VERSION "0.8.13"

// ---------- Экран ILI9341 2.8" 240x320 (SPI, LED -> 3V3) ----------
#if defined(SPIN_RIBBON) && defined(SPIN_STANDARD)
#error "Choose one wiring profile"
#endif
#ifdef SPIN_RIBBON
// Шлейф в порядке контактов модуля, от USB-C вниз: CS, RESET, DC, SDI, SCK.
#define PIN_TFT_SCL 9
#define PIN_TFT_SDA 8
#define PIN_TFT_RES 6
#define PIN_TFT_DC  7
#define PIN_TFT_CS  5
#else
#define PIN_TFT_SCL 5
#define PIN_TFT_SDA 6
#define PIN_TFT_RES 7
#define PIN_TFT_DC  8
#define PIN_TFT_CS  9
#endif
#define PIN_TFT_BLK -1   // LED wired directly to 3V3

#define TFT_ROTATION 1   // 1 или 3: экран лёжа (320 x 240), 3 = перевёрнут на 180°
#define TFT_SPI_MHZ 40   // 40 МГц (80/2 на ESP32-C3; при помехах на проводах — 27)
#define TFT_SPI_MODE 0   // режим SPI 0 для ILI9341
#define TFT_INVERT 0     // ILI9341: без инверсии
#define TFT_BGR 1        // ILI9341: порядок BGR

// Rotary encoder (5-pin breakout, VCC -> 3V3, GND -> GND). Keep existing NVS and SpinPi pin slots.
#ifdef SPIN_RIBBON
// Right header from USB-C: 5V (unused), GND, 3V3, SW, DT, CLK, spare, STEP.
#define PIN_JOY_X 2
#define PIN_JOY_Y 3
#define PIN_JOY_SW 4
#define PIN_STEP 0
#else
#define PIN_JOY_X 0   // CLK / A
#define PIN_JOY_Y 1   // DT / B
#define PIN_JOY_SW 3  // SW (push to GND)
#define PIN_STEP 4
#endif
#define ENC_EDGES 4   // transitions per detent (2 or 4)
#define ENC_REVERSE 0 // 1 to reverse rotation
// Reserved fields in the existing board signature.
#define JOY_SWAP_XY 0
#define JOY_INVERT_Y 0
#define JOY_INVERT_X 0

// ---------- Шаговый мотор (TMC2209 в режиме STEP/DIR) ----------
#define PIN_DIR  10
#define PIN_EN   21   // EN у драйвера: LOW = мотор включён

// ---------- Пищалка ----------
#define PIN_BUZZER 20

// Значения по умолчанию. Потом всё меняется прямо в меню «Мотор» и запоминается.
#define MOTOR_STEPS_PER_REV 200  // обычный NEMA17 = 200 шагов (1.8°)
#define MOTOR_MICROSTEPS 16      // как настроен драйвер: TMC2209 перемычками MS1/MS2 умеет 8, 16, 32 или 64
#define MOTOR_GEAR 1.0f          // передаточное число (1.0 = колба прямо на валу), меняется в Сервис → Мотор
#define MOTOR_ACCEL_RPM_S 6.0f   // плавный разгон: об/мин в секунду

#define RPM_MIN 1.0f
#define RPM_MAX 30.0f
#define RPM_DEFAULT 4.0f        // SpinSlicer по умолчанию: 360 кадров при 24 Гц = 4 об/мин

// ---------- Связь с Raspberry Pi: USB-кабель (USB-C платы в любой USB-порт Pi) ----------
#define SERIAL_BAUD 115200
#define PI_TIMEOUT_MS 3000      // если от Pi нет сообщений столько времени: "Pi не подключена"
