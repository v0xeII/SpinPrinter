// Arduino builds with -Os (small code). The drawing code is the hot path, so this file is
// compiled for speed instead.
#pragma GCC optimize("O2")
// Screen driver over SPI with DMA for the ILI9341 2.8" 240x320 panel (config.h), landscape 320x240.
//  * one RGB565 strip in .bss (single-buffered with tile hashes on ESP32-C3)
//  * pixels go out through small staging buffers, byte-swapped on the way, so drawing the next
//    frame never waits for the SPI
//  * only what changed goes over SPI (dirty.h), so a calm screen costs almost nothing
#ifdef ARDUINO
#include "display.h"

#include <Arduino.h>

#include "config.h"
#include "dirty.h"
#include "driver/gpio.h"
#include "driver/spi_master.h"
#include "esp_heap_caps.h"

static int W = 320, H = 240;
static int pinDC = -1, pinBLK = -1;
static const int CHUNK_PX = 2048;  // pixels per DMA transaction (4 KB)
static spi_device_handle_t dev;
static int syncPin = -1;
static uint32_t writeHz;
static bool readSpeed = false;
static PanelClock panel;
const PanelClock& display_clock() { return panel; }
const char* display_sync_name() {
  return panel.shift == PanelClock::OFF ? "timer" : panel.shift == PanelClock::TE ? "TE" : "SDO";
}
alignas(4) static uint16_t fbStatic[320 * DISPLAY_ROWS];
static_assert(DISPLAY_ROWS % DIRTY_BAND == 0);
// Staging: a ring of chunks the pixels are copied into (byte-swapped) on their way to the DMA.
// Reserve room for the station, DHCP and network traffic.
static const int MAX_RING = 3;
static uint16_t* ring[MAX_RING];
static uint32_t ringSeq[MAX_RING];  // the transaction that last used each chunk
static int nRing = 0, ringNext = 0;
static uint32_t qSeq = 0, doneSeq = 0;  // transactions queued / finished (they finish in order)
static int inflight = 0;
static bool first = true;
static spi_transaction_t trs[64];
static int trNext = 0;
// one buffer only: hashes per tile of the last frame sent (dirty.h: dirtyTiles)
static uint32_t* tileHash = nullptr;

static void IRAM_ATTR preCb(spi_transaction_t* t) {
  gpio_set_level((gpio_num_t)pinDC, (int)(intptr_t)t->user);
}

static void waitAll();
static void sendBytes(const uint8_t* d, int n, int dc) {
  waitAll();  // a polling send may not overtake queued transactions
  spi_transaction_t t = {};
  t.length = 8 * n;
  t.user = (void*)(intptr_t)dc;
  if (n <= 4) {
    t.flags = SPI_TRANS_USE_TXDATA;
    memcpy(t.tx_data, d, n);
  } else {
    t.tx_buffer = d;
  }
  spi_device_polling_transmit(dev, &t);
}
static void cmd(uint8_t c) { sendBytes(&c, 1, 0); }
static void cmdData(uint8_t c, const uint8_t* d, int n) {
  cmd(c);
  if (n) sendBytes(d, n, 1);
}

static void waitOne() {
  spi_transaction_t* r;
  spi_device_get_trans_result(dev, &r, portMAX_DELAY);
  inflight--;
  doneSeq++;
}
static void waitAll() {
  while (inflight > 0) waitOne();
}
// queue one transaction; dc = level of the D/C line (0 command, 1 data). Returns its number.
static uint32_t queueTx(const void* data, int bytes, int dc) {
  if (inflight >= (int)(sizeof(trs) / sizeof(trs[0]))) waitOne();
  spi_transaction_t& t = trs[trNext];
  trNext = (trNext + 1) % (int)(sizeof(trs) / sizeof(trs[0]));
  memset(&t, 0, sizeof t);
  if (readSpeed) { t.override_freq_hz = writeHz; readSpeed = false; }
  t.length = bytes * 8;
  t.user = (void*)(intptr_t)dc;
  if (bytes <= 4) {
    t.flags = SPI_TRANS_USE_TXDATA;
    memcpy(t.tx_data, data, bytes);
  } else {
    t.tx_buffer = data;
  }
  spi_device_queue_trans(dev, &t, portMAX_DELAY);
  inflight++;
  return ++qSeq;
}

