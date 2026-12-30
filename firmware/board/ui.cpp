// Keep the graphics primitives and render loop fast. On the board, compile
// the event handlers and menus for size to leave room in both OTA slots.
#pragma GCC optimize("O2")
// Printer UI. Everything on the screen is drawn here, every frame.
//
//   Печать ──► список видео (флешка + загруженные) ──► подготовка: скорость, экспозиция,
//              пауза до света + розовая кнопка ПЕЧАТЬ ──► экран печати ──► Готово!
//   Подключение ──► QR-код страницы принтера
//   Настройки ──► Проектор ──► Калибровка / Экспозиция
#include "ui.h"
#include "usb_identity.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "config.h"
#include "fonts.h"
#include "lang.h"
#include "menu_motion.h"
#include "wifi_menu.h"
#include "vial_fit.h"
#include "projection_view.h"
#include "qrcodegen.h"
#include "spinny.h"
#include "board.h"
#include "buzzer.h"
#ifdef ARDUINO
#include "display.h"
#endif

// this board's wiring, as text. The Raspberry asks for it (PINS) and finds the same string inside a
// firmware file: it only offers an update built for these very pins (a release built for the stock
// wiring would leave a board with other pins without a picture).
#define SS_(x) #x
#define SS(x) SS_(x)
static const char PIN_SIG[] = "SPINPINS " SS(PIN_TFT_SCL) "," SS(PIN_TFT_SDA) "," SS(PIN_TFT_RES) "," SS(PIN_TFT_DC) ","
    SS(PIN_TFT_CS) "," SS(PIN_TFT_BLK) "," SS(TFT_ROTATION) "," SS(TFT_SPI_MHZ) "," SS(TFT_SPI_MODE) "," SS(TFT_INVERT) ","
    SS(TFT_BGR) "," SS(PIN_JOY_X) "," SS(PIN_JOY_Y) "," SS(PIN_JOY_SW) "," SS(JOY_SWAP_XY) "," SS(JOY_INVERT_Y) ","
    SS(JOY_INVERT_X) "," SS(PIN_STEP) "," SS(PIN_DIR) "," SS(PIN_EN);
// release = takes the wiring the board saved (any board can get it over the air); local = sets it
static const char BUILD_TAG[] = "SPINBUILD " SPIN_BUILD;
#include "logo.h"
#include "symbols.h"

using namespace pal;

#ifdef ARDUINO
#pragma GCC optimize("Os")
#endif

// ================================================================ animation helpers
struct Ease {  // exponential approach: smooth, never overshoots
  float v = 0, target = 0;
  void step(float dt, float speed) { v += (target - v) * (1.f - expf(-dt * speed)); }
};
struct Spring {  // springy approach with a small natural overshoot
  float v = 0, vel = 0, target = 0;
  void step(float dt, float k = 320.f, float damp = 24.f) {
    while (dt > 0) {
      float h = dt > 0.008f ? 0.008f : dt;
      vel += (k * (target - v) - damp * vel) * h;
      v += vel * h;
      dt -= h;
    }
  }
  void snap(float x) { v = target = x; vel = 0; }
};
static float easeOut(float x) {
  x = clampf(x, 0, 1);
  float u = 1 - x;
  return 1 - u * u * u;
}

// ================================================================ menu model
enum ItemId {
  I_PRINT, I_CONNECT, I_SETTINGS,
  I_ROT, I_SPEED, I_DIR, I_ACCEL, I_MICRO, I_STEPS, I_GEAR, I_ONEREV, I_ZERO,
  I_BRIGHT, I_LANG, I_REVERSE_DIAL, I_DOUBLE,
  I_REBOOT, I_POWEROFF,
  I_SU_RPM, I_SU_TURNS, I_SU_FACTOR, I_SU_DELAY,  // print setup rows
  I_G_MOTOR, I_G_DISPLAY, I_G_PROJ, I_G_SYSTEM,  // the sub-menus of Settings
  I_P_FOCUS, I_P_FIT, I_P_COLLIMATION, I_P_RUNOUT, I_P_EXPOSURE,
  // System: facts, not buttons (keep them together: infoRow() is a range)
  I_INF_VER, I_INF_RASP, I_INF_SPACE, I_INF_PRINTS, I_INF_PROJ, I_PINS,
  I_FWUP, I_SLEEP, I_UPD,
  I_THEME, I_SOUND, I_CLICKS, I_G_SOUND,
  I_FILE,                          // a video in the list
  I_BACK, I_RECENT, I_NEXT, I_PREV,
  I_NONE,                          // past the end of a page
};
static const Str ITEM_NAME[] = {
    S_PRINT, S_CONNECT, S_SERVICE,
    S_ROTATION, S_SPEED, S_DIRECTION, S_ACCEL, S_MICROSTEP, S_STEPS_REV, S_GEAR, S_ONEREV, S_ZERO,
    S_BRIGHT, S_LANG, S_REVERSE_DIAL, S_DOUBLE,
    S_REBOOT, S_POWEROFF,
    S_SPEED, S_SU_TURNS, S_SU_FACTOR, S_SU_DELAY,
    S_G_MOTOR, S_G_DISPLAY, S_PROJECTOR, S_G_SYSTEM,
    S_P_FOCUS, S_P_FIT, S_P_COLLIMATION, S_P_RUNOUT, S_SU_FACTOR,
    S_VERSION, S_PI, S_SPACE, S_PRINTS, S_PROJECTOR, S_PINS,
    S_FWUP, S_SLEEP, S_UPD_CHECK,
    S_THEME, S_SOUND, S_CLICKS, S_G_SOUND,
    S_FILES,
    S_BACK, S_RECENT, S_NEXT, S_PREV,
};
enum PageId { PG_MAIN, PG_SETTINGS, PG_MOTOR, PG_DISPLAY, PG_SYSTEM, PG_SOUND, PG_PROJ, PG_FILES };
static const ItemId MAIN_ITEMS[] = {I_PRINT, I_CONNECT, I_SETTINGS, I_RECENT};
// Settings is a short list of groups; every group is its own page
static const ItemId SETTINGS_ITEMS[] = {I_G_MOTOR, I_G_PROJ, I_G_DISPLAY, I_G_SOUND, I_G_SYSTEM};
// rotation and the motor's own settings are one page: the everyday rows first
static const ItemId MOTOR_ITEMS[] = {I_ROT, I_SPEED, I_DIR, I_ACCEL, I_MICRO, I_STEPS, I_GEAR, I_ONEREV, I_ZERO};
static const ItemId DISPLAY_ITEMS[] = {I_THEME, I_LANG, I_REVERSE_DIAL, I_DOUBLE};
static const ItemId SOUND_ITEMS[] = {I_SOUND, I_CLICKS};
static const ItemId PROJECTOR_ITEMS[] = {I_P_FOCUS, I_P_FIT, I_P_COLLIMATION, I_P_RUNOUT, I_P_EXPOSURE};
// System shows what the printer is at once (short rows, skipped by the pill), then the buttons.
// "Update firmware" is there only while the Raspberry offers one (FW line).
static const ItemId SYSTEM_ITEMS[] = {I_INF_VER, I_INF_RASP, I_INF_SPACE, I_INF_PRINTS, I_INF_PROJ,
                                      I_UPD, I_PINS, I_FWUP, I_REBOOT, I_POWEROFF};
struct PageDef { const ItemId* items; int n; };
#define PG_N(a) ((int)(sizeof(a) / sizeof((a)[0])))
static const PageDef PAGES[] = {{MAIN_ITEMS, PG_N(MAIN_ITEMS)},     {SETTINGS_ITEMS, PG_N(SETTINGS_ITEMS)},
                                {MOTOR_ITEMS, PG_N(MOTOR_ITEMS)},   {DISPLAY_ITEMS, PG_N(DISPLAY_ITEMS)},
                                {SYSTEM_ITEMS, PG_N(SYSTEM_ITEMS)},
                                {SOUND_ITEMS, PG_N(SOUND_ITEMS)},   {PROJECTOR_ITEMS, PG_N(PROJECTOR_ITEMS)},
                                {nullptr, 0}};
static_assert(PG_N(PAGES) == PG_FILES + 1 && PG_N(ITEM_NAME) == I_NONE, "Missing menu definition");
// TMC2209 on STEP/DIR: the MS1 / MS2 jumpers give 1/8, 1/16, 1/32 or 1/64, nothing else
static const int MICRO_OPTS[] = {8, 16, 32, 64};
static const int STEPS_OPTS[] = {200, 400};
static const int SLEEP_OPTS[] = {0, 1, 5, 15, 30};  // minutes; 0 = never

struct PageView {
  int page = PG_MAIN, sel = 0;
  MenuAxis pill, scroll;
  bool fresh = true;
};

// ================================================================ state
enum ScreenId { SC_BOOT, SC_MENU, SC_SETUP, SC_PRINT, SC_DONE, SC_CONNECT, SC_ASK, SC_ERR, SC_FIT, SC_WIFI, SC_OPTICS, SC_RECORD, SC_FRAMES, SC_PINS };

static UiHal H;
static Settings S, draft;
// the buzzer, if there is one: buzzer.cpp keeps it rare (one sound at a time, none within 1.5 s)
static void beep(int snd) {
  if (H.beep && S.buzzPin >= 0) H.beep(snd, S.sound);
}
static ScreenId screen = SC_BOOT;
static float now = 0, last = 0, enterT = 0, fps = 60;
static uint32_t bootMs = 0;
static bool redraw = true;

static PageView pv;
static int stackPage[6], stackSel[6], depth = 0;
static float stackScroll[6];
static float navStart = -1, nav = 1;
static int navDir = 0;

static bool editing = false;
// Forms and dialogs keep their data indices even while the last action has focus.
static bool backFocused = false;
static ItemId editItem = I_SPEED;
static Spring edit;
static Key lastKey = K_NONE;
static float lastKeyT = -1;
static int fast = 0;
static ItemId confirmItem = I_REBOOT;
static Spring confirm;

// Legacy mascot resources remain available for the standalone simulator tests.
static constexpr bool SHOW_MASCOT = false;
static Spring spS, squash;

static Ease leftDial;
static Ease spHide;  // Spinny fades out on full-width screens
static Ease bootHide; // Spinny waits until the logo is gone
static Mood tempMood = MOOD_IDLE;
static float tempMoodUntil = -1, lastInput = 0;

static char toastText[96] = "";
static float toastUntil = -1;
static Spring toast;

static bool motorOn = false;
static float printRpm = 0;  // FILE through SPIN 0. A job never overwrites the motor menu's speed.
static float lastRx = -100;
static bool everRx = false;

static char url[96] = "", host[48] = "", wifi[48] = "", fileName[64] = "";
static uint8_t qr[qrcodegen_BUFFER_LEN_FOR_VERSION(8)];
static bool qrOk = false;
static WifiMenu networks;
static Str wifiError;
static bool scanOnPi = false, espWeb = false, targetedScan = false;
static char espIp[16] = "", espSsid[33] = "", piUrl[96] = "";
static bool piOk();
// Only an explicit network choice on the dial can queue a transfer. In particular,
// a boot, a portal login or a Pi greeting never authorizes reading a saved key.
static struct PiWifi {
  enum Stage { OFF, LOCAL, QUEUED, SCAN, JOIN, MISSING, INCOMPATIBLE, AUTH, UNAVAILABLE, FAILED } stage = OFF;
  char name[33] = {};
  int mode = 0;
  float retryAt = 0;
  bool active() const { return stage == SCAN || stage == JOIN; }
} piWifi;
static char apName[20], apKey[14];
static bool apClient;
static constexpr char AP_URL[] = "http://192.168.4.1/";
enum QrKind { QR_NONE, QR_WEB, QR_JOIN, QR_AP_WEB };
static QrKind qrKind;
bool ui_pi_address() {
  return piOk() && !strncmp(piUrl, "http://", 7) && strncmp(piUrl, "http://127.", 11) &&
         strncmp(piUrl, "http://0.0.0.0", 14) && strncmp(piUrl, "http://169.254.", 15);
}

static void refreshAddress() {
  char next[sizeof url] = "";
  QrKind kind = QR_WEB;
  if (espWeb && espIp[0] && piOk()) snprintf(next, sizeof next, "http://%s", espIp);
  else if (ui_pi_address()) snprintf(next, sizeof next, "%s", piUrl);
  else if (apName[0]) {
    if (apClient) {
      kind = QR_AP_WEB;
      strcpy(next, AP_URL);
    } else {
      kind = QR_JOIN;
      // Both values are generated locally from a restricted alphabet.
      snprintf(next, sizeof next, "WIFI:T:WPA;S:%s;P:%s;;", apName, apKey);
    }
  } else kind = QR_NONE;
  if (kind == qrKind && !strcmp(next, url)) return;
  qrKind = kind;
  memset(url, 0, sizeof url);
  strcpy(url, next);
  uint8_t tmp[sizeof qr];
  qrOk = kind != QR_NONE && qrcodegen_encodeText(url, tmp, qr, qrcodegen_Ecc_MEDIUM, 1, 8, qrcodegen_Mask_AUTO, true);
}

void ui_access_point(const char* ssid, const char* key, bool client) {
  redraw = true;
  snprintf(apName, sizeof apName, "%s", ssid);
  snprintf(apKey, sizeof apKey, "%s", key);
  apClient = client;
  refreshAddress();
}

void ui_station(const char* ssid, const char* address, bool web) {
  redraw = true;
  snprintf(espIp, sizeof espIp, "%s", address);
  snprintf(espSsid, sizeof espSsid, "%s", ssid);
  espWeb = web && espIp[0];
  refreshAddress();
}

// video list from the Pi
struct FileEntry {
  char name[64];
  float rpm, planRevs, tol, revS, maxRpm, resin;
  int frames, baseTurns;
  bool usb, cadOk, reslice;
  uint8_t fit;
};
static const int MAX_FILES = 32;  // the controller sends at most this many
static FileEntry files[MAX_FILES];
static int nFiles = 0, nIncoming = 0, nTotal = 0;  // nTotal: all of the controller's files (it sends 32 at most)
static bool listing = false;
static bool skipList = true;
static int pendingLists = 0, listRetries = 0;
static bool catalog = false, paged = false, recent = false;
static int pageOffset = 0, generation = 0;
static constexpr int PAGE_SIZE = 12;
struct Record {
  int number, verdict, turns, reason, presented, total;
  float rpm, pct, delay, seconds;
  char date[8];
};
static Record records[8];
static bool hasNext() { return generation && !recent && !listing && pageOffset + nFiles < nTotal; }
static bool hasPrevious() { return generation && !recent && !listing && pageOffset > 0; }
static int knownVideos = -1;  // from the last list the Pi sent; -1 = not asked yet
static float listAskedT = -10;
static float defFactor = 0, defDelay = 3;
// The printer profile uses absolute percentages. Print setup sends a delta from 100%.
static float exposurePct = 0, exposureDraft = 0, exposureBase = 0, exposureSentT = -1;
static bool jobExposure = false;  // FL EXPOSURE advertises EV PRINT_JOB
// Older API clients could save a wider range. Display it until the user chooses a new value.
static bool readExposure(const char* value) {
  char* end;
  float pct = strtof(value, &end);
  if (*end || !(pct >= 5 && pct <= 2000)) return false;
  exposurePct = pct;
  defFactor = pct - 100;
  return true;
}
static constexpr int MAX_TURNS = 100000;  // EV RUN and /api/print share this limit
static int defTurns = 5;
static bool speedFix = false;  // FL BEGIN: the controller shows frames by angle, so the speed makes up a fraction

// The same sum as the controller's plan_for: the speed that gives `need` turns' dose in `turns` whole turns
// (at most 20 % off the video's speed, within the motor's range), or 0 when there is none.
static float speedFor(const FileEntry& f, int turns, float need) {
  if (!speedFix || need <= 0 || turns < 1 || f.rpm <= 0) return 0;
  float r = f.rpm * turns / need;
  if (fabsf(r / f.rpm - 1.f) > 0.2000002f || r < RPM_MIN || r > RPM_MAX) return 0;
  return r;
}
// Same interval as Printer.best_turns(). At a tie prefer the slower of the two.
static int bestTurns(const FileEntry& f, float need) {
  if (!(need > 0) || !(f.rpm > 0)) return 1;
  int near = (int)clampf(ceilf(need - 0.5f), 1, MAX_TURNS + 1);
  if (speedFix) {
    float limit = f.maxRpm > 0 ? f.maxRpm : RPM_MAX;
    float low = ceilf(need * RPM_MIN / f.rpm - 1e-6f);
    float high = floorf(need * limit / f.rpm + 1e-6f);
    if (low <= high && low <= MAX_TURNS && high >= 1) {
      int t = (int)clampf(near, low, high);
      if (speedFor(f, t, need) > 0) return t;
    }
  }
  return near;
}
static float needTurns(const FileEntry& f, float factorPct) { return f.planRevs * (1 + factorPct / 100.f); }
// print setup
static ItemId suRows[4];
static int suFile, suSel, suCount;
static int printButton() { return suCount + (files[suFile].frames > 0); }
static ProjectionView film;
struct PrintChoices {
  int turns;
  float factor, delay, rpm;  // percentage change from plan, seconds, 0 = auto
  bool fixedTurns;
};
static PrintChoices su, beforeEdit;

static float setupRpm() {
  const FileEntry& f = files[suFile];
  if (su.rpm > 0) return su.rpm;
  float r = speedFor(f, su.turns, needTurns(f, su.factor));
  return r > 0 ? r : f.rpm;
}
static void planTurns() {
  const FileEntry& f = files[suFile];
  if (f.planRevs <= 0 || su.fixedTurns) return;
  float need = needTurns(f, su.factor);
  if (su.rpm > 0) su.turns = (int)clampf(roundf(need * su.rpm / f.rpm), 1, MAX_TURNS + 1);
  else su.turns = bestTurns(f, need);
}

// Bounds are [left, right) in the projector's native frame. Only SAVE commits them.
static VialFit fit;
static float fitRequested = -1;
static float cancelledFit = -10;
static ItemId opticsItem = I_NONE;
static bool opticsReady = false;
static const char* opticsName(ItemId item) {
  switch (item) {
    case I_P_FOCUS: return "focus";
    case I_P_COLLIMATION: return "collimation";
    case I_P_RUNOUT: return "runout";
    default: return "";
  }
}
static bool moveActive() { return (H.motorMoving && H.motorMoving()) || H.motorRpm() > 0.005f; }
static float runoutSpeed() { return clampf(S.rpm, RPM_MIN, 4.f); }

static float progress = 0;
static int secLeft = -1;
static bool infinite = false;
static int turnsTotal = 0, drops = 0, waitSec = 0, liveTurn = 0;
static bool printDetail = false, hdmiLate = false;
static int doneNumber = 0, presented = 0, frameTotal = 0;
static bool validCoverage(int shown, int total) {
  return total > 0 && total <= 100000 && shown >= 0 && shown <= total;
}
static float startingAt = -1;
struct JobInfo { float seconds, pct, delay; int frames; float rpm; };
static JobInfo job;
static char waitKind[8] = "";
static int decodedFrames = 0;
static int doneSel = 1;  // Недосвет / Норма / Пересвет
static bool stopping = false;
static float stopAskT = -10;  // when ← was pressed once on the print screen: a second ← stops
// a print sent from SpinSlicer waits here for a yes on the printer (ASK from the Pi)
static char askName[64] = "";
static int askTurns = 0, askSec = 0;
static bool askSent = false;
static char askWarn[2][72];      // ASKW lines: what the controller knows is off about this print
static int askWarnN = 0;
static uint32_t askMs = 0;  // prompt arrival, then the moment GO was sent
static char errText[160] = "";   // the error screen's text (STATE ERROR <why>)
static int mdir = -1;            // MDIR from the controller: 1 = the vial turns counter-clockwise seen from above, 0 = clockwise

// what the Raspberry tells about itself (SYS line, every ~10 s); -1 / "" = not known
static char sysIp[24] = "", piVersion[16] = "";
static int sysWifi = -1;     // signal %, -1 = no Wi-Fi (cable or unknown)
static float sysTemp = -1;   // CPU °C
static float sysSd = -1, sysUsb = -1;  // free GB
static int sysPrints = -1;
static float sysProjH = -1;  // hours the projector was on (HDMI connected)
static int sysHdmi = -1;     // the projector on HDMI: 1 / 0, -1 = not known
static bool sysSeen = false;  // a SYS line came: the Raspberry runs a service that sends one
static float piSince = -100;  // when the link to the Raspberry came up
// a firmware the Raspberry can put on this board (FW <version> <source>), and the update itself
static char fwVer[16] = "", fwSrc[8] = "";
static bool fwFlashing = false;
// updates over the air: the Raspberry asks GitHub (EV UPDCHECK) and puts the release on itself and
// on this board (EV UPDATE)
enum { UPD_IDLE, UPD_CHECKING, UPD_NONE, UPD_AVAIL, UPD_ERR };
static int updState = UPD_IDLE;
static char updVer[16] = "";
static float updT = -100;     // when the check was asked
static const int CHECK_TIMEOUT = 75;  // 60 s per download, then time to ask the board for its pins
static bool updRun = false;   // the Raspberry is updating itself (it restarts on the way)
static float updRunT = 0;

static bool asleep = false;  // backlight off after S.sleepMin idle minutes

// the part's silhouette (SHAPE lines, from the .spin preview): 1 bit a pixel, rows of (w+7)/8 bytes.
// Keep the preview still. The timing and turn number come from the controller.
static const int SHAPE_MAX = 64;
static uint8_t shapeBits[SHAPE_MAX * SHAPE_MAX / 8];
static int shapeW = 0, shapeH = 0;
static bool shapeOk = false;

// Rows of the lists.
static int ROW_H = 30, PILL_H = 26, ROW_PAD = 13, ROW_TY = 6;  // row pitch, pill height, text inset, baseline
static const Font* FR = &F_MD;    // row text
static const Font* FBIG = &F_LG;  // headings
static const Font* FVAL = &F_XL;  // the number on the edit card

// ---- layout of the 320x240 screen: Spinny / dial on the left, the list on the right.
//  Without Spinny (Кастомизация → Главная → Карточка) the list takes his place, animated.
struct Lay {
  int W = 0, H = 0;
  float artX0, artX1, artY0, artY1, artCx, artCy, dialR, spinS;  // Spinny / dial / QR area
  float lx[2], lw[2], ltop[2], lclip[2];                         // list: [0] beside Spinny, [1] without
  int vis[2];
};
static Lay L;
static void layout(int W, int H) {
  L.W = W;
  L.H = H;
  ROW_H = 30; PILL_H = 28; ROW_PAD = 13; ROW_TY = 6;
  FR = &F_MD; FBIG = &F_LG; FVAL = &F_XL;
  L.artX0 = 0; L.artX1 = 122; L.artY0 = 26; L.artY1 = (float)H;
  L.artCx = 62; L.artCy = 26 + (H - 26) * 0.51f; L.dialR = 44; L.spinS = 0.8f;
  L.lx[0] = 122; L.lw[0] = W - 128.f; L.lx[1] = 8; L.lw[1] = W - 16.f;
  L.ltop[0] = L.ltop[1] = 45; L.lclip[0] = L.lclip[1] = 26;
  L.vis[0] = L.vis[1] = (H - 26) / ROW_H;
}
static float LIST_X = 122, LIST_W = 192, LIST_TOP = 45, LIST_CLIP = 26;
static int VISIBLE = 4;
static Ease wide;  // 0 = beside Spinny, 1 = without him

// ---- Spinny's behaviour: swims about, turns round, follows the menu, eats, sleeps, cheers
struct Brain {
  SpinnyBody body;
  float tx = 60, ty = 100, nextWander = 3, kickY = 0;
  bool food = false;
  float fx = 0, fy = 0, fa = 0, nextFood = 30, eatT = -10;
  float nextAir = 45, airT = -10;  // swims up to gulp air now and then
  float startleT = -10, sleepX = -1;
  int startleDir = 1;
  int side = 1;        // which way he faces for the current goal (+1 right, -1 left)
  float x = 0, y = 0;  // body centre (for the glow and the z's)
};
static Brain B;
static uint32_t rnd = 12345;
static float frand(float a, float b) {
  rnd = rnd * 1664525u + 1013904223u;
  return a + (b - a) * ((rnd >> 8) & 0xFFFF) / 65535.f;
}
static float renderMs = 0, pushKB = 0, drawMsAvg = 0;
static int capFps = 60;  // what the board manages: 60, or 30 if a frame takes longer than ~16 ms

static const char* T(Str s) { return STR[S.lang][s]; }

// the hints about the controls are in lang.h: turn, click, hold
#define HT T
static bool piOk() { return everRx && (now - lastRx) * 1000.f < PI_TIMEOUT_MS; }
// a Raspberry that has been there a while without one SYS line runs older software
static bool oldController() { return piOk() && !sysSeen && now - piSince > 15; }

static void copyArg(char* dst, size_t n, const char* src) {
  if (!n) return;
  size_t end = strlen(src);
  if (end >= n) {
    end = n - 1;
    while (end && ((uint8_t)src[end] & 0xC0) == 0x80) --end;
  }
  memmove(dst, src, end);
  dst[end] = 0;
}

static void say(const char* txt, float secs = 1.8f) {
  copyArg(toastText, sizeof toastText, txt);
  toastUntil = now + secs;
  toast.target = 1;
}
static void startle();
static void mood(Mood m, float secs) {
  if (!SHOW_MASCOT) return;
  if (m == MOOD_SAD && tempMood != MOOD_SAD) startle();
  tempMood = m;
  tempMoodUntil = now + secs;
}
static void hop(float k = 4.f) { if (SHOW_MASCOT) squash.vel += k; }
static void startle() {  // dart away from where he looks
  B.startleT = now;
  B.startleDir = spinnyFacingRight(B.body) ? -1 : 1;
}
static void sendf(const char* fmt, ...) __attribute__((format(printf, 1, 2)));
static void sendf(const char* fmt, ...) {
  char b[120];
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(b, sizeof b, fmt, ap);
  va_end(ap);
  H.send(b);
}

