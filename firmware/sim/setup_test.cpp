// Drive the real menus through the public UI interface. Only the controller and hardware are fake.
#include <cassert>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <initializer_list>
#include <string>
#include <vector>

#include "ui.h"
#include "fonts.h"
#include "board.h"
#include "spinny.h"
#include "vial_fit.h"
#include "qrcodegen.h"

static uint16_t pixels[320 * 240];
static Canvas canvas(320, 240, pixels);
static uint32_t nowMs = 0;
static Board wiring = board_compiled();
static int brightness;
static float motorRpm = 0;
static bool moving = false;
static int moves = 0;
static void motorSpin(bool on, float rpm) {
  moving = false;
  motorRpm = on ? rpm : 0.f;
}
static void motorMove(double degrees, float rpm) {
  if (moving || degrees != 360 || rpm != 4.f) {
    fprintf(stderr, "Unexpected runout move: %.2f degrees at %.2f rpm\n", degrees, (double)rpm);
    exit(1);
  }
  ++moves;
  moving = true;  // initially stationary while the driver wakes up
}
static void checkMotion(int count, bool active, int line) {
  if (moves != count || moving != active) {
    fprintf(stderr, "setup_test.cpp:%d unexpected motor state: %d moves, active=%d\n", line, moves, (int)moving);
    exit(1);
  }
}
#define MOTION(count, active) checkMotion(count, active, __LINE__)
static std::vector<std::string> events;

static void sent(const char* line) {
  if (strcmp(line, "OK") && strncmp(line, "PONG ", 5)) events.emplace_back(line);
}

static void check(const char* expected, int line) {
  if (expected ? events.size() != 1 || events.front() != expected : !events.empty()) {
    fprintf(stderr, "setup_test.cpp:%d expected %s, got %zu events\n",
            line, expected ? expected : "no event", events.size());
    for (const auto& event : events) fprintf(stderr, "  %s\n", event.c_str());
    exit(1);
  }
  events.clear();
}
#define EXPECT(event) check(event, __LINE__)

static bool piPresent = true;
static void frames(uint32_t duration) {
  for (uint32_t end = nowMs + duration; nowMs < end; nowMs += 16) {
    if (piPresent && nowMs % 1000 < 16) ui_line("PING", nowMs);
    ui_frame(canvas, nowMs);
  }
}

static void keys(std::initializer_list<Key> sequence) {
  for (Key k : sequence) {
    ui_key(k, nowMs);
    frames(320);  // let the menu slide finish, and keep each detent below the acceleration threshold
  }
}

static void openSetup(bool speed, bool exposure = false) {
  keys({K_OK});
  EXPECT("EV LIST");
  ui_line("FL BEGIN 1 0 3 5 1 1", nowMs);
  ui_line("FL 0 4.00 1 6.00 4.0 15.000 1 cube.spin", nowMs);
  if (speed) ui_line("FL SPEED 0 10.0000", nowMs);
  if (exposure) ui_line("FL EXPOSURE 101.25", nowMs);
  ui_line("FL END", nowMs);
  keys({K_OK});
  EXPECT(nullptr);
}

static void returnHome() {
  ui_line("STATE PRINT", nowMs);
  frames(160);
  ui_line("STATE IDLE", nowMs);
  frames(320);
  EXPECT(nullptr);
}

static std::vector<uint16_t> steadyFrame(const char* stage) {
  frames(2800);  // let the screen transition, progress bar and previous toast settle
  const std::vector<uint16_t> sample(pixels, pixels + sizeof pixels / sizeof pixels[0]);
  for (int delay : {96, 304, 688}) {
    frames(delay);
    if (memcmp(sample.data(), pixels, sizeof pixels)) {
      fprintf(stderr, "%s changed with identical telemetry at %u ms\n", stage, nowMs);
      exit(1);
    }
  }
  return sample;
}

static void printTelemetry() {
  ui_line("SHAPE BEGIN 8 8", nowMs);
  ui_line("SHAPE 0 183c7edbdb7e3c18", nowMs);
  ui_line("SHAPE END", nowMs);
  ui_line("FILE cube.spin", nowMs);
  ui_line("TURNS 6 91.125 101.25 3 360 3.9506", nowMs);
  ui_line("RPM 3.9506", nowMs);
  ui_line("SPIN 1", nowMs);
  ui_line("STATE PRINT", nowMs);
  ui_line("WAIT 135 warm", nowMs);
  const auto warm = steadyFrame("Warm-up");
  ui_line("PROG 42 51", nowMs);
  const auto printing = steadyFrame("Printing");
  assert(!ui_back_hit(32, 13));
  for (const char* sample : {"SYNC 2", "SYNC 50"}) {
    ui_line(sample, nowMs);
    frames(160);
    EXPECT(nullptr);
    if (memcmp(printing.data(), pixels, sizeof pixels)) {
      fprintf(stderr, "SYNC telemetry changed the print display\n");
      exit(1);
    }
  }
  ui_line("DROPS 2", nowMs);
  frames(160);
  if (!memcmp(printing.data(), pixels, sizeof pixels)) {
    fprintf(stderr, "Missing dropped-frame warning\n");
    exit(1);
  }
  ui_line("DROPS 0", nowMs);
  keys({K_OK});
  assert(printing != steadyFrame("Job details"));
  keys({K_DOWN});
  assert(printing == steadyFrame("Back to live telemetry"));
  // Rounded telemetry at a turn boundary can stand for either side.
  ui_line("PROG 50.0 46 3", nowMs);
  auto lastFrame = steadyFrame("End of third turn");
  ui_line("PROG 50.0 46 4", nowMs);
  assert(lastFrame != steadyFrame("Start of fourth turn"));
  EXPECT(nullptr);
  if (warm == printing) {
    fprintf(stderr, "Display did not react to the change from warm-up to printing\n");
    exit(1);
  }
  // An MP4 without a silhouette used to show a second rotating dial instead.
  ui_line("SHAPE -", nowMs);
  ui_line("FILE opencal_style_9rpm.mp4", nowMs);
  ui_line("PROG 0 90", nowMs);
  const auto start = steadyFrame("Video start");
  ui_line("PROG 25 68", nowMs);
  if (start == steadyFrame("Video")) {
    fprintf(stderr, "Video progress did not advance\n");
    exit(1);
  }
  ui_line("SPIN 0", nowMs);
  keys({K_BACK, K_BACK, K_BACK});
  EXPECT("EV STOP");
  frames(4200);  // STOP lost but telemetry and the connection survived
  EXPECT(nullptr);
  keys({K_BACK, K_BACK});
  EXPECT("EV STOP");
  ui_line("STATE IDLE", nowMs);
  frames(320);
  EXPECT(nullptr);
}

static void completionFeedback() {
  auto finish = [](const char* line) {
    ui_line("TURNS 2 30 100 0 360 4", nowMs);
    ui_line("STATE PRINT", nowMs);
    ui_line(line, nowMs);
    return steadyFrame(line);
  };
  auto normal = finish("STATE DONE");
  keys({K_OK});
  EXPECT("EV RESULT ok");  // old controller
  assert(normal == finish("STATE DONE 15 360 360"));
  keys({K_OK});
  EXPECT("EV RESULT ok 15");
  auto home = steadyFrame("submitted feedback");
  ui_line("RESULT ERROR", nowMs);
  frames(640);
  EXPECT(nullptr);
  assert(memcmp(home.data(), pixels, sizeof pixels));
  frames(4400);
  assert(home == steadyFrame("feedback error dismissed"));
  assert(normal != finish("STATE DONE 16 358 360"));
  keys({K_OK});
  EXPECT(nullptr);  // skip is selected if some angles were never shown
  finish("STATE DONE 17 358 360");
  keys({K_UP, K_OK});
  EXPECT("EV RESULT over 17");
  finish("STATE DONE 18 372 360");
  keys({K_OK});
  EXPECT(nullptr);
  finish("STATE DONE 19 358");
  keys({K_OK});
  EXPECT(nullptr);
  finish("STATE DONE 20");
  keys({K_OK});
  EXPECT("EV RESULT ok 20");  // new controller with a legacy player
  ui_line("STATE PRINT", nowMs);
  ui_line("STATE DONE 21", nowMs);
  ui_key(K_OK, nowMs);  // a click on details queued before the print ended
  EXPECT(nullptr);
  frames(600);
  keys({K_BACK});
}