static void window(int x, int y, int w, int h) {
  uint16_t x0 = x, x1 = x + w - 1, y0 = y, y1 = y + h - 1;
  uint8_t ca[4] = {(uint8_t)(x0 >> 8), (uint8_t)x0, (uint8_t)(x1 >> 8), (uint8_t)x1};
  uint8_t ra[4] = {(uint8_t)(y0 >> 8), (uint8_t)y0, (uint8_t)(y1 >> 8), (uint8_t)y1};
  // queued, not polled: no need to wait for the pixels of the previous rectangle first
  static const uint8_t CASET = 0x2A, RASET = 0x2B, RAMWR = 0x2C;
  queueTx(&CASET, 1, 0);
  queueTx(ca, 4, 1);
  queueTx(&RASET, 1, 0);
  queueTx(ra, 4, 1);
  queueTx(&RAMWR, 1, 0);  // memory write
}

// Optional feedback on a spare input. Never transmit on this pin. A module
// without TE can report the same frame boundary via SDO and GET_SCANLINE.
// Both polling transactions share CS. The next DMA window restores writeHz.
#pragma GCC push_options
#pragma GCC optimize("Os")
static bool readScan(uint32_t& data) {
  if (spi_device_acquire_bus(dev, portMAX_DELAY) != ESP_OK) return false;
  spi_transaction_t t = {};
  t.flags = SPI_TRANS_USE_TXDATA | SPI_TRANS_CS_KEEP_ACTIVE;
  t.tx_data[0] = 0x45;
  t.length = 8;
  if (!readSpeed) t.override_freq_hz = 5000000;
  readSpeed = true;
  bool ok = spi_device_polling_transmit(dev, &t) == ESP_OK;
  if (ok) {
    t = {};
    t.user = (void*)(intptr_t)1;
    t.flags = SPI_TRANS_USE_TXDATA | SPI_TRANS_USE_RXDATA;
    // Include a full dummy byte plus a possible turnaround clock. The
    // detector discards any trailing bits after the two scanline bytes.
    t.length = t.rxlength = 32;
    ok = spi_device_polling_transmit(dev, &t) == ESP_OK;
    data = (uint32_t)t.rx_data[0] << 24 | (uint32_t)t.rx_data[1] << 16 |
           (uint32_t)t.rx_data[2] << 8 | t.rx_data[3];
  }
  spi_device_release_bus(dev);
  return ok;
}

static void detectSync() {
  if (syncPin < 0) return;
  gpio_set_direction((gpio_num_t)syncPin, GPIO_MODE_INPUT);
  gpio_pullup_en((gpio_num_t)syncPin);  // unwired or idle SDO reads high
  uint8_t verticalOnly = 0;
  cmdData(0x35, &verticalOnly, 1);
  PanelEdges edges;
  uint32_t start = micros();
  int last = gpio_get_level((gpio_num_t)syncPin);
  while (micros() - start < (edges.count ? 80000u : 25000u)) {
    int high = gpio_get_level((gpio_num_t)syncPin);
    if (high && !last && edges.edge(micros())) {
      panel.shift = PanelClock::TE;
      panel.period = edges.period;
      return;
    }
    last = high;
    delayMicroseconds(30);
  }
  cmd(0x34);  // no TE pulses, try the exposed SDO pad
  const int shifts[] = {8, 15, 16, 7};  // eight, one, zero or nine dummy clocks
  ScanProbe probes[sizeof shifts / sizeof shifts[0]];
  start = micros();
  int empty = 0;
  while (micros() - start < 80000u) {
    uint32_t data = 0;
    if (!readScan(data)) return;
    empty = (data == 0xffffffffu || !data) ? empty + 1 : 0;
    if (empty >= 6) return;
    for (size_t i = 0; i < sizeof shifts / sizeof shifts[0]; i++) {
      if (probes[i].sample(panelScanLine(data, shifts[i]), micros())) {
        panel.shift = shifts[i];
        panel.period = probes[i].edges.period;
        return;
      }
    }
    delayMicroseconds(320);
  }
}