static void endEdit(bool accept);
static void cancelFit() {
  if (fitRequested >= 0 && now - fitRequested < 4) cancelledFit = now;
  fitRequested = -1;
  H.send("EV FIT CANCEL");
}
static bool pendingStart() { return startingAt >= 0 || (screen == SC_ASK && askSent); }
static void go(ScreenId s, bool opticsEnded = false) {
  if (editing && screen == SC_MENU) endEdit(false);
  ScreenId prev = screen;
  if (prev == SC_OPTICS && s != SC_OPTICS) {
    if (opticsItem == I_P_RUNOUT && opticsReady && moveActive()) H.spin(false, S.rpm);
    opticsReady = false;
    opticsItem = I_NONE;
    if (!opticsEnded) H.send("EV OPTICS STOP");
  }
  if (prev == SC_FRAMES && s != SC_FRAMES) H.send("EV VIEW CLOSE");
  if (fitRequested >= 0 && s != SC_FIT) cancelFit();
  if (prev == SC_WIFI && s != SC_WIFI) networks.clearPassword();
  if (s == SC_MENU && (prev == SC_PRINT || prev == SC_DONE || pendingStart())) {
    listing = false;  // the controller has consumed the page, even on a very early stop
    depth = 0;
    pv = PageView();
    navDir = 0;
  }
  screen = s;
  backFocused = false;
  confirm.target = 0;
  enterT = now;
  editing = false;
  edit.target = 0;
  if (prev == SC_PRINT && s != SC_PRINT) printRpm = 0;
  if (s == SC_ASK) askSent = false;
  if (s != SC_SETUP) startingAt = -1;
  if (s == SC_PRINT) {
    printDetail = false;
    toast.target = 0;
    stopping = false;
    stopAskT = -10;
    drops = 0;
    hdmiLate = false;
  }
  if (s == SC_SETUP) suSel = prev == SC_FRAMES ? suCount : printButton();
  if (s == SC_DONE) { doneSel = presented < frameTotal || doneNumber < 0 ? 3 : 1; toast.target = 0; }
}

// ASK END and the first print status can both be lost. Check at key
// dispatch too, since the dial queue is drained before the next frame.
static bool expireAsk(uint32_t nowMs) {
  // The LCD's scheduled frame time may trail a freshly received command by one frame.
  if (screen != SC_ASK || (piOk() && (int32_t)(nowMs - askMs) < (askSent ? 10000 : 600000))) return false;
  go(SC_MENU);
  say(T(piOk() ? S_UPD_NOANSWER : S_NEED_PI), 4);
  return true;
}

// ================================================================ formatting
// Display labels only. Dates, names, firmware versions and the serial protocol
// do not follow the UI decimal separator.
static void fmtDecimal(char* b, size_t n, const char* fmt, ...) __attribute__((format(printf, 3, 4)));
static void fmtDecimal(char* b, size_t n, const char* fmt, ...) {
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(b, n, fmt, ap);
  va_end(ap);
  if (!S.lang && n)
    for (char* p = b; *p; ++p)
      if (*p == '.' && p[1] >= '0' && p[1] <= '9') *p = ',';
}
static void fmt2(char* b, size_t n, float v) { fmtDecimal(b, n, "%.2f", (double)v); }
static void fmtExposure(char* b, size_t n, float pct) {
  int hundredths = (int)lroundf(pct * 100);
  int decimals = hundredths % 100 == 0 ? 0 : (hundredths % 10 == 0 ? 1 : 2);
  fmtDecimal(b, n, "%.*f", decimals, (double)pct);
}
static void fmtTime(char* b, size_t n, int s) {
  if (s < 0) { snprintf(b, n, "—"); return; }
  if (s >= 3600) snprintf(b, n, "%d:%02d:%02d", s / 3600, (s / 60) % 60, s % 60);
  else snprintf(b, n, "%d:%02d", s / 60, s % 60);
}
static int turnsDuration(int turns, float rpm) {
  if (turns > MAX_TURNS || rpm < RPM_MIN || rpm > RPM_MAX) return -1;
  return (int)lroundf(turns * 60.f / rpm);
}
static float angleNow() {
  double m = fmod(H.motorAngle(), 360.0);
  if (m < 0) m += 360.0;
  return (float)m;
}
// shorten a UTF-8 string with "…" until it fits maxW pixels
static void fitText(const Font& f, const char* src, char* dst, size_t n, int maxW) {
  copyArg(dst, n, src);
  if (Canvas::textWidth(f, dst) <= maxW) return;
  size_t len = strlen(dst);
  while (len > 0) {
    do { len--; } while (len > 0 && ((uint8_t)dst[len] & 0xC0) == 0x80);  // step back one UTF-8 char
    if (len + 4 > n) continue;
    memcpy(dst + len, "…", 4);  // "…" is 3 bytes + NUL
    if (Canvas::textWidth(f, dst) <= maxW) return;
  }
}

// Preserve the extension and the distinguishing end of a long filename.
static void fitName(const Font& font, const char* name, char* dst, size_t n, int width) {
  if (Canvas::textWidth(font, name) <= width) { copyArg(dst, n, name); return; }
  size_t end = strlen(name), tail = end;
  while (tail && end - tail < 10) {
    do { --tail; } while (tail && ((unsigned char)name[tail] & 0xC0) == 0x80);
  }
  int room = width - Canvas::textWidth(font, name + tail);
  if (room < 48 || end - tail + 6 >= n) { fitText(font, name, dst, n, width); return; }
  fitText(font, name, dst, n - (end - tail), room);
  size_t used = strlen(dst);
  copyArg(dst + used, n - used, name + tail);
}

// Word wrap by glyphs. An unbroken filename is split only at a UTF-8
// boundary, and even the last line must fit inside the message area.
static int wrapText(Canvas& c, const Font& f, int x, int y, int w, int lh, const char* src, uint16_t col, float a,
                    int maxLines = 3) {
  char line[160];
  while (*src && maxLines-- > 0) {
    while (*src == ' ') ++src;
    if (!*src) break;
    if (!maxLines) {
      fitText(f, src, line, sizeof line, w);
      c.text(f, x, y, line, col, a);
      return y + lh;
    }
    const char* end = src;
    const char* space = nullptr;
    int width = 0;
    while (*end) {
      const char* next = end;
      const Glyph* g = Canvas::find(f, Canvas::nextCp(next));
      if (!g) g = Canvas::find(f, '?');
      if (*end == ' ') space = end;
      if (g) width += g->adv;
      if (next - src >= (int)sizeof line || width > w) {
        if (space && space > src) end = space;
        else if (end == src) end = next;
        break;
      }
      end = next;
    }
    memcpy(line, src, end - src);
    line[end - src] = 0;
    c.text(f, x, y, line, col, a);
    src = end;
    y += lh;
  }
  return y;
}

// 7.1 / 12 (Russian: 7,1): one decimal below 10, none above
static void fmtNum(char* b, size_t n, float v) {
  fmtDecimal(b, n, "%.*f", v >= 9.95f ? 0 : 1, (double)v);
}
static void itemValue(ItemId it, char* b, size_t n) {
  char r[16];
  switch (it) {
    case I_PRINT: snprintf(b, n, "%s", piOk() ? "→" : T(S_PI_NO)); break;
    case I_CONNECT: snprintf(b, n, "Wi-Fi"); break;
    case I_P_EXPOSURE:
      if (!piOk() || exposurePct <= 0) snprintf(b, n, "—");
      else if (exposureSentT >= 0) snprintf(b, n, "…");
      else { fmtExposure(r, sizeof r, exposurePct); snprintf(b, n, "%s%%", r); }
      break;
    case I_ROT: snprintf(b, n, "%s", motorOn ? T(S_ON) : T(S_OFF)); break;
    case I_SPEED: fmt2(r, sizeof r, S.rpm); snprintf(b, n, "%s %s", r, T(S_RPM)); break;
    case I_DIR: snprintf(b, n, "%s", (mdir >= 0 ? mdir : S.dirInv) ? T(S_CCW) : T(S_CW)); break;
    case I_ACCEL: snprintf(b, n, "%.0f %s", (double)S.accel, T(S_RPM_S)); break;
    case I_MICRO: snprintf(b, n, "1/%d", S.micro); break;
    case I_STEPS: snprintf(b, n, "%d", S.stepsRev); break;
    case I_GEAR: fmtDecimal(b, n, "%.2f", (double)S.gear); break;
    case I_ZERO: fmtDecimal(b, n, "%.1f°", (double)angleNow()); break;
    case I_BRIGHT: snprintf(b, n, "%d%%", S.bright); break;
    case I_LANG: snprintf(b, n, "%s", T(S_LANGNAME)); break;
    case I_THEME: snprintf(b, n, "%s", T(S.theme ? S_TH_LIGHT : S_TH_DARK)); break;
    case I_SOUND:
      snprintf(b, n, "%s", T(S.sound == SOUND_LOUD ? S_SND_LOUD : (S.sound == SOUND_QUIET ? S_SND_QUIET : S_OFF)));
      break;
    case I_REVERSE_DIAL: snprintf(b, n, "%s", T(S.reverseDial ? S_ON : S_OFF)); break;
    case I_DOUBLE: snprintf(b, n, "%s", T(S.immediate ? S_OFF : S_BACK)); break;
    case I_CLICKS: snprintf(b, n, "%s", S.clicks ? T(S_ON) : T(S_OFF)); break;
    case I_INF_VER:
      if (fwVer[0]) snprintf(b, n, "%s → %s", FW_VERSION, fwVer);
      else snprintf(b, n, "%s", FW_VERSION);
      break;
    case I_INF_RASP:
      if (!piOk()) snprintf(b, n, "%s", T(S_NOT_CONNECTED));
      else if (oldController()) snprintf(b, n, "%s · %s", T(S_CONNECTED), T(S_RASP_OLD));
      else if (sysTemp >= 0) snprintf(b, n, "%s · %.0f °C", piVersion[0] ? piVersion : T(S_CONNECTED), (double)sysTemp);
      else if (piVersion[0]) snprintf(b, n, "%s", piVersion);
      else snprintf(b, n, "%s", T(S_CONNECTED));
      break;
    case I_INF_SPACE: {
      char a[16], u[16];
      if (!piOk() || sysSd < 0) { snprintf(b, n, "—"); break; }
      fmtNum(a, sizeof a, sysSd);
      if (sysUsb < 0) { snprintf(b, n, "SD %s %s", a, T(S_GB)); break; }
      fmtNum(u, sizeof u, sysUsb);
      snprintf(b, n, "SD %s · USB %s %s", a, u, T(S_GB));
      break;
    }
    case I_INF_PRINTS:
      if (piOk() && sysPrints >= 0) snprintf(b, n, "%d", sysPrints);
      else snprintf(b, n, "—");
      break;
    case I_INF_PROJ:
      if (!piOk()) snprintf(b, n, "—");
      else if (sysHdmi == 0) snprintf(b, n, "%s", T(S_NOT_CONNECTED_M));
      else if (sysProjH >= 0) { fmtNum(r, sizeof r, sysProjH); snprintf(b, n, "%s %s", r, T(S_HOURS)); }
      else snprintf(b, n, "—");
      break;
    case I_FWUP: snprintf(b, n, "%s", fwVer); break;
    case I_UPD:
      if (updState == UPD_CHECKING) snprintf(b, n, "…");
      else if (updState == UPD_NONE) snprintf(b, n, "%s", T(S_UPD_NONE));
      else if (updState == UPD_AVAIL) snprintf(b, n, "%s", updVer);
      else if (updState == UPD_ERR) snprintf(b, n, "%s", T(S_UPD_ERR));
      else b[0] = 0;
      break;
    case I_SLEEP:
      if (S.sleepMin > 0) snprintf(b, n, "%d %s", S.sleepMin, T(S_MIN));
      else snprintf(b, n, "%s", T(S_OFF));
      break;
    case I_ONEREV: case I_REBOOT: case I_POWEROFF: b[0] = 0; break;
    case I_BACK: snprintf(b, n, "←"); break;
    default: snprintf(b, n, "→"); break;
  }
}
static bool editable(ItemId it) {
  switch (it) {
    case I_SPEED: case I_ACCEL: case I_MICRO: case I_STEPS: case I_GEAR: case I_BRIGHT: return true;
    default: return false;
  }
}
// info rows (System) are shown, not chosen: the pill steps over them
static bool infoRow(ItemId it) { return it >= I_INF_VER && it <= I_INF_PROJ; }
// System uses compact rows for read-only information.
static int infoH() { return 23; }
// rows that are on a page only some of the time
static bool hiddenRow(ItemId it) {
  return (it == I_FWUP && !fwVer[0]) || (it == I_RECENT && !catalog);
}
static int pageCount(const PageView& p) {
  if (p.page == PG_FILES) return nFiles + 1 + hasNext() + hasPrevious();  // Back also works with an empty list
  int n = p.page == PG_MAIN ? 0 : 1;
  for (int i = 0; i < PAGES[p.page].n; i++) n += !hiddenRow(PAGES[p.page].items[i]);
  return n;
}
static ItemId itemAt(const PageView& p, int i) {
  if (p.page == PG_FILES) {
    if (i < nFiles) return I_FILE;
    i -= nFiles;
    if (hasNext() && i-- == 0) return I_NEXT;
    if (hasPrevious() && i-- == 0) return I_PREV;
    return i == 0 ? I_BACK : I_NONE;
  }
  for (int j = 0; j < PAGES[p.page].n; j++) {
    ItemId it = PAGES[p.page].items[j];
    if (hiddenRow(it)) continue;
    if (i-- == 0) return it;
  }
  return i == 0 && p.page != PG_MAIN ? I_BACK : I_NONE;
}
static ItemId curItem() { return itemAt(pv, pv.sel); }
// row geometry: rows are ROW_H high except the info rows. rowEdge = top edge of row i from the
// first row's top; rowPos = its centre, counted like i * ROW_H (the pill and the list use that)
static float rowHt(const PageView& p, int i) {
  if (p.page == PG_FILES) return paged && i < nFiles ? 46 : ROW_H;
  return infoRow(itemAt(p, i)) ? infoH() : ROW_H;
}
static float rowEdge(const PageView& p, int i) {
  float e = 0;
  for (int j = 0; j < i; j++) e += rowHt(p, j);
  return e;
}
static float rowPos(const PageView& p, int i) { return rowEdge(p, i) + rowHt(p, i) / 2 - ROW_H / 2.f; }
static float pageHt(const PageView& p) { return rowEdge(p, pageCount(p)); }
static bool listFooter(const PageView& p) {
  return p.page == PG_MOTOR || (p.page == PG_FILES && !paged && nFiles > 0 && nTotal > nFiles);
}
// the next row the pill may stop on, from sel in direction d; -1 = none
static int nextSel(const PageView& p, int sel, int d) {
  for (int i = sel + d; i >= 0 && i < pageCount(p); i += d)
    if (!infoRow(itemAt(p, i))) return i;
  return -1;
}

static void moveSelection(int d) {
  int n = nextSel(pv, pv.sel, d);
  if (n < 0 && pv.page != PG_MAIN) {
    // One detent up from the first selectable row reaches Back, even with 32 files.
    n = d < 0 ? pageCount(pv) - 1 : nextSel(pv, -1, 1);
    pv.pill.snap(rowPos(pv, n));
    pv.scroll.snap(d < 0 ? fmx(0, pageHt(pv) - VISIBLE * ROW_H) : 0);
  }
  if (n < 0) return;
  pv.sel = n;
  if (pv.page == PG_MAIN) {
    navStart = now;
    navDir = 0;  // the new selection is immediately clickable
  }
  B.kickY += d * 14;
}

// ================================================================ actions
// the driver is not reconfigured under a spinning motor: the change waits for the stop
static bool cfgPending = false;
static void applyMotorCfg() {
  if (motorOn || moveActive()) { cfgPending = true; return; }
  H.motorConfig(S);
  cfgPending = false;
}

// the controller keeps which way the vial turns (it decides from it whether the frames go backwards) and the
// gear (SpinSlicer reads both). It hears every change made here, so the two never disagree.
static void tellPiCfg(bool flipped) {
  if (flipped && mdir >= 0) mdir = !mdir;
  sendf("EV CFG DIR %d GEAR %.4f", S.dirInv, (double)S.gear);
}

// "exactly 1 turn" waits until the vial stands still: started while it still slowed down, the
// turn was counted from a moving point and the mark never came back to its place
static bool turnPending = false;
static bool motorBusy() { return turnPending || motorOn || moveActive(); }
static void oneTurn() {
  if (H.motorMoving && H.motorMoving()) return;  // never queue a second test behind the first
  if (moveActive()) { turnPending = true; return; }
  turnPending = false;
  H.motorZero();
  H.motorMove(360, S.rpm);
}

static void setMotor(bool on) {
  motorOn = on;
  if (on) turnPending = false;
  H.spin(on, S.rpm);
  sendf("EV SPIN %d", on ? 1 : 0);
}
static void stopJobMotor() {
  motorOn = turnPending = false;
  printRpm = 0;
  H.spin(false, 0);
}
static void loadPage(int offset) {
  if (!listing) listRetries = 0;
  // Back and reopen can put two pages in flight. Each request owns one
  // header. Until it arrives ignore the unfinished tail of the old page.
  pendingLists = paged && now - listAskedT < 15 ? pendingLists + 1 : 1;
  skipList = true;
  generation = nFiles = nIncoming = nTotal = 0;
  pageOffset = offset;
  pv.sel = 0;
  pv.pill.snap(0);
  pv.scroll = {};
  listing = true;
  listAskedT = now;
  if (recent) H.send("EV RECENT");
  else if (paged) sendf("EV LIST %d", pageOffset);
  else H.send("EV LIST");
}

static void pushPage(int page) {
  backFocused = false;
  stackPage[depth] = pv.page;
  stackSel[depth] = pv.sel;
  stackScroll[depth] = pv.scroll.target;
  depth++;
  pv = PageView();
  pv.page = page;
  if (page != PG_FILES && infoRow(itemAt(pv, 0))) {  // start on the first button, below the facts
    int f = nextSel(pv, 0, 1);
    pv.sel = f < 0 ? 0 : f;
    pv.pill.snap(rowPos(pv, pv.sel));
  }
  navStart = now; nav = 0; navDir = 1;
  if (page == PG_FILES) loadPage(0);
}
static void popPage() {
  if (depth == 0) return;
  if (pv.page == PG_FILES) listing = false;
  if (pv.page == PG_MOTOR) turnPending = false;
  backFocused = false;
  depth--;
  pv = PageView();
  pv.page = stackPage[depth];
  pv.sel = stackSel[depth];
  pv.pill.snap(rowPos(pv, pv.sel));
  pv.scroll.snap(stackScroll[depth]);
  navStart = now; nav = 0; navDir = -1;
}

static int indexOf(const int* a, int n, int v) {
  for (int i = 0; i < n; i++) if (a[i] == v) return i;
  return 0;
}
static float stepRpm(float v, int dir) {
  static const float STEP[] = {0.1f, 0.5f, 1.0f, 5.0f};
  float st = STEP[fast < 4 ? 0 : (fast < 12 ? 1 : (fast < 24 ? 2 : 3))];
  float r = v + st * dir;
  return roundf(clampf(r, RPM_MIN, RPM_MAX) * 100.f) / 100.f;
}

static void changeValue(ItemId it, int dir) {
  bool changed = false;
  switch (it) {
    case I_SPEED: {
      float v = stepRpm(draft.rpm, dir);
      changed = v != draft.rpm;
      draft.rpm = v;
      if (changed && motorOn) H.spin(true, draft.rpm);
      break;
    }
    case I_SU_RPM: {
      float limit = files[suFile].maxRpm;
      float step = fast < 8 ? 0.1f : 0.5f;
      float next = roundf((setupRpm() + dir * step) * 10.f) / 10.f;
      if (next < RPM_MIN && su.rpm > 0 && su.rpm <= RPM_MIN) next = 0;  // back to auto
      else next = clampf(next, RPM_MIN, limit);
      changed = next != su.rpm;
      su.rpm = next;
      planTurns();
      break;
    }
    case I_SU_TURNS: {
      int v = su.turns + dir * (fast < 6 ? 1 : 5);
      v = v < 1 ? 1 : (v > MAX_TURNS ? MAX_TURNS : v);
      changed = v != su.turns;
      su.turns = v;
      if (changed) su.fixedTurns = true;
      break;
    }
    case I_P_EXPOSURE: {
      float v = clampf(exposureDraft + dir * (fast < 6 ? 1.f : 5.f), 30, 300);
      changed = v != exposureDraft;
      exposureDraft = v;
      break;
    }
    case I_SU_FACTOR: {
      float v = clampf(su.factor + dir * (fast < 6 ? 1.f : 5.f), -70, 200);
      changed = v != su.factor;
      if (changed) {
        su.factor = v;
        su.fixedTurns = false;  // the new exposure target takes precedence over the old turn count
        planTurns();
      }
      break;
    }
    case I_SU_DELAY: {
      float v = clampf(su.delay + dir * (fast < 6 ? 1 : 5), 0, 600);
      changed = v != su.delay;
      su.delay = v;
      break;
    }
    case I_ACCEL: {
      float v = clampf(draft.accel + dir * (fast < 6 ? 1.f : 5.f), 1, 60);
      changed = v != draft.accel;
      draft.accel = v;
      break;
    }
    case I_MICRO: {
      int i = indexOf(MICRO_OPTS, PG_N(MICRO_OPTS), draft.micro) + dir;
      if (i >= 0 && i < PG_N(MICRO_OPTS)) { draft.micro = MICRO_OPTS[i]; changed = true; }
      break;
    }
    case I_STEPS: {
      int i = indexOf(STEPS_OPTS, 2, draft.stepsRev) + dir;
      if (i >= 0 && i < 2) { draft.stepsRev = STEPS_OPTS[i]; changed = true; }
      break;
    }
    case I_GEAR: {
      float v = roundf(clampf(draft.gear + dir * (fast < 6 ? 0.01f : 0.1f), 0.1f, 50.f) * 100.f) / 100.f;
      changed = v != draft.gear;
      draft.gear = v;
      break;
    }
    case I_BRIGHT: {
      int v = draft.bright + 5 * dir;
      v = v < 10 ? 10 : (v > 100 ? 100 : v);
      changed = v != draft.bright;
      draft.bright = v;
      H.brightness(draft.bright);
      break;
    }
    default: break;
  }
  if (!changed) { hop(-2); return; }
}

static void startEdit(ItemId it) {
  draft = S;
  editing = true;
  editItem = it;
  edit.target = 1;
}
// Only speed (when already spinning) and brightness provide a live preview.
// Configuration reads, flash writes and a remote print all see committed values.
static void endEdit(bool accept) {
  editing = false;
  edit.target = 0;
  if (!accept) {
    if (editItem == I_SPEED && motorOn && !printRpm) H.spin(true, S.rpm);
    if (editItem == I_BRIGHT) H.brightness(S.bright);
    return;
  }
  switch (editItem) {
    case I_SPEED: S.rpm = draft.rpm; sendf("EV RPM %.2f", (double)S.rpm); break;
    case I_BRIGHT: S.bright = draft.bright; break;
    case I_ACCEL: S.accel = draft.accel; applyMotorCfg(); break;
    case I_MICRO: S.micro = draft.micro; applyMotorCfg(); break;
    case I_STEPS: S.stepsRev = draft.stepsRev; applyMotorCfg(); break;
    case I_GEAR: S.gear = draft.gear; applyMotorCfg(); tellPiCfg(false); break;
    default: return;
  }
  H.save(S);
  say(T(S_SAVED), 1.2f);
}

static void openSetup(int i) {
  suFile = i;
  su = {defTurns, defFactor, defDelay, 0, false};
  planTurns();
  suCount = 0;
  if (speedFix && files[i].maxRpm >= RPM_MIN) suRows[suCount++] = I_SU_RPM;
  suRows[suCount++] = I_SU_TURNS;
  if (files[i].planRevs > 0) suRows[suCount++] = I_SU_FACTOR;
  suRows[suCount++] = I_SU_DELAY;
  go(SC_SETUP);
}

static void afterBoot() {
  go(SC_MENU);
}

static void activate() {
  ItemId it = curItem();
  hop();
  switch (it) {
    case I_BACK: popPage(); break;
    case I_NEXT: loadPage(pageOffset + nFiles); break;
    case I_PREV: loadPage(pageOffset >= PAGE_SIZE ? pageOffset - PAGE_SIZE : 0); break;
    case I_PRINT: case I_RECENT:
      if (piOk()) {
        recent = it == I_RECENT;
        paged = catalog;
        pushPage(PG_FILES);
      }
      else { say(T(S_NEED_PI)); mood(MOOD_SAD, 1.8f); }
      break;
    case I_FILE:  // a file the controller cannot print (rpm 0) only says why
      if (listing || (paged && !generation)) { say(T(S_WAIT_PI)); break; }
      if (recent) { suFile = pv.sel; go(SC_RECORD); break; }
      if (nFiles > 0 && files[pv.sel].rpm <= 0) { say(files[pv.sel].name, 5); mood(MOOD_SAD, 1.5f); }
      else if (nFiles > 0) openSetup(pv.sel);
      break;
    case I_CONNECT: go(SC_CONNECT); break;
    case I_SETTINGS: pushPage(PG_SETTINGS); break;
    case I_G_DISPLAY: pushPage(PG_DISPLAY); break;
    case I_G_PROJ:
      pushPage(PG_PROJ);
      if (piOk()) H.send("EV EXPOSURE GET");
      break;
    case I_P_FOCUS: case I_P_COLLIMATION: case I_P_RUNOUT:
      if (!piOk()) say(T(S_NEED_PI));
      else if (motorBusy()) say(T(S_P_MOTOR_BUSY));
      else {
        opticsItem = it;
        opticsReady = false;
        go(SC_OPTICS);
        sendf("EV OPTICS START %s", opticsName(it));
      }
      break;
    case I_P_EXPOSURE:
      if (!piOk()) say(T(S_NEED_PI));
      else if (exposureSentT >= 0) say(T(S_WAIT_PI));
      else if (exposurePct <= 0) { H.send("EV EXPOSURE GET"); say(T(S_WAIT_PI)); }
      else { exposureDraft = exposureBase = exposurePct; startEdit(it); }
      break;
    case I_P_FIT:
      if (!piOk()) say(T(S_NEED_PI));
      else if (motorBusy()) say(T(S_P_MOTOR_BUSY));
      else if (fitRequested < 0) {
        fitRequested = now;
        H.send("EV FIT START");
      }
      break;
    case I_G_MOTOR: pushPage(PG_MOTOR); break;
    case I_G_SYSTEM: pushPage(PG_SYSTEM); break;
    case I_G_SOUND: pushPage(PG_SOUND); break;
    case I_REVERSE_DIAL: S.reverseDial = !S.reverseDial; H.save(S); break;
    case I_DOUBLE: S.immediate = !S.immediate; H.save(S); break;
    case I_THEME: S.theme = !S.theme; H.save(S); break;  // the next frame is drawn in it
    case I_SOUND:
      if (S.buzzPin < 0) { say(T(S_BUZZ_FIRST)); break; }
      S.sound = (S.sound + 1) % 3;
      H.save(S);
      if (H.beep) H.beep(SND_TEST, S.sound);
      break;
    case I_CLICKS:
      if (S.buzzPin < 0) { say(T(S_BUZZ_FIRST)); break; }
      S.clicks = !S.clicks;
      H.save(S);
      break;
    case I_SLEEP: {
      int i = (indexOf(SLEEP_OPTS, 5, S.sleepMin) + 1) % 5;
      S.sleepMin = SLEEP_OPTS[i];
      H.save(S);
      say(T(S_SAVED), 1.2f);
      break;
    }
    case I_PINS: go(SC_PINS); break;
    case I_FWUP:
    case I_UPD:
      if (!piOk()) { say(T(S_NEED_PI)); mood(MOOD_SAD, 1.8f); }
      else if (it == I_FWUP || updState == UPD_AVAIL) { confirmItem = it; confirm.target = 1; }
      else if (oldController()) { updState = UPD_ERR; say(T(S_RASP_OLD), 4); mood(MOOD_SAD, 2); }
      else if (updState != UPD_CHECKING) {
        updState = UPD_CHECKING;
        updT = now;
        H.send("EV UPDCHECK");
        say(T(S_UPD_ASK), CHECK_TIMEOUT);
      }
      break;
    case I_ROT: setMotor(!motorOn); say(motorOn ? T(S_SPINNING) : T(S_STOPPED)); break;
    case I_DIR: S.dirInv = !S.dirInv; applyMotorCfg(); tellPiCfg(true); H.save(S); say(T(S_SAVED), 1.2f); break;
    case I_ONEREV: if (motorOn) setMotor(false); oneTurn(); break;
    case I_ZERO: H.motorZero(); say(T(S_ZEROED)); break;
    case I_LANG: S.lang = 1 - S.lang; H.save(S); say(T(S_SAVED), 1.2f); break;
    case I_REBOOT: case I_POWEROFF:
      if (!piOk()) { say(T(S_NEED_PI)); break; }
      if (!ui_radio_idle()) { say(T(S_WF_BUSY)); break; }
      confirmItem = it;
      backFocused = true;
      confirm.target = 1;
      break;
    default:
      if (editable(it)) startEdit(it);
      break;
  }
}

