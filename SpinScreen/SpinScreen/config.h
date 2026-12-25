// ============================================================
//  SpinScreen config: железо принтера.
//    ESP32-S3 Super Mini: ST7789 2.4" 240x320 + энкодер + TMC2209
//    ESP32-C3 Super Mini: ILI9341 2.8" 240x320 (LED -> 3V3) + энкодер + TMC2209 + пищалка
//    с Pi: USB-кабель
//  Номера пинов = номера GPIO, подписанные на плате.
// ============================================================
#pragma once

#define FW_VERSION "0.8.10"

#ifdef CONFIG_IDF_TARGET_ESP32C3

// ---------- Экран ILI9341 2.8" 240x320 (SPI, LED -> 3V3) ----------
#define TFT_ILI9341 1
#define PIN_TFT_SCL 5
#define PIN_TFT_SDA 6
#define PIN_TFT_RES 7
#define PIN_TFT_DC  8
#define PIN_TFT_CS  9
#define PIN_TFT_BLK -1   // LED wired directly to 3V3

#define TFT_ROTATION 1   // 1 или 3: экран лёжа (320 x 240), 3 = перевёрнут на 180°
#define TFT_SPI_MHZ 40   // 40 МГц (80/2 на ESP32-C3; при помехах на проводах — 27)
#define TFT_SPI_MODE 0   // режим SPI 0 для ILI9341
#define TFT_INVERT 0     // ILI9341: без инверсии
#define TFT_BGR 1        // ILI9341: порядок BGR

// Rotary encoder (5-pin breakout, VCC -> 3V3, GND -> GND). Keep existing NVS and SpinPi pin slots.
#define PIN_JOY_X 0   // CLK / A
#define PIN_JOY_Y 1   // DT / B
#define PIN_JOY_SW 3  // SW (push to GND)
#define ENC_EDGES 4   // transitions per detent (2 or 4)
#define ENC_REVERSE 0 // 1 to reverse rotation
// Reserved fields in the existing board signature.
#define JOY_SWAP_XY 0
#define JOY_INVERT_Y 0
#define JOY_INVERT_X 0

// ---------- Шаговый мотор (TMC2209 в режиме STEP/DIR) ----------
#define PIN_STEP 4
#define PIN_DIR  10
#define PIN_EN   21   // EN у драйвера: LOW = мотор включён

// ---------- Пищалка ----------
#define PIN_BUZZER 20

#else

// ---------- Экран ST7789 240x320 (SPI) ----------
//  экран  ->  ESP32-S3
//  GND    ->  GND
//  VCC    ->  3V3   (не 5V!)
//  SCL    ->  43    (TX платы)
//  SDA    ->  44    (RX платы)
//  RES    ->  1
//  DC     ->  2
//  CS     ->  3
//  BLK    ->  4     (подсветка, яркость через PWM)
#define PIN_TFT_SCL 43
#define PIN_TFT_SDA 44
#define PIN_TFT_RES 1
#define PIN_TFT_DC  2
#define PIN_TFT_CS  3
#define PIN_TFT_BLK 4

#define TFT_ROTATION 1   // 1 или 3: экран лёжа (320 x 240), 3 = перевёрнут на 180°
#define TFT_SPI_MHZ 10   // для экрана на проводах. При стабильном изображении можно попробовать 20 или 40
#define TFT_SPI_MODE 3   // режим SPI 3 для этой проводки (как в пресете breadboard 0.7.1)
#define TFT_INVERT 1     // цвета «негатив»: 0
#define TFT_BGR 0        // красный и синий перепутаны: 1

// Rotary encoder, 3.3 V, common GND. Keep existing NVS and SpinPi pin slots.
#define PIN_JOY_X 13  // CLK / A
#define PIN_JOY_Y 11  // DT / B
#define PIN_JOY_SW 12 // push to GND
#define ENC_EDGES 4   // transitions per detent (2 or 4)
#define ENC_REVERSE 0 // 1 to reverse rotation
// Reserved fields in the existing board signature.
#define JOY_SWAP_XY 0
#define JOY_INVERT_Y 0
#define JOY_INVERT_X 0

// ---------- Шаговый мотор (TMC2209 в режиме STEP/DIR) ----------
#define PIN_STEP 5
#define PIN_DIR  6
#define PIN_EN   7    // EN у драйвера: LOW = мотор включён

// ---------- Пищалка (необязательно) ----------
//  пассивная пищалка (без своего генератора), 3 В:  «+» -> свободный пин,  «−» -> GND
//  Пин выбирается прямо на экране: Настройки → Звук → Пищалка (каждое нажатие = следующий свободный
//  пин и тихий писк). Здесь только то, с чего начать на новой плате: -1 = пищалки нет.
#define PIN_BUZZER -1

#endif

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