static bool visibleBackRow() {
  assert(!ui_back_hit(32, 13));
  for (int y = 26; y < 240; ++y)
    if (ui_back_hit(32, y)) return true;
  return false;
}

static void fileBackRow() {
  const auto home = steadyFrame("home before Back");
  assert(!visibleBackRow());
  for (bool loading : {true, false}) {
    keys({K_OK});
    EXPECT("EV LIST");
    if (!loading) {
      ui_line("FL BEGIN 0 0 3 5 1 0", nowMs);
      ui_line("FL END", nowMs);
    }
    frames(800);
    assert(visibleBackRow());
    keys({K_OK});  // Back is the only selectable row until a file arrives.
    assert(home == steadyFrame("home after empty or loading list"));
  }

  keys({K_OK});
  EXPECT("EV LIST");
  ui_line("FL BEGIN 32 0 3 5 1 32", nowMs);
  for (int i = 0; i < 32; ++i) {
    char row[80];
    snprintf(row, sizeof row, "FL %d 4.00 1 6.00 4.0 15.000 1 model-%d.spin", i, i);
    ui_line(row, nowMs);
  }
  ui_line("FL END", nowMs);
  const auto first = steadyFrame("full file list");
  assert(!visibleBackRow());
  for (int i = 0; i < 32; ++i) keys({K_DOWN});
  const auto last = steadyFrame("Back after 32 files");
  assert(visibleBackRow());
  keys({K_DOWN});
  assert(first == steadyFrame("first file after wrap"));
  assert(!visibleBackRow());
  keys({K_UP});
  assert(last == steadyFrame("Back from first file"));
  keys({K_OK});
  EXPECT(nullptr);
}

static void backButton() {
  completionFeedback();
  fileBackRow();
  openSetup(true);
  keys({K_DOWN, K_OK});  // Print -> Back -> files
  EXPECT(nullptr);
  keys({K_OK, K_DOWN, K_OK});  // same file still opens, no print command
  EXPECT(nullptr);
  keys({K_DOWN, K_OK});  // single file -> Back
  const auto withFiles = steadyFrame("home after setup");  // the card now shows a file count

  keys({K_DOWN, K_DOWN, K_OK});
  const auto settings = steadyFrame("Settings");
  assert(!ui_back_hit(32, 13) && ui_back_hit(32, 195));  // after all five groups
  keys({K_DOWN, K_DOWN, K_DOWN, K_DOWN, K_DOWN, K_OK});
  keys({K_OK});  // home remembers Settings
  assert(settings == steadyFrame("reopened Settings"));

  keys({K_DOWN, K_OK});  // Settings -> Projector
  EXPECT("EV EXPOSURE GET");
  ui_line("EXPOSURE 100", nowMs);
  const auto projector = steadyFrame("Projector");
  assert(!ui_back_hit(32, 13) && !ui_back_hit(32, 75) && ui_back_hit(32, 195));
  keys({K_UP});
  const auto back = steadyFrame("Back selected");
  assert(projector != back);
  keys({K_DOWN});
  assert(projector == steadyFrame("Projector selection restored"));
  keys({K_DOWN, K_DOWN, K_DOWN, K_DOWN, K_DOWN});  // Focus through Exposure, then Back
  EXPECT(nullptr);  // moving through the menu never turns on a target
  assert(back == steadyFrame("Back after Exposure"));
  keys({K_OK, K_OK});  // Settings remembers Projector
  EXPECT("EV EXPOSURE GET");
  keys({K_UP, K_OK, K_DOWN, K_DOWN, K_DOWN});  // Projector -> Settings -> System
  const auto systemRow = steadyFrame("System selected");
  for (bool update : {false, true}) {
    ui_line(update ? "FW 0.8.15 usb" : "FW -", nowMs);
    keys({K_OK});  // the first selectable row is Check updates, below the facts
    for (int i = 0; i < (update ? 5 : 4); ++i) keys({K_DOWN});
    frames(800);
    assert(visibleBackRow());
    ui_line(update ? "FW -" : "FW 0.8.15 usb", nowMs);  // the optional row moves mid-selection
    frames(800);
    keys({K_OK});  // Back follows Shut down even with an optional firmware update
    EXPECT(nullptr);
    assert(systemRow == steadyFrame("Settings after System"));
  }
  ui_line("FW -", nowMs);
  keys({K_DOWN, K_OK, K_UP, K_UP});
  assert(withFiles == steadyFrame("home after nested pages"));
  EXPECT(nullptr);
}

static void printSetup() {
  ui_line("ASK 5 80 sample.spin", nowMs);
  ui_frame(canvas, nowMs - 12);  // scheduled frame time before the command
  assert(!ui_radio_idle());
  ui_key(K_OK, nowMs);  // a click already queued before the prompt appeared
  EXPECT(nullptr);
  frames(600);
  assert(ui_back_hit(280, 186));
  keys({K_DOWN, K_OK});
  EXPECT("EV NO");
  ui_line("ASK 5 80 old.spin", nowMs);
  frames(640);
  ui_line("ASK 7 110 new.spin", nowMs);  // previous ASK END was lost
  ui_key(K_OK, nowMs);
  EXPECT(nullptr);
  frames(640);
  moving = true;
  keys({K_OK});
  EXPECT(nullptr);
  moving = false;
  keys({K_OK, K_OK});
  EXPECT("EV GO");
  nowMs += 4000;  // Pi unplugged after GO, before any print telemetry
  ui_frame(canvas, nowMs);
  assert(ui_radio_idle());
  ui_line("PING", nowMs);
  frames(640);
  ui_line("ASK 5 80 expired.spin", nowMs);
  nowMs += 600000;
  ui_line("PING", nowMs);  // foreground key can precede the next LCD refresh
  ui_key(K_OK, nowMs);
  EXPECT(nullptr);
  ui_frame(canvas, nowMs);
  assert(ui_radio_idle());
  ui_line("ASK 5 80 no-reply.spin", nowMs);
  frames(640);
  keys({K_OK});
  EXPECT("EV GO");
  frames(10400);  // no job status despite a working serial link
  assert(ui_radio_idle());
  frames(320);
  // Stop from the web can arrive before FILE / STATE PRINT, on either launch path.
  ui_line("ASK 5 80 cancel.spin", nowMs);
  frames(640);
  ui_line("STATE IDLE", nowMs);  // no launch yet, keep the question open
  keys({K_OK});
  EXPECT("EV GO");
  ui_line("STATE IDLE", nowMs);
  frames(320);
  assert(ui_radio_idle());
  openSetup(true, true);
  keys({K_OK});
  EXPECT("EV PRINT_JOB 0 6 1.25 3");
  assert(!ui_radio_idle() && !ui_back_hit(280, 206));
  ui_line("STATE IDLE", nowMs);
  frames(320);
  assert(ui_radio_idle());
  openSetup(true, true);
  keys({K_OK});
  EXPECT("EV PRINT_JOB 0 6 1.25 3");
  keys({K_OK});
  EXPECT(nullptr);  // waiting for the controller, no duplicate start
  printTelemetry();

  openSetup(true, true);
  keys({K_DOWN, K_DOWN, K_OK, K_DOWN, K_OK, K_UP, K_UP, K_OK});  // 3.9506 -> 4.1 rpm
  EXPECT("EV PRINT_RPM 0 6 1.25 3 4.1000");
  returnHome();

  // A new list without EXPOSURE must restore the legacy command and clear the correction.
  openSetup(true);
  keys({K_OK});  // Print is selected on entry.
  EXPECT("EV PRINT 0 6 0 3");
  returnHome();

  openSetup(true);
  keys({K_DOWN, K_DOWN, K_OK, K_DOWN, K_BACK});  // cancel manual RPM
  keys({K_DOWN, K_OK, K_DOWN, K_OK});    // keep seven turns
  keys({K_DOWN, K_OK, K_DOWN, K_BACK});  // cancel exposure, including its recalculated turns
  keys({K_DOWN, K_OK, K_DOWN, K_BACK});  // cancel pause
  EXPECT(nullptr);
  keys({K_DOWN, K_OK});
  EXPECT("EV PRINT 0 7 0 3");
  returnHome();

  openSetup(true);
  keys({K_DOWN, K_DOWN, K_OK, K_DOWN, K_OK});  // speed 4.0 -> 4.1
  keys({K_DOWN, K_OK, K_DOWN, K_OK});  // seven turns
  keys({K_DOWN, K_OK, K_DOWN, K_OK});  // +1% recalculates to round(6 * 1.01 * 4.1 / 4) = 6
  keys({K_DOWN, K_OK, K_DOWN, K_OK});  // pause 3 -> 4 seconds
  EXPECT(nullptr);
  keys({K_DOWN, K_OK});
  EXPECT("EV PRINT_RPM 0 6 1 4 4.1000");
  returnHome();

  // An old controller reuses the same file slot but sends no SPEED. First row must be turns.
  openSetup(false);
  keys({K_DOWN, K_DOWN, K_OK, K_UP, K_OK});
  keys({K_UP, K_UP, K_OK});
  EXPECT("EV PRINT 0 5 0 3");
  returnHome();
}