static void startPrint() {
  if (!piOk()) { say(T(S_NEED_PI)); return; }
  if (motorBusy()) { say(T(S_P_MOTOR_BUSY)); return; }
  const FileEntry& f = files[suFile];
  if (su.turns > MAX_TURNS) { suSel = suRows[0] == I_SU_RPM ? 1 : 0; return; }
  float rpm = setupRpm();
  if (rpm < RPM_MIN || rpm > RPM_MAX || (f.maxRpm > 0 && rpm > f.maxRpm + 0.0001f)) { suSel = 0; return; }
  if (startingAt >= 0 || now - enterT < 0.18f) return;
  startingAt = now;
  int decimals = jobExposure ? 2 : 0;
  if (paged) {
    char speed[20] = "auto";
    if (su.rpm > 0) snprintf(speed, sizeof speed, "%.4f", (double)su.rpm);
    sendf("EV RUN %d %d %d %.2f %.1f %s end", generation, suFile, su.turns,
          (double)(100 + su.factor), (double)su.delay, speed);
  } else if (su.rpm > 0) {
    sendf("EV PRINT_RPM %d %d %.*f %.0f %.4f", suFile, su.turns, decimals, (double)su.factor, (double)su.delay, (double)su.rpm);
  } else {
    sendf("EV %s %d %d %.*f %.0f", jobExposure ? "PRINT_JOB" : "PRINT", suFile, su.turns,
          decimals, (double)su.factor, (double)su.delay);
    if (f.planRevs <= 0) defTurns = su.turns;
    else if (!jobExposure) defFactor = su.factor;
    defDelay = su.delay;
  }
  snprintf(fileName, sizeof fileName, "%s", files[suFile].name);
  toast.target = 0;
  hop(6);
}

// ================================================================ public API
void ui_init(const UiHal& hal, const Settings& s, uint32_t nowMs) {
  redraw = true;
  H = hal;
  S = s;
  bootMs = nowMs;
  now = last = 0;
  spS.snap(1.2f);
  B = Brain();
  screen = SC_BOOT;
  navStart = -1; nav = 1; navDir = 0;
  backFocused = false;
  enterT = 0;
  H.brightness(S.bright);
}

bool ui_radio_idle() {
  return !motorBusy() && !fwFlashing && !updRun && startingAt < 0 &&
         screen != SC_PRINT && screen != SC_ASK && screen != SC_OPTICS && screen != SC_FIT;
}

static void scanWifi() {
  if (!ui_radio_idle()) { say(T(S_WF_BUSY)); return; }
  if (piWifi.stage == PiWifi::LOCAL) { say(T(S_JOINING)); return; }
  if (piWifi.active()) { say(T(S_PI_JOINING)); return; }
  scanOnPi = !H.scanWifi || !H.joinWifi;
  go(SC_WIFI);
  networks.scan(now);
  if (scanOnPi) H.send("EV WIFI SCAN");
  else H.scanWifi();
}

static void queuePiWifi(const WifiMenu::Network& ap, bool connected) {
  if (!H.shareWifi) return;
  piWifi = {};
  strcpy(piWifi.name, ap.name);
  piWifi.mode = ap.mode;
  piWifi.stage = connected ? PiWifi::QUEUED : PiWifi::LOCAL;
  redraw = true;
}

static void deferPiWifi() {
  piWifi.stage = PiWifi::QUEUED;
  piWifi.retryAt = now + 3;
  networks.clearPassword();
  redraw = true;
}

static void tickPiWifi() {
  if (piWifi.stage == PiWifi::OFF || piWifi.stage == PiWifi::LOCAL || screen == SC_WIFI) return;
  if (espIp[0] && strcmp(espSsid, piWifi.name)) {
    piWifi = {};  // the user has since changed the ESP network
    redraw = true;
    return;
  }
  if (piWifi.active()) {
    if (!piOk() || !espIp[0]) { deferPiWifi(); return; }
    if (now - networks.started > (piWifi.stage == PiWifi::SCAN ? 20 : 60)) {
      piWifi.stage = PiWifi::FAILED;
      redraw = true;
    }
    return;
  }
  if (piWifi.stage != PiWifi::QUEUED || !espIp[0] || !piOk() || !sysSeen ||
      !ui_radio_idle() || now < piWifi.retryAt) return;
  // Reuse the network list only after leaving the keyboard. An old controller
  // can handle the same scan/join protocol without a software update.
  networks.scan(now);
  piWifi.stage = PiWifi::SCAN;
  if (targetedScan) {
    char name[65];
    WifiMenu::appendHex(name, piWifi.name, strlen(piWifi.name));
    sendf("EV WIFI SCAN %s", name);
  } else H.send("EV WIFI SCAN");
  redraw = true;
}

static void piWifiReply(const char* line) {
  WifiMenu& m = networks;
  if (!espIp[0] || strcmp(espSsid, piWifi.name) || !sysSeen) { deferPiWifi(); return; }
  if (!strncmp(line, "ERROR ", 6)) {
    if (!strcmp(line + 6, "BUSY")) { deferPiWifi(); return; }
    piWifi.stage = !strcmp(line + 6, "AUTH") ? PiWifi::AUTH :
                   !strcmp(line + 6, "UNAVAILABLE") ? PiWifi::UNAVAILABLE :
                   !strcmp(line + 6, "STALE") ? PiWifi::MISSING : PiWifi::FAILED;
  } else if (piWifi.stage == PiWifi::JOIN) {
    if (strncmp(line, "OK ", 3) || !line[3]) return;
    snprintf(wifi, sizeof wifi, "%s", piWifi.name);
    snprintf(sysIp, sizeof sysIp, "%s", line + 3);
    piWifi = {};
    if (screen == SC_CONNECT) say(T(S_WF_ON));
  } else if (!strcmp(line, "BEGIN")) {
    m.count = 0;
    m.receiving = true;
  } else if (!strncmp(line, "AP ", 3)) {
    m.addNetwork(line + 3);
  } else if (!strcmp(line, "END") && m.receiving) {
    m.receiving = false;
    if (!ui_radio_idle()) { deferPiWifi(); return; }
    piWifi.stage = PiWifi::MISSING;
    for (int i = 0; i < m.count; ++i) {
      const auto& ap = m.networks[i];
      if (strcmp(ap.name, piWifi.name)) continue;
      if (ap.mode != piWifi.mode || ap.mode == 2) { piWifi.stage = PiWifi::INCOMPATIBLE; return; }
      if (ap.active) { piWifi = {}; return; }  // never resend the key to a connected Pi
      if (!H.shareWifi(piWifi.name, ap.mode, m.password)) {
        m.clearPassword();
        piWifi.stage = PiWifi::FAILED;
        return;
      }
      m.selected = i;
      m.length = strlen(m.password);
      piWifi.stage = PiWifi::JOIN;
      m.join(now, H.send, nullptr);  // clears both the key and the encoded serial line
      return;
    }
  }
}

static const char* piWifiStatus() {
  switch (piWifi.stage) {
    case PiWifi::LOCAL: return T(S_JOINING);
    case PiWifi::QUEUED: return T(S_PI_WAIT);
    case PiWifi::SCAN: case PiWifi::JOIN: return T(S_PI_JOINING);
    case PiWifi::MISSING: return T(S_PI_NO_NET);
    case PiWifi::INCOMPATIBLE: return T(S_PI_SECURITY);
    case PiWifi::AUTH: return T(S_PI_AUTH);
    case PiWifi::UNAVAILABLE: return S.lang ? "Pi Wi-Fi unavailable" : "На Pi недоступен Wi-Fi";
    case PiWifi::FAILED: return T(S_PI_FAILED);
    default: return nullptr;
  }
}

static void wifiReply(const char* line) {
  WifiMenu& m = networks;
  if (m.stage != WifiMenu::SCANNING && m.stage != WifiMenu::JOINING) return;
  if (!strncmp(line, "ERROR ", 6)) {
    const char* code = line + 6;
    wifiError = S_WF_FAILED;
    if (!strcmp(code, "AUTH")) wifiError = S_WF_AUTH;
    else if (!strcmp(code, "TIMEOUT")) wifiError = S_WF_TIMEOUT;
    else if (!strcmp(code, "BUSY")) wifiError = S_WF_BUSY;
    else if (!strcmp(code, "UNAVAILABLE")) wifiError = S_WF_UNAVAILABLE;
    else if (!strcmp(code, "UNSUPPORTED")) wifiError = S_WF_UNSUPPORTED;
    else if (!strcmp(code, "STALE")) wifiError = S_WF_STALE;
    m.stage = WifiMenu::FAILED;
  } else if (m.stage == WifiMenu::JOINING) {
    if (!strncmp(line, "OK ", 3)) {
      if (scanOnPi) {
        snprintf(wifi, sizeof wifi, "%s", m.networks[m.selected].name);
        snprintf(sysIp, sizeof sysIp, "%s", line + 3);
      }
      go(SC_CONNECT);
      if (scanOnPi || !H.shareWifi) say(T(S_WF_ON));
    }
  } else if (!strcmp(line, "BEGIN")) {
    m.count = 0;
    m.receiving = true;
  } else if (!strncmp(line, "AP ", 3)) {
    m.addNetwork(line + 3);
  } else if (!strcmp(line, "END") && m.receiving) {
    m.stage = WifiMenu::NETWORKS;
    m.receiving = false;
  }
}

void ui_portal_status(const char* msg) {
  Str label = !strcmp(msg, "JOIN") ? S_JOINING : !strcmp(msg, "OK") ? S_WF_ON :
              !strcmp(msg, "ERROR BUSY") ? S_WF_BUSY :
              !strcmp(msg, "ERROR AUTH") ? S_WF_AUTH : !strcmp(msg, "ERROR STALE") ? S_WF_STALE : S_WF_TIMEOUT;
  say(T(label), 5);
}

void ui_radio_reply(const char* line) {
  if (scanOnPi) return;
  // A print request can take over the screen before the local DHCP reply.
  // Keep the accepted selection, without dismissing the incoming request.
  if (piWifi.stage == PiWifi::LOCAL) {
    if (!strncmp(line, "OK ", 3)) piWifi.stage = PiWifi::QUEUED;
    else if (!strncmp(line, "ERROR ", 6)) piWifi = {};
  }
  if (screen == SC_WIFI) wifiReply(line);
}

static void joinNetwork() {
  if (!ui_radio_idle()) { say(T(S_WF_BUSY)); return; }
  piWifi = {};
  if (!scanOnPi) queuePiWifi(networks.networks[networks.selected], false);
  networks.join(now, H.send, scanOnPi ? nullptr : H.joinWifi);
}

static bool hasBackButton() {
  if (editing || fwFlashing || updRun || confirm.target > 0) return false;
  switch (screen) {
    case SC_MENU: return depth > 0;
    case SC_FIT: return !fit.saving;
    case SC_WIFI: return networks.stage != WifiMenu::JOINING;
    case SC_ASK: return !askSent;
    case SC_RECORD: case SC_FRAMES: case SC_PINS: return true;
    case SC_SETUP: return startingAt < 0;
    case SC_CONNECT: case SC_OPTICS: case SC_ERR: return true;
    default: return false;  // In particular, BACK during printing is a stop request.
  }
}

// Circular controls have one extra stop between the last and the first item.
static int cycleWithBack(int index, int count, Key k) {
  int next = (backFocused ? count : index) + (k == K_DOWN ? 1 : -1);
  if (next < 0) next = count;
  if (next > count) next = 0;
  backFocused = next == count;
  return backFocused ? index : next;
}

static void wifiKey(Key k) {
  WifiMenu& m = networks;
  if (m.stage == WifiMenu::JOINING) return;
  if (k == K_BACK) {
    if (m.stage == WifiMenu::PASSWORD || m.stage == WifiMenu::OPEN_NETWORK) {
      m.clearPassword();
      m.stage = WifiMenu::NETWORKS;
    } else go(SC_CONNECT);
    return;
  }
  if (m.stage == WifiMenu::NETWORKS) {
    int n = m.count + 1;  // the last item refreshes the list
    if (k != K_OK) m.selected = cycleWithBack(m.selected, n, k);
    else if (m.selected == m.count) scanWifi();
    else {
      auto& ap = m.networks[m.selected];
      if (ap.mode == 2) { say(T(S_WF_UNSUPPORTED)); return; }
      if (ap.active) {
        if (!scanOnPi) queuePiWifi(ap, true);
        go(SC_CONNECT);
        return;
      }
      m.clearPassword();
      m.stage = ap.mode == 0 ? WifiMenu::OPEN_NETWORK : WifiMenu::PASSWORD;
    }
  } else if (m.stage == WifiMenu::PASSWORD) {
    int n = (int)strlen(m.keys()) + 4;
    if (k != K_OK) m.key = cycleWithBack(m.key, n, k);
    else if (m.typeKey()) joinNetwork();
  } else if (k == K_UP || k == K_DOWN) {
    backFocused = m.stage == WifiMenu::SCANNING || !backFocused;
  } else if (k == K_OK && m.stage == WifiMenu::OPEN_NETWORK) {
    joinNetwork();
  } else if (k == K_OK && m.stage == WifiMenu::FAILED) scanWifi();
}

void ui_key(Key k, uint32_t nowMs) {
  redraw = true;
  now = (nowMs - bootMs) / 1000.f;
  bool wasSleepy = (now - lastInput) > 60;
  fast = (k == lastKey && now - lastKeyT < 0.18f) ? fast + 1 : 0;
  lastKey = k;
  lastKeyT = now;
  lastInput = now;
  if (k == K_NONE) return;
  if (fwFlashing || updRun) return;  // the Raspberry is writing a new firmware / updating itself
  if (asleep) { asleep = false; H.brightness(S.bright); return; }  // the first touch only wakes the screen
  if (S.clicks) beep(SND_TICK);
  if (screen == SC_BOOT) { afterBoot(); return; }
  if (SHOW_MASCOT && wasSleepy && screen == SC_MENU) { mood(MOOD_HAPPY, 0.8f); hop(); return; }

  if (confirm.target > 0) {
    if (k == K_OK && confirm.v < .85f) return;
    if (k == K_UP || k == K_DOWN) { backFocused = !backFocused; return; }
    if (backFocused) k = K_BACK;
    backFocused = false;
    if (k == K_OK) {
      if (!piOk()) { say(T(S_NEED_PI)); return; }
      if (!ui_radio_idle()) { say(T(S_WF_BUSY)); return; }
      if (confirmItem == I_UPD) H.send("EV UPDATE");
      else H.send(confirmItem == I_FWUP ? "EV FWUPDATE" : (confirmItem == I_REBOOT ? "EV REBOOT" : "EV POWEROFF"));
      say(T(S_SENT));
    }
    if (k == K_OK || k == K_BACK) confirm.target = 0;
    return;
  }
  if (backFocused && (k == K_OK || k == K_BACK)) {
    backFocused = false;
    if (hasBackButton()) k = K_BACK;  // reuse each screen's cleanup, including Wi-Fi and optics
  }
  if (screen == SC_OPTICS) {
    if (k == K_BACK) go(SC_MENU);
    else if (k == K_UP || k == K_DOWN) backFocused = !opticsReady || !backFocused;
    else if (k == K_OK && opticsReady) {
      if (opticsItem != I_P_RUNOUT) go(SC_MENU);
      else if (moveActive()) H.spin(false, S.rpm);
      else if (piOk() && !motorOn && !turnPending) H.motorMove(360, runoutSpeed());
    }
    return;
  }
  if (fitRequested >= 0) {
    if (k == K_BACK) cancelFit();
    else if (k == K_UP || k == K_DOWN) backFocused = true;
    return;
  }
  if (screen == SC_FIT) {
    if (fit.saving) return;
    if (fit.recalling) {
      if (k == K_UP || k == K_DOWN) {
        fit.pick = cycleWithBack(fit.pick, fit.choices, k);
        fit.set(backFocused ? fit.before : fit.items[fit.pick].bounds);
      } else {
        fit.set(k == K_OK ? fit.items[fit.pick].bounds : fit.before);
        fit.recalling = false;
      }
    } else if (editing) {
      if (k == K_UP || k == K_DOWN) {
        int step = fast < 5 ? 1 : (fast < 12 ? 5 : 16);
        fit.step(k == K_DOWN ? step : -step);
      } else {
        if (k == K_BACK) fit.set(fit.before);
        editing = false;
      }
    } else if (k == K_UP || k == K_DOWN) {
      fit.sel = cycleWithBack(fit.sel, VialFit::COUNT, k);
    } else if (k == K_BACK) {
      cancelFit();
      go(SC_MENU);
    } else if (fit.sel == VialFit::RECALL) {
      if (fit.choices == 1) fit.set(fit.items[0].bounds);
      else { fit.before = {fit.left, fit.right}; fit.pick = 0; fit.recalling = true; }
    } else if (fit.sel == VialFit::SAVE) {
      fit.saving = true;
      fit.dirty = false;
      fit.sent = now;
      sendf("EV FIT SAVE %d %d", fit.left, fit.right);
    } else {
      fit.before = {fit.left, fit.right};
      editing = true;
    }
    return;
  }
  if (editing) {
    if (k == K_DOWN) changeValue(editItem, +1);
    else if (k == K_UP) changeValue(editItem, -1);
    else if (screen == SC_SETUP) {
      if (k == K_BACK) su = beforeEdit;
      editing = false;
    } else if (editItem == I_P_EXPOSURE) {
      editing = false;
      edit.target = 0;
      if (k == K_OK && fabsf(exposureDraft - exposureBase) >= 0.005f) {
        if (!piOk()) say(T(S_NEED_PI));
        else if (exposureBase != exposurePct) say(T(S_CONFIG_CHANGED));
        else {
          exposureSentT = now;
          sendf("EV EXPOSURE SET %.2f", (double)exposureDraft);
        }
      }
    } else { endEdit(k == K_OK); hop(); }
    return;
  }

  switch (screen) {
    case SC_MENU: {
      // The new page already owns the dial. Guard only against a second press
      // activating a row before it becomes visible.
      if (k == K_OK && (confirm.v > 0.15f || (navDir && now - navStart < .055f))) break;
      if (k == K_UP || k == K_DOWN) {
        moveSelection(k == K_DOWN ? 1 : -1);
      } else if (k == K_OK) {
        activate();
      } else if (k == K_BACK) {
        popPage();
      }
      break;
    }
    case SC_PINS:
      if (k == K_OK || k == K_BACK) go(SC_MENU);
      break;
    case SC_FRAMES:
      if (k == K_UP || k == K_DOWN)
        film.select(film.sample + (k == K_UP ? -1 : 1), now + 0.095f);
      else if (k == K_OK || k == K_BACK) go(SC_SETUP);
      break;
    case SC_RECORD: {
      const Record& h = records[suFile];
      if (k == K_BACK || (h.reason && k == K_OK)) go(SC_MENU);
      else if (k == K_UP || k == K_DOWN) backFocused = !backFocused;
      else if (k == K_OK) {
        openSetup(suFile);
        su = {h.turns, h.pct - 100, h.delay, h.rpm, true};
      }
      break;
    }
    case SC_SETUP: {
      if (startingAt >= 0) return;
      if (k == K_UP || k == K_DOWN) {
        suSel = cycleWithBack(suSel, printButton() + 1, k);
      } else if (k == K_OK) {
        if (suSel == printButton()) startPrint();
        else if (suSel == suCount) {
          film.open(files[suFile].frames, now);
          go(SC_FRAMES);
        } else {
          beforeEdit = su;
          editing = true;
          editItem = suRows[suSel];
        }
      } else if (k == K_BACK) {
        go(recent ? SC_RECORD : SC_MENU);
      }
      break;
    }
    case SC_PRINT:
      // one ← only asks: a bump of the stick (or noise from the motor on its wires) must never
      // end a print. A second ← within 3 s stops it.
      if (k == K_BACK && !stopping) {
        if (now - stopAskT < 3) { stopping = true; stopAskT = now; toast.target = 0; H.send("EV STOP"); }
        else { stopAskT = now; say(T(S_STOP_AGAIN), 3); }
      } else if (!stopping && (k == K_OK || k == K_DOWN || k == K_UP)) {
        printDetail = !printDetail;
        stopAskT = -10;
        toast.target = 0;
      }
      break;
    case SC_ASK:
      if (expireAsk(nowMs) || askSent) break;
      if (k == K_UP || k == K_DOWN) backFocused = !backFocused;
      else if (k == K_OK && (int32_t)(nowMs - askMs) >= 450) {
        if (motorBusy()) say(T(S_P_MOTOR_BUSY));
        else { askSent = true; askMs = nowMs; H.send("EV GO"); }
      }
      else if (k == K_BACK) { H.send("EV NO"); go(SC_MENU); say(T(S_ASK_NO)); }
      break;
    case SC_ERR:
      if (k == K_OK || k == K_BACK) go(SC_MENU);
      break;
    case SC_DONE:
      if (k == K_OK && now - enterT < .45f) break;  // a click queued on the print screen is not feedback
      // the three answers are a column: ↑↓ choose, → sends the one lit up, ← skips. (They were a
      // row chosen with ↑↓: pushing right to reach "Over" sent "Good" at once.)
      if (k == K_UP || k == K_DOWN) {
        int n = doneSel + (k == K_DOWN ? 1 : -1);
        if (n >= 0 && n <= 3) doneSel = n;
        else hop(-2);
      } else if (k == K_OK) {
        static const char* R[3] = {"under", "ok", "over"};
        if (doneSel < 3 && doneNumber > 0) sendf("EV RESULT %s %d", R[doneSel], doneNumber);
        else if (doneSel < 3 && !doneNumber) sendf("EV RESULT %s", R[doneSel]);  // old controller
        go(SC_MENU);
      } else {
        go(SC_MENU);
      }
      break;
    case SC_CONNECT:
      if (k == K_BACK || (!H.scanWifi && !piOk())) go(SC_MENU);
      else if (k == K_OK) scanWifi();
      else cycleWithBack(0, 1, k);
      break;
    case SC_WIFI: wifiKey(k); break;
    default: break;
  }
}

static void firmwareOffer(const char* offer) {
  // The optional update row can move Back, reboot and power off while the menu is open.
  ItemId selected = pv.page == PG_SYSTEM ? curItem() : I_NONE;
  if (confirm.target && confirmItem == I_FWUP) {
    char b[sizeof fwVer + sizeof fwSrc];
    snprintf(b, sizeof b, "%s %s", fwVer, fwSrc);
    if (strcmp(b, offer)) { confirm.target = 0; backFocused = false; }
  }
  fwVer[0] = fwSrc[0] = 0;
  if (strcmp(offer, "-")) sscanf(offer, "%15s %7s", fwVer, fwSrc);
  if (selected != I_NONE && curItem() != selected) {
    pv.sel = pageCount(pv) - 1;  // return to Back if the selected update disappeared
    for (int i = 0; i < pv.sel; ++i)
      if (itemAt(pv, i) == selected) { pv.sel = i; break; }
  }
}

static void forgetOffers() {
  if (fwFlashing || updRun) return;  // USB normally disappears while installing
  if (fwVer[0]) firmwareOffer("-");
  if (updState == UPD_CHECKING || updState == UPD_AVAIL) {
    if (confirm.target && confirmItem == I_UPD) { confirm.target = 0; backFocused = false; }
    updState = UPD_IDLE;
    toast.target = 0;
  }
}

