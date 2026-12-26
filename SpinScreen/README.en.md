# SpinScreen: screen and motor firmware for the SpinSlicer CAL printer

[Русский](README.md) · **English**

Two hardware profiles in `config.h`: **ESP32-S3 Super Mini** with a **2.4" ST7789 240×320** screen,
or **ESP32-C3 SuperMini** with a **2.8" ILI9341 240×320** screen (`LED → 3V3`), a 5-pin rotary encoder on wires,
a **TMC2209** motor driver, and a **USB cable** to the
Raspberry Pi. All of it is set in `config.h`, nothing to set up on the board: flash it and the screen
works. Black background, pink UI, smooth animation, the SpinSlicer logo at boot, a big PRINT card on top
of the main page, menus in Russian and English.

**Menu:**
- **Readiness line** at the bottom of the main page: "Ready to print" or the first thing missing (Raspberry
  not connected, an old SpinPi on it, projector not connected), and "Update 0.8.x available" when the
  check found one. With room to spare, "Raspberry" and "Projector" dots on the right.
- **Print** → video list (USB stick in the Raspberry and network uploads) → setup: **turns** (from the SpinSlicer
  plan), **exposure correction**, dark spin-up + the pink **PRINT** button → spin-up / warm-up / dark →
  print screen (time, turn k of N, sync) → "Done!" + "Under / Good / Over". For a `.spin` with a preview
  the **part's silhouette** sits inside the progress ring: dark until the light is on, then lighting up
  with the dose; a dot on the inner circle turns with the vial.
- **Print?** A print sent from SpinSlicer does not start by itself: the screen shows what came (name,
  turns, time) and waits. Click = print, double-click or hold = cancel.