static void projectorSettings() {
  keys({K_DOWN, K_DOWN, K_OK, K_DOWN, K_OK});  // Settings -> projector
  EXPECT("EV EXPOSURE GET");
  ui_line("EXPOSURE 100", nowMs);
  frames(320);
  keys({K_UP, K_UP, K_OK, K_DOWN, K_BACK});  // discard 101%, stay on Exposure
  EXPECT(nullptr);
  keys({K_OK, K_DOWN, K_OK});
  EXPECT("EV EXPOSURE SET 101.00");
  ui_line("EXPOSURE SAVED 101.00", nowMs);
  frames(320);
  keys({K_OK, K_DOWN, K_OK});  // edit from the value confirmed by the controller
  EXPECT("EV EXPOSURE SET 102.00");
  ui_line("EXPOSURE ERROR", nowMs);
  frames(320);
  EXPECT(nullptr);
  keys({K_OK, K_DOWN, K_OK});
  EXPECT("EV EXPOSURE SET 102.00");  // failed write left the confirmed value unchanged
  frames(4300);
  EXPECT("EV EXPOSURE GET");         // lost acknowledgement: reload instead of retrying the write
  ui_line("EXPOSURE 103.25", nowMs);
  keys({K_OK, K_UP, K_OK});
  EXPECT("EV EXPOSURE SET 102.25");
  ui_line("EXPOSURE SAVED 102.25", nowMs);
  ui_line("EXPOSURE 450", nowMs);   // older software allowed a wider range
  keys({K_OK, K_OK});              // viewing it cannot change the printer profile
  EXPECT(nullptr);
  keys({K_OK, K_DOWN, K_OK});
  EXPECT("EV EXPOSURE SET 300.00");
  ui_line("EXPOSURE SAVED 300", nowMs);
  ui_line("EXPOSURE 31", nowMs);
  keys({K_OK, K_UP, K_UP, K_OK});
  EXPECT("EV EXPOSURE SET 30.00");
  ui_line("EXPOSURE SAVED 30", nowMs);
  keys({K_OK, K_DOWN});
  ui_line("EXPOSURE 90", nowMs);  // another client changed the profile
  keys({K_OK});
  EXPECT(nullptr);
  frames(320);
}

static void fitLimits() {
  VialFit v;
  assert(!v.begin(1280, -1, 200));
  assert(!v.begin(1280, 100, 119));
  assert(!v.begin(1280, 12, 1290));
  for (int w : {128, 319, 800, 1280, 1920, 3840, 8192}) {
    for (int start : {0, 1, w / 4, w / 2, w - 20}) {
      for (int end : {start + 20, w - 1, w}) {
        if (end < start + 20) continue;
        assert(v.begin(w, start, end));
        for (int sel = VialFit::LEFT_EDGE; sel <= VialFit::RIGHT_EDGE; ++sel) {
          v.sel = sel;
          for (int move : {-1, 5, 16, -10000, 10000, 1, -1, -16, -5, 1}) {
            int l = v.left, r = v.right;
            v.dirty = false;
            v.step(move);
            assert(v.left >= 0 && v.right <= w && v.right - v.left >= 20);
            assert(v.dirty == (l != v.left || r != v.right));
            if (sel == VialFit::LEFT_EDGE) assert(v.right == r);
            if (sel == VialFit::RIGHT_EDGE) assert(v.left == l);
          }
          v.set(v.items[0].bounds);
          assert(v.left == start && v.right == end);
        }
      }
    }
  }
}

static void fitVial() {
  keys({K_DOWN, K_DOWN});  // Exposure -> Back -> Focus
  EXPECT(nullptr);     // no light or movement on entry
  keys({K_OK});
  EXPECT("EV OPTICS START focus");
  ui_line("OPTICS START focus", nowMs);
  keys({K_OK});
  EXPECT("EV OPTICS STOP");
  ui_line("OPTICS END", nowMs);
  keys({K_DOWN, K_OK});  // second item in Projector: fit to vial
  EXPECT("EV FIT START");
  ui_line("FIT 1280 440 840", nowMs);
  keys({K_OK, K_DOWN});
  EXPECT("EV FIT PREVIEW 441 840");
  keys({K_BACK});  // discard this edge, stay in the fit editor
  EXPECT("EV FIT PREVIEW 440 840");
  keys({K_UP, K_OK});  // outside an edit, Back leaves the fit screen without saving
  EXPECT("EV FIT CANCEL");
  keys({K_OK});
  EXPECT("EV FIT START");
  ui_line("FIT END", nowMs);  // the previous cancellation is still in the serial queue
  ui_line("FIT 1280 440 840", nowMs);
  keys({K_OK, K_UP, K_OK});
  EXPECT("EV FIT PREVIEW 439 840");
  keys({K_DOWN, K_OK, K_DOWN, K_OK});
  EXPECT("EV FIT PREVIEW 439 841");
  keys({K_UP, K_UP, K_UP, K_OK});  // right edge -> left edge -> Back -> Save
  EXPECT("EV FIT SAVE 439 841");
  keys({K_DOWN, K_OK, K_BACK});  // no duplicate save or cancel while waiting for the reply
  EXPECT(nullptr);
  ui_line("FIT SAVED", nowMs);
  keys({K_OK});
  EXPECT("EV FIT START");
  ui_line("FIT 1280 440 841", nowMs);
  ui_line("VIAL 1920 0 1280 01.01 00:01", nowMs);  // different HDMI mode
  ui_line("VIAL 1280 10 60 02.01 00:01", nowMs);    // too narrow to save
  ui_line("VIAL 1280 12 360 wrong", nowMs);
  ui_line("VIAL 1280 12 400 03.01 12:40", nowMs);
  keys({K_OK, K_UP, K_OK});  // left edge
  EXPECT("EV FIT PREVIEW 439 841");
  keys({K_DOWN, K_OK, K_UP, K_OK});  // right edge
  EXPECT("EV FIT PREVIEW 439 840");
  keys({K_DOWN, K_OK, K_UP, K_OK});  // Back from memory leaves the fit active
  EXPECT(nullptr);
  keys({K_OK, K_DOWN});  // preview each recalled pair before choosing it
  EXPECT("EV FIT PREVIEW 12 400");
  keys({K_BACK});
  EXPECT("EV FIT PREVIEW 439 840");  // restore the unsaved draft, not the initial bounds
  keys({K_OK, K_DOWN, K_OK});
  EXPECT("EV FIT PREVIEW 12 400");
  keys({K_OK, K_OK});  // initial bounds, still a draft
  EXPECT("EV FIT PREVIEW 440 841");
  keys({K_DOWN, K_OK});
  EXPECT("EV FIT SAVE 440 841");
  ui_line("FIT STORE", nowMs);
  keys({K_BACK});
  EXPECT("EV FIT CANCEL");
  ui_line("FIT END", nowMs);
  keys({K_OK});
  EXPECT("EV FIT START");
  keys({K_BACK});  // cancel while still waiting for the initial bounds
  EXPECT("EV FIT CANCEL");
  keys({K_OK});
  EXPECT("EV FIT START");
  ui_line("FIT 1280 440 840", nowMs);  // cancelled start
  ui_line("FIT END", nowMs);
  ui_line("FIT 1280 400 800", nowMs);
  keys({K_OK, K_DOWN});
  EXPECT("EV FIT PREVIEW 401 800");
  keys({K_OK, K_BACK});
  EXPECT("EV FIT CANCEL");
  ui_line("FIT END", nowMs);
}