void ui_line(const char* line, uint32_t nowMs) {
  now = (nowMs - bootMs) / 1000.f;
  if (!piOk()) {
    forgetOffers();
    piSince = now;
    piVersion[0] = sysIp[0] = piUrl[0] = wifi[0] = 0;
    sysSeen = catalog = targetedScan = false;
    sysHdmi = -1;
    sysWifi = -1;
    sysTemp = -1;
    refreshAddress();
  }
  lastRx = now;
  if (!everRx) { everRx = true; say(T(S_PI_HELLO)); }
  if (strcmp(line, "PING")) redraw = true;
  char b[112];
  // lines that want the screen: count as activity, so a sleeping screen wakes up for them
  if (!strncmp(line, "MSG ", 4) || !strncmp(line, "ASK ", 4) || !strncmp(line, "STATE ", 6) ||
      !strncmp(line, "FWUP", 4) || !strncmp(line, "UPD ", 4))
    lastInput = now;
  if (!strcmp(line, "PING")) {
    H.send(USB_PONG FW_VERSION);
  } else if (!strcmp(line, "PINS")) {  // the wiring in use; "nvs" = the board keeps it (board.h)
    if (H.wiring) { snprintf(b, sizeof b, "SPINPINS %s nvs", H.wiring); H.send(b); }
    else H.send(PIN_SIG);
    H.send(BUILD_TAG);
    return;
  } else if (!strncmp(line, "SYS ", 4)) {  // SYS ip=.. wifi=.. temp=.. sd=.. usb=.. prints=.. proj=..  (- = unknown)
    char tmp[160];
    targetedScan = false;
    copyArg(tmp, sizeof tmp, line + 4);
    for (char* t = strtok(tmp, " "); t; t = strtok(nullptr, " ")) {
      char* v = strchr(t, '=');
      if (!v) continue;
      *v++ = 0;
      bool none = !strcmp(v, "-");
      if (!strcmp(t, "ui")) catalog = atoi(v) >= 2;
      else if (!strcmp(t, "wscan")) targetedScan = !strcmp(v, "1");
      else if (!strcmp(t, "ip")) copyArg(sysIp, sizeof sysIp, none ? "" : v);
      else if (!strcmp(t, "ver")) copyArg(piVersion, sizeof piVersion, none ? "" : v);
      else if (!strcmp(t, "wifi")) sysWifi = none ? -1 : atoi(v);
      else if (!strcmp(t, "temp")) sysTemp = none ? -1 : (float)atof(v);
      else if (!strcmp(t, "sd")) sysSd = none ? -1 : (float)atof(v);
      else if (!strcmp(t, "usb")) {
        float freeGb = none ? -1 : (float)atof(v);
        if (freeGb != sysUsb) knownVideos = -1;
        sysUsb = freeGb;
      }
      else if (!strcmp(t, "prints")) sysPrints = none ? -1 : atoi(v);
      else if (!strcmp(t, "proj")) sysProjH = none ? -1 : (float)atof(v);
      else if (!strcmp(t, "hdmi")) sysHdmi = none ? -1 : atoi(v);
    }
    sysSeen = true;
    return;
  } else if (!strncmp(line, "VIEW ", 5)) {
    if (screen == SC_FRAMES) film.receive(line + 5);
    return;
  } else if (!strncmp(line, "SHAPE ", 6)) {  // SHAPE BEGIN w h · SHAPE <row> <hex of 8 rows> · SHAPE END · SHAPE -
    const char* a = line + 6;
    if (!strncmp(a, "BEGIN ", 6)) {
      int w = 0, h = 0;
      sscanf(a + 6, "%d %d", &w, &h);
      shapeOk = false;
      memset(shapeBits, 0, sizeof shapeBits);
      shapeW = (w > 0 && w <= SHAPE_MAX) ? w : 0;
      shapeH = (h > 0 && h <= SHAPE_MAX) ? h : 0;
    } else if (!strncmp(a, "END", 3)) {
      shapeOk = shapeW > 0 && shapeH > 0;
    } else if (a[0] == '-') {
      shapeOk = false;
    } else if (shapeW > 0) {
      int y = atoi(a);
      const char* hx = strchr(a, ' ');
      int bpr = (shapeW + 7) / 8;
      if (hx && y >= 0 && y < shapeH) {
        hx++;
        for (int i = 0; hx[0] && hx[1] && y * bpr + i < shapeH * bpr; i++, hx += 2) {
          char two[3] = {hx[0], hx[1], 0};
          shapeBits[y * bpr + i] = (uint8_t)strtol(two, nullptr, 16);
        }
      }
    }
    return;
  } else if (!strncmp(line, "FW ", 3)) {  // FW <version> <usb|release> = an update is there · FW - = none
    firmwareOffer(line + 3);
    return;
  } else if (!strncmp(line, "UPD ", 4)) {  // CHECKING · NONE · AVAIL <ver> · ERR <text> · RUN pi · IDLE
    const char* a = line + 4;
    bool run = !strcmp(a, "RUN pi"), idle = !strcmp(a, "IDLE"), error = !strncmp(a, "ERR", 3);
    if (run || idle || error) fwFlashing = updRun = false;
    else if (updRun || fwFlashing) return;
    if (confirm.target && confirmItem == I_UPD && (strncmp(a, "AVAIL ", 6) || strcmp(a + 6, updVer))) {
      confirm.target = 0;
      backFocused = false;
    }
    if (!strncmp(a, "CHECKING", 8)) { updState = UPD_CHECKING; updT = now; }
    else if (!strncmp(a, "STEP ", 5)) { if (updState == UPD_CHECKING) { updT = now; say(a + 5, CHECK_TIMEOUT); } }
    else if (!strncmp(a, "NONE", 4)) { updState = UPD_NONE; say(T(S_UPD_LATEST), 3); mood(MOOD_HAPPY, 1); }
    else if (!strncmp(a, "AVAIL ", 6)) {
      updState = UPD_AVAIL;
      copyArg(updVer, sizeof updVer, a + 6);
      snprintf(b, sizeof b, T(S_UPD_FOUND), updVer);
      say(b, 5);
      mood(MOOD_HAPPY, 1.5f);
      hop(5);
    }
    else if (error) {
      updState = UPD_ERR;
      if (!strcmp(a, "ERR Нет связи с GitHub") && !ui_pi_address())
        say(S.lang ? "Pi needs internet" : "На Pi нужен интернет", 5);
      else say(a[3] ? a + 4 : T(S_UPD_ERR), 4);
      mood(MOOD_SAD, 2);
    }
    else if (run) { updRun = true; updRunT = now; confirm.target = 0; backFocused = false; }
    else if (idle) {
      if (updState == UPD_CHECKING) toast.target = 0;
      if (updState == UPD_CHECKING || updState == UPD_AVAIL) updState = UPD_IDLE;
    }
    if (asleep) { asleep = false; H.brightness(S.bright); }
    return;
  } else if (!strcmp(line, "FWUP") || !strcmp(line, "FWUP END")) {
    if (updRun) return;
    fwFlashing = line[4] == 0;
    updRunT = now;
    confirm.target = 0;
    backFocused = false;
    if (asleep) { asleep = false; H.brightness(S.bright); }
    return;
  } else if (!strncmp(line, "EXPOSURE ", 9)) {
    const char* reply = line + 9;
    bool saved = !strncmp(reply, "SAVED ", 6);
    if (readExposure(reply + (saved ? 6 : 0))) {
      if (saved && exposureSentT >= 0) { exposureSentT = -1; say(T(S_SAVED), 1.2f); }
    } else if (exposureSentT >= 0) {
      exposureSentT = -1;
      say(T(S_ERROR));
    }
    return;
  } else if (!strncmp(line, "FL ", 3)) {  // video list
    const char* a = line + 3;
    // A pending page can finish underneath an ASK. It must never move files[suFile] during setup.
    bool onPage = pv.page == PG_FILES && (screen == SC_MENU || screen == SC_ASK);
    if (!strncmp(a, "BEGIN", 5)) {
      skipList = !onPage || (!listing && !pendingLists);
      if (pendingLists) --pendingLists;
      if (skipList) return;
      float fac = 0, d = 3;
      int dt = 5;
      int fix = 0;
      int count = 0, total = 0, offset = 0, gen = 0, log = 0;
      char extra;
      int fields = sscanf(a + 5, "%d %f %f %d %d %d %d %d %d%c", &count, &fac, &d, &dt, &fix,
                          &total, &offset, &gen, &log, &extra);
      if (fields < 1 || a[5] != ' ' || count < 0 || count > (recent ? 8 : MAX_FILES) ||
          !(fac >= -95 && fac <= 1900 && d >= 0 && d <= 600) || dt < 1 || dt > MAX_TURNS ||
          (paged && (fields != 9 || gen <= 0 || log != int(recent) || (fix != 0 && fix != 1) || offset < 0 ||
                     total < count || offset > total - count ||
                     (offset != pageOffset && (offset || pageOffset < total)))) || (!paged && fields > 6)) {
        skipList = true;
        return;
      }
      nIncoming = count;
      nTotal = total;
      generation = gen;
      pageOffset = offset;
      listing = true;
      for (auto& h : records) h = {};
      speedFix = fix != 0;
      jobExposure = false;
      defFactor = fac;
      defDelay = d;
      defTurns = dt;
      nFiles = 0;
      // every row empty first: a line lost on the way must not leave the last list's file under its
      // number (EV PRINT sends the number, and it would print the wrong video)
      for (auto& f : files) f = {};
    } else if (skipList || !listing || !onPage) {
      return;
    } else if (!strncmp(a, "END", 3)) {
      char expected[24] = "END";
      if (paged) snprintf(expected, sizeof expected, "END %d", generation);
      bool gap = nFiles != nIncoming || strcmp(a, expected) || (paged && (!generation || !jobExposure));
      for (int k = 0; k < nFiles; k++) {
        gap = gap || !files[k].name[0] || (recent && records[k].turns < 1);
        if (paged && speedFix && files[k].rpm > 0 && !files[k].maxRpm) gap = true;
        if (recent && !records[k].reason && (files[k].rpm <= 0 || !speedFix || records[k].rpm > files[k].maxRpm))
          gap = true;
      }
      if (gap && listRetries < 2) {  // a row did not come: ask for the whole list again
        listRetries++;
        loadPage(pageOffset);
        return;
      }
      listRetries = 0;
      if (gap && paged) {
        listing = false;
        generation = nFiles = 0;
        say(T(S_UPD_NOANSWER), 3);
        return;
      }
      if (gap) {  // still holes: keep only the rows before the first one
        int k = 0;
        while (k < nFiles && files[k].name[0]) k++;
        nFiles = k;
      }
      listing = false;
      if (!recent) knownVideos = nTotal > nFiles ? nTotal : nFiles;
    } else if (!strncmp(a, "REC ", 4)) {
      int i;
      Record h = {};
      int used = 0;
      char extra;
      if (recent && sscanf(a + 4, "%d %d %7s %d %d %f %f %f %f %d%n", &i, &h.number, h.date, &h.verdict,
                          &h.turns, &h.rpm, &h.pct, &h.delay, &h.seconds, &h.reason, &used) == 10 &&
          (!a[4 + used] || (sscanf(a + 4 + used, " %d %d%c", &h.presented, &h.total, &extra) == 2 &&
                             validCoverage(h.presented, h.total))) &&
          i >= 0 && i < PG_N(records) && h.turns > 0 && h.turns <= MAX_TURNS && h.verdict >= 0 && h.verdict <= 3 &&
          h.reason >= 0 && h.reason <= 5 && h.seconds >= 0 && h.seconds <= 6000000 &&
          h.pct >= 5 && h.pct <= 2000 && h.delay >= 0 && h.delay <= 600 && h.rpm > 0) records[i] = h;
    } else if (!strncmp(a, "EXPOSURE ", 9)) {
      jobExposure = readExposure(a + 9);
    } else if (!strncmp(a, "VIEWS ", 6)) {
      int i, total;
      char extra;
      if (paged && sscanf(a + 6, "%d %d%c", &i, &total, &extra) == 2 &&
          i >= 0 && i < nFiles && total > 0 && total <= 100000) files[i].frames = total;
    } else if (!strncmp(a, "BASE ", 5)) {
      int i, turns;
      char extra;
      if (sscanf(a + 5, "%d %d%c", &i, &turns, &extra) == 2 && i >= 0 && i < nFiles &&
          turns >= 1 && turns <= MAX_TURNS) files[i].baseTurns = turns;
    } else if (!strncmp(a, "RESIN ", 6)) {
      // The Pi has already included this multiplier in planRevs.
      int i;
      float factor;
      char extra;
      if (sscanf(a + 6, "%d %f%c", &i, &factor, &extra) == 2 && i >= 0 && i < nFiles &&
          factor >= .3f && factor <= 3.f) files[i].resin = factor;
    } else if (!strncmp(a, "FIT ", 4)) {
      int i, fit;
      char extra;
      if (sscanf(a + 4, "%d %d%c", &i, &fit, &extra) == 2 && i >= 0 && i < nFiles && (fit == 1 || fit == 2))
        files[i].fit = fit;
    } else if (!strncmp(a, "RESLICE ", 8)) {
      int i;
      if (sscanf(a + 8, "%d", &i) == 1 && i >= 0 && i < nFiles) files[i].reslice = true;
    } else if (!strncmp(a, "SPEED ", 6)) {
      int i;
      float limit;
      char extra;
      if (sscanf(a + 6, "%d %f%c", &i, &limit, &extra) == 2 && i >= 0 && i < nFiles && limit > 0 && limit <= RPM_MAX)
        files[i].maxRpm = limit;
    } else {
      int i = 0, usb = 0, cad = 1, used = 0;
      float rpm = 0, plan = -1, tol = -1, revS = 0;
      if (sscanf(a, "%d %f %d %f %f %f %d %n", &i, &rpm, &usb, &plan, &tol, &revS, &cad, &used) >= 7 && i >= 0 &&
          i < (recent ? PG_N(records) : MAX_FILES) && i < nIncoming && used > 0 && rpm >= 0 && rpm <= 100000 &&
          plan >= -1 && plan <= 2000000 && tol >= -1 && tol <= 1e30f && revS >= 0 && revS <= 6000000) {
        copyArg(files[i].name, sizeof files[i].name, a + used);
        files[i].rpm = rpm;
        files[i].usb = usb != 0;
        files[i].planRevs = plan;
        files[i].tol = tol;
        files[i].revS = revS;
        files[i].cadOk = cad != 0;
        if (i + 1 > nFiles) nFiles = i + 1;
      }
    }
    return;
  } else if (!strncmp(line, "CAL ", 4)) {
    return;  // old controllers broadcast the saved calibration. FIT returns live bounds.
  } else if (!strncmp(line, "OPTICS ", 7)) {
    const char* reply = line + 7;
    if (!strncmp(reply, "START ", 6)) {
      if (screen == SC_OPTICS && !strcmp(reply + 6, opticsName(opticsItem))) opticsReady = true;
      else if (screen != SC_OPTICS) H.send("EV OPTICS STOP");  // late acknowledgement after Back
    } else if (screen == SC_OPTICS && ((!strcmp(reply, "END") && opticsReady) || !strcmp(reply, "ERROR"))) {
      // Until START arrives, END belongs to the previously closed target.
      go(SC_MENU, true);
      if (!strcmp(reply, "ERROR")) say(T(S_P_ERROR), 3);
    }
    return;
  } else if (!strncmp(line, "VIAL ", 5)) {
    int w, left, right;
    char date[12], extra;
    if (screen == SC_FIT && sscanf(line + 5, "%d %d %d %11[0-9.: ]%c", &w, &left, &right, date, &extra) == 4)
      fit.remember(w, left, right, date);
    return;
  } else if (!strncmp(line, "FIT ", 4)) {
    const char* reply = line + 4;
    // On a quick reopen the old START reply can still precede its END.
    // Consume neither as the bounds of the new calibration.
    if (now - cancelledFit < 4) { cancelledFit = -10; return; }
    if (fitRequested >= 0 && !strcmp(reply, "END")) return;
    int w, left, right;
    if (sscanf(reply, "%d %d %d", &w, &left, &right) == 3) {
      if (fitRequested >= 0 && screen == SC_MENU && fit.begin(w, left, right)) {
        go(SC_FIT);
      } else H.send("EV FIT CANCEL");
    } else if (screen == SC_FIT && (!strcmp(reply, "RANGE") || !strcmp(reply, "STORE"))) {
      fit.saving = false;
      say(T(!strcmp(reply, "STORE") ? S_FIT_STORE : S_FIT_RANGE), 3);
    } else if (fitRequested >= 0 || screen == SC_FIT) {
      if (screen == SC_FIT) go(SC_MENU);
      if (!strcmp(reply, "SAVED")) say(T(S_SAVED));
      else if (strcmp(reply, "END")) say(T(S_FIT_ERROR), 3);
    }
    if (fitRequested >= 0) backFocused = false;
    fitRequested = -1;
    return;
  } else if (!strncmp(line, "RPM ", 4)) {
    float& rpm = printRpm > 0 ? printRpm : S.rpm;
    rpm = roundf(clampf((float)atof(line + 4), RPM_MIN, RPM_MAX) * 10000.f) / 10000.f;
    if (motorOn) H.spin(true, rpm);
  } else if (!strncmp(line, "SPIN ", 5)) {
    turnPending = false;  // an explicit motor command supersedes a deferred one-turn test
    motorOn = atoi(line + 5) != 0;
    H.spin(motorOn, printRpm > 0 ? printRpm : S.rpm);
    if (!motorOn) printRpm = 0;
  } else if (!strncmp(line, "PROG ", 5)) {
    float p = 0;
    int s = -1;
    liveTurn = 0;
    sscanf(line + 5, "%f %d %d", &p, &s, &liveTurn);
    infinite = p < 0;
    waitKind[0] = 0;  // the light is on
    progress = infinite ? 0 : clampf(p / 100.f, 0, 1);
    secLeft = s;
    if (screen != SC_PRINT) go(SC_PRINT);
  } else if (!strncmp(line, "ASK ", 4)) {  // ASK <turns> <seconds> <name> · ASK END
    const char* a = line + 4;
    if (!strncmp(a, "END", 3)) {
      if (screen == SC_ASK) go(SC_MENU);
      return;
    }
    int used = 0;
    if (sscanf(a, "%d %d %n", &askTurns, &askSec, &used) >= 2) {
      copyArg(askName, sizeof askName, a + used);
      askWarnN = 0;
      if (screen != SC_ASK) beep(SND_ASK);
      askMs = nowMs;
      go(SC_ASK);  // replacement or reconnect: require a fresh confirmation
      mood(MOOD_HAPPY, 1.5f);
      hop(6);
    }
    return;
  } else if (!strncmp(line, "ASKW ", 5)) {  // a warning about the print the question is about (after ASK)
    if (askWarnN < 2) copyArg(askWarn[askWarnN++], sizeof askWarn[0], line + 5);
    return;
  } else if (!strncmp(line, "MDIR ", 5)) {  // which way the vial turns, as the controller knows it: cw / ccw
    mdir = !strncmp(line + 5, "ccw", 3) ? 1 : 0;
    return;
  } else if (!strncmp(line, "TURNS ", 6)) {
    job = {};
    turnsTotal = liveTurn = 0;
    // The original TURNS line has just the first field.
    if (sscanf(line + 6, "%d %f %f %f %d %f", &turnsTotal, &job.seconds, &job.pct, &job.delay,
               &job.frames, &job.rpm) != 6) job = {};
    return;
  } else if (!strncmp(line, "DROPS ", 6)) {
    drops = atoi(line + 6);
    hdmiLate = strstr(line + 6, " HDMI") != nullptr;
    return;
  } else if (!strncmp(line, "WAIT ", 5)) {
    waitSec = 0;
    waitKind[0] = 0;
    decodedFrames = 0;
    sscanf(line + 5, "%d %7s %d", &waitSec, waitKind, &decodedFrames);
    if (decodedFrames < 0 || decodedFrames > job.frames) decodedFrames = 0;
    if (screen != SC_PRINT) go(SC_PRINT);
    return;
  } else if (!strncmp(line, "SYNC ", 5)) {
    return;  // Controller diagnostics stay in the job log.
  } else if (!strncmp(line, "STATE ", 6)) {
    const char* st = line + 6;
    const bool done = !strncmp(st, "DONE", 4) && (!st[4] || st[4] == ' ');
    const bool idle = !strcmp(st, "IDLE");
    const bool error = !strncmp(st, "ERROR", 5) && (!st[5] || st[5] == ' ');
    // A terminal job message can survive a dropped SPIN 0. Leave manual rotation alone.
    if ((done || idle || error) && (printRpm > 0 || (motorOn && screen == SC_PRINT))) stopJobMotor();
    if (!strncmp(st, "PRINT", 5)) {
      if (screen != SC_PRINT) { go(SC_PRINT); progress = 0; secLeft = -1; }
      strcpy(waitKind, "spin");
      waitSec = 0;
    }
    else if (done) {
      int number, shown, total, used = 0;
      char extra;
      doneNumber = 0;
      presented = frameTotal = 0;
      if (st[4]) {
        doneNumber = -1;  // never apply a verdict to a truncated job number
        if (sscanf(st + 4, " %d%n", &number, &used) == 1 && number > 0) {
          if (!st[4 + used]) doneNumber = number;
          else if (sscanf(st + 4 + used, " %d %d%c", &shown, &total, &extra) == 2 && validCoverage(shown, total)) {
            doneNumber = number;
            presented = shown;
            frameTotal = total;
          }
        }
      }
      if (screen != SC_DONE) beep(SND_DONE);
      go(SC_DONE);
    }
    else if (idle) {
      if (screen == SC_PRINT || pendingStart()) { go(SC_MENU); say(T(S_STOPPED)); }
    }
    else if (error) {
      // its own screen until a button: a toast for 4 s was missed by whoever looked at the vial
      const char* reason = st[5] ? st + 6 : T(S_ERROR);
      if (S.lang && !strcmp(reason, "ESP32 не передаёт угол колбы")) reason = "No vial angle data from ESP32";
      if (screen == SC_ERR && !strcmp(reason, errText)) return;
      copyArg(errText, sizeof errText, reason);
      go(SC_ERR);
      mood(MOOD_SAD, 4);
      beep(SND_ERR);
    }
  } else if (!strncmp(line, "WIFI ", 5)) {
    if (piWifi.active()) piWifiReply(line + 5);
    else if (screen == SC_WIFI && scanOnPi) wifiReply(line + 5);
    return;
  } else if (!strncmp(line, "URL ", 4)) {
    copyArg(piUrl, sizeof piUrl, line + 4);
    refreshAddress();
  } else if (!strncmp(line, "HOST ", 5)) {
    copyArg(host, sizeof host, line + 5);
  } else if (!strncmp(line, "NET ", 4)) {
    copyArg(wifi, sizeof wifi, line + 4);
  } else if (!strncmp(line, "FILE ", 5)) {
    job = {};
    turnsTotal = liveTurn = 0;
    copyArg(fileName, sizeof fileName, line + 5);
    printRpm = S.rpm;
  } else if (!strcmp(line, "RESULT ERROR")) {
    say(T(S_RESULT_ERROR), 4);
  } else if (!strncmp(line, "MSG ", 4)) {
    say(line + 4, 3);
  } else if (!strcmp(line, "STATS")) {  // for tuning: frame rate, work per frame, KB over SPI per frame
    snprintf(b, sizeof b, "STATS %.1f fps %.2f ms %.1f KB draw %.2f ms scr %d page %d sel %d", (double)fps,
             (double)renderMs, (double)pushKB, (double)drawMsAvg, (int)screen, pv.page, pv.sel);
    H.send(b);
    return;
  } else if (!strncmp(line, "KEY ", 4)) {  // press a button from the PC: KEY u / d / o / b
    char k = line[4];
    Key kk = k == 'u' ? K_UP : k == 'd' ? K_DOWN : k == 'o' ? K_OK : k == 'b' ? K_BACK : K_NONE;
    if (kk != K_NONE) ui_key(kk, nowMs);
    return;
  } else if (!strcmp(line, "GET")) {
    snprintf(b, sizeof b, "CFG RPM %.2f SPIN %d DIR %d MICRO %d STEPS %d GEAR %.2f ACCEL %.0f LANG %s BUZZ %d", (double)S.rpm,
             motorOn ? 1 : 0, S.dirInv, S.micro, S.stepsRev, (double)S.gear, (double)S.accel, S.lang ? "en" : "ru", S.buzzPin);
    H.send(b);
    return;
  } else {
    if (line[0]) H.send("ERR unknown command");
    return;
  }
  H.send("OK");
}

// a filled triangle with rounded corners (rr), anti-aliased
static void fillTriangle(Canvas& c, const float* px, const float* py, float rr, uint16_t col, float a) {
  float bx0 = fmn(fmn(px[0], px[1]), px[2]), bx1 = fmx(fmx(px[0], px[1]), px[2]);
  float by0 = fmn(fmn(py[0], py[1]), py[2]), by1 = fmx(fmx(py[0], py[1]), py[2]);
  float X0 = px[0], Y0 = py[0], X1 = px[1], Y1 = py[1], X2 = px[2], Y2 = py[2];
  c.shape(bx0 - rr, by0 - rr, bx1 + rr, by1 + rr, col, a, [=](float x, float y) {
    // signed distance to a triangle (after Inigo Quilez), minus the rounding
    float e0x = X1 - X0, e0y = Y1 - Y0, e1x = X2 - X1, e1y = Y2 - Y1, e2x = X0 - X2, e2y = Y0 - Y2;
    float v0x = x - X0, v0y = y - Y0, v1x = x - X1, v1y = y - Y1, v2x = x - X2, v2y = y - Y2;
    float t0 = clampf((v0x * e0x + v0y * e0y) / (e0x * e0x + e0y * e0y), 0, 1);
    float t1 = clampf((v1x * e1x + v1y * e1y) / (e1x * e1x + e1y * e1y), 0, 1);
    float t2 = clampf((v2x * e2x + v2y * e2y) / (e2x * e2x + e2y * e2y), 0, 1);
    float q0x = v0x - e0x * t0, q0y = v0y - e0y * t0, q1x = v1x - e1x * t1, q1y = v1y - e1y * t1;
    float q2x = v2x - e2x * t2, q2y = v2y - e2y * t2;
    float d = fmn(fmn(q0x * q0x + q0y * q0y, q1x * q1x + q1y * q1y), q2x * q2x + q2y * q2y);
    float sg = e0x * e2y - e0y * e2x > 0 ? 1.f : -1.f;
    float c0 = sg * (v0x * e0y - v0y * e0x), c1 = sg * (v1x * e1y - v1y * e1x), c2 = sg * (v2x * e2y - v2y * e2x);
    bool in = (c0 >= 0 && c1 >= 0 && c2 >= 0) || (c0 <= 0 && c1 <= 0 && c2 <= 0);
    return (in ? -1.f : 1.f) * fsqrt(d) - rr;
  });
}