- **Connect**: QR code of the printer page.
- **Setup wizard** (the first row of Settings; opens by itself on a new board's first start), 10 steps
  with a progress bar: language → links (Raspberry, projector on HDMI, network: what is there and what
  is not) → focus (↑↓ target / grid / circle) → centering → vial width (SpinSlicer needs this number) →
  direction (the vial turns, ↑↓ flips it) → exactly 1 turn (a mark shows if the gear ratio is right;
  ↑ again) → print speed (↑↓, live) → brightness → summary. ← on the first step skips it.
- **Settings**: Setup wizard, Motor, Projector, Display, Sound, System, each its own page (no "Back" row: tilt
  left or long press goes back):
  - Motor: test spin, speed, direction, ramp, microsteps, steps per turn, gear, "exactly 1 turn", zero
    (live tachometer on the left). Changes made while the motor spins are applied when it stops.
  - Display: **Theme** (dark or light, both SpinSlicer's), brightness, language, **Sleep after** (backlight off after 1 / 5 /
    15 / 30 idle minutes, 5 by default; the first touch only wakes it; a print, "Print?" and messages wake it); **Home**: Card (default: PRINT as a big card
    on top) or Axolotl (Spinny at the side); **Colour** of the axolotl: pink, gold, wild, black, blue, RGB.
  - Projector: Black, White, Grid, Focus, Circle, Center, Vial width.
  - Sound (needs a buzzer, see Wiring): **Buzzer** (each press = the next free pin and a quiet beep: it
    beeped = found), **Volume** (off / quiet / louder, quiet by default), **Button clicks** (off by
    default). It is heard rarely: a soft chord when a print is done, two low notes on an error, a short
    question when SpinSlicer waits for "Print?". Notes fade in and out, a second sound within 1.5 s is
    dropped, nothing repeats.
  - System: the printer at a glance: firmware version, Raspberry (link, temperature), network (IP, Wi-Fi),
    free space (SD, USB stick), prints made, projector hours, board (uptime, fps). Buttons: **Check for
    updates** (then **Update to …**, see below), **Update firmware** (only with a fitting one on a USB
    stick), reboot or shut down the Raspberry (all with confirmation).

**Updates over the air.** Settings → System → **Check for updates**: the Raspberry asks GitHub for the
latest release. If it is newer than the Raspberry's software or the board's firmware, the button turns
into **Update to 0.8.x**. Press, confirm: the Raspberry first writes the release's firmware to the board
(`esptool`), then updates itself (the release's `get.sh`, 2–5 minutes, no reboot) and says on the
screen how it went. Never during a print.

**The pins live on the board** (`board.h`). Your own build (Arduino IDE, arduino-cli) takes the pins from
`config.h` and saves them in the board's flash. A release build (made by GitHub with `-DSPIN_RELEASE=1`)
takes the pins the board saved, so a release over the air also fits a board wired differently, and
the pins stay the board's. A new board with nothing saved takes the release's pins. Only the app is
written (from 0x10000): settings and pins in the board's flash stay. Rewired? Fix `config.h` and flash
your own build from a computer.

**Firmware from a USB stick.** A `spinscreen*.bin` in the stick's top folder (your own build) is offered
as **Update firmware** when it fits the board: built for the same pins (the `SPINPINS …` string) or a
release build. The first firmware with these buttons (0.8.5) goes on from a computer, as before.

**Encoder** — clockwise moves down or increases a value. Click to select, double-click or hold for 0.8 s to go back. To stop printing, trigger Back twice within 3 s.

**Motor:** steps come from a 10 MHz hardware timer with a fractional period accumulator, so the
average speed is exact and every step is counted. The Raspberry asks for the angle (`POS`).

- `SpinScreen/`: the firmware, opens in the Arduino IDE (`SpinScreen.ino`)
- `SpinScreen/config.h`: the pins and hardware (the one setup), motor defaults
- `screens/`: **screenshots of every screen** (the light theme too: `screens_320x240_light.png`) (drawn by the real UI: `sim/shots.cpp` + `dev/make_shots.py`)
- `tools/flash.sh`: build and flash in one command · `tools/pi_test.py`: pretend to be the Raspberry from a PC
- `sim/`: the UI on a PC. `make virtual_esp`: a **virtual ESP32** in a window (the real UI, the encoder
  from the keyboard, motor, the link to SpinPi through a virtual serial port); `spinny_stress`: Spinny under lag for 20 minutes
- `SpinScreen/qrcodegen.*`: QR codes, Project Nayuki library (MIT)
- `gen/make_fonts.py`: Cyrillic fonts from [Onest](https://fonts.google.com/specimen/Onest) (SIL OFL)

## Wiring

| ST7789 2.4" screen | ESP32-S3 |
|---|---|
| GND | GND |
| VCC | **3V3** (not 5V) |
| SCL | 43 (TX) |
| SDA | 44 (RX) |
| RES | 1 |
| DC | 2 |
| CS | 3 |
| BLK | 4 |

| Rotary encoder | ESP32-S3 |
|---|---|
| GND | GND |
| VCC | **3V3** (not 5V: that would put more than 3.3 V on the ESP's inputs) |
| CLK | 13 |
| DT | 11 |
| SW | 12 |

TMC2209 motor driver: STEP → 5, DIR → 6, EN → 7, plus a common GND with the ESP32; the motor has its own 12–24 V supply.

**ESP32-C3 SuperMini + ILI9341 2.8"** (`LED → 3V3`, selected automatically when built for ESP32-C3):
screen SCL → 5, SDA → 6, RES → 7, DC → 8, CS → 9; encoder CLK → 0, DT → 1, SW → 3 (`VCC → 3V3`, `GND`);
TMC2209 STEP → 4, DIR → 10, EN → 21; buzzer → 20.

Buzzer (optional): a **passive** one (no generator of its own), + to any free pin, − to GND. The pin is
picked on the screen: Settings → Sound → Buzzer. Only pins the board's wiring does not use (and not USB
or strapping pins) are offered, so an update over the air leaves it alone.

To the Raspberry Pi: a USB cable that carries data (the board's USB-C to any Raspberry USB port).

Set `ENC_REVERSE` to 1 to reverse rotation. Use `ENC_EDGES 2` if two detents move one row.
The `ENC` command over USB shows what the board reads.

## Flashing

**Easiest: from the browser** (Windows, Mac, Linux): https://v0xeii.github.io/SpinPrinter/flasher/ in Chrome or Edge.

**One command** (board on USB, Arduino IDE 2 with the esp32 core installed): `bash SpinScreen/tools/flash.sh`

Or in the Arduino IDE: Boards Manager → **esp32** (Espressif) → Install; Board: **ESP32S3 Dev Module**;
**USB CDC On Boot: Enabled**; open `SpinScreen/SpinScreen.ino`, Upload. Not found: hold BOOT, press and
release RESET, release BOOT, Upload again.

## If the screen looks wrong

All of it is in `config.h`, then flash again:
- Nothing / white: the screen's wires, the BLK backlight, 3V3 power.
- Colours like a negative: `TFT_INVERT 0`.
- Red and blue swapped: `TFT_BGR 1`.
- Upside down: `TFT_ROTATION 3`.
- For stripes or corrupted pixels, check the clock with `TFT`. The wired display defaults to 10 MHz in `config.h`. Release builds keep the clock saved on the board. To change it, flash a local build with the correct pin assignments and check for `SPI=10MHz` in the reply.

## Smoothness

The UI keeps a **steady 60 fps** on an exact microsecond grid, and animation follows the frame
time, so there is no 16/17 ms shimmer. It drops to 30 fps only when everything is still, or settles
on a steady 30 if the board cannot draw 60. Drawing is cheap: fast inline math instead of library
calls, span-skipping shape fills, Spinny's body as one shape, `-O2` for the drawing code, and only
changed areas go to the screen (DMA). Measured in the Espressif QEMU: ~1.7–1.9 million instructions
per frame (v0.6: ~9.7–11.9 million). Real frame time on your board: Settings → System, the "Display" row.

## Spinny

A flexible chain of 15 joints: the head swims to a goal and the body follows, so he bends and turns
round through himself, facing you. He folds his legs at speed and paddles when still, his gills
breathe. He swims about his corner, follows the selected row, comes up for air, eats food, sinks
to the bottom and sleeps after a minute without keys, dashes about on "Done!" and startles on errors.

## Protocol with the Raspberry Pi (USB, 115200, text lines)

| Raspberry → ESP | does |
|---|---|
| `PING` | answers `PONG SpinScreen 0.8.10`; the Raspberry sends it every second |
| `RPM 9.5` · `SPIN 1/0` | speed in rpm · motor on/off (with a ramp) |
| `STATE PRINT/DONE/IDLE/ERROR text` · `PROG 42 80` | print state · progress 42 %, 80 s left |
| `MSG text` | Spinny says it in a bubble |
| `STATS` | for tuning: replies `STATS <fps> fps <work> ms <KB> KB draw <draw> ms scr <screen> page <page> sel <item>` |
| `KEY u` / `d` / `o` / `b` | press up / down / OK / back (tests from a PC) |
| `GET` | current settings |
| `POS` | answers `POS <angle°> <rpm> <at speed 0/1>` within ~1 ms |
| `ZERO` · `SETANGLE 12.5` | angle := 0 · angle := 12.5° |
| `TURNS 6` · `WAIT 30 warm` · `DROPS 2` | turns · waiting before light (spin/warm/dark) · dropped frames |
| `URL …` / `HOST …` / `NET …` · `FILE name` · `SYNC 12` | QR address, host, Wi-Fi · file · sync error ms |
| `FL BEGIN …` · `FL i …` · `FL END` | video list for the Print screen |
| `ASK turns seconds name` · `ASK END` | a print from SpinSlicer waits for a yes on the screen · the question is gone (expired or replaced) |
| `CAL offset vial` | centering and vial width (Projector menu) |
| `ENC` | what the encoder reads (wiring check) |
| `PINS` | answers `SPINPINS 43,44,… nvs` (pins in use; `nvs` = the board keeps them) and `SPINBUILD release/local` |
| `TFT` | repeats the `TFT boot` line with the display GPIOs, SPI speed and mode, brightness and PWM setup status at startup |
| `SYS ip=… wifi=% temp=°C sd=GB usb=GB prints=n proj=h hdmi=1/0` | for the System page and the wizard, every 10 s; `-` = unknown. None for 15 s while linked: the Raspberry runs an old SpinPi (the screen says so) |
| `FW version usb/release` · `FW -` | the Raspberry can put this firmware on · nothing to put on |
| `SHAPE BEGIN 56 56` · `SHAPE y hex` · `SHAPE END` · `SHAPE -` | the part's silhouette for the print screen (1 bit a pixel, 8 rows a line) · none |
| `FWUP` · `FWUP END` | the Raspberry starts writing the firmware ("Updating firmware…") · it is over |
| `UPD CHECKING` · `UPD STEP text` · `UPD NONE` · `UPD AVAIL 0.9.0` · `UPD ERR text` | the answer to "Check for updates": a spinner turns in the row meanwhile, `STEP` says what is going on |
| `UPD RUN pi` · `UPD IDLE` | the Raspberry updates itself ("Updating the Raspberry…") · a new SpinPi started |

At power-up the board prints `READY SpinScreen 0.8.10 st7789_240x320 320x240 encoder`. It appends `noscreen` if SPI setup or memory allocation failed.
On the next line, `TFT boot`, `PWM=ok` means the ESP32 configured backlight PWM. The board cannot tell whether the signal reached BLK or the panel received the SPI commands.

| ESP → Raspberry | when |
|---|---|
| `EV LIST` · `EV PRINT i turns correction% pause` | list opened · PRINT pressed |
| `EV RESULT under/ok/over` | answer to "How did it come out?" |
| `EV PATTERN name` · `EV OFFSET px` · `EV VIALW px` | Settings → Projector |
| `EV REBOOT` / `EV POWEROFF` · `EV FWUPDATE` · `EV UPDCHECK` · `EV UPDATE` · `EV STOP` | Settings → System · ← twice within 3 s on the print screen |
| `EV GO` / `EV NO` | the answer to "Print?" |
| `EV SPIN 1/0`, `EV RPM 9.5` | motor or speed changed on the screen |