static void calibration() {
  keys({K_DOWN, K_OK});
  EXPECT("EV OPTICS START collimation");
  ui_line("OPTICS ERROR", nowMs);
  keys({K_OK});
  EXPECT("EV OPTICS START collimation");
  ui_line("OPTICS START collimation", nowMs);
  ui_line("OPTICS END", nowMs);  // auto-off returns to the selected menu row
  keys({K_DOWN, K_OK, K_OK});
  EXPECT("EV OPTICS START runout");
  MOTION(0, false);  // never turn before the projector accepts the target
  keys({K_BACK});
  EXPECT("EV OPTICS STOP");
  ui_line("OPTICS START runout", nowMs);
  EXPECT("EV OPTICS STOP");  // late start must leave the projector dark
  ui_line("OPTICS END", nowMs);
  keys({K_OK});
  EXPECT("EV OPTICS START runout");
  frames(4300);
  EXPECT("EV OPTICS STOP");  // unresponsive controller
  keys({K_OK});
  EXPECT("EV OPTICS START runout");
  ui_line("OPTICS END", nowMs);  // delayed reply to the previous stop
  ui_line("OPTICS START runout", nowMs);
  MOTION(0, false);
  ui_line("RPM 8.00", nowMs);  // high regular setting must still give a slow test
  keys({K_OK});
  MOTION(1, true);
  keys({K_OK});               // stop even before first step
  MOTION(1, false);
  keys({K_OK});
  MOTION(2, true);
  motorSpin(false, 0);        // target reached
  keys({K_OK});
  MOTION(3, true);
  motorRpm = 4;
  keys({K_UP, K_OK});  // Back stops the active turn as well as the projection
  MOTION(3, false);
  EXPECT("EV OPTICS STOP");
  ui_line("OPTICS END", nowMs);
  keys({K_OK});
  EXPECT("EV OPTICS START runout");
  ui_line("OPTICS START runout", nowMs);
  keys({K_OK});
  MOTION(4, true);
  ui_line("OPTICS END", nowMs);
  MOTION(4, false);
  EXPECT(nullptr);
  keys({K_OK});
  EXPECT("EV OPTICS START runout");
  ui_line("OPTICS START runout", nowMs);
  keys({K_OK});
  MOTION(5, true);
  nowMs += 4000;  // no heartbeat
  ui_frame(canvas, nowMs);
  MOTION(5, false);
  EXPECT("EV OPTICS STOP");
  ui_line("PING", nowMs);
  frames(400);

  // Exposure follows the last calibration target directly.
  ui_line("EXPOSURE 100", nowMs);
  frames(32);
  keys({K_DOWN, K_OK, K_DOWN, K_OK});
  EXPECT("EV EXPOSURE SET 101.00");
  ui_line("EXPOSURE SAVED 101", nowMs);
}

static bool showActive, fullList;
static int localScans, localJoins, sharedKeys;
static void wifiScan() {
  int before = localScans;
  keys({K_OK});  // the single Wi-Fi button always scans on the ESP first
  assert(localScans == before + 1);
  EXPECT(nullptr);
}

static void wifiSetup() {
  fullList = true;
  keys({K_BACK, K_BACK, K_UP, K_OK});  // Settings -> Connection
  ui_line("SYS ip=- wifi=- ver=0.8.12", nowMs);
  EXPECT(nullptr);
  wifiScan();
  assert(ui_back_hit(32, 182) && !ui_back_hit(32, 13));  // after three networks and Refresh
  keys({K_DOWN, K_DOWN, K_DOWN, K_DOWN, K_OK});
  EXPECT(nullptr);
  assert(ui_back_hit(276, 200));  // the last action next to Wi-Fi
  wifiScan();

  keys({K_OK});  // protected network, cursor starts on '1'
  assert(ui_back_hit(278, 215));
  for (int i = 0; i < 7; ++i) keys({K_OK});
  keys({K_UP, K_UP, K_OK});  // wrap past Back to Connect, reject the seven-character password
  EXPECT(nullptr);
  keys({K_DOWN, K_OK, K_UP, K_OK, K_DOWN, K_OK});  // Back: password -> networks -> QR -> home
  EXPECT(nullptr);

  keys({K_OK});
  wifiScan();
  keys({K_OK});
  for (int i = 0; i < 7; ++i) keys({K_OK});
  keys({K_DOWN, K_OK});               // append '2'
  keys({K_UP, K_UP, K_UP, K_UP, K_OK});  // '2' -> '1' -> Back -> Connect -> Erase
  for (int i = 0; i < 7; ++i) keys({K_UP});  // Erase (42) -> z (35)
  keys({K_OK});
  for (int i = 0; i < 8; ++i) keys({K_DOWN});  // z -> Connect (43)
  EXPECT(nullptr);
  keys({K_OK});
  EXPECT(nullptr);
  assert(!ui_back_hit(278, 215));
  keys({K_UP, K_OK, K_BACK, K_OK});
  EXPECT(nullptr);  // the Pi must not see an unconfirmed key
  ui_radio_reply("OK ESP32");  // real station.cpp updates the IP later in the same tick
  ui_station("Тестовая сеть", "192.0.2.8", true);
  frames(64);
  EXPECT("EV WIFI SCAN");
  ui_line("WIFI BEGIN", nowMs);
  ui_line("WIFI AP 0 80 1 0 Other", nowMs);
  ui_line("WIFI AP 2 70 1 0 Тестовая сеть", nowMs);
  ui_line("WIFI END", nowMs);
  EXPECT("EV WIFI JOIN 2 313131313131317a");  // seven '1's and 'z', no erased input
  ui_line("WIFI OK 192.0.2.11", nowMs);
  frames(320);

  wifiScan();
  keys({K_DOWN, K_OK});  // open network still needs confirmation
  EXPECT(nullptr);
  keys({K_OK});
  EXPECT(nullptr);
  ui_station("Guest network", "192.0.2.7", true);
  ui_radio_reply("OK ESP32");
  frames(64);
  EXPECT("EV WIFI SCAN");
  ui_line("WIFI BEGIN", nowMs);
  ui_line("WIFI AP 1 69 0 0 Guest network", nowMs);
  ui_line("WIFI END", nowMs);
  EXPECT("EV WIFI JOIN 1 -");
  keys({K_OK});
  EXPECT(nullptr);
  ui_line("WIFI OK 192.0.2.12", nowMs);
  frames(320);
  keys({K_BACK, K_UP});  // Connection -> Home -> Print
  EXPECT(nullptr);
}

static void wifiDuringRequest() {
  // The host may be reachable via USB while the ESP waits for its own IP.
  ui_line("SYS ip=- wifi=- ui=2 wscan=1", nowMs);
  keys({K_DOWN, K_OK});
  wifiScan();
  keys({K_DOWN, K_OK, K_OK});
  ui_line("ASK 3 111 sample.spin", nowMs);
  ui_radio_reply("OK ESP32");
  ui_station("Guest network", "192.0.2.8", true);
  frames(640);
  assert(!ui_radio_idle());  // the question is still on the screen
  EXPECT(nullptr);
  ui_line("ASK END", nowMs);
  frames(96);
  EXPECT("EV WIFI SCAN 4775657374206e6574776f726b");
  ui_line("WIFI BEGIN", nowMs);
  ui_line("WIFI AP 0 11 0 0 Guest network", nowMs);
  ui_station("Workshop", "192.0.2.9", true);  // changed before scan completion
  ui_line("WIFI END", nowMs);
  frames(4000);
  EXPECT(nullptr);  // never join the new network using the old consent
  keys({K_UP});
}