// ================================================================ logo + main page
// The SpinSlicer icon, from the numbers in assets/spinslicer.svg (a 256-unit tile): a pink tile
// with round corners, a dark vial seen from above, the "S" (a bitmap made by gen/make_logo.py)
// and the arrow round the vial. sz = tile size in px; rot turns the arrow (0 = as in the SVG).
static void drawLogo(Canvas& c, float cx, float cy, float sz, float a, float rot) {
  if (a <= 0.01f || sz < 8) return;
  const uint16_t INK = hex(0x141217);
  float k = sz / 256.f, ox = cx - sz / 2, oy = cy - sz / 2;
  c.fillRoundRect(ox, oy, sz, sz, 56 * k, PINK, a);
  c.fillCircle(cx, cy, 88 * k, INK, a);
  // the S: sample the mask (bilinear) and hand it to shape() as "0.5 - coverage"
  float mk = LOGO_S_SCALE / k;  // mask px per screen px
  float sx0 = ox + LOGO_S_X0 * k, sy0 = oy + LOGO_S_Y0 * k;
  c.shape(sx0, sy0, sx0 + LOGO_S_W / LOGO_S_SCALE * k, sy0 + LOGO_S_H / LOGO_S_SCALE * k, PINK, a,
          [=](float x, float y) {
            float u = (x - sx0) * mk - 0.5f, v = (y - sy0) * mk - 0.5f;
            int iu = ifloor(u), iv = ifloor(v);
            float fu = u - iu, fv = v - iv;
            auto at = [](int i, int j) -> float {
              return (i < 0 || j < 0 || i >= LOGO_S_W || j >= LOGO_S_H) ? 0.f : LOGO_S[j * LOGO_S_W + i];
            };
            float m = (at(iu, iv) * (1 - fu) + at(iu + 1, iv) * fu) * (1 - fv) +
                      (at(iu, iv + 1) * (1 - fu) + at(iu + 1, iv + 1) * fu) * fv;
            return 0.5f - m * (1.f / 255.f);
          });
  // the arrow: an arc (r 106, stroke 8, from -100° to -15°) and a rounded triangle at its end
  c.arc(cx, cy, 106 * k, 8 * k, -1.745f + rot, -0.262f + rot, INK, a);
  const float TX[3] = {234.7f, 241.6f, 219.2f}, TY[3] = {116.8f, 97.6f, 103.6f};
  float px[3], py[3], cr = cosf(rot), sr = sinf(rot);
  for (int i = 0; i < 3; i++) {
    float dx = (TX[i] - 128) * k, dy = (TY[i] - 128) * k;
    px[i] = cx + dx * cr - dy * sr;
    py[i] = cy + dx * sr + dy * cr;
  }
  fillTriangle(c, px, py, 2 * k, INK, a);  // stroke-width 4 with round joins
}

// Four white modules around the entire symbol, integer scaling on the LCD.
static void drawQr(Canvas& c, int cx, int cy, int box, float a) {
  int n = qrcodegen_getSize(qr);
  int scale = box / (n + 8);
  if (!scale) return;
  int side = (n + 8) * scale;
  int x = cx - side / 2, y = cy - side / 2;
  c.fillRect(x, y, side, side, WHITE, a);
  for (int j = 0; j < n; ++j)
    for (int i = 0; i < n; ++i)
      if (qrcodegen_getModule(qr, i, j))
        c.fillRect(x + (i + 4) * scale, y + (j + 4) * scale, scale, scale, INK, a);
}

static void symbol(Canvas& c, SymbolId id, int x, int cy, uint16_t color, float a) {
  int top = cy - 9;
  if (top >= c.cy1 || top + 18 <= c.cy0 || a <= 0) return;
  const uint8_t* src = SYMBOLS[id];
  uint32_t k = (uint32_t)(clampf(a, 0, 1) * 274);
  for (int y = top; y < top + 18; y++)
    for (int i = x; i < x + 18; i += 2) {
      int v = *src++;
      if (v & 15) c.blend(i, y, color, ((v & 15) * k) >> 4);
      if (v >> 4) c.blend(i + 1, y, color, ((v >> 4) * k) >> 4);
    }
}

static SymbolId rowIcon(ItemId item) {
  switch (item) {
    case I_CONNECT: return SYM_LINK;
    case I_SETTINGS: return SYM_SETTINGS;
    case I_G_MOTOR: return SYM_MOTOR;
    case I_G_PROJ: return SYM_PROJECTOR;
    case I_G_DISPLAY: return SYM_DISPLAY;
    case I_G_SOUND: return SYM_SOUND;
    case I_G_SYSTEM: return SYM_SYSTEM;
    case I_P_FOCUS: return SYM_FOCUS;
    case I_P_FIT: return SYM_FIT;
    case I_P_COLLIMATION: return SYM_FRAME;
    case I_P_RUNOUT: return SYM_RUNOUT;
    case I_P_EXPOSURE: return SYM_TIMER;
    case I_BACK: return SYM_BACK;
    default: return SYM_HISTORY;
  }
}

// Only the selected action is filled. Reserve the right edge for the
// direction of travel so file count and connection faults have a full line.
static void drawHome(Canvas& c, const PageView& page, float dx, float a) {
  if (a <= 0.01f) return;
  int x = 8 + (int)dx, w = L.W - 16;
  bool active = page.sel == 0;
  const uint16_t ink = active ? DARK : LIGHT;
  int inset = (int)roundf(9 * (1 - nav));
  c.fillRoundRect(x, 32, active ? w - inset : w, 80, 10, active ? ACT : PANEL, a);
  int tx = x + 16;
  c.text(F_LG, tx, 69, T(S_PRINT), ink, a);
  const int arrow = x + w - 21;
  c.capsule(arrow - 19, 72, arrow, 72, 1.25f, ink, a);
  c.capsule(arrow - 8, 64, arrow, 72, 1.25f, ink, a);
  c.capsule(arrow - 8, 80, arrow, 72, 1.25f, ink, a);
  char info[72], clipped[72];
  bool issue = !piOk() || sysHdmi == 0 || oldController();
  if (issue) snprintf(info, sizeof info, "%s", !piOk() ? (S.lang ? "Pi offline" : "Нет связи с Pi")
                      : sysHdmi == 0 ? (S.lang ? "No HDMI" : "Нет сигнала HDMI") : T(S_OLD_CONTROLLER));
  else if (knownVideos > 0) {
    int last = knownVideos % 10, pair = knownVideos % 100;
    const char* unit = S.lang ? (knownVideos == 1 ? "file" : "files") :
        (pair >= 11 && pair <= 14) ? "файлов" : last == 1 ? "файл" : (last >= 2 && last <= 4) ? "файла" : "файлов";
    snprintf(info, sizeof info, "%s  ·  %d %s", T(S_CARD_PICK), knownVideos, unit);
  } else snprintf(info, sizeof info, "%s", T(S_CARD_PICK));
  fitText(F_SM, info, clipped, sizeof clipped, w - 70);
  c.text(F_SM, tx, 93, clipped, active ? DARK : issue ? WARN : DIM, a * (active && !issue ? .84f : 1.f));

  int n = pageCount(page), h = n == 4 ? 40 : 60;
  for (int i = 1; i < n; ++i) {
    int cy = 116 + h * (i - 1) + h / 2;
    bool selected = page.sel == i;
    ItemId item = itemAt(page, i);
    if (selected) c.fillRoundRect(x, cy - h / 2 + 1, w - inset, h - 2, 8, ACT, a);
    else if (i > 1 && page.sel != i - 1) c.fillRect(x + 40, cy - h / 2, w - 55, 1, LINE, a);
    symbol(c, rowIcon(item), x + 11, cy, selected ? DARK : DIM, a);
    c.text(F_MD, x + 40, cy + 6, T(ITEM_NAME[item]), selected ? DARK : LIGHT, a);
    const char* right = item == I_CONNECT ? (espIp[0] ? espSsid : apName[0] ? T(S_AP)
                                       : ui_pi_address() && wifi[0] ? wifi : "Wi-Fi") : "";
    if (right[0]) {
      char value[42];
      fitText(F_SM, right, value, sizeof value, w - 66 - Canvas::textWidth(F_MD, T(ITEM_NAME[item])));
      c.textRight(F_SM, x + w - 14, cy + 5, value, selected ? DARK : DIM, a);
    } else symbol(c, SYM_OUT, x + w - 28, cy, selected ? DARK : DIM, a);
  }
}

// ================================================================ drawing pieces
// The header names the current page alongside the status icons.
static const char* topTitle() {
  static char t[64];
  t[0] = 0;
  if (screen == SC_MENU) {
    static const ItemId GROUP[] = {I_NONE, I_NONE, I_G_MOTOR, I_G_DISPLAY, I_G_SYSTEM, I_G_SOUND, I_G_PROJ, I_NONE};
    if (pv.page == PG_FILES) {
      if (!recent && paged && nTotal > nFiles && nFiles)
        snprintf(t, sizeof t, "%s  %d-%d / %d", T(S_FILES), pageOffset + 1, pageOffset + nFiles, nTotal);
      else snprintf(t, sizeof t, "%s", T(recent ? S_RECENT : S_T_FILES));
    }
    else if (pv.page == PG_SETTINGS) snprintf(t, sizeof t, "%s", T(S_T_SETTINGS));
    else if (pv.page > PG_SETTINGS && pv.page < PG_FILES)
      snprintf(t, sizeof t, "%s", T(ITEM_NAME[GROUP[pv.page]]));
  } else if (screen == SC_OPTICS) {
    snprintf(t, sizeof t, "%s", T(ITEM_NAME[opticsItem]));
  } else if (screen == SC_FIT) {
    snprintf(t, sizeof t, "%s", T(fit.recalling ? S_FIT_MEMORY : S_P_FIT));
  } else if (screen == SC_PRINT) {
    snprintf(t, sizeof t, "%s", printDetail ? (S.lang ? "Job details" : "Задание") : T(S_PRINTING));
  } else if (screen == SC_FRAMES) {
    snprintf(t, sizeof t, "%s", T(film.warning() ? S_SPILL : S_PROJECTIONS));
  } else if (screen == SC_PINS) {
    snprintf(t, sizeof t, "ESP32-C3   ·   GPIO");
  } else if (screen == SC_RECORD) {
    snprintf(t, sizeof t, "%s  #%d", T(S_RECENT), records[suFile].number);
  } else if (screen == SC_SETUP) {
    snprintf(t, sizeof t, "%s", T(S_T_FILES));
  } else if (screen == SC_CONNECT) {
    snprintf(t, sizeof t, "%s", T(qrKind == QR_JOIN ? S_AP : qrKind == QR_AP_WEB ? S_WEB : S_CONNECT));
  } else if (screen == SC_WIFI) {
    bool joining = networks.stage == WifiMenu::PASSWORD || networks.stage == WifiMenu::OPEN_NETWORK ||
                   networks.stage == WifiMenu::JOINING;
    snprintf(t, sizeof t, "%s", scanOnPi ? "Wi-Fi" : joining && H.shareWifi ?
             (S.lang ? "Wi-Fi · ESP32 and Pi" : "Wi-Fi · ESP32 и Pi") :
             (S.lang ? "Wi-Fi · 2.4 GHz" : "Wi-Fi · 2,4 ГГц"));
  }
  return t;
}

static int headerRight = 0;  // where the speed / Raspberry chip begin in the top bar (toasts stop there)

#ifndef ARDUINO
// Only the simulator has a mouse. Never turn a click on an old frame into a print stop.
static struct { int x, y, w, h; bool dialog; } backBounds;
static void backTarget(int x, int y, int w, int h, bool dialog = false) {
  backBounds = {x, y, w, h, dialog};
}
bool ui_back_hit(int x, int y) {
  const auto& b = backBounds;
  if (b.dialog ? confirm.target <= 0 : !hasBackButton()) return false;
  return x >= b.x && x < b.x + b.w && y >= b.y && y < b.y + b.h;
}
#else
static void backTarget(int, int, int, int, bool = false) {}
#endif

static void drawTopBar(Canvas& c) {
  const uint16_t OK_COL = lightTheme ? hex(0x137258) : hex(0x6ADABA);
  bool pi = piOk();
  bool hdmi = pi && sysHdmi == 1;
  float rpm = H.motorRpm();
  bool spin = rpm > 0.005f || motorOn;
  char r[16];
  fmt2(r, sizeof r, rpm);

  // Large, bold right-aligned status icons (~15-16 px tall) directly on the top bar
  int rx = L.W - 8;

  // 1. Raspberry Pi board icon (16x13 body + 3 top GPIO pins = 15 px tall)
  {
    int px = rx - 16, py = 7;
    uint16_t col = pi ? OK_COL : FAINT;
    c.fillRect(px + 3, py - 2, 2, 2, col);
    c.fillRect(px + 7, py - 2, 2, 2, col);
    c.fillRect(px + 11, py - 2, 2, 2, col);
    c.strokeRoundRect((float)px, (float)py, 16, 13, 3, 2, col);
    c.fillRect(px + 4, py + 4, 5, 5, col);
    c.fillRect(px + 11, py + 7, 2, 2, col);
    rx = px - 9;
  }

  // 2. Projector icon (18x12 body + feet = 14 px tall, bold bezel & lens)
  {
    int px = rx - 18, py = 6;
    uint16_t col = hdmi ? OK_COL : FAINT;
    c.strokeRoundRect((float)px, (float)py, 18, 12, 3, 2, col);
    c.fillCircle(px + 12.f, py + 6.f, 3.0f, col);
    c.fillRect(px + 3, py + 4, 4, 2, col);
    c.fillRect(px + 3, py + 7, 4, 2, col);
    c.fillRect(px + 3, py + 12, 3, 2, col);
    c.fillRect(px + 12, py + 12, 3, 2, col);
    rx = px - 9;
  }

  // 3. Motor rotor icon (14x14, r=6.5, 2 px stroke; PINK + live RPM when spinning)
  if (spin) {
    const bool speedInBody = screen == SC_PRINT || screen == SC_OPTICS;
    if (speedInBody) r[0] = 0;
    int rw = Canvas::textWidth(F_SM, r);
    int tx = rx - rw;
    c.text(F_SM, tx, 18, r, LIGHT);
    float cx = (float)(tx - 11), cy = 13.f;
    c.ring(cx, cy, 6.2f, 2.0f, PINK);
    if (speedInBody) c.fillCircle(cx, cy, 2.3f, PINK);
    else {
      float a = angleNow() * 0.0174533f;
      c.fillCircle(cx + cosf(a) * 6.2f, cy + sinf(a) * 6.2f, 2.3f, PINK);
    }
    rx = tx - 21;
  } else {
    int px = rx - 14, py = 6;
    c.strokeRoundRect((float)px, (float)py, 14, 14, 7, 2, FAINT);
    c.fillRect(px + 5, py + 5, 4, 4, FAINT);
    rx = px - 8;
  }

  headerRight = rx;
  const char* title = topTitle();
  if (!title[0] && screen == SC_MENU && pv.page == PG_MAIN) title = "SpinPrinter";
  if (title[0]) {
    char tt[64];
    int room = headerRight - 8;
    if (room > 16) {
      if (screen == SC_PRINT) {
        c.fillCircle(153, 14, printDetail ? 2 : 3, printDetail ? FAINT : PINK);
        c.fillCircle(164, 14, printDetail ? 3 : 2, printDetail ? PINK : FAINT);
      }
      const int x = screen == SC_MENU && pv.page == PG_MAIN ? 8 : 12;
      const Font& font = Canvas::textWidth(F_MD, title) <= headerRight - x ? F_MD : F_SM;
      fitText(font, title, tt, sizeof tt, headerRight - x);
      c.text(font, x, &font == &F_MD ? 20 : 19, tt, screen == SC_FRAMES && film.warning() ? WARN : LIGHT);
    }
  }
}

static void drawToast(Canvas& c) {
  if (screen == SC_BOOT || fwFlashing || updRun || toast.v < 0.02f || !toastText[0] || confirm.target > 0) return;
  float a = clampf(toast.v, 0, 1);
  // In the top bar where the title is, never over the speed and the Raspberry chip (it hid them);
  // under the bar it covered the first row of a list instead.
  int right = (screen == SC_BOOT || headerRight <= 0) ? L.W - 4 : headerRight - 4;
  char t[96];
  fitText(F_SM, toastText, t, sizeof t, right - 4 - 24);
  int tw = Canvas::textWidth(F_SM, t);
  float w = tw + 24, h = 20;
  float x = 4, y = 3.5f - (1 - a) * 22;
  if (screen == SC_BOOT) x = L.W / 2.f - w / 2;
  c.fillRect(0, 0, right, 25, BG, a);
  c.fillRoundRect(x, y, w, h, 10, PANEL, a);
  c.strokeRoundRect(x, y, w, h, 10, 1, HOT, a * 0.8f);
  c.text(F_SM, (int)(x + 12), (int)(y + 14.5f), t, LIGHT, a);
}

// Scale tracks the draft at one tick per slow detent. A fixed indicator
// keeps the value readable even while the dial is moving quickly.
static void drawScale(Canvas& c, int cx, int y, int value, int lo, int hi, ItemId it, float a) {
  const int pitch = (it == I_MICRO || it == I_STEPS) ? 58 : 10;
  char label[20];
  for (int d = -13; d <= 13; d++) {
    int t = value + d, x = cx + d * pitch;
    if (t < lo || t > hi || x < cx - 133 || x > cx + 133) continue;
    bool major = pitch == 58 || d % 5 == 0;
    c.fillRect(x, y, d == 0 ? 2 : 1, d == 0 ? 21 : major ? 14 : 7,
               d == 0 ? PINK : major ? DIM : FAINT, a);
    if (!major || abs(d * pitch) > 118) continue;
    if (it == I_SPEED) fmtDecimal(label, sizeof label, "%.1f", t * .1);
    else if (it == I_GEAR) fmtDecimal(label, sizeof label, "%.2f", t * .01);
    else if (it == I_MICRO) snprintf(label, sizeof label, "1/%d", MICRO_OPTS[t]);
    else if (it == I_STEPS) snprintf(label, sizeof label, "%d", STEPS_OPTS[t]);
    else snprintf(label, sizeof label, "%d", t);
    c.textCentered(F_SM, x, y + 37, label, d == 0 ? PINK : DIM, a);
  }
  c.fillRect(cx - 3, y - 4, 8, 3, PINK, a);
}

static void drawEditCard(Canvas& c, float tx, float ty, float tw, float th, float alpha) {
  float e = clampf(edit.v, 0, 1);
  if (e < 0.01f) return;
  int ocx0 = c.cx0, ocy0 = c.cy0, ocx1 = c.cx1, ocy1 = c.cy1;
  c.noClip();
  const int x = (int)tx, y = (int)ty + (int)(12 * (1 - e)), cx = x + (int)tw / 2;
  float ia = alpha * e;
  c.fillRect(0, 26, L.W, L.H - 26, BG, ia);
  c.fillRoundRect(x, y, tw, th, 9, PANEL, ia);
  ItemId it = editItem;
  c.textCentered(F_MD, cx, y + 26, T(ITEM_NAME[it]), LIGHT, ia);
  int tick = 0, low = 0, high = 0;
  char v[20], sub[48] = "";
  const char* unit = "";
  switch (it) {
    case I_SPEED: {
      float r = draft.rpm;
      tick = lroundf(r * 10); low = (int)(RPM_MIN * 10); high = (int)(RPM_MAX * 10);
      fmt2(v, sizeof v, r);
      unit = T(S_RPM);
      fmtDecimal(sub, sizeof sub, "%.1f %s     %.2f %s", (double)(r * 6.f), T(S_DEG_S), (double)(60.f / r), T(S_SEC_REV));
      break;
    }
    case I_P_EXPOSURE: {
      char pct[16];
      fmtExposure(pct, sizeof pct, exposureDraft);
      snprintf(v, sizeof v, "%s%%", pct);
      unit = T(S_OF_PLAN);
      tick = lroundf(exposureDraft); low = 30; high = 300;
      fmtExposure(pct, sizeof pct, exposurePct);
      snprintf(sub, sizeof sub, "%s  %s%%", S.lang ? "Saved" : "Сохранено", pct);
      break;
    }
    case I_ACCEL:
      tick = (int)draft.accel; low = 1; high = 60;
      snprintf(v, sizeof v, "%.0f", (double)draft.accel);
      unit = T(S_RPM_S);
      break;
    case I_MICRO:
      tick = indexOf(MICRO_OPTS, PG_N(MICRO_OPTS), draft.micro); high = PG_N(MICRO_OPTS) - 1;
      snprintf(v, sizeof v, "1/%d", draft.micro);
      snprintf(sub, sizeof sub, "%d %s", (int)(draft.stepsRev * draft.micro * draft.gear), T(S_STEPS));
      break;
    case I_STEPS:
      tick = indexOf(STEPS_OPTS, PG_N(STEPS_OPTS), draft.stepsRev); high = PG_N(STEPS_OPTS) - 1;
      snprintf(v, sizeof v, "%d", draft.stepsRev); fmtDecimal(sub, sizeof sub, "%.1f°", 360.0 / draft.stepsRev); break;
    case I_GEAR:
      tick = lroundf(draft.gear * 100); low = 10; high = 5000;
      fmtDecimal(v, sizeof v, "%.2f", (double)draft.gear);
      snprintf(sub, sizeof sub, "%d %s", (int)(draft.stepsRev * draft.micro * draft.gear), T(S_STEPS));
      break;
    default: tick = draft.bright; low = 10; high = 100; snprintf(v, sizeof v, "%d", draft.bright); unit = "%"; break;
  }
  const Font& valueFont = (it == I_MICRO || Canvas::textWidth(*FVAL, v) > (int)tw - 16) ? F_LG : *FVAL;
  c.textCentered(valueFont, cx, y + 78, v, PINK, ia);
  c.textCentered(F_SM, cx, y + 100, unit, DIM, ia);
  drawScale(c, cx, y + 119, tick, low, high, it, ia);
  if (sub[0]) c.textCentered(F_SM, cx, y + 188, sub, LIGHT, ia);
  c.clip(ocx0, ocy0, ocx1, ocy1);
}

static void editTarget(float& x, float& y, float& w, float& h) {
  x = LIST_X; y = 30; w = LIST_W; h = L.H - 36.f;
}

static Str verdictName(int verdict);