// Wait only before the first changed rectangle, never between strips. Keep
// interrupts enabled (encoder, motor and serial task) and bound a broken wire
// to one refresh. Three misses switch the UI back to its timer.
static void alignFrame() {
  waitAll();
  uint32_t start = micros();
  bool seen = false;
  int prev = -1;
  while (micros() - start < panel.period + 1800u) {
    if (panel.shift == PanelClock::TE) {
      int high = gpio_get_level((gpio_num_t)syncPin);
      if (high && prev == 0) { seen = true; break; }
      prev = high;
      delayMicroseconds(30);
    } else {
      uint32_t data = 0;
      if (!readScan(data)) break;
      int line = panelScanLine(data, panel.shift);
      if (line > 399) break;
      if (prev >= 285 && line < 16) { seen = true; break; }
      prev = line;
      if (line < 245) delay(1);
      else delayMicroseconds(55);
    }
  }
  panel.finish(seen, start, micros());
}

// ILI9341 orientation (MADCTL) per rotation 0..3; odd = landscape. MV swaps the axes, MX / MY mirror.
static const uint8_t MAD_PANEL[4] = {0x40, 0x20, 0x80, 0xE0};

bool display_init(const Board& b, int feedbackPin) {
  syncPin = feedbackPin;
  int rot = b.rotation & 3;
  W = (rot & 1) ? 320 : 240;
  H = (rot & 1) ? 240 : 320;
  pinDC = b.tftDc;
  pinBLK = b.tftBlk == 255 ? -1 : b.tftBlk;
  pinMode(b.tftDc, OUTPUT);
  pinMode(b.tftRes, OUTPUT);
  digitalWrite(b.tftRes, HIGH);
  delay(5);
  digitalWrite(b.tftRes, LOW);
  delay(20);
  digitalWrite(b.tftRes, HIGH);
  delay(120);

  auto fail = [](const char* step, esp_err_t err = ESP_OK) {
    Serial.printf("ERR display_init: %s (err=%d free=%u largest=%u)\n", step, (int)err,
                  (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
                  (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL));
    return false;
  };

  spi_bus_config_t bus = {};
  bus.mosi_io_num = b.tftSda;
  bus.miso_io_num = syncPin;
  bus.sclk_io_num = b.tftScl;
  bus.quadwp_io_num = -1;
  bus.quadhd_io_num = -1;
  bus.max_transfer_sz = CHUNK_PX * 2;
  esp_err_t err = spi_bus_initialize(SPI2_HOST, &bus, SPI_DMA_CH_AUTO);
  if (err != ESP_OK) return fail("spi_bus_initialize", err);

  spi_device_interface_config_t dc = {};
  dc.clock_speed_hz = writeHz = b.spiMhz * 1000000;
  dc.mode = b.spiMode;
  dc.spics_io_num = b.tftCs;
  dc.queue_size = sizeof(trs) / sizeof(trs[0]);
  dc.pre_cb = preCb;
  err = spi_bus_add_device(SPI2_HOST, &dc, &dev);
  if (err != ESP_OK) return fail("spi_bus_add_device", err);

  uint8_t colmod = 0x55;  // 16-bit colour
  uint8_t madctl = MAD_PANEL[rot] | (b.bgr ? 0x08 : 0x00);
  cmd(0x01);  // software reset
  delay(150);
  // ILI9341 power, VCOM, frame rate and display function.
  static const uint8_t init[][7] = {  // command, length, up to 5 data bytes
    {0xCF, 3, 0x00, 0xC1, 0x30}, {0xED, 4, 0x64, 0x03, 0x12, 0x81},
    {0xE8, 3, 0x85, 0x00, 0x78}, {0xCB, 5, 0x39, 0x2C, 0x00, 0x34, 0x02},
    {0xF7, 1, 0x20}, {0xEA, 2, 0, 0}, {0xC0, 1, 0x23}, {0xC1, 1, 0x10},
    {0xC5, 2, 0x3E, 0x28}, {0xC7, 1, 0x86}, {0xB1, 2, 0, 0x1F},  // nominal 61 Hz, near the unwired timer
    {0xB6, 3, 0x08, 0x82, 0x27}, {0xF2, 1, 0}, {0x26, 1, 1}
  };
  for (const auto& r : init) cmdData(r[0], r + 2, r[1]);
  cmdData(0x36, &madctl, 1);
  cmdData(0x3A, &colmod, 1);
  cmd(b.invert ? 0x21 : 0x20);
  cmd(0x11);  // sleep out
  delay(150);
  cmd(0x13);  // normal display mode

  tileHash = (uint32_t*)heap_caps_calloc(dirtyTileCount(W, H), 4, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  if (!tileHash) return fail("tileHash");
  for (nRing = 0; nRing < MAX_RING; nRing++) {
    ring[nRing] = (uint16_t*)heap_caps_malloc(CHUNK_PX * 2, MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL);
    if (!ring[nRing]) return fail("ring");
    ringSeq[nRing] = 0;
  }
  memset(fbStatic, 0, sizeof fbStatic);
  first = true;
  for (int y = 0; y < H; y += DISPLAY_ROWS) display_push(y);
  waitAll();
  cmd(0x29);  // display on
  detectSync();
  return true;
}
#pragma GCC pop_options

uint16_t* display_buffer() { return fbStatic; }
int display_width() { return W; }
int display_height() { return H; }


static inline void swapCopy(uint16_t* dst, const uint16_t* src, int n) {
  if (!(((uintptr_t)dst | (uintptr_t)src) & 3)) {  // two pixels at a time
    const uint32_t* s = (const uint32_t*)src;
    uint32_t* d = (uint32_t*)dst;
    for (int i = 0; i < n / 2; i++) {
      uint32_t v = s[i];
      d[i] = ((v & 0x00FF00FFu) << 8) | ((v >> 8) & 0x00FF00FFu);
    }
    if (n & 1) dst[n - 1] = __builtin_bswap16(src[n - 1]);
  } else {
    for (int i = 0; i < n; i++) dst[i] = __builtin_bswap16(src[i]);
  }
}

static uint32_t sendRect(const uint16_t* b, const DirtyRect& r, int top) {
  window(r.x, top + r.y, r.w, r.h);
  // rows are copied into the staging ring and byte-swapped on the way (the panel wants big-endian
  // pixels). The framebuffers stay untouched, so the next frame can be drawn and compared while
  // these pieces are still going out.
  int rowsPer = CHUNK_PX / r.w;
  for (int y = r.y; y < r.y + r.h; y += rowsPer) {
    int rows = r.y + r.h - y < rowsPer ? r.y + r.h - y : rowsPer;
    int k = ringNext;
    ringNext = (ringNext + 1) % nRing;
    while ((int32_t)(ringSeq[k] - doneSeq) > 0) waitOne();  // safe across queue counter rollover
    uint16_t* dst = ring[k];
    for (int j = 0; j < rows; j++) swapCopy(dst + j * r.w, b + (y + j) * W + r.x, r.w);
    ringSeq[k] = queueTx(dst, rows * r.w * 2, 1);
  }
  return (uint32_t)r.w * r.h * 2;
}

static BandRefresh refresh;
bool display_refresh_due() { return refresh.due(); }

uint32_t display_push(int top) {
  static bool syncPending = false;
  if (!top) {
    panel.waitUs = 0;
    syncPending = !first && panel.period;
  }
  constexpr int MAXRECTS = 24;
  static DirtyRect rects[MAXRECTS];
  uint32_t* hashes = tileHash + dirtyTileCount(W, top);
  int n = dirtyTiles(fbStatic, W, DISPLAY_ROWS, hashes, rects, MAXRECTS);
  if (syncPending && n) {
    alignFrame();
    syncPending = false;
  }
  if (first) {
    rects[0] = {0, 0, W, DISPLAY_ROWS};
    n = 1;
  }
  if (!first) refresh.append(rects, n, MAXRECTS, top, DISPLAY_ROWS, W, H);
  uint32_t bytes = 0;
  for (int i = 0; i < n; ++i) bytes += sendRect(fbStatic, rects[i], top);
  if (top + DISPLAY_ROWS == H) first = false;
  return bytes;
}

bool display_backlight(int pct) {
  if (pinBLK < 0) return true;  // LED wired directly to 3V3
  static bool attached = false;
  if (!attached) {
    if (!ledcAttachChannel(pinBLK, 20000, 8, 0)) return false;
    attached = true;
  }
  float u = pct / 100.f;
  int duty = (int)(u * u * 255);
  if (pct <= 0) duty = 0;  // asleep: really dark
  else if (duty < 6) duty = 6;
  return ledcWrite(pinBLK, duty);
}
#endif