static void checkConnectCode(const char* payload) {
  uint8_t tmp[qrcodegen_BUFFER_LEN_FOR_VERSION(8)], code[sizeof tmp];
  assert(qrcodegen_encodeText(payload, tmp, code, qrcodegen_Ecc_MEDIUM, 1, 8, qrcodegen_Mask_AUTO, true));
  int modules = qrcodegen_getSize(code), scale = 132 / (modules + 8);
  int side = (modules + 8) * scale;
  assert(scale >= 3);
  // Check the actual symbol and all four quiet zones, including across LCD strip boundaries.
  for (int y = 0; y < side; ++y) {
    for (int x = 0; x < side; ++x) {
      bool dark = qrcodegen_getModule(code, x / scale - 4, y / scale - 4);
      uint16_t pixel = pixels[(104 - side / 2 + y) * 320 + 76 - side / 2 + x];
      assert(pixel == (dark ? hex(0x170910) : hex(0xFFFFFF)));
    }
  }
}

static void shareSetup() {
  // Start at Print. The controller's offline URL must not suppress the AP QR.
  ui_line("URL http://127.0.0.1", nowMs);
  assert(!ui_pi_address());
  ui_line("SYS ip=- wifi=- ver=0.8.12", nowMs);
  auto home = steadyFrame("home");
  ui_access_point("Spin-AB0123", "ABCDEF234567", false);
  auto checkLinkLabel = [&](const char* title) {
    // Only the connection row can change. QR and credentials stay off Home.
    auto updated = steadyFrame(title);
    assert(home != updated);
    for (size_t i = 0; i < home.size(); ++i)
      if (home[i] != updated[i] && (i % 320 < 166 || i / 320 < 132 || i / 320 >= 178)) {
        fprintf(stderr, "%s changed outside the network label at %zu,%zu\n", title, i % 320, i / 320);
        exit(1);
      }
  };
  checkLinkLabel("home with AP");
  keys({K_DOWN, K_OK});
  auto join = steadyFrame("join AP");
  checkConnectCode("WIFI:T:WPA;S:Spin-AB0123;P:ABCDEF234567;;");
  ui_access_point("Spin-AB0123", "ABCDEF234567", true);
  assert(join != steadyFrame("web QR"));
  checkConnectCode("http://192.168.4.1/");
  ui_access_point("Spin-AB0123", "ABCDEF234567", false);
  assert(join == steadyFrame("disconnected AP"));
  ui_station("Workshop", "192.0.2.6", true);
  ui_line("URL http://192.0.2.99", nowMs);
  assert(ui_pi_address());
  steadyFrame("station takes priority");
  checkConnectCode("http://192.0.2.6");
  ui_access_point("", "", false);
  keys({K_BACK, K_UP});
  checkLinkLabel("home with station");
  ui_line("SYS ip=192.0.2.99 wifi=- ver=0.8.12", nowMs);
  EXPECT(nullptr);  // a station report alone never authorizes a transfer
  showActive = true;
  keys({K_DOWN, K_OK, K_DOWN, K_OK});  // one detent on Connection selects Back
  EXPECT(nullptr);
  keys({K_OK, K_OK, K_OK});  // choose the active ESP network again to retry without typing
  EXPECT("EV WIFI SCAN");
  ui_line("WIFI BEGIN", nowMs);
  ui_line("WIFI AP 0 85 1 0 Other", nowMs);
  ui_line("WIFI END", nowMs);
  frames(600);
  EXPECT(nullptr);
  assert(!sharedKeys);
  keys({K_OK, K_OK});
  EXPECT("EV WIFI SCAN");
  ui_line("WIFI BEGIN", nowMs);
  ui_line("WIFI AP 0 99 0 0 Workshop", nowMs);  // never downgrade to open
  ui_line("WIFI END", nowMs);
  frames(600);
  EXPECT(nullptr);
  assert(!sharedKeys);
  keys({K_OK, K_OK});
  EXPECT("EV WIFI SCAN");
  ui_line("WIFI BEGIN", nowMs);
  ui_line("WIFI AP 0 90 1 1 Workshop", nowMs);
  ui_line("WIFI END", nowMs);
  EXPECT(nullptr);  // the Pi is already on this network
  assert(!sharedKeys);
  ui_line("SYS ip=- wifi=- ui=2 wscan=1", nowMs);
  keys({K_OK, K_OK});
  EXPECT("EV WIFI SCAN 576f726b73686f70");
  ui_line("WIFI ERROR UNAVAILABLE", nowMs);
  frames(3600);
  EXPECT(nullptr);
  assert(!sharedKeys);
  ui_line("SYS ip=192.0.2.99 wifi=- ver=0.8.12", nowMs);
  keys({K_OK, K_OK});
  EXPECT("EV WIFI SCAN");
  ui_line("WIFI ERROR BUSY", nowMs);
  frames(1000);
  EXPECT(nullptr);
  frames(2240);
  EXPECT("EV WIFI SCAN");
  ui_line("WIFI BEGIN", nowMs);
  ui_line("WIFI AP 0 90 1 0 Other", nowMs);
  ui_line("WIFI AP 1 76 1 0 Workshop", nowMs);
  ui_line("WIFI END", nowMs);
  EXPECT("EV WIFI JOIN 1 3131313131313131");
  assert(sharedKeys == 1);
  ui_line("WIFI OK 192.0.2.55", nowMs);
  frames(600);
  showActive = false;
  keys({K_BACK, K_DOWN, K_OK, K_DOWN, K_DOWN, K_DOWN, K_DOWN, K_OK, K_OK});
  EXPECT("EV UPDCHECK");
  ui_line("UPD CHECKING", nowMs);
  ui_line("UPD STEP Download", nowMs);
  for (int i = 0; i < 80; ++i) {
    nowMs += 1000;
    ui_line("PING", nowMs);
    ui_frame(canvas, nowMs);
    if (i == 49) {
      keys({K_OK});  // the controller still has time to finish a 60-second download
      EXPECT(nullptr);
    }
  }
  keys({K_OK});  // no answer after the check's deadline
  EXPECT("EV UPDCHECK");
  ui_line("UPD AVAIL 0.8.15", nowMs);
  keys({K_OK});
  assert(!ui_back_hit(100, 149) && ui_back_hit(240, 149) && !ui_back_hit(32, 13));
  keys({K_UP, K_OK});  // Back dismisses confirmation without sending the command
  EXPECT(nullptr);
  keys({K_OK});
  ui_line("UPD IDLE", nowMs);
  ui_key(K_OK, nowMs);  // the offered update vanished
  EXPECT(nullptr);
  frames(640);
  ui_line("UPD AVAIL 0.8.15", nowMs);
  keys({K_OK, K_OK});
  EXPECT("EV UPDATE");
  ui_line("FWUP", nowMs);
  assert(!ui_radio_idle());
  ui_line("FWUP END", nowMs);
  assert(ui_radio_idle());
  ui_line("FWUP EN", nowMs);  // truncated reply must not start a new installation
  EXPECT("ERR unknown command");
  assert(ui_radio_idle());
  ui_line("FWUP", nowMs);
  ui_line("UPD IDLE", nowMs);  // controller came back without FWUP END
  assert(ui_radio_idle());
  ui_line("FWUP", nowMs);
  ui_line("UPD RUN pi", nowMs);
  ui_line("UPD STEP stale", nowMs);
  assert(!ui_radio_idle());
  ui_line("UPD IDLE", nowMs);
  assert(ui_radio_idle());
  ui_line("FWUP", nowMs);
  nowMs += 541000;  // no controller to send either completion message
  ui_frame(canvas, nowMs);
  assert(ui_radio_idle());
  ui_line("SYS ip=192.0.2.99 wifi=- ver=0.8.12", nowMs);
  ui_line("UPD AVAIL 0.8.15", nowMs);
  keys({K_OK});
  nowMs += 4000;  // an old confirmation cannot survive losing the controller
  ui_frame(canvas, nowMs);
  ui_line("SYS ip=192.0.2.99 wifi=- ver=0.8.12", nowMs);
  frames(640);
  keys({K_OK});
  EXPECT("EV UPDCHECK");
  ui_line("UPD IDLE", nowMs);
  keys({K_DOWN, K_OK});
  auto pins = steadyFrame("GPIO map");
  keys({K_OK});
  assert(pins != steadyFrame("System menu"));
  ui_line("FW 0.8.15 usb", nowMs);
  keys({K_DOWN, K_OK});
  ui_line("FW -", nowMs);
  ui_key(K_OK, nowMs);
  EXPECT(nullptr);
  frames(640);
  keys({K_DOWN, K_DOWN});  // Back -> updates -> GPIO
  keys({K_DOWN, K_OK, K_OK});  // reboot defaults to Back
  EXPECT(nullptr);
  keys({K_OK, K_UP, K_OK});
  EXPECT("EV REBOOT");
  keys({K_DOWN, K_OK, K_OK});  // shutdown also defaults to Back
  EXPECT(nullptr);
  keys({K_OK, K_UP, K_OK});
  EXPECT("EV POWEROFF");
  keys({K_BACK, K_BACK, K_UP, K_UP});
  ui_station("", "", false);
}
static void radioSetup() {
  piPresent = false;
  keys({K_DOWN, K_OK, K_OK});  // no Pi or NetworkManager
  assert(localScans == 1);
  keys({K_OK});
  for (int i = 0; i < 8; ++i) keys({K_OK});
  keys({K_UP, K_UP, K_OK});
  assert(localJoins == 1);
  EXPECT(nullptr);  // no credentials or Wi-Fi commands sent over USB
  ui_station("Workshop", "192.0.2.6", false);
  ui_radio_reply("OK ESP32");
  frames(3800);
  keys({K_OK});
  assert(localScans == 2);
  keys({K_BACK});
  piPresent = true;
  frames(1200);
  ui_station("Workshop", "192.0.2.6", true);
  ui_line("URL http://192.0.2.99", nowMs);
  EXPECT(nullptr);  // a PING alone is not a controller greeting
  ui_line("SYS ip=192.0.2.99 wifi=- ver=0.8.12", nowMs);
  frames(64);
  EXPECT("EV WIFI SCAN");  // the Pi came online after the screen had finished joining
  ui_line("WIFI BEGIN", nowMs);
  ui_line("WIFI AP 4 65 1 0 Workshop", nowMs);
  ui_line("WIFI END", nowMs);
  EXPECT("EV WIFI JOIN 4 3131313131313131");
  ui_line("WIFI OK 192.0.2.55", nowMs);
  sharedKeys = 0;
  keys({K_OK});  // ESP stays first even with a Pi present
  assert(localScans == 3);
  EXPECT(nullptr);
  keys({K_BACK, K_BACK, K_UP});
  ui_station("", "", false);
}