static void drawList(Canvas& c, PageView& p, float dx, float alpha) {
  float e = clampf(edit.v, 0, 1.15f);
  float listA = alpha * clampf(1 - e * 1.6f, 0, 1);
  int clipB = listFooter(p) ? L.H - ROW_H : L.H;
  c.clip((int)LIST_X - 6, (int)LIST_CLIP, L.W, clipB);
  float listTop = LIST_TOP;
  if (p.page == PG_FILES && nFiles == 0) {  // loading / empty / no Pi
    bool loading = listing && now - listAskedT < 15;  // the Pi may be reading a big USB stick
    int x = (int)(LIST_X + 8 + dx);
    float k = ROW_H / 30.f;
    if (loading) {
      c.text(*FR, x, (int)(LIST_TOP + 35 * k), T(S_LOADING), LIGHT, alpha);
      for (int i = 0; i < 3; i++)
        c.fillCircle(x + 6 + i * 12, LIST_TOP + 55 * k, 3, PINK, alpha * (0.3f + 0.7f * (0.5f + 0.5f * sinf(now * 6 - i))));
    } else {
      c.text(*FR, x, (int)(LIST_TOP + 29 * k), T(recent ? S_NO_RECENT : S_NO_FILES1), LIGHT, alpha);
      char l1[64];
      fitText(F_SM, T(S_NO_FILES2), l1, sizeof l1, (int)LIST_W - 16);
      if (!recent) c.text(F_SM, x, (int)(LIST_TOP + 51 * k), l1, DIM, alpha);
    }
    listTop += 3 * ROW_H;  // leave the only row, Back, below the empty-state text
  }
  float py = listTop + p.pill.v - p.scroll.v;
  if (listA > 0.01f) {
    float height = p.page == PG_FILES && paged && p.sel < nFiles ? 43 : PILL_H;
    // Reveal the highlighted row from the side the user entered from.
    // Repaint just the highlight during entry, keeping the labels in place.
    float inset = roundf(12.f * (1.f - nav));
    c.fillRoundRect(LIST_X + dx + (navDir > 0 ? inset : 0), py - height / 2.f,
                    LIST_W - inset, height, 7, ACT, listA * (.70f + .30f * nav));
    int n = pageCount(p);
    // Keep the text crisp as the highlight crosses a label. Blending the
    // whole row into grey loses contrast on both the panel and the highlight.
    auto drawRow = [&](int i, int ry, float k, float listA) {
      ItemId it = itemAt(p, i);
      int ty = (int)(ry + ROW_TY);
      uint16_t vc = lerpColor(DIM, DARK, k);
      if (it == I_FILE) {
        char v[24], nm[64];
        const FileEntry& fe = files[i];
        if (paged) v[0] = 0;
        else if (fe.rpm <= 0) {
          snprintf(v, sizeof v, "!");  // a file the controller cannot print: OK says why
        } else if (fe.planRevs > 0) {
          float need = needTurns(fe, defFactor);
          int tn = bestTurns(fe, need);
          float rp = speedFor(fe, tn, need);
          char tm[16];
          fmtTime(tm, sizeof tm, turnsDuration(tn, rp > 0 ? rp : fe.rpm));
          snprintf(v, sizeof v, "%d · %s", tn, tm);
        } else {
          char rv[12];
          fmt2(rv, sizeof rv, fe.rpm);
          snprintf(v, sizeof v, "%s %s", rv, T(S_RPM));
        }
        if (paged) {
          int left = (int)(LIST_X + ROW_PAD + dx), right = (int)(LIST_X + LIST_W - ROW_PAD + dx);
          const Record* rec = recent ? &records[i] : nullptr;
          const char* side = fe.usb ? "USB" : "SD";
          if (rec) side = rec->verdict ? T(verdictName(rec->verdict)) : "";
          fitName(*FR, fe.name, nm, sizeof nm, right - left);
          c.text(*FR, left, ty - 9, nm, lerpColor(LIGHT, DARK, k), listA);
          uint16_t warn = lerpColor(WARN, DARK, k);
          bool offDose = rec && (rec->verdict == 1 || rec->verdict == 3);
          c.textRight(F_SM, right, ty + 9, side, offDose ? warn : vc, listA);
          int end = right - 9 - Canvas::textWidth(F_SM, side);
          if (!rec && (fe.rpm <= 0 || fe.reslice)) {
            fitText(F_SM, T(fe.rpm <= 0 ? S_ERROR : S_RESLICE), nm, sizeof nm, end - left);
            c.text(F_SM, left, ty + 9, nm, warn, listA);
            return;
          }
          // Keep the date, duration and speed in consistent columns. Long
          // runs can take the spare space ahead of the source or verdict.
          float rpm;
          int seconds;
          if (rec) {
            c.text(F_SM, left, ty + 9, rec->date, vc, listA);
            left += 43;
            rpm = rec->rpm;
            seconds = (int)lroundf(rec->seconds);
          } else {
            float need = needTurns(fe, defFactor);
            int turns = fe.planRevs > 0 ? bestTurns(fe, need) : defTurns;
            rpm = speedFor(fe, turns, need);
            if (rpm <= 0) rpm = fe.rpm;
            seconds = turnsDuration(turns, rpm);
          }
          char tm[20], speed[32];
          fmtTime(tm, sizeof tm, seconds);
          fmtDecimal(speed, sizeof speed, "%.2f %s", (double)rpm, T(S_RPM));
          int timeEnd = left + 34, timeWidth = Canvas::textWidth(F_SM, tm);
          if (timeWidth > 34) timeEnd = left + timeWidth;
          c.textRight(F_SM, timeEnd, ty + 9, tm, vc, listA);
          int speedEnd = timeEnd + 10 + Canvas::textWidth(F_SM, speed);
          if (speedEnd < left + 130) speedEnd = left + 130;
          if (speedEnd > end) speedEnd = end;
          fitText(F_SM, speed, nm, sizeof nm, speedEnd - timeEnd - 8);
          c.textRight(F_SM, speedEnd, ty + 9, nm, vc, listA);
          return;
        }
        int vw = Canvas::textWidth(F_SM, v);
        int bw = files[i].usb ? Canvas::textWidth(F_SM, T(S_USB)) + 12 : 0;
        fitText(*FR, files[i].name, nm, sizeof nm, (int)LIST_W - 2 * ROW_PAD - 8 - vw - bw);
        c.text(*FR, (int)(LIST_X + ROW_PAD + dx), ty, nm, lerpColor(ROWTXT, DARK, k), listA);
        int rx = (int)(LIST_X + LIST_W - ROW_PAD + dx);
        c.textRight(F_SM, rx, ty - 1, v, vc, listA);
        if (files[i].usb) {
          int bx = rx - vw - bw - 2;
          c.fillRoundRect(bx, ty - 12, bw - 4, 15, 7.5f, k > 0.5f ? DARK : LINE, listA);
          c.text(F_SM, bx + 4, ty - 1, T(S_USB), k > 0.5f ? PINK : DIM, listA);
        }
        return;
      }
      if (infoRow(it)) {  // System: a fact, a dim name and its value (as the old About screen)
        char v[48], fv[48];
        itemValue(it, v, sizeof v);
        const char* nm = it == I_INF_VER ? "ESP32-C3" : T(ITEM_NAME[it]);
        int lx = (int)(LIST_X + ROW_PAD + dx);
        int rx = (int)(LIST_X + LIST_W - ROW_PAD + dx);
        int iy = (int)(ry + 4);  // a short row (infoH): text a little higher, the rule at its bottom
        c.text(F_SM, lx, iy, nm, DIM, listA);
        fitText(F_SM, v, fv, sizeof fv, rx - lx - Canvas::textWidth(F_SM, nm) - 10);
        bool offline = (it == I_INF_RASP && !piOk()) || (it == I_INF_PROJ && piOk() && sysHdmi == 0);
        uint16_t col = offline ? WARN : it == I_INF_VER && fwVer[0] ? PINK : LIGHT;
        c.textRight(F_SM, rx, iy, fv, col, listA);
        c.fillRect(lx, (int)(ry + infoH() / 2.f - 1), rx - lx, 1, LINE, listA);
        return;
      }
      if (it == I_BACK && ry >= LIST_CLIP && ry < clipB) {
        int top = (int)fmx(LIST_CLIP, ry - ROW_H / 2);
        int bottom = (int)fmn(clipB, ry + ROW_H / 2);
        backTarget((int)(LIST_X + dx), top, (int)LIST_W, bottom - top);
      }
      bool icon = p.page == PG_SETTINGS || p.page == PG_PROJ || it == I_BACK;
      bool arrow = !infoRow(it) && it != I_BACK;
      int iconW = icon ? 26 : 0;
      uint16_t base = it == I_BACK ? DIM : ROWTXT;
      if (icon) symbol(c, rowIcon(it), (int)(LIST_X + ROW_PAD - 2 + dx), (int)ry, lerpColor(DIM, DARK, k), listA);
      if (it == I_POWEROFF || it == I_REBOOT) base = WARN;
      char v[32];
      itemValue(it, v, sizeof v);
      if (it == I_BACK) v[0] = 0;
      arrow = arrow && !strcmp(v, "→");
      const char* nm = T(ITEM_NAME[it]);
      // beside Spinny "Перезагрузить Raspberry" is too long: the row says just the verb
      int room = (int)LIST_W - 2 * ROW_PAD - Canvas::textWidth(F_SM, v) - 6;
      if (it == I_UPD) {  // "Check for updates" → "Update to 0.8.5"; beside Spinny just "Updates"
        if (updState == UPD_AVAIL) nm = T(S_UPD_DO);
        else if (Canvas::textWidth(*FR, nm) > room) nm = T(S_UPD_SHORT);
      }
      if (it == I_FWUP && Canvas::textWidth(*FR, nm) > room) {  // narrow: the Version row has the number
        v[0] = 0;
        room = (int)LIST_W - 2 * ROW_PAD;
      }
      if ((it == I_REBOOT || it == I_POWEROFF) &&  // both or neither, so the pair reads alike
          fmaxf(Canvas::textWidth(*FR, T(S_REBOOT)), Canvas::textWidth(*FR, T(S_POWEROFF))) > room)
        nm = T(it == I_REBOOT ? S_REBOOT_SHORT : S_POWEROFF_SHORT);
      char label[80];
      fitText(*FR, nm, label, sizeof label, room - iconW);
      c.text(*FR, (int)(LIST_X + ROW_PAD + dx) + iconW, ty, label, lerpColor(base, DARK, k), listA);
      if (arrow) {
        symbol(c, SYM_OUT, (int)(LIST_X + LIST_W - ROW_PAD - 13 + dx), (int)ry, vc, listA);
        return;
      }
      if (it == I_UPD && updState == UPD_CHECKING) {  // a turning dot: it is working
        float sx = LIST_X + LIST_W - ROW_PAD - 7 + dx, sy = ry, ang = now * 7;
        uint16_t col = lerpColor(PINK, DARK, k);
        c.ring(sx, sy, 6, 1.6f, lerpColor(FAINT, DARK, k * 0.6f), listA);
        c.fillCircle(sx + cosf(ang) * 6, sy + sinf(ang) * 6, 2.2f, col, listA);
        return;
      }
      if ((it == I_ROT || it == I_CLICKS || it == I_SOUND) && v[0] &&
          strcmp(v, T(S_OFF))) vc = lerpColor(PINK, DARK, k);
      c.textRight(F_SM, (int)(LIST_X + LIST_W - ROW_PAD + dx), ty - 1, v, vc, listA);
    };
    const int pillTop = (int)roundf(py - height * .5f), pillEnd = pillTop + (int)height;
    int clipX = (int)LIST_X - 6, clipTop = (int)LIST_CLIP;
    float edgeY = listTop - ROW_H * .5f - p.scroll.v;
    for (int i = 0; i < n; i++) {
      int h = (int)rowHt(p, i), top = (int)roundf(edgeY);
      edgeY += h;
      int bottom = top + h, ry = top + h / 2;
      if (top >= clipB || top >= c.bandEnd) break;
      if (bottom <= clipTop || bottom <= c.bandY) continue;
      float fade = clampf(fmn(ry - clipTop, clipB - ry) / (h * .43f), 0, 1);
      if (fade <= 0) continue;
      auto part = [&](int y0, int y1, float k) {
        if (y0 < clipTop) y0 = clipTop;
        if (y1 > clipB) y1 = clipB;
        if (y0 >= y1 || y0 >= c.bandEnd || y1 <= c.bandY) return;
        c.clip(clipX, y0, L.W, y1);
        drawRow(i, ry, k, listA * fade);
      };
      // The outermost pixel of a centred row contains no glyphs.
      if (pillTop <= top + 1 && pillEnd >= bottom - 1) part(top, bottom, 1);
      else {
        part(top, bottom < pillTop ? bottom : pillTop, 0);
        part(top > pillTop ? top : pillTop, bottom < pillEnd ? bottom : pillEnd, 1);
        part(top > pillEnd ? top : pillEnd, bottom, 0);
      }
    }
    c.clip(clipX, clipTop, L.W, clipB);
    float view = VISIBLE * ROW_H, all = pageHt(p);
    if (all > view + 0.5f) {  // scroll indicator
      float span = clipB - LIST_CLIP - 8;
      float frac = clampf(p.scroll.v / (all - view), 0, 1);
      float th = span * view / all;
      c.fillRoundRect(L.W - 3 + dx, LIST_CLIP + 4 + (span - th) * frac, 2, th, 1, FAINT, listA);
    }
  }
  float x, y, w, h;
  editTarget(x, y, w, h);
  drawEditCard(c, x + dx, y, w, h, alpha);
  c.noClip();
}

static void drawMenu(Canvas& c, float dx, float ca) {
  if (pv.page == PG_MAIN) drawHome(c, pv, dx, ca);
  else drawList(c, pv, dx, ca);
}

// Setup and fit use the same stationary focus. Only a value being edited is filled.
static void drawChoice(Canvas& c, int x, int y, int w, int h, const char* label, bool selected, bool filled, float a) {
  if (backFocused) selected = filled = false;
  if (filled) c.fillRoundRect(x, y, w, h, 9, ACT, a);
  else if (selected) c.strokeRoundRect(x, y, w, h, 9, 2, ACT, a);
  else c.fillRoundRect(x, y, w, h, 9, PANEL, a);
  c.textCentered(F_MD, x + w / 2, y + h / 2 + 6, label, filled ? DARK : LIGHT, a);
}

// On screens with a button row the last action is on the right, in dial order.
static void drawBackAction(Canvas& c, int x, int y, int w, int h, float a, bool only = false) {
  bool focused = backFocused || only;
  c.fillRoundRect(x, y, w, h, 9, focused ? ACT : PANEL, a);
  c.textCentered(F_MD, x + w / 2, y + h / 2 + 6, T(S_BACK), editing ? FAINT : focused ? DARK : LIGHT, a);
  backTarget(x, y, w, h);
}

static void drawActions(Canvas& c, int x, int y, int w, int h, const char* label, bool selected, float a) {
  const int backWidth = 100;
  drawChoice(c, x, y, w - backWidth - 8, h, label, selected, selected, a);
  drawBackAction(c, x + w - backWidth, y, backWidth, h, a);
}

static void drawFrames(Canvas& c, float dx, float a) {
  const int x = (int)dx + 10, w = L.W - 20;
  const int ox = x + w / 2 - 120, oy = 32;
  c.fillRoundRect(x, oy, w, 150, 9, 0, a);
  c.strokeRoundRect(x, oy - 1, w, 152, 9, 1, LINE, a);
  if (film.shown >= 0 && film.state != ProjectionView::FAILED) {
    // Scale 96x60 to 240x150. Adjacent samples form a 5x5 square. The
    // black field and level values stay the same in both UI themes.
    const uint8_t* src = film.data[film.visible];
    for (int j = 0; j < film.H; j++) {
      int y = oy + j * 5 / 2, h = 2 + (j & 1);
      if (y + h <= c.bandY || y >= c.bandEnd) continue;
      for (int i = 0; i < film.W; ++i) {
        uint8_t pair = src[(j * film.W + i) >> 1];
        uint8_t g = ((i & 1) ? pair & 15 : pair >> 4) * 17;
        bool spill = ((film.outside & 1) && i * 2 + 1 < film.left) ||
                     ((film.outside & 2) && i * 2 >= film.right);
        if (g) c.fillRect(ox + i * 5 / 2, y, 2 + (i & 1), h, spill ? rgb(g, g*2/3, g/4) : rgb(g, g, g), a);
      }
    }
    if (film.left >= 0) {
      for (int side = 0; side < 2; side++) {
        int u = ox + (side ? film.right : film.left) * 5 / 4;
        uint16_t color = film.outside & (1 << side) ? hex(0xFFC060) : hex(0xFFA0C2);
        for (int y = oy + 2; y < oy + 148; y += 7) c.fillRect(u, y, 1, 4, color, 0.8f * a);
        c.fillRect(u - 4, oy + 2, 9, 2, color, a);
        c.fillRect(u - 4, oy + 146, 9, 2, color, a);
      }
    }
  } else {
    c.textCentered(F_MD, x + w / 2, oy + 81, T(film.state == ProjectionView::FAILED ? S_NO_FRAME : S_FRAME_WAIT),
                   hex(0xE2DFE6), a);
  }
  int span = w - 98;
  int inset = film.count > 1 ? 21 : 0;
  if (inset) {
    const uint16_t col = film.peak() ? ACT : DIM;
    c.strokeRoundRect(x + 5, 194, 11, 8, 1, 1, col, a);
    c.fillRect(x + 8, 191, 11, 1, col, a);
    c.fillRect(x + 18, 192, 1, 7, col, a);
  }
  for (int i = 0; i < film.count; i++) {
    int u = x + 5 + inset + (film.count > 1 ? i * (span - inset - 12) / (film.count - 1) : 0);
    int ht = i == film.sample ? 12 : (i % 3 == 0 ? 8 : 5);
    c.fillRect(u, 202 - ht, i == film.sample ? 3 : 2, ht, i == film.sample || film.peak() ? ACT : FAINT, a);
  }
  char b[64];
  if (film.peak())
    snprintf(b, sizeof b, "%s · %d%s", T(S_SWEEP), film.count, film.state == ProjectionView::LOADING ? "…" : "");
  else if (film.state == ProjectionView::READY)
    snprintf(b, sizeof b, "%s  %d / %d", T(S_FRAME),
             film.sample * film.total / film.count + 1, film.total);
  else snprintf(b, sizeof b, "%d / %d   %s", film.sample + 1, film.count, film.state == ProjectionView::FAILED ? "" : "…");
  c.text(F_MD, x + 4, 225, b, LIGHT, a);
  drawBackAction(c, x + w - 88, 190, 88, 41, a, true);
}

static void drawSetup(Canvas& c, float dx, float a) {
  const FileEntry& f = files[suFile];
  int x = (int)dx + 8, w = L.W - 16;
  float rpm = setupRpm();
  float seconds = 60.f * su.turns / rpm;
  float target = f.planRevs > 0 ? 60.f * needTurns(f, su.factor) / f.rpm : 0;
  float diff = target > 0 ? (seconds / target - 1) * 100 : 0;
  bool tooMany = su.turns > MAX_TURNS;
  bool over = rpm < RPM_MIN || rpm > RPM_MAX || (f.maxRpm > 0 && rpm > f.maxRpm + 0.0001f);
  char b[80], name[72];
  fitName(F_MD, f.name, name, sizeof name, w - 12);
  c.text(F_MD, x + 6, 48, name, LIGHT, a);
  bool views = f.frames > 0;
  int pitch = suCount == 4 ? (views ? 26 : 31) : (views ? 32 : 37);
  for (int i = 0; i < suCount; ++i) {
    ItemId row = suRows[i];
    int y = (views ? 54 : 57) + i * pitch;
    int rowH = views ? 25 : 29;
    int baseline = y + rowH / 2 + 6;
    bool selected = !backFocused && i == suSel, active = selected && editing;
    if (active) c.fillRoundRect(x, y, w, rowH, 8, ACT, a);
    else if (selected) c.strokeRoundRect(x, y, w, rowH, 8, 2, ACT, a);
    const char* label = T(ITEM_NAME[row]);
    c.text(F_MD, x + 9, baseline, label, active ? DARK : ROWTXT, a);
    if (row == I_SU_RPM)
      fmtDecimal(b, sizeof b, "%s%s%.2f %s", su.rpm > 0 ? "" : T(S_AUTO), su.rpm > 0 ? "" : "  ", (double)rpm, T(S_RPM));
    else if (row == I_SU_TURNS) snprintf(b, sizeof b, tooMany ? ">%d" : "%d", tooMany ? MAX_TURNS : su.turns);
    else if (row == I_SU_FACTOR) {
      char pct[16];
      fmtExposure(pct, sizeof pct, 100 + su.factor);
      // The editable number stays the job's base setting. Show the combined
      // target alongside it, and keep the actual light time in the footer.
      if (f.resin > 0 && f.resin != 1) {
        char total[16];
        fmtExposure(total, sizeof total, (100 + su.factor) * f.resin);
        snprintf(b, sizeof b, "%s%%   %s %s%%", pct, T(S_PLAN), total);
        if (Canvas::textWidth(F_SM, b) + Canvas::textWidth(F_MD, label) > w - 24)
          snprintf(b, sizeof b, "%s%% / %s%%", pct, total);
      } else {
        bool showTarget = fabsf(diff) >= .05f;
        if (showTarget) fmtDecimal(b, sizeof b, "%s%%   %s %.1f %s", pct, T(S_PLAN), (double)target, T(S_SEC));
        if (!showTarget || Canvas::textWidth(F_SM, b) + Canvas::textWidth(F_MD, label) > w - 24)
          snprintf(b, sizeof b, "%s%%", pct);
      }
    } else fmtDecimal(b, sizeof b, "%.*f %s", su.delay == floorf(su.delay) ? 0 : 1, (double)su.delay, T(S_SEC));
    const Font& value = Canvas::textWidth(F_MD, b) + Canvas::textWidth(F_MD, label) < w - 24 ? F_MD : F_SM;
    c.textRight(value, x + w - 9, baseline, b, active ? DARK : ((row == I_SU_RPM && over) || (row == I_SU_TURNS && tooMany) ? WARN : LIGHT), a);
  }
  const int by = L.H - 51, printWidth = views ? 112 : 90, backWidth = views ? 84 : 70;
  const int buttons = printWidth + 6 + backWidth, room = views ? w / 2 - 7 : w - buttons - 12;
  c.fillRect(x + 4, by - (views ? 31 : 6), w - 8, 1, LINE, a);
  if (startingAt >= 0) {
    int width = views ? w : buttons;
    drawChoice(c, x + w - width, by, width, 43, T(S_ASK_STARTING), true, true, a);
  } else {
    if (views)
      drawChoice(c, x, by, w - buttons - 6, 43, T(S_VIEWS), suSel == suCount, suSel == suCount, a);
    drawChoice(c, x + w - buttons, by, printWidth, 43, T(S_ASK_BTN),
               suSel == printButton(), suSel == printButton() && !over && !tooMany, a);
    drawBackAction(c, x + w - backWidth, by, backWidth, 43, a);
  }
  fmtDecimal(b, sizeof b, "%s %.1f %s", T(S_EXPOSED), (double)seconds, T(S_SEC));
  if (Canvas::textWidth(F_SM, b) > room) fmtDecimal(b, sizeof b, "%.1f %s", (double)seconds, T(S_SEC));
  const Font& font = !views && Canvas::textWidth(F_MD, b) <= room ? F_MD : F_SM;
  c.text(font, x + 6, views ? by - 11 : by + 17, b, LIGHT, a);
  uint16_t color = DIM;
  if (tooMany) {
    snprintf(b, sizeof b, "%s %d", T(S_LIMIT), MAX_TURNS);
    color = WARN;
  } else if (over) {
    if (rpm < RPM_MIN) snprintf(b, sizeof b, "%s 1 %s", S.lang ? "Min" : "Мин.", T(S_RPM));
    else fmtDecimal(b, sizeof b, "%s %.2f %s", T(S_LIMIT), (double)(f.maxRpm > 0 ? f.maxRpm : RPM_MAX), T(S_RPM));
    color = WARN;
  } else if (f.reslice) {
    snprintf(b, sizeof b, "%s", T(S_RESLICE));
    color = WARN;
  } else if (!f.cadOk && !speedFix) {
    snprintf(b, sizeof b, "%s", T(S_W_CADENCE));
    color = WARN;
  } else if (f.baseTurns && fabsf(diff) < .05f) {
    fmtDecimal(b, sizeof b, "100%% = %.1f %s", 60.0 * f.baseTurns / f.rpm, T(S_SEC));
  } else if (f.fit && (target <= 0 || fabsf(diff) < 0.05f)) {
    snprintf(b, sizeof b, "%s", T(f.fit == 1 ? S_AUTOFIT : S_ACTUAL_SIZE));
  } else if (target > 0) {
    if (fabsf(diff) < 0.05f) snprintf(b, sizeof b, "%s", T(S_DOSE_EXACT));
    else {
      fmtDecimal(b, sizeof b, "%s %+.1f%%", T(S_W_DOSE), (double)diff);
      if (fabsf(diff) > (f.tol > 0 ? f.tol : 5)) color = WARN;
    }
  } else fmtDecimal(b, sizeof b, "%.2f %s", (double)rpm, T(S_RPM));
  char summary[80];
  fitText(F_SM, b, summary, sizeof summary, room);
  if (views) c.textRight(F_SM, x + w - 6, by - 11, summary, color, a);
  else c.text(F_SM, x + 6, by + 37, summary, color, a);
}

// A schematic of the projected target. No camera or runout sensor is assumed.
static void drawOptics(Canvas& c, float dx, float a) {
  const int x = (int)dx + 10, w = L.W - 20, cx = x + w / 2, cy = 91;
  if (!opticsReady) {
    c.textCentered(F_MD, cx, 123, T(S_WAIT_PI), DIM, a);
    drawBackAction(c, x, 190, w, 41, a);
    return;
  }
  c.fillRoundRect(x, 34, w, 114, 8, PANEL, a);
  const char* note = "";
  const char* action = nullptr;
  char status[64];
  switch (opticsItem) {
    case I_P_FOCUS:
      note = T(S_P_FOCUS_NOTE);
      for (int i = -1; i <= 1; ++i) {
        int bx = cx + 90 * i;
        for (int step = 1; step <= 3; ++step) {
          int by = cy - 12 + 30 * (step - 2);
          for (int j = 0; j < 24; j += 2 * step) {
            c.fillRect(bx - 26 + j, by, step, 24, LIGHT, a);
            c.fillRect(bx + 2, by + j, 24, step, LIGHT, a);
          }
        }
      }
      break;
    case I_P_COLLIMATION:
      note = T(S_P_COLLIMATION_NOTE);
      for (int sign = -1; sign <= 1; sign += 2) {
        c.fillRect(cx - 99, cy + sign * 37, 199, 1, LIGHT, a);
        c.fillRect(cx + sign * 99, cy - 37, 1, 75, LIGHT, a);
        for (int i = -1; i <= 1; ++i) {
          c.fillRect(cx + i * 50, cy + sign * 33 - 4, 1, 9, PINK, a);
          c.fillRect(cx + sign * 95 - 4, cy + i * 19, 9, 1, PINK, a);
        }
      }
      break;
    case I_P_RUNOUT: {
      bool moving = moveActive();
      action = T(moving ? S_P_STOP : S_P_TURN);
      fmtDecimal(status, sizeof status, "%s     %.2f %s", T(S_P_EMPTY),
               (double)(moving ? H.motorRpm() : runoutSpeed()), T(S_RPM));
      note = status;
      for (int sign = -1; sign <= 1; sign += 2)
        c.fillRect(cx + sign * 48 - 1, cy - 47, 2, 95, PINK, a);
      for (int j = -42; j <= 42; j += 9) c.fillRect(cx, cy + j, 1, 4, DIM, a);
      c.fillRect(cx - 10, cy, 21, 1, DIM, a);
      break;
    }
    default: return;
  }
  c.textCentered(F_MD, cx, 174, note, ROWTXT, a);
  if (action) drawActions(c, x, 190, w, 41, action, true, a);
  else drawBackAction(c, x, 190, w, 41, a, true);
}

static void drawFitHistory(Canvas& c, int x, int w, float a) {
  for (int i = 0; i < fit.choices; ++i) {
    auto& entry = fit.items[i];
    int y = 33 + i * 38;
    bool sel = !backFocused && fit.pick == i;
    if (sel) c.fillRoundRect(x, y, w, 34, 8, ACT, a);
    int l = x + w - 134, line = 120;
    int x0 = l + line * entry.bounds.left / fit.width;
    int x1 = l + line * entry.bounds.right / fit.width;
    uint16_t ink = sel ? DARK : PINK;
    c.text(F_MD, x + 10, y + 23, i ? entry.date : T(S_FIT_OPENING), sel ? DARK : LIGHT, a);
    c.fillRect(l, y + 16, line, 2, ink, .35f * a);
    c.fillRect(x0, y + 10, x1 - x0, 14, ink, .24f * a);
    c.fillRect(x0 - 1, y + 7, 2, 20, ink, a);
    c.fillRect(x1 - 1, y + 7, 2, 20, ink, a);
  }
  drawBackAction(c, x, 193, w, 38, a);
}

static void drawFit(Canvas& c, float dx, float a) {
  int x = (int)dx + 10, w = L.W - 20, half = (w - 8) / 2;
  if (fit.recalling) { drawFitHistory(c, x, w, a); return; }
  auto pos = [=](int v) { return x + 8 + (w - 16) * v / fit.width; };
  int l = pos(fit.left), r = pos(fit.right), mid = (l + r) / 2;
  constexpr int top = 40, bottom = 121, center = (top + bottom) / 2;
  c.fillRoundRect(x, 33, w, 96, 8, PANEL, a);
  c.fillRect(l, top, r - l, bottom - top, PINK, 0.1f * a);
  for (int y = top + 2; y < bottom - 2; y += 9) c.fillRect(mid, y, 1, 4, DIM, a);
  for (int i = 0; i < 2; ++i) {
    const int u = i ? r : l;
    const int original = pos(i ? fit.items[0].bounds.right : fit.items[0].bounds.left);
    if (abs(original - u) > 3)
      for (int y = top + 2; y < bottom; y += 5) c.fillRect(original, y, 1, 2, DIM, .7f * a);
    bool active = !backFocused && fit.sel == i;
    int thick = active ? 3 : 1;
    uint16_t col = active ? PINK : LIGHT;
    c.fillRect(u - thick / 2, top, thick, bottom - top, col, a);
    c.fillRect(u - 4, top, 9, 2, col, a);
    c.fillRect(u - 4, bottom - 2, 9, 2, col, a);
    if (active && r - l >= 40) {
      const int dir = i ? 1 : -1;
      const int arrow = u - dir * 7;
      c.line(arrow - dir * 5, center - 5, arrow, center, 2, col, a);
      c.line(arrow, center, arrow - dir * 5, center + 5, 2, col, a);
    }
    drawChoice(c, x + i * (half + 8), 138, half, 44, T(i ? S_EDGE_R : S_EDGE_L), active, active && editing, a);
  }
  if (fit.saving) drawChoice(c, x, 192, w, 39, "…", true, true, a);
  else {
    bool recall = fit.sel == VialFit::RECALL, save = fit.sel == VialFit::SAVE;
    int first = 92, back = 75;
    drawChoice(c, x, 192, first, 39, T(fit.choices > 1 ? S_FIT_UNDO : S_FIT_RESET), recall, recall, a);
    drawChoice(c, x + first + 6, 192, w - first - back - 12, 39, T(S_SAVE), save, save, a);
    drawBackAction(c, x + w - back, 192, back, 39, a);
  }
}