// Compare the rendered right column using the firmware's own glyphs.
static void exposureRow(const char* value, bool views = false) {
  int y = views ? 124 : 139;
  uint16_t expected[320 * 24];
  Canvas c(320, 24, expected);
  c.clear(pal::BG);
  assert(Canvas::textWidth(F_MD, value) <= 180);
  c.textRight(F_MD, 303, 17, value, pal::LIGHT);
  for (int dy = 0; dy < 22; ++dy)
    if (memcmp(expected + dy * 320 + 121, pixels + (y - 17 + dy) * 320 + 121, 183 * sizeof(uint16_t))) {
      fprintf(stderr, "Exposure row does not read %s\n", value);
      exit(1);
    }
}

static void delayedPages() {
  auto row = [](int generation, int offset) {
    char msg[72];
    snprintf(msg, sizeof msg, "FL BEGIN 1 0 3 5 1 2 %d %d 0", offset, generation);
    ui_line(msg, nowMs);
    ui_line("FL 0 4 0 5 4 15 1 test.spin", nowMs);
    ui_line("FL SPEED 0 10.0000", nowMs);
    ui_line("FL EXPOSURE 100", nowMs);
    snprintf(msg, sizeof msg, "FL END %d", generation);
    ui_line(msg, nowMs);
  };
  keys({K_OK});
  EXPECT("EV LIST 0");
  row(50, 0);
  keys({K_DOWN, K_OK});
  EXPECT("EV LIST 1");
  keys({K_BACK, K_OK});
  EXPECT("EV LIST 0");
  row(51, 1);  // this answer belongs to the page we left
  row(52, 0);
  keys({K_OK, K_OK});
  EXPECT("EV RUN 52 0 5 100.00 3.0 auto end");
  returnHome();

  keys({K_OK});
  EXPECT("EV LIST 0");
  keys({K_BACK, K_OK});
  EXPECT("EV LIST 0");
  row(53, 0);
  row(54, 0);  // two outstanding responses for the same offset
  row(55, 0);  // unsolicited after the list is complete
  keys({K_OK, K_OK});
  EXPECT("EV RUN 54 0 5 100.00 3.0 auto end");
  returnHome();

  keys({K_OK});
  EXPECT("EV LIST 0");
  ui_line("FL BEGIN 1 0 3 5 1 2 0 56 0", nowMs);
  keys({K_BACK, K_OK});
  EXPECT("EV LIST 0");
  ui_line("FL END 56", nowMs);  // late tail must not waste a retry
  EXPECT(nullptr);
  ui_line("ASK 5 80 remote.spin", nowMs);
  row(57, 0);  // the file request can finish behind the confirmation
  keys({K_BACK});
  EXPECT("EV NO");
  keys({K_OK, K_OK});
  EXPECT("EV RUN 57 0 5 100.00 3.0 auto end");
  returnHome();
}

static void pagedLibrary() {
  ui_line("SYS ip=- wifi=- hdmi=1 ver=0.8.14 ui=2", nowMs);
  delayedPages();
  keys({K_OK});
  EXPECT("EV LIST 0");
  ui_line("FL BEGIN 1 0 75.5 5 1 1 0 99 0", nowMs);
  ui_line("FL 0 4 0 5 4 15 1 пауза.spin", nowMs);
  ui_line("FL SPEED 0 10.0000", nowMs);
  ui_line("FL EXPOSURE 100", nowMs);
  ui_line("FL END 99", nowMs);
  keys({K_OK});
  exposureRow("100%");
  keys({K_UP, K_OK, K_DOWN, K_OK, K_DOWN, K_OK});
  EXPECT("EV RUN 99 0 5 100.00 76.5 auto end");
  returnHome();
  // An old .spin without a dose calculation uses five nominal turns.
  // FL already contains the resin correction. The board sends the base
  // percentage back once, even though it also shows the combined target.
  keys({K_OK});
  EXPECT("EV LIST 0");
  ui_line("FL BEGIN 1 50 0 5 1 1 0 109 0", nowMs);
  ui_line("FL 0 15 1 5.50000 10 4 1 cylinder.spin", nowMs);
  ui_line("FL SPEED 0 30.0000", nowMs);
  ui_line("FL BASE 0 5", nowMs);
  ui_line("FL RESIN 0 1.1000", nowMs);
  ui_line("FL EXPOSURE 150", nowMs);
  ui_line("FL END 109", nowMs);
  keys({K_OK});
  exposureRow("150%   цель 165%");
  keys({K_OK});
  EXPECT("EV RUN 109 0 8 150.00 0.0 auto end");
  returnHome();
  // Four turns for a 5.0005-turn plan need more than the controller's
  // 20% trim. It keeps 4 rpm, so 60 s of light misses the 75 s target.
  keys({K_OK});
  EXPECT("EV LIST 0");
  ui_line("FL BEGIN 1 0 3.5 5 1 1 0 105 0", nowMs);
  ui_line("FL 0 4 0 5.0005 4 15 1 trim.spin", nowMs);
  ui_line("FL SPEED 0 10.0000", nowMs);
  ui_line("FL EXPOSURE 100", nowMs);
  ui_line("FL END 105", nowMs);
  keys({K_OK, K_DOWN, K_DOWN, K_DOWN, K_OK, K_UP, K_OK});
  exposureRow("100%   цель 75,0 с");
  keys({K_DOWN, K_DOWN, K_DOWN, K_OK});
  EXPECT("EV RUN 105 0 4 100.00 3.5 auto end");
  returnHome();
  const char* autoPlan[] = {
    "FL 0 3.00000 1 5.55000 4.0 20.000 1 near.spin",
    "FL 0 3.30000 1 32.40000 4.0 18.182 1 many.spin",
    "FL 0 2.00000 1 4.50000 4.0 30.000 1 tie.spin",
    "FL 0 1.00000 1 5.50000 4.0 60.000 1 slow.spin",
  };
  const int turns[] = {5, 29, 4, 6};
  for (int i = 0; i < 4; ++i) {
    keys({K_OK});
    EXPECT("EV LIST 0");
    ui_line("FL BEGIN 1 0 3 5 1 1 0 100 0", nowMs);
    ui_line(autoPlan[i], nowMs);
    ui_line("FL SPEED 0 3.0000", nowMs);
    ui_line("FL EXPOSURE 100", nowMs);
    ui_line("FL END 100", nowMs);
    keys({K_OK, K_OK});
    char expected[80];
    snprintf(expected, sizeof expected, "EV RUN 100 0 %d 100.00 3.0 auto end", turns[i]);
    EXPECT(expected);
    returnHome();
  }
  keys({K_OK});
  EXPECT("EV LIST 0");
  // A partial terminator or malformed speed must retry the page, never
  // open a job with data retained from the preceding response.
  for (int pass = 0; pass < 2; ++pass) {
    ui_line("FL BEGIN 1 0 3 5 1 1 0 101 0", nowMs);
    ui_line(autoPlan[0], nowMs);
    ui_line(pass ? "FL SPEED 0 3.0000x" : "FL SPEED 0 3.0000", nowMs);
    ui_line("FL EXPOSURE 100", nowMs);
    ui_line(pass ? "FL END 101" : "FL END 101x", nowMs);
    EXPECT("EV LIST 0");
  }
  ui_line("FL BEGIN 1 0 3 5 1 1 0 101 0", nowMs);
  ui_line("FL 0 4 1 1200 4 15 1 many.spin", nowMs);
  ui_line("FL SPEED 0 10.0000", nowMs);
  ui_line("FL EXPOSURE 100", nowMs);
  ui_line("FL END 101", nowMs);
  keys({K_OK, K_DOWN, K_DOWN, K_DOWN, K_OK, K_UP, K_OK, K_DOWN, K_DOWN, K_DOWN, K_OK});
  EXPECT("EV RUN 101 0 1199 100.00 3.0 auto end");
  returnHome();
  keys({K_OK});
  EXPECT("EV LIST 0");
  ui_line("FL BEGIN 1 0 3 5 1 1 0 101 0", nowMs);
  ui_line("FL 0 4 1 80000 4 15 1 limit.spin", nowMs);
  ui_line("FL SPEED 0 10.0000", nowMs);
  ui_line("FL EXPOSURE 200", nowMs);
  ui_line("FL END 101", nowMs);
  keys({K_OK, K_OK});
  EXPECT(nullptr);
  returnHome();

  keys({K_OK});
  EXPECT("EV LIST 0");
  ui_line("FL BEGIN 1 0 3 5 1 33 0 101 0", nowMs);
  ui_line("FL 0 4.00 1 6.00 4.0 15.000 1 тест.spin", nowMs);
  ui_line("FL SPEED 0 10.0000", nowMs);
  ui_line("FL EXPOSURE 100", nowMs);
  ui_line("FL END 101", nowMs);
  keys({K_DOWN, K_OK});
  EXPECT("EV LIST 1");
  ui_line("FL BEGIN 1 0 3 5 1 2 1 102 0", nowMs);
  ui_line("FL 0 4.00 1 6.00 4.0 15.000 1 тест 2.spin", nowMs);
  ui_line("FL SPEED 0 10.0000", nowMs);
  ui_line("FL EXPOSURE 100", nowMs);
  ui_line("FL END 102", nowMs);
  keys({K_OK, K_OK});
  EXPECT("EV RUN 102 0 6 100.00 3.0 auto end");
  returnHome();

  keys({K_DOWN, K_DOWN, K_DOWN, K_OK});
  EXPECT("EV RECENT");
  ui_line("FL BEGIN 2 0 3 5 1 2 0 103 1", nowMs);
  ui_line("FL REC 0 14 29.12 2 6 3.8000 104.25 3.5 94.7 0 360 360", nowMs);
  ui_line("FL 0 4.00 1 6.00 4.0 15.000 1 Решётка.spin", nowMs);
  ui_line("FL SPEED 0 10.0000", nowMs);
  ui_line("FL REC 1 13 27.12 1 4 3.7400 90 2 64.2 1", nowMs);
  ui_line("FL 1 0 0 -1 -1 0 0 Файл.spin", nowMs);
  ui_line("FL EXPOSURE 100", nowMs);
  ui_line("FL END 103", nowMs);
  keys({K_DOWN});
  auto missing = steadyFrame("history");
  keys({K_OK, K_OK});
  assert(missing == steadyFrame("Back from missing record"));
  keys({K_UP, K_OK, K_OK});
  EXPECT(nullptr);  // restoring values cannot send a print
  exposureRow("104,25%   цель 93,8 с");
  keys({K_BACK, K_BACK, K_OK, K_OK});
  EXPECT(nullptr);
  keys({K_OK});
  EXPECT("EV RUN 103 0 6 104.25 3.5 3.8000 end");
  returnHome();
  keys({K_DOWN, K_DOWN, K_DOWN, K_OK});
  EXPECT("EV RECENT");
  ui_line("FL BEGIN 1 0 3 5 1 1 0 104 1", nowMs);
  ui_line("FL 0 0 0 -1 -1 0 0 Удалён.spin", nowMs);
  ui_line("FL EXPOSURE 100", nowMs);
  ui_line("FL END 104", nowMs);
  EXPECT("EV RECENT");  // a missing REC line must never reuse the previous job's parameters
  keys({K_BACK, K_UP, K_UP, K_UP});
}

static void viewProjection() {
  keys({K_OK});
  EXPECT("EV LIST 0");
  ui_line("FL BEGIN 1 0 3 5 1 1 0 105 0", nowMs);
  ui_line("FL 0 4.00 1 6.00 4.0 15.000 1 тест.spin", nowMs);
  ui_line("FL VIEWS 0 720", nowMs);
  ui_line("FL SPEED 0 10.0000", nowMs);
  ui_line("FL EXPOSURE 100", nowMs);
  ui_line("FL END 105", nowMs);
  keys({K_OK, K_UP});
  exposureRow("100%", true);
  auto selected = steadyFrame("Frames button");
  keys({K_OK});
  EXPECT("EV VIEW 105 0 1 0");
  auto loading = steadyFrame("Loading preview");
  ui_line("VIEW 1 BEGIN 66 126", nowMs);
  for (int i = 0; i < 45; i++) {
    std::string row = "VIEW 1 " + std::to_string(i) + " " + std::string(128, i & 1 ? 'f' : '5');
    ui_line(row.c_str(), nowMs);
    if (i == 42) assert(loading == steadyFrame("Incomplete preview"));
  }
  ui_line("VIEW 1 END", nowMs);
  auto ready = steadyFrame("Complete preview");
  assert(ready != loading);
  for (int i = 0; i < 3; i++) {
    ui_key(K_DOWN, nowMs);
    frames(32);
  }
  frames(176);
  EXPECT("EV VIEW 105 0 4 3");
  ui_line("VIEW 1 ERROR", nowMs);
  auto pending = steadyFrame("No old preview error");
  ui_line("VIEW 4 BEGIN -1 -1", nowMs);
  ui_line("VIEW 4 0 truncated", nowMs);
  ui_line("VIEW 4 END", nowMs);
  assert(pending != steadyFrame("Rejected preview"));
  keys({K_BACK});
  EXPECT("EV VIEW CLOSE");
  ui_line("VIEW 4 ERROR", nowMs);
  assert(selected == steadyFrame("Back from preview"));
  keys({K_OK, K_UP});
  assert(events.size() == 2 && events.back() == "EV VIEW 105 0 6 peak");
  events.clear();
  keys({K_UP});
  EXPECT("EV VIEW 105 0 7 35");
  keys({K_OK});
  EXPECT("EV VIEW CLOSE");
  keys({K_DOWN, K_OK});
  EXPECT("EV RUN 105 0 6 100.00 3.0 auto end");
  returnHome();
}