// the silhouette centred on (cx, cy): one rectangle per run of set pixels in a row (cheap)
static void drawShape(Canvas& c, float cx, float cy, uint16_t col, float a) {
  if (!shapeOk || a < 0.01f) return;
  int bpr = (shapeW + 7) / 8;
  float x0 = cx - shapeW / 2.f, y0 = cy - shapeH / 2.f;
  for (int y = 0; y < shapeH; y++) {
    const uint8_t* row = shapeBits + y * bpr;
    int x = 0;
    while (x < shapeW) {
      while (x < shapeW && !(row[x >> 3] & (0x80 >> (x & 7)))) x++;
      int s = x;
      while (x < shapeW && (row[x >> 3] & (0x80 >> (x & 7)))) x++;
      if (x > s) c.fillRect(x0 + s, y0 + y, x - s, 1, col, a);
    }
  }
}

// Compact full-width live motor status bar at the bottom of PG_MOTOR (real RPM + real revolutions).
static void drawMotorBar(Canvas& c, float dx, float a) {
  if (a < 0.01f) return;
  float x = LIST_X + dx, y = L.H - 28.f, w = LIST_W, h = 24.f;
  c.fillRoundRect(x, y, w, h, 8, PANEL, a);
  c.strokeRoundRect(x, y, w, h, 8, 1.f, LINE, a);
  float rpm = H.motorRpm();
  bool spin = rpm > 0.005f || motorOn;
  c.fillCircle(x + 11, y + 12, 3, spin ? PINK : FAINT, a);
  char rs[16], left[40];
  fmt2(rs, sizeof rs, rpm);
  snprintf(left, sizeof left, "%s %s", rs, T(S_RPM));
  c.text(F_SM, (int)(x + 20), (int)(y + 16), left, spin ? LIGHT : DIM, a);
  double angDeg = H.motorAngle();
  double revs = angDeg / 360.0;
  int deg = ((int)lround(angDeg) % 360 + 360) % 360;
  int barW = 54, barH = 6;
  int bx = (int)(x + w) - 10 - barW, by = (int)y + 9;
  c.fillRoundRect((float)bx, (float)by, (float)barW, (float)barH, 3, BG, a);
  int fillW = (barW * deg) / 360;
  if (fillW > 0) c.fillRoundRect((float)bx, (float)by, (float)(fillW < 4 ? 4 : fillW), (float)barH, 3, PINK, a);
  char revStr[24];
  fmtDecimal(revStr, sizeof revStr, "%.1f %s", revs, S.lang == 0 ? "об" : "rev");
  c.textRight(F_SM, bx - 6, (int)(y + 16), revStr, spin ? LIGHT : DIM, a);
}

static void printData(Canvas& c, int x, int w, int y, const char* label, const char* value, float a) {
  c.text(F_SM, x, y, label, DIM, a);
  c.textRight(F_MD, x + w, y, value, LIGHT, a);
}

static Str verdictName(int verdict) {
  static const Str labels[] = {S_HOW, S_R_UNDER, S_R_OK, S_R_OVER};
  return labels[verdict];
}

static void drawRecord(Canvas& c, int x, float a) {
  const FileEntry& f = files[suFile];
  const Record& h = records[suFile];
  constexpr int w = 292;
  char b[80], v[32], tm[24];
  fitName(F_MD, f.name, b, sizeof b, w);
  c.text(F_MD, x, 49, b, LIGHT, a);
  c.text(F_SM, x, 71, h.date, DIM, a);
  if (h.total) {
    snprintf(b, sizeof b, S.lang ? "Frames %d/%d" : "Кадры %d/%d", h.presented, h.total);
    c.textCentered(F_SM, x + w / 2, 71, b, h.presented < h.total ? WARN : DIM, a);
  }
  if (h.verdict) c.textRight(F_SM, x + w, 71, T(verdictName(h.verdict)), h.verdict == 2 ? PINK : WARN, a);
  c.fillRect(x, 81, w, 1, LINE, a);
  fmtTime(tm, sizeof tm, (int)lroundf(h.seconds));
  snprintf(b, sizeof b, S.lang ? "%d in %s" : "%d за %s", h.turns, tm);
  printData(c, x, w, 103, T(S_SU_TURNS), b, a);
  fmtDecimal(b, sizeof b, "%.2f %s", (double)h.rpm, T(S_RPM));
  printData(c, x, w, 128, T(S_SPEED), b, a);
  if (f.planRevs > 0 || f.resin > 0 || h.reason) {
    fmtExposure(v, sizeof v, h.pct * (f.resin > 0 ? f.resin : 1.f));
    snprintf(b, sizeof b, "%s%%", v);
  } else strcpy(b, "—");
  printData(c, x, w, 153, T(S_SU_FACTOR), b, a);
  fmtDecimal(b, sizeof b, "%.1f %s", (double)h.delay, T(S_SEC));
  printData(c, x, w, 178, T(S_SU_DELAY), b, a);
  if (h.reason) {
    const Str reason = (Str)(S_NO_JOB + h.reason - 1);
    fitText(F_SM, T(reason), b, sizeof b, w - 105);
    c.text(F_SM, x, 216, b, WARN, a);
    drawBackAction(c, x + w - 96, 191, 96, 40, a, true);
  } else drawActions(c, x, 191, w, 40, T(S_AGAIN), true, a);
}

static void drawPrint(Canvas& c, float dx, float a) {
  // The controller advances the display. Between telemetry packets the panel stays still.
  const int x = 14 + (int)dx, w = L.W - 28, r = x + w;
  const bool waiting = waitKind[0] != 0;
  char name[68], b[64], time[24];
  fitName(F_MD, fileName[0] ? fileName : T(S_PRINTING), name, sizeof name, w);
  c.text(F_MD, x, 53, name, LIGHT, a);
  c.fillRect(x, 65, w, 1, LINE, a);
  if (printDetail) {
    int col = x;
    if (shapeOk) {
      c.fillRoundRect(x, 80, 72, 72, 8, PANEL, a);
      drawShape(c, x + 36, 116, PINK, a);
      col += 82;
    }
    fmtTime(time, sizeof time, job.seconds > 0 ? (int)lroundf(job.seconds) : -1);
    printData(c, col, r - col, 96, T(S_EXPOSED), time, a);
    if (job.pct > 0) { fmtExposure(time, sizeof time, job.pct); snprintf(b, sizeof b, "%s%%", time); }
    else strcpy(b, "—");
    printData(c, col, r - col, 122, T(S_SU_FACTOR), b, a);
    if (job.frames > 0) snprintf(b, sizeof b, "%d", job.frames);
    else strcpy(b, "—");
    printData(c, col, r - col, 148, S.lang ? "Frames / turn" : "Кадров за оборот", b, a);
    if (job.rpm > 0) fmtDecimal(b, sizeof b, "%.2f %s", (double)job.rpm, T(S_RPM));
    else strcpy(b, "—");
    printData(c, x, w, 177, T(S_SPEED), b, a);
    if (job.seconds > 0) fmtDecimal(b, sizeof b, "%.1f %s", (double)job.delay, T(S_SEC));
    else strcpy(b, "—");
    printData(c, x, w, 204, T(S_SU_DELAY), b, a);
  } else {
    int seconds = waiting ? waitSec : secLeft;
    if (seconds < 0 || (waiting && seconds == 0)) strcpy(time, "--:--");
    else fmtTime(time, sizeof time, seconds);
    bool loading = !strcmp(waitKind, "frames") && job.frames > 0;
    c.text(F_SM, x, 87, T(loading ? S_VIEWS : !waiting && infinite ? S_ELAPSED : S_LEFT), DIM, a);
    if (loading) {
      snprintf(time, sizeof time, "%d/%d", decodedFrames, job.frames);
      snprintf(b, sizeof b, "%d%%", (int)(100.f * decodedFrames / job.frames));
      c.textRight(F_SM, r, 87, S.lang ? "Preparing" : "Подготовка", DIM, a);
      c.fillRoundRect(x, 150, w, 8, 3, LINE, a);
      if (decodedFrames) c.fillRoundRect(x, 150, fmx(4, (float)w * decodedFrames / job.frames), 8, 3, PINK, a);
    } else if (waiting) {
      const int step = !strcmp(waitKind, "warm") ? 1 : (!strcmp(waitKind, "dark") ? 2 : 0);
      static const Str stages[] = {S_ST_SPIN, S_ST_WARM, S_ST_DARK, S_ST_LIGHT};
      snprintf(b, sizeof b, "%s", T(stages[step]));
      int sw = (w - 12) / 4;
      for (int i = 0; i < 4; ++i)
        c.fillRoundRect(x + i * (sw + 4), 150, sw, 8, 3, i == step ? PINK : i < step ? DIM : LINE, a);
    } else {
      if (infinite) strcpy(b, "∞");
      else snprintf(b, sizeof b, "%d%%", (int)lroundf(progress * 100));
      if (!infinite) c.textRight(F_SM, r, 87, T(S_PROGRESS), DIM, a);
      c.fillRoundRect(x, 150, w, 8, 3, LINE, a);
      if (progress > 0) c.fillRoundRect(x, 150, fmx(4, w * progress), 8, 3, PINK, a);
      if (turnsTotal <= 24 && !infinite)
        for (int i = 1; i < turnsTotal; ++i) c.fillRect(x + w * i / turnsTotal, 150, 2, 8, BG, a);
    }
    const Font& pctFont = waiting || Canvas::textWidth(F_XL, time) + Canvas::textWidth(F_XL, b) + 10 > w ? F_LG : F_XL;
    const Font& timeFont = Canvas::textWidth(F_XL, time) + Canvas::textWidth(pctFont, b) + 8 > w ? F_LG : F_XL;
    c.text(timeFont, x - 1, 131, time, LIGHT, a);
    c.textRight(pctFont, r, 131, b, PINK, a);
    fmtDecimal(b, sizeof b, "%.2f %s", (double)H.motorRpm(), T(S_RPM));
    symbol(c, SYM_SPEED, x, 186, DIM, a);
    c.text(F_MD, x + 25, 192, b, LIGHT, a);
    if (turnsTotal > 0 && !infinite && !waiting) {
      int turn = liveTurn > 0 ? liveTurn : (int)(progress * turnsTotal) + 1;
      if (turn > turnsTotal) turn = turnsTotal;
      snprintf(b, sizeof b, "%s %d / %d", T(S_REV), turn, turnsTotal);
      const Font& turnFont = Canvas::textWidth(F_MD, b) > w / 2 ? F_SM : F_MD;
      c.textRight(turnFont, r, 192, b, LIGHT, a);
    }
  }
  if (stopping) c.text(F_SM, x, 228, T(S_STOPPING), PINK, a);
  else if (drops > 0) {
    snprintf(b, sizeof b, "%s %d", hdmiLate ? (S.lang ? "Late HDMI refreshes" : "Задержки HDMI") : T(S_DROPS), drops);
    c.text(F_SM, x, 228, b, WARN, a);
  }
}

static void drawDone(Canvas& c, float dx, float a) {
  static const Str OPT[4] = {S_R_UNDER, S_R_OK, S_R_OVER, S_R_SKIP};
  int x = (int)dx + 10, w = L.W - 20;
  if (presented < frameTotal) c.text(F_LG, x + 6, 51, S.lang ? "Missing frames" : "Не все кадры", WARN, a);
  else c.text(F_LG, x + 6, 51, T(S_DONE), PINK, a);
  if (job.seconds > 0) {
    char time[24];
    fmtTime(time, sizeof time, (int)lroundf(job.seconds));
    c.textRight(F_MD, x + w - 6, 50, time, LIGHT, a);
  }
  if (presented < frameTotal) {
    char b[64];
    snprintf(b, sizeof b, S.lang ? "Frames shown  %d / %d" : "Показано кадров  %d / %d", presented, frameTotal);
    c.text(F_SM, x + 6, 78, b, WARN, a);
  } else c.text(F_MD, x + 6, 78, T(S_HOW), LIGHT, a);
  for (int i = 0; i < 4; i++) {
    int y = 90 + i * 36;
    bool on = i == doneSel;
    if (on) c.fillRoundRect(x, y, w, 32, 7, ACT, a);
    c.text(F_MD, x + 12, y + 22, T(OPT[i]), on ? DARK : i == 3 ? DIM : LIGHT, a);
    if (on) symbol(c, SYM_OUT, x + w - 28, y + 16, DARK, a);
  }
}

// A print sent from SpinSlicer. The yes means "the vial is in place": that is what is asked, next to
// what the controller found off about the file, the part's silhouette and the time the question has left.
static void drawAsk(Canvas& c, float dx, float ca) {
  int x = (int)(LIST_X + 6 + dx), r = L.W - 8;
  int textR = shapeOk ? r - 64 : r;
  char b[72], t[24];
  c.text(F_SM, x, 44, T(S_ASK_FROM), DIM, ca);
  fitName(F_MD, askName, b, sizeof b, textR - x);
  c.text(F_MD, x, 64, b, LIGHT, ca);
  fmtTime(t, sizeof t, askSec);
  if (askTurns > 0) snprintf(b, sizeof b, "%d %s · %s", askTurns, T(S_TURNS_UNIT), t);
  else snprintf(b, sizeof b, "%s", t);
  c.text(F_SM, x, 82, b, LIGHT, ca * 0.85f);
  if (shapeOk) {
    c.ring(r - 30, 64, 29, 1.2f, LINE, ca);
    drawShape(c, r - 30, 64, PINK, ca * 0.9f);
  }
  int y = 104;
  fitText(F_MD, T(S_ASK_Q), b, sizeof b, r - x);
  c.text(F_MD, x, y, b, LIGHT, ca);
  for (int i = 0; i < askWarnN; i++) {
    y += 16;
    fitText(F_SM, askWarn[i], b, sizeof b, r - x);
    c.text(F_SM, x, y, b, WARN, ca);
  }
  if (askSent) drawChoice(c, x, 175, r - x, 46, T(S_ASK_STARTING), true, true, ca);
  else {
    drawActions(c, x, 175, r - x, 46, T(S_ASK_BTN), true, ca);
    float left = clampf(1.f - (now - enterT) / 600.f, 0, 1);
    c.fillRect(x, 229, r - x, 2, LINE, ca);
    c.fillRect(x, 229, (int)((r - x) * left), 2, DIM, ca);
  }
}

// An error stays until a button: the reason in full, and how to go on
static void drawErr(Canvas& c, float dx, float ca) {
  int x = (int)(16 + dx), w = L.W - 32;
  c.text(F_LG, x, 62, T(S_ERR_TITLE), WARN, ca);
  wrapText(c, F_MD, x, 92, w, 21, errText, LIGHT, ca, 5);
  drawBackAction(c, x, 190, w, 41, ca, true);
}

static void drawPassword(Canvas& c, int x, float a) {
  const WifiMenu& m = networks;
  const char* chars = m.keys();
  int n = (int)strlen(chars);
  char name[64], count[12];
  fitText(F_MD, m.networks[m.selected].name, name, sizeof name, L.W - 24);
  c.text(F_MD, x + 5, 48, name, LIGHT, a);
  c.text(F_SM, x + 5, 73, T(S_PASSWORD), DIM, a);
  snprintf(count, sizeof count, "%d", m.length);
  c.textRight(F_SM, x + 298, 73, count, m.valid() ? PINK : DIM, a);
  int visible = m.length > 22 ? 22 : m.length;
  for (int i = 0; i < visible; ++i) c.fillCircle(x + 92 + i * 8, 68, 2, LIGHT, a);
  if (m.length > visible) c.text(F_SM, x + 74, 73, "…", DIM, a);
  for (int i = 0; i < n; ++i) {
    int kx = x + 2 + i % 10 * 30, ky = 84 + i / 10 * 27;
    bool sel = !backFocused && i == m.key;
    uint16_t ink = sel ? DARK : LIGHT;
    c.fillRoundRect(kx, ky, 27, 24, 5, sel ? ACT : PANEL, a);
    if (chars[i] != ' ') {
      char symbol[] = {chars[i], 0};
      c.textCentered(F_MD, kx + 14, ky + 18, symbol, ink, a);
    } else {
      c.fillRect(kx + 6, ky + 15, 15, 2, ink, a);
      c.fillRect(kx + 6, ky + 12, 2, 4, ink, a);
      c.fillRect(kx + 19, ky + 12, 2, 4, ink, a);
    }
  }
  int widths[] = {37, 37, 65, 92, 54};
  const char* labels[] = {m.upper && !m.symbols ? "abc" : "ABC", m.symbols ? "123" : "#+=",
                          T(S_ERASE), T(S_JOIN), T(S_BACK)};
  for (int i = 0, bx = x + 2; i < 5; bx += widths[i++] + 4) {
    bool sel = backFocused ? i == 4 : i < 4 && m.key == n + i;
    bool enabled = i != 3 || m.valid();
    if (i == 4) backTarget(bx, 197, widths[i], 35);
    c.fillRoundRect(bx, 197, widths[i], 35, 7, sel && enabled ? ACT : PANEL, a);
    if (sel && !enabled) c.strokeRoundRect(bx, 197, widths[i], 35, 7, 2, ACT, a);
    c.textCentered(F_SM, bx + widths[i] / 2, 219, labels[i],
                   !enabled ? FAINT : sel ? DARK : i == 3 ? PINK : LIGHT, a);
  }
}

static void drawWifi(Canvas& c, float dx, float a) {
  const WifiMenu& m = networks;
  int x = (int)dx + 8, w = L.W - 16;
  char name[64];
  if (m.stage == WifiMenu::PASSWORD) {
    drawPassword(c, x, a);
  } else if (m.stage == WifiMenu::NETWORKS && m.count) {
    int total = m.count + 2;  // networks, Refresh, Back
    int selected = backFocused ? total - 1 : m.selected;
    int first = selected < 6 ? 0 : selected - 5;
    for (int i = first; i < total && i < first + 6; ++i) {
      int y = 31 + (i - first) * 34;
      bool sel = i == selected;
      uint16_t color = sel ? DARK : LIGHT;
      if (sel) c.fillRoundRect(x, y, w, 31, 8, ACT, a);
      if (i >= m.count) {
        bool back = i == total - 1;
        c.text(F_MD, x + 10, y + 21, T(back ? S_BACK : S_RESCAN), color, a);
        if (back) {
          c.textRight(F_SM, x + w - 10, y + 20, "←", sel ? DARK : DIM, a);
          backTarget(x, y, w, 31);
        }
        continue;
      }
      const auto& ap = m.networks[i];
      for (int j = 0; j < 4; ++j) {
        int h = 4 + j * 4;
        c.fillRect(x + 10 + j * 5, y + 23 - h, 3, h, color, a * (ap.strength > j * 25 ? 1 : 0.25f));
      }
      const char* status = ap.active ? T(S_CONNECTED) : ap.mode == 2 ? "—" :
                           ap.mode == 0 ? T(S_OPEN_NET) : ap.mode == 3 ? "WPA3" : "WPA";
      fitText(F_MD, ap.name, name, sizeof name, w - 56 - Canvas::textWidth(F_SM, status));
      c.text(F_MD, x + 38, y + 21, name, color, a);
      c.textRight(F_SM, x + w - 10, y + 20, status, sel ? DARK : (ap.active ? PINK : DIM), a);
    }
    if (total > 6) {
      int h = 202 * 6 / total;
      c.fillRoundRect(x + w + 3, 31 + first * 202 / total, 2, h, 1, FAINT, a);
    }
  } else if (m.stage == WifiMenu::OPEN_NETWORK || m.stage == WifiMenu::JOINING) {
    fitText(F_MD, m.networks[m.selected].name, name, sizeof name, w - 12);
    c.textCentered(F_MD, x + w / 2, 94, name, LIGHT, a);
    c.textCentered(F_SM, x + w / 2, 122, T(m.stage == WifiMenu::JOINING ? S_JOINING : S_OPEN_NET), DIM, a);
    if (m.stage == WifiMenu::OPEN_NETWORK) drawActions(c, x, 182, w, 43, T(S_JOIN), true, a);
  } else {
    Str text = m.stage == WifiMenu::FAILED ? wifiError : (m.stage == WifiMenu::SCANNING ? S_SCAN : S_NO_NET);
    c.textCentered(F_MD, x + w / 2, 115, T(text), LIGHT, a);
    if (m.stage == WifiMenu::SCANNING) drawBackAction(c, x, 182, w, 43, a);
    else drawActions(c, x, 182, w, 43, T(S_RESCAN), true, a);
  }
}

static void drawConnect(Canvas& c, float dx, float ca) {
  char b[64], fb[64];
  const int left = 10 + (int)dx;
  if (piOk() || H.scanWifi) {
    drawActions(c, left, 183, L.W - 20, 45, T(S_WIFI), true, ca);
  } else drawBackAction(c, left, 183, L.W - 20, 45, ca, true);
  if (!qrOk) {
    if (espIp[0]) {
      fitText(F_MD, espSsid, fb, sizeof fb, L.W - 24);
      c.textCentered(F_MD, L.W / 2, 73, fb, LIGHT, ca);
      snprintf(b, sizeof b, "ESP32 · %s", espIp);
      c.textCentered(F_SM, L.W / 2, 100, b, PINK, ca);
      const char* status = piWifiStatus();
      c.textCentered(F_SM, L.W / 2, 132, status ? status : T(piOk() ? S_WF_UPDATE : S_NOPI1), DIM, ca);
      return;
    }
    int x = 14 + (int)dx, y = 74;
    if (piOk()) {
      c.textCentered(F_MD, L.W / 2, 103, T(S_NO_ADDRESS), DIM, ca);
      return;
    }
    c.text(F_MD, x, y, T(S_NOPI1), LIGHT, ca);
    fitText(F_SM, T(S_NOPI2), fb, sizeof fb, L.W - x - 4);
    c.text(F_SM, x, y + 22, fb, DIM, ca);
    return;
  }
  drawQr(c, 76, 104, 132, ca);
  const int textLeft = 154, x = (int)(textLeft + dx), tw = L.W - textLeft - 8;
  const uint16_t linkColor = lightTheme ? HOT : PINK;
  if (qrKind == QR_JOIN || qrKind == QR_AP_WEB) {
    c.text(F_MD, x, 60, apName, LIGHT, ca);
    c.text(F_SM, x, 89, T(S_PASSWORD), DIM, ca);
    c.text(Canvas::textWidth(F_MD, apKey) > tw ? F_SM : F_MD, x, 110, apKey, LIGHT, ca);
    c.text(F_SM, x, 145, AP_URL, linkColor, ca);
    return;
  }
  fitText(F_MD, espWeb ? espSsid : (wifi[0] ? wifi : "SpinPrinter"), fb, sizeof fb, tw);
  c.text(F_MD, x, 70, fb, LIGHT, ca);
  fitText(F_SM, Canvas::textWidth(F_SM, url) > tw ? url + 7 : url, b, sizeof b, tw);
  c.text(F_SM, x, 98, b, linkColor, ca);
  if (const char* status = piWifiStatus()) {
    wrapText(c, F_SM, x, 121, tw, 18, status, piWifi.stage >= PiWifi::MISSING ? WARN : DIM, ca, 2);
  } else if (espWeb || espIp[0] || host[0]) {
    if (espWeb && ui_pi_address()) snprintf(b, sizeof b, "Pi · %.21s", piUrl + 7);
    else if (espWeb) snprintf(b, sizeof b, "ESP32 · USB");
    else if (espIp[0]) snprintf(b, sizeof b, "ESP32 · %s", espIp);
    else fitText(F_SM, host, b, sizeof b, tw);
    c.text(F_SM, x, 121, b, DIM, ca);
  }
}

// SuperMini seen from the component side, USB above the two eight-pin
// headers. Signal names come from the Board selected at boot (including NVS).
static void drawPins(Canvas& c, int shift, float a) {
  const Board b = H.board ? *H.board : board_compiled();
  const int cx = L.W / 2 + shift, y0 = 34, pitch = 19, w = 132;
  const uint16_t screenColor = lightTheme ? hex(0xB43065) : PINK;
  const uint16_t knobColor = lightTheme ? hex(0x086B58) : hex(0x68D8C0);
  const uint16_t driverColor = lightTheme ? hex(0x375BB4) : hex(0x9EBEFF);
  struct Signal { int pin; const char* name; uint16_t color; };
  const Signal signals[] = {
    {b.tftCs, "CS", screenColor}, {b.tftRes, "RESET", screenColor}, {b.tftDc, "DC", screenColor},
    {b.tftSda, "MOSI", screenColor}, {b.tftScl, "SCK", screenColor}, {b.tftBlk, "BL", screenColor},
    {b.joyX, "CLK", knobColor}, {b.joyY, "DT", knobColor}, {b.joySw, "SW", knobColor},
    {b.step, "STEP", driverColor}, {b.dir, "DIR", driverColor}, {b.en, "EN", driverColor},
#ifdef ARDUINO
    {display_clock().period ? PANEL_SYNC_PIN : -1, display_sync_name(), screenColor},
#endif
    {S.buzzPin, "BUZZ", DIM}
  };
  c.fillRoundRect(cx - w / 2, y0, w, 8 * pitch, 10, PANEL, a);
  c.strokeRoundRect(cx - w / 2, y0, w, 8 * pitch, 10, 1, LINE, a);
  c.fillRoundRect(cx - 25, y0 - 4, 50, 23, 4, DIM, a);
  c.textCentered(F_SM, cx, y0 + 12, "USB-C", BG, a);
  for (int d = -1; d <= 1; d += 2) {
    c.fillCircle(cx + d * 13, y0 + 33, 5, FAINT, a);
    c.fillCircle(cx + d * 13, y0 + 33, 2, PANEL, a);
  }
  c.fillRoundRect(cx - 21, y0 + 56, 42, 42, 4, BG, a);
  c.textCentered(F_MD, cx, y0 + 83, "C3", DIM, a);
  c.fillRoundRect(cx - 17, y0 + 132, 34, 12, 3, LINE, a);
  const int gpio[] = {5, 6, 7, 8, 9, 10, 20, 21, -1, -2, -3, 4, 3, 2, 1, 0};
  const char* const supply[] = {"5V", "GND", "3V3"};
  for (int i = 0; i < 16; ++i) {
    int pin = gpio[i], d = i < 8 ? -1 : 1, y = y0 + (i % 8) * pitch + 10;
    const char* name = pin < 0 ? supply[-pin - 1] : "";
    uint16_t ink = DIM;
    if (pin >= 0) {
      for (auto& sig : signals) {
        if (sig.pin == pin) { name = sig.name; ink = sig.color; break; }
      }
      char text[12];
      snprintf(text, sizeof text, "%d", pin);
      c.textCentered(F_SM, cx + d * 39, y + 4, text, LIGHT, a);
    }
    int dot = cx + d * 56;
    c.fillCircle(dot, y, 4, ink, a);
    c.fillCircle(dot, y, 2, PANEL, a);
    if (!name[0]) continue;
    c.fillRect(d > 0 ? dot + 5 : dot - 31, y, 26, 1, ink, a * .7f);
    if (d < 0) c.textRight(F_MD, cx - 93, y + 6, name, ink, a);
    else c.text(F_MD, cx + 93, y + 6, name, ink, a);
  }
  drawBackAction(c, cx - 150, 195, 300, 36, a, true);
}