static int saves, configurations;
static Settings saved;
static void reversibleSettings() {
  int savedBefore = saves, appliedBefore = configurations;
  keys({K_DOWN, K_DOWN, K_OK, K_OK, K_OK});  // Motor, manual spin
  EXPECT("EV SPIN 1");
  keys({K_DOWN, K_OK, K_DOWN});
  assert(motorRpm == 4.1f);
  keys({K_BACK});
  assert(motorRpm == 4.f && saves == savedBefore);
  EXPECT(nullptr);
  keys({K_OK, K_DOWN, K_OK});
  EXPECT("EV RPM 4.10");
  assert(saves == savedBefore + 1 && saved.rpm == 4.1f);
  keys({K_OK, K_UP, K_OK});
  EXPECT("EV RPM 4.00");
  keys({K_DOWN, K_DOWN, K_OK, K_DOWN, K_BACK});  // ramp
  keys({K_DOWN, K_OK, K_UP, K_BACK});           // microsteps
  keys({K_DOWN, K_OK, K_DOWN, K_BACK});         // motor steps
  keys({K_DOWN, K_OK, K_DOWN, K_BACK});         // gear
  assert(saves == savedBefore + 2 && configurations == appliedBefore);
  EXPECT(nullptr);
  keys({K_OK, K_DOWN, K_OK});  // apply the new ratio only after stopping
  EXPECT("EV CFG DIR 0 GEAR 1.0100");
  assert(configurations == appliedBefore);
  keys({K_UP, K_UP, K_UP, K_UP, K_UP, K_UP, K_OK});
  EXPECT("EV SPIN 0");
  assert(configurations == appliedBefore + 1 && saved.accel == 6.f &&
         saved.micro == 16 && saved.stepsRev == 200);
  keys({K_BACK, K_DOWN, K_DOWN, K_OK, K_DOWN, K_DOWN, K_OK});
  assert(saved.reverseDial && !saved.immediate);
  keys({K_DOWN, K_OK});
  assert(saved.reverseDial && saved.immediate);
  keys({K_BACK, K_BACK, K_UP, K_UP});
  EXPECT(nullptr);
}

static void motorInterlocks() {
  int previous = moves;
  ui_line("RPM 4", nowMs);
  keys({K_DOWN, K_DOWN, K_OK, K_OK, K_UP, K_UP, K_UP});  // exactly one turn
  keys({K_OK, K_OK});
  MOTION(previous + 1, true);
  motorSpin(false, 0);
  frames(320);
  MOTION(previous + 1, false);  // no second turn queued during the first
  motorRpm = 1;                 // still slowing down
  keys({K_OK});
  ui_line("SPIN 0", nowMs);
  frames(320);
  MOTION(previous + 1, false);  // a remote Stop cancels a deferred test too
  keys({K_BACK, K_BACK, K_UP, K_UP});
  ui_line("SYS ui=1", nowMs);
  openSetup(true);
  moving = true;
  keys({K_OK});
  EXPECT(nullptr);
  moving = false;
  keys({K_BACK, K_BACK});
  ui_line("FILE interrupted.spin", nowMs);
  ui_line("RPM 5", nowMs);
  ui_line("SPIN 1", nowMs);
  assert(motorRpm == 5);
  nowMs += 4000;  // interrupted before STATE PRINT
  ui_frame(canvas, nowMs);
  assert(motorRpm == 0);
  EXPECT(nullptr);
  for (const char* end : {"STATE ERROR link", "STATE IDLE", "STATE DONE 1"}) {
    ui_line("FILE interrupted.spin", nowMs);
    ui_line("RPM 5", nowMs);
    ui_line("SPIN 1", nowMs);
    ui_line("STATE PRINT", nowMs);
    assert(motorRpm == 5);
    ui_line(end, nowMs);  // the preceding SPIN 0 was lost
    assert(motorRpm == 0);
    keys({K_BACK});
    EXPECT(nullptr);
  }
  ui_line("RPM 4", nowMs);
  ui_line("SPIN 1", nowMs);
  ui_line("STATE IDLE", nowMs);
  assert(motorRpm == 4);  // the manual motor does not belong to a print
  ui_line("SPIN 0", nowMs);
}

static void backlightSleep() {
  for (int pin : {255, 1}) {
    wiring.tftBlk = pin;
    nowMs += 301000;
    ui_line("PING", nowMs);
    ui_frame(canvas, nowMs);
    assert(brightness == (pin == 255 ? 80 : 0));
    if (pin != 255) {
      keys({K_OK});  // only an actually dark panel needs waking
      EXPECT(nullptr);
      assert(brightness == 80);
    }
    keys({K_OK});
    EXPECT("EV LIST");
    keys({K_BACK});
  }
  wiring = board_compiled();
}

int main() {
  // A character missing from the flash font still draws a question mark.
  assert(Canvas::textWidth(F_MD, "中") == Canvas::textWidth(F_MD, "?"));
  assert(canvas.text(F_MD, 0, 60, "Тест中.spin", 0xFFFF) == Canvas::textWidth(F_MD, "Тест中.spin"));
  for (const char* start : {"\x80", "\xc2", "\xe2\x80", "\xf0\x9f\x94"}) {
    const char* p = start;
    assert(Canvas::nextCp(p) == '?' && p == start + strlen(start));
  }
  UiHal hal{sent, motorSpin, [](int pct) { brightness = pct; }, [](const Settings& v) { saved = v; ++saves; },
            [] { return motorRpm; }, [] { return nowMs * motorRpm * 0.006; },
            [](const Settings&) { ++configurations; }, [] {}, motorMove};
  hal.motorMoving = [] { return moving; };
  hal.board = &wiring;
  hal.scanWifi = [] {
    ++localScans;
    ui_radio_reply("BEGIN");
    if (fullList) {
      ui_radio_reply("AP 0 82 1 0 Тестовая сеть");
      ui_radio_reply("AP 1 69 0 0 Guest network");
      ui_radio_reply("AP 2 50 2 0 Enterprise");
    } else ui_radio_reply(showActive ? "AP 0 75 1 1 Workshop" : "AP 0 75 1 0 Workshop");
    ui_radio_reply("END");
  };
  hal.joinWifi = [](const char* name, int mode, const char* password) {
    ++localJoins;
    if (fullList && mode == 0) assert(!strcmp(name, "Guest network") && !password[0]);
    else if (fullList) assert(!strcmp(name, "Тестовая сеть") && mode == 1 && !strcmp(password, "1111111z"));
    else assert(!strcmp(name, "Workshop") && mode == 1 && !strcmp(password, "11111111"));
  };
  hal.shareWifi = [](const char* name, int mode, char* key) {
    if (!strcmp(name, "Тестовая сеть") && mode == 1) { strcpy(key, "1111111z"); return true; }
    if (!strcmp(name, "Guest network") && mode == 0) { *key = 0; return true; }
    if (strcmp(name, "Workshop") || mode != 1) return false;
    ++sharedKeys;
    strcpy(key, "11111111");
    return true;
  };
  Settings settings{4.f, 0, 80, 16, 200, 6.f, 0, 1.f, HOME_CARD, 0};
  piPresent = false;
  ui_init(hal, settings, nowMs);
  // Russian labels use a comma, but the controller still expects a decimal point.
  ui_line("GET", nowMs);
  EXPECT("CFG RPM 4.00 SPIN 0 DIR 0 MICRO 16 STEPS 200 GEAR 1.00 ACCEL 6 LANG ru BUZZ -1");
  frames(3200);
  radioSetup();
  shareSetup();
  backButton();
  backlightSleep();
  reversibleSettings();
  printSetup();
  projectorSettings();
  fitLimits();
  fitVial();
  calibration();
  wifiSetup();
  wifiDuringRequest();
  pagedLibrary();
  viewProjection();
  motorInterlocks();
  puts("Back navigation, print setup, telemetry, projector settings, optical calibration, runout and Wi-Fi OK");
  return 0;
}