static void drawConfirm(Canvas& c) {
  float a = clampf(confirm.v, 0, 1);
  if (a < 0.01f) return;
  c.fillRect(0, 0, L.W, L.H, BG, 0.78f * a);
  int x = 14, y = 55 + (int)((1 - a) * 10), w = L.W - 2 * x;
  c.fillRoundRect(x, y, w, 130, 14, PANEL, a);
  c.strokeRoundRect(x, y, w, 130, 14, 1, LINE, a);
  char title[80], detail[80];
  const char* action;
  if (confirmItem == I_UPD || confirmItem == I_FWUP) {
    bool boardOnly = confirmItem == I_FWUP;
    snprintf(title, sizeof title, "%s", boardOnly ? "ESP32-C3" : "SpinPrinter");
    snprintf(detail, sizeof detail, "%s  →  %s", boardOnly || !piVersion[0] ? FW_VERSION : piVersion,
             boardOnly ? fwVer : updVer);
    action = T(S_INSTALL);
  } else {
    bool reboot = confirmItem == I_REBOOT;
    snprintf(title, sizeof title, "%s?", T(ITEM_NAME[confirmItem]));
    snprintf(detail, sizeof detail, "%s", T(reboot ? S_REBOOT_NOTE : S_SHUT_NOTE));
    action = T(reboot ? S_REBOOT_SHORT : S_POWEROFF_SHORT);
  }
  c.textCentered(F_MD, L.W / 2, y + 31, title, LIGHT, a);
  c.textCentered(F_SM, L.W / 2, y + 56, detail, DIM, a);
  int bw = 94;
  for (int i = 0; i < 2; ++i) {
    int bx = i ? x + w - bw - 12 : x + 12, width = i ? bw : w - bw - 32;
    bool focused = (i != 0) == backFocused;
    c.fillRoundRect(bx, y + 76, width, 41, 9, focused ? ACT : LINE, a);
    if (i && confirm.target > 0) backTarget(bx, y + 76, width, 41, true);
    c.textCentered(F_MD, bx + width / 2, y + 102, i ? T(S_BACK) : action, focused ? DARK : LIGHT, a);
  }
}

// while the Raspberry writes a new firmware the board stops answering: say so, big
static void drawFlashing(Canvas& c) {
  if (!fwFlashing && !updRun) return;
  c.fillRect(0, 0, L.W, L.H, BG);
  drawLogo(c, L.W / 2, 60, 42, 1, 0);
  char b[64];
  fitText(F_LG, T(updRun ? S_UPD_PI : S_FW_FLASHING), b, sizeof b, L.W - 16);
  c.textCentered(F_LG, L.W / 2, L.H / 2 - 4, b, PINK);
  fitText(F_SM, T(S_FW_DONT), b, sizeof b, L.W - 16);
  c.textCentered(F_SM, L.W / 2, L.H / 2 + 22, b, LIGHT);
  const char* sub = updRun ? T(S_UPD_PI_SUB) : (fwVer[0] ? fwVer : (updVer[0] ? updVer : ""));
  fitText(F_SM, sub, b, sizeof b, L.W - 16);
  c.textCentered(F_SM, L.W / 2, L.H / 2 + 42, b, DIM);
}

// ================================================================ Spinny's behaviour
static void think(float dt, bool visible, float s) {
  // where his head may go: inside his corner, a margin from the edges
  float mx = 26 * s, xMin = L.artX0 + mx, xMax = L.artX1 - mx;
  // his body trails behind the head, so where the head may go depends on which way he faces:
  // facing right the head stays at least a body length from the left edge, and the other way round
  float bodyL = 108 * s * 0.95f;
  float rMin = fminf(L.artX0 + bodyL, xMax), lMax = fmaxf(L.artX1 - bodyL, xMin);
  float yMin = L.artY0 + 30 * s, yMax = L.artY1 - 24 * s;
  bool idle = now - lastInput > 12, sleepy = now - lastInput > 60 && screen == SC_MENU && !motorOn;
  SpinnyGoal g;
  g.maxV = 42 * s;
  float headX, headY;
  spinnyHeadXY(B.body, headX, headY);
  float homeY = 84;
  if (!B.body.init) spinnyPlace(B.body, -20, homeY, s, true);  // enters from the left

  if (screen == SC_BOOT) {
    g.tx = L.artX1 - 24;  // across the logo, ends near his corner
    g.ty = homeY;
    g.maxV = 70 * s;
  } else if (screen == SC_DONE) {  // happy laps: dash across, flip round, dash back, then rest
    float u = now - enterT;
    float midY = 82;
    if (u < 5) {
      int lap = (int)(u / 1.25f);
      g.tx = lap & 1 ? xMin : xMax;
      g.ty = midY + ((lap & 1) ? -8 : 8) * s;
      g.maxV = 95 * s;
    } else { g.tx = (rMin + xMax) / 2; g.ty = midY; g.hover = true; }
  } else if (now - B.startleT < 0.7f) {  // frightened: dash away
    g.tx = B.startleDir > 0 ? xMax : xMin;
    g.ty = headY;
    g.maxV = 130 * s;
  } else if (sleepy) {  // stops, sinks to the bottom level and dozes there
    if (B.sleepX < 0) B.sleepX = headX;
    g.tx = B.sleepX;
    g.ty = yMax + 6 * s;
    g.hover = true;
    g.sink = 8 * s;
  } else if (B.food) {  // goes for the pellet, head first
    g.tx = B.fx;
    g.ty = B.fy;
    g.maxV = 65 * s;
    float ddx = headX - B.fx, ddy = headY - B.fy;
    if (ddx * ddx + ddy * ddy < 36 && visible) {  // gulp
      B.food = false;
      B.eatT = now;
      mood(MOOD_HAPPY, 1.2f);
      hop(3);
#ifdef SIM_LOG
      fprintf(stderr, "gulp at %.1f s\n", (double)now);
#endif
    }
  } else if (now - B.airT < 2.2f) {  // up for a breath of air
    float u = now - B.airT;
    g.tx = B.tx;
    g.ty = u < 1.1f ? L.artY0 + 10 * s : yMin + 18 * s;
    g.maxV = 40 * s;
    if (u > 1.0f && u < 1.4f) B.eatT = now - 0.2f;  // mouth open at the top
  } else {
    if (now > B.nextWander) {  // now and then: a few strokes on the same side, or turn and cross over
      bool right = B.side > 0;
      if (frand(0, 1) < 0.45f) B.tx = right ? frand(rMin, xMax) : frand(xMin, lMax);
      else B.tx = right ? frand(xMin, lMax) : frand(rMin, xMax);
      B.nextWander = now + frand(4.5f, 10);
    }
    float base = (yMin + yMax) / 2;
    if (screen == SC_MENU) {  // swim alongside the highlighted row
      float pillY = LIST_TOP + pv.pill.v - pv.scroll.v;
      base = base * 0.35f + clampf(pillY, yMin, yMax) * 0.65f;
    }
    g.tx = B.tx;
    g.ty = base + sinf(now * 0.45f) * 5 * s + B.kickY;
    // close to the spot: hover and just breathe
    float ddx = headX - g.tx, ddy = headY - g.ty;
    g.hover = ddx * ddx + ddy * ddy < 25;
    // treats and air, only when he is visible and left alone
    if (visible && idle && screen == SC_MENU && now > B.nextFood) {
#ifdef SIM_LOG
      fprintf(stderr, "food at %.1f s\n", (double)now);
#endif
      B.food = true;
      B.fx = frand(0, 1) < 0.5f ? frand(xMin + 6, lMax) : frand(rMin, xMax - 6);  // where he can reach it
      B.fy = L.artY0 + 4;
      B.fa = 0;
      B.nextFood = now + frand(25, 45);
    } else if (visible && idle && screen == SC_MENU && now > B.nextAir) {
      B.airT = now;
      B.nextAir = now + frand(35, 70);
    }
  }
  if (!sleepy) B.sleepX = -1;
  B.kickY *= expf(-dt * 2.5f);
  if (B.food) {
    B.fy += 9 * dt;
    B.fx += sinf(now * 2.3f) * 3 * dt;
    B.fa = fminf(1, B.fa + dt * 3);
    if (B.fy > yMax + 14 || !visible || screen != SC_MENU) B.food = false;
  }
  if (screen != SC_BOOT) {
    // Facing right the head needs a body length of room on its left, and the other way round,
    // so each side has its own range for the head. A goal that suits both sides (or neither:
    // the middle of a narrow corner) keeps the side he has. Without this, a goal in the middle
    // made him turn back and forth for ever (the "twitching").
    float tR = clampf(g.tx, rMin, xMax), tL = clampf(g.tx, xMin, lMax);
    float dR = fabsf(tR - g.tx), dL = fabsf(tL - g.tx);
    if (B.side > 0 ? dL + 10 < dR : dR + 10 < dL) B.side = -B.side;
    g.tx = B.side > 0 ? tR : tL;
    g.ty = clampf(g.ty, yMin, yMax + 6 * s);
    // a small step backwards on his own side: paddle there, no U-turn
    bool facing = spinnyFacingRight(B.body) == (B.side > 0);
    if (facing && (g.tx - headX) * B.side < -2 && fabsf(g.tx - headX) < 40 * s) g.hover = true;
    g.face = B.side;
    g.wx0 = L.artX0 + 1;
    g.wx1 = L.artX1 - 1;
    g.wy0 = L.artY0;
    g.wy1 = L.artY1;
  }
  spinnyUpdate(B.body, g, dt, s);
  float e = (now - B.eatT) / 0.4f;
  B.body.mouth = e >= 0 && e < 1 ? sinf(e * 3.14159f) : 0;
  spinnyCenter(B.body, B.x, B.y);
}

// ================================================================ frame
#ifdef ARDUINO
#pragma GCC optimize("O2")
#endif
int ui_frame(Canvas& c, uint32_t nowMs, float subMs, int stripRows, void (*flush)(int), bool canRetain) {
  if (c.W != L.W || c.H != L.H) { layout(c.W, c.H); redraw = true; }
  now = ((nowMs - bootMs) + subMs) / 1000.f;
  float dt = clampf(now - last, 0.001f, 0.07f);
  last = now;
  fps += (1.f / dt - fps) * 0.05f;

  bool pressed = H.pressed && H.pressed();
  pal::theme(S.theme);
  if (!S.theme) {
    BG = hex(0x000000); PANEL = hex(0x1B1D25); LINE = hex(0x30313B);
    DIM = hex(0xB7B6C2); FAINT = hex(0x868594); ROWTXT = hex(0xF5F3FA);
  }
  if (screen == SC_BOOT && now > 2.6f) afterBoot();
  expireAsk(nowMs);
  tickPiWifi();
  if (screen == SC_WIFI) {
    if ((scanOnPi && !piOk()) || now - lastInput > 180) go(SC_CONNECT);
    else if ((networks.stage == WifiMenu::SCANNING && now - networks.started > 20) ||
             (networks.stage == WifiMenu::JOINING && now - networks.started > 60)) {
      if (scanOnPi) wifiReply("ERROR TIMEOUT");
      else ui_radio_reply("ERROR TIMEOUT");
    }
  }
  if (cfgPending && !motorOn && !moveActive()) applyMotorCfg();
  if (turnPending && screen != SC_MENU) turnPending = false;
  if (turnPending && !moveActive()) oneTurn();  // the vial has stopped: now the exact turn
  if (screen == SC_OPTICS && (!piOk() || now - enterT >= (opticsReady ? 300.f : 4.f))) {
    bool failed = !piOk() || !opticsReady;
    go(SC_MENU);
    if (failed) say(T(S_P_ERROR), 3);
  }
  if (screen == SC_MENU && listing && pv.page == PG_FILES && (!piOk() || now - listAskedT > 15)) {
    pendingLists = 0;
    nFiles = generation = nTotal = 0;
    listing = false;
    say(T(piOk() ? S_UPD_NOANSWER : S_NEED_PI), 4);
  }
  if (screen == SC_FRAMES && film.request(now)) {
    if (film.peak()) sendf("EV VIEW %d %d %d peak", generation, suFile, film.ticket);
    else sendf("EV VIEW %d %d %d %d", generation, suFile, film.ticket, film.sample);
  }
  if (startingAt >= 0 && (!piOk() || now - startingAt > 10)) {
    startingAt = -1;
    say(T(piOk() ? S_UPD_NOANSWER : S_NEED_PI), 4);
  }
  if (!piOk()) exposurePct = 0;
  if (exposureSentT >= 0 && (!piOk() || now - exposureSentT > 4)) {
    exposureSentT = -1;
    say(T(S_ERROR));
    if (piOk()) H.send("EV EXPOSURE GET");
  }
  if ((fitRequested >= 0 && now - fitRequested > 4) ||
      (screen == SC_FIT && (!piOk() || (fit.saving && now - fit.sent > 4)))) {
    cancelFit();
    backFocused = false;
    if (screen == SC_FIT) go(SC_MENU);
    say(T(S_FIT_ERROR), 3);
  }
  if (screen == SC_FIT && fit.dirty && now - fit.sent >= 0.05f) {
    fit.dirty = false;
    fit.sent = now;
    sendf("EV FIT PREVIEW %d %d", fit.left, fit.right);
  }
  if (screen == SC_PRINT && stopping && now - stopAskT > 4) {
    stopping = false;  // let the user retry a lost stop request
    say(T(S_UPD_NOANSWER), 3);
  }
  // FILE and SPIN can arrive just before a disconnect drops STATE PRINT.
  if ((screen == SC_PRINT || (motorOn && printRpm > 0)) && everRx && !piOk()) {
    stopJobMotor();
    go(SC_MENU);
    say(T(S_PI_LOST), 5);
    mood(MOOD_SAD, 5);
  }
  if (toastUntil >= 0 && now > toastUntil) toast.target = 0;
  if (tempMoodUntil >= 0 && now > tempMoodUntil) tempMoodUntil = -1;
  if (pv.sel >= pageCount(pv)) pv.sel = pageCount(pv) - 1;

  // list geometry (animated between "beside Spinny" and "without him")
  static bool hadPi;
  if (hadPi != piOk()) {
    hadPi = piOk();
    if (!hadPi) forgetOffers();
    refreshAddress();
    redraw = true;
  }
  bool dial = screen == SC_CONNECT && qrOk;
  leftDial.target = dial ? 1 : 0;
  leftDial.step(dt, 8);
  wide.target = (!SHOW_MASCOT && !dial) ? 1 : 0;
  wide.step(dt, 9);
  float w = wide.v;
  LIST_X = L.lx[0] + (L.lx[1] - L.lx[0]) * w;
  LIST_W = L.lw[0] + (L.lw[1] - L.lw[0]) * w;
  LIST_TOP = L.ltop[0] + (L.ltop[1] - L.ltop[0]) * w;
  LIST_CLIP = L.lclip[0] + (L.lclip[1] - L.lclip[0]) * w;
  VISIBLE = w > 0.5f ? L.vis[1] : L.vis[0];
  if (screen == SC_MENU && listFooter(pv) && VISIBLE > 1) VISIBLE--;

  int selected = fitRequested >= 0 && backFocused ? pageCount(pv) - 1 : pv.sel;
  float top = rowPos(pv, selected);
  float edge = rowEdge(pv, selected), selH = rowHt(pv, selected);
  {  // the list starts to move one row before the selection reaches the edge: no sudden jumps
    float view = VISIBLE * ROW_H, all = pageHt(pv);
    float maxS = all > view ? all - view : 0;
    float pad = (VISIBLE >= 3 && all > view) ? ROW_H : 0;
    float lo = edge + selH - view + pad, hi = edge - pad;
    if (pv.scroll.target < lo) pv.scroll.target = lo;
    if (pv.scroll.target > hi) pv.scroll.target = hi;
    pv.scroll.target = clampf(pv.scroll.target, 0, maxS);
  }
  pv.pill.target = top;
  if (pv.fresh) {
    // Both heights and the footer belong to the new page. Apply the saved
    // position before its first draw, without a second vertical transition.
    pv.scroll.snap(pv.scroll.target);
    pv.fresh = false;
  }
  float decay = MenuAxis::damping(dt);
  pv.pill.step(dt, decay);
  pv.scroll.step(dt, decay);
  nav = menuProgress(now - navStart);
  edit.step(dt, 540, 43);
  toast.step(dt, 300, 22);
  confirm.step(dt, 300, 24);
  squash.step(dt, 400, 16);

  float bootS = 1.2f, doneS = 0.8f;
  spS.target = screen == SC_BOOT ? bootS : (screen == SC_DONE ? doneS : L.spinS);
  spS.step(dt, 90, 16);

  Mood m = MOOD_IDLE;
  if (tempMoodUntil >= 0) m = tempMood;
  else if (screen == SC_PRINT) m = MOOD_WORK;
  else if (screen == SC_DONE) m = MOOD_HAPPY;
  else if (screen == SC_MENU && !editing && !motorOn && now - lastInput > 60) m = MOOD_SLEEPY;

  spHide.target = screen == SC_SETUP ? 1 : 0;

  // a check the Raspberry never answered (old software, no link); an update that never came back
  if (updState == UPD_CHECKING && now - updT > CHECK_TIMEOUT) { updState = UPD_ERR; say(T(S_UPD_NOANSWER), 4); }
  // A lost END must not lock every key forever. Allow two 240 s writer runs and USB discovery.
  if ((updRun || fwFlashing) && now - updRunT > (updRun ? 15 : 9) * 60) {
    fwFlashing = updRun = false;
    forgetOffers();
    updState = UPD_ERR;
    lastInput = now;
    say(T(S_UPD_NOANSWER), 4);
    redraw = true;
  }
  // sleep: the backlight goes off after S.sleepMin idle minutes on a quiet screen. Anything that
  // needs the screen (a print, "Print?", a message, a key) wakes it.
  // The standard panel's LED is wired to 3V3. It cannot sleep, so its
  // first detent or click after a long pause must still reach the menu.
  bool canSleep = H.board ? H.board->tftBlk != 255 : PIN_TFT_BLK >= 0;
  bool sleepy = canSleep && S.sleepMin > 0 && (screen == SC_MENU || screen == SC_CONNECT) && !motorOn && !editing &&
                confirm.target == 0 && !fwFlashing && !updRun && now - lastInput > S.sleepMin * 60.f;
  if (sleepy != asleep) {
    asleep = sleepy;
    H.brightness(asleep ? 0 : S.bright);
  }
  spHide.step(dt, 14);
  static Ease axoFade;
  axoFade.target = SHOW_MASCOT ? 1 : 0;
  axoFade.step(dt, 10);
  bootHide.target = 0;
  bootHide.step(dt, 5);
  if (screen == SC_BOOT) bootHide.v = 1;  // after the step, or he would show through a little
  float sa = SHOW_MASCOT ? clampf(1 - leftDial.v * 1.6f, 0, 1) * (1 - spHide.v) * axoFade.v * (1 - bootHide.v) : 0;
#ifdef UI_PROBE
  extern float ui_probe_sa;
  ui_probe_sa = sa;
  think(dt, sa > 0.5f, spS.v);
#else
  if (SHOW_MASCOT) think(dt, sa > 0.5f, spS.v);
#endif

  float ce = menuProgress(now - enterT);
  float currentRpm = H.motorRpm();
  // Reuse only a fully settled drawing. Input, fades, timeouts, automatic stops
  // and display recovery still run at the original rate, before this point.
  bool quietPage = (screen == SC_MENU && pv.page != PG_MOTOR && !listing && fitRequested < 0 &&
                    nav == 1 && pv.pill.v == top && pv.scroll.v == pv.scroll.target) ||
                   screen == SC_PRINT || screen == SC_CONNECT || screen == SC_PINS || screen == SC_RECORD ||
                   screen == SC_SETUP || (screen == SC_FRAMES && film.state == ProjectionView::READY);
  bool settled = quietPage && !SHOW_MASCOT && now - lastInput > 1 && now - enterT > 1 && !editing &&
                 updState != UPD_CHECKING && exposureSentT < 0 &&
                 !fwFlashing && !updRun && startingAt < 0 && toast.target == 0 && fabsf(toast.v) < 0.01f &&
                 confirm.target == 0 && fabsf(confirm.v) < 0.01f;
  // The initial menu has no navigation animation (navDir == 0).
  // Keep the 60 Hz response while moving and the normal 30 Hz print tick.
  bool still = (settled && currentRpm < 0.01f && now - lastInput > 3) ||
               (screen == SC_PRINT && ce >= 1 && toast.v < 0.01f);
  static float stillSince = -1;
  if (!still) stillSince = -1;
  else if (stillSince < 0) stillSince = now;
  int rate = still && now - stillSince > 2 ? 30 : 60;

  static bool wasSettled, wasPressed, wasOld;
  static float previousRpm;
  bool keep = canRetain && flush && settled && wasSettled && !redraw && pressed == wasPressed &&
              currentRpm == previousRpm && wasOld == oldController();
  wasPressed = pressed;
  wasSettled = settled;
  wasOld = oldController();
  previousRpm = currentRpm;
  redraw = false;
  if (keep) return rate;

  backTarget(0, 0, 0, 0);  // a scroll or transition can move Back off screen
  if (stripRows <= 0 || !flush) stripRows = c.H;
  for (int y = 0; y < c.H; y += stripRows) {
    c.band(y, stripRows < c.H - y ? stripRows : c.H - y);
    c.clear(BG);
    float dx = screen == SC_MENU ? 0 : roundf((1.f - ce) * 7.f);
    float ca = screen == SC_MENU ? 1 : .72f + .28f * ce;

    // Spinny first: menus, cards and text are drawn over him
    if (B.food && sa > 0.01f) {  // the pellet
      c.fillCircle(B.fx, B.fy, 2.2f, hex(0xE0B070), B.fa * sa);
      c.fillCircle(B.fx - 0.6f, B.fy - 0.7f, 0.8f, WHITE, 0.6f * B.fa * sa);
    }
    if (sa > 0.01f && !(screen == SC_CONNECT && qrOk))
      drawSpinny(c, B.body, now, m, spinnyPalette(S.axoColor, now), clampf(squash.v, -1, 1), sa);
    if (m == MOOD_SLEEPY && sa > 0.5f) {
      for (int i = 0; i < 3; i++) {
        float u = fmodf(now * 0.4f + i / 3.f, 1.f);
        float hx, hy;
        spinnyHeadXY(B.body, hx, hy);
        float zx = hx + (spinnyFacingRight(B.body) ? 4 : -14) * spS.v;
        c.text(F_SM, (int)(zx + u * 10), (int)(B.y - 22 - u * 26), "z", LIGHT, sinf(u * 3.14159f) * 0.7f);
      }
    }

    if (screen != SC_BOOT) drawTopBar(c);
    switch (screen) {
      case SC_BOOT: {
        float pop = easeOut(now / 0.6f), fade = 1 - clampf((now - 2.3f) / 0.3f, 0, 1);
        float sz = 84.f;
        float cy = 90.f;
        int ty = 173, sy = 195;
        drawLogo(c, L.W / 2.f, cy, sz * (0.7f + 0.3f * pop), pop * fade, (easeOut(now / 1.8f) - 1) * 6.2832f);
        float a = easeOut((now - 0.9f) / 0.6f) * fade;
        char tl[64];
        fitText(F_SM, T(S_TAGLINE), tl, sizeof tl, L.W - 8);
        c.textCentered(*FBIG, L.W / 2, (int)(ty + (1 - a) * 8), "SpinPrinter", PINK, a);
        c.textCentered(F_SM, L.W / 2, (int)(sy + (1 - a) * 8), tl, DIM, a);
        break;
      }
      case SC_MENU:
        drawMenu(c, dx, ca);
        if (pv.page == PG_MOTOR && edit.v < 0.5f)
          drawMotorBar(c, dx, ca * clampf(1 - edit.v * 2.f, 0, 1));
        if (pv.page == PG_FILES && !paged && nTotal > nFiles && nFiles > 0) {  // the list stops at 32: say where the rest is
          char mb[64], mf[64];
          snprintf(mb, sizeof mb, T(S_MORE_FILES), nTotal - nFiles);
          fitText(F_SM, mb, mf, sizeof mf, (int)LIST_W - 8);
          c.text(F_SM, (int)(LIST_X + 8 + dx), L.H - 8, mf, DIM, ca);
        }
        break;
      case SC_RECORD: drawRecord(c, 14 + (int)dx, ca); break;
      case SC_SETUP: drawSetup(c, dx, ca); break;
      case SC_FRAMES: drawFrames(c, dx, ca); break;
      case SC_PINS: drawPins(c, (int)dx, ca); break;
      case SC_FIT: drawFit(c, dx, ca); break;
      case SC_OPTICS: drawOptics(c, dx, ca); break;
      case SC_PRINT: drawPrint(c, dx, ca); break;
      case SC_DONE: drawDone(c, dx, ca); break;
      case SC_CONNECT: drawConnect(c, dx, ca); break;
      case SC_WIFI: drawWifi(c, dx, ca); break;
      case SC_ASK: drawAsk(c, dx, ca); break;
      case SC_ERR: drawErr(c, dx, ca); break;
    }

    drawConfirm(c);
    drawFlashing(c);
    drawToast(c);
    if (pressed) c.fillRect(0, L.H - 2, L.W, 2, ACT);

    if (flush) flush(y);
  }

  return rate;
}

void ui_stats(float frameMs, float kbPerFrame, float drawMs, int cap) {
  if (cap > 0) capFps = cap;
  renderMs += (frameMs - renderMs) * 0.1f;
  if (drawMs >= 0) drawMsAvg += (drawMs - drawMsAvg) * 0.1f;
  pushKB += (kbPerFrame - pushKB) * 0.1f;
}

#ifdef UI_PROBE  // PC tests only (sim/spinny_stress.cpp): look at Spinny from outside
float ui_probe_sa = 0;
const SpinnyBody& ui_probe_body() { return B.body; }
void ui_probe_area(float* a) { a[0] = L.artX0; a[1] = L.artX1; a[2] = L.artY0; a[3] = L.artY1; a[4] = spS.v; a[5] = screen; }
#endif
