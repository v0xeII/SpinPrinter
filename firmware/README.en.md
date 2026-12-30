# Display and motor firmware

Firmware: 0.9.0

[Русский](README.md) · **English**

The firmware supports an **ESP32-C3 SuperMini**, a **2.8″ ILI9341 240×320** display in
landscape orientation, a five-pin rotary encoder with a push button and a **TMC2209** motor
driver. The board connects to the Raspberry Pi over USB. [config.h](board/config.h) defines
the pin assignments and motor defaults.

## Interface

The board opens the main menu at startup. The top bar shows the Raspberry Pi connection,
projector HDMI status and rotation speed. **Connect** displays a QR code for the printer page.
Under **Wi-Fi**, select one 2.4 GHz network for both boards. The ESP32 scans even when the Pi
is offline. The password field masks printable ASCII input.

[Screens in English](screens/screens_320x240_en.png) · [In Russian](screens/screens_320x240.png) · [Light theme](screens/screens_320x240_light.png)

### Printing

**Print** lists both USB files and uploads. The controller sends pages of 12 files.
Older controllers send up to 32 files. A SpinSlicer start request expires after 10 minutes.

- **Frames** previews up to 36 projections from the first turn of a `.spin` file. The combined
  view takes the brightest sample at each pixel. Guides use the saved vial bounds. Preview
  leaves the motor and projector off and does not measure dose.
- **Exposure** sets the percentage for one job. For a `.spin` without a calculated dose,
  the display shows the reference time at 100%. It uses the default turns (initially five)
  at the file's nominal speed. A separate target includes any resin adjustment.
- **Turns** sets the number of full vial rotations. Changing exposure recalculates the turn
  count. **Dark spin-up** is separate from exposure.
- **Speed** is available when the projector selects frames by angle. In Auto mode, the
  controller can vary vial speed by up to 20% from the video's nominal rpm to match the target light time
  over whole turns. A manual speed applies only to the current job.
- **Light time** shows how long the selected speed and turns will take. For example, 5 turns
  at 10 rpm take 30 seconds. The screen shows any difference from the target and blocks
  printing above the speed limit for the file.

During printing the time remaining updates in place. The screen also shows a progress bar,
speed and turn number. A second page shows the job settings. The result screen reports
incomplete frame coverage when the player supplies counts. The rating is optional.

**Print history** shows up to eight recent jobs. Restoring settings opens the setup page
for review. Starting the job still requires confirmation.

### Settings

- **Motor**. Test rotation, speed, direction, acceleration, microsteps, steps per turn, gear
  ratio, a single-turn test and angle reset.
- **Projector**. Focus, vial fitting, collimation, vial runout and default exposure.
- **Display & input**. Theme, language, encoder direction and double click.
- **Sound**. Volume and button clicks for the optional buzzer.
- **System**. Firmware version, board pinout, Raspberry Pi status, available storage, print
  count, projector hours, board statistics, updates, restart and shutdown.

### Projector

Open **Settings → Projector**. Use a projection screen or an empty vial without resin.

1. **Focus**. The grid contains horizontal and vertical lines of different widths.
   Check how clearly the fine lines resolve at the centre and edges.
2. **Fit to vial**. Align the left and right lines with the edges of the vial and choose
   **Save**. The controller calculates the width and midpoint. **Recall** offers up to three
   previous alignments for that resolution. **Back** closes fitting without saving.
3. **Collimation**. Compare the width and height of the marked frame in two planes. Move
   the screen along the beam while keeping the screen angle and projector scale unchanged.
4. **Vial runout**. Two fixed lines show the saved bounds. Select **One turn** and watch
   whether the vial edges move relative to the lines. The board uses the configured motor
   speed, capped at 4 rpm. **Stop** or **Back** stops the motor during rotation. You can
   repeat the turn once the vial has stopped.

**Back** blanks the target on exit. The target times out after 300 seconds. Printing is
unavailable during a check. The **Projector** tab of the web panel includes fitting, exposure,
warm-up, irradiance, contrast and vial properties. **Save profile** applies only the edits to
optics and the vial. The printer name and rotation direction are saved separately in **Settings**.

Under **Settings → Projector → Exposure**, use the rotary encoder to set 30–300% of the planned
exposure. The Pi stores this default. With a 20 s reference and a 150% setting, the target
is 30 s. If an underexposure rating sets the resin multiplier to 1.10, the next target
is 165% (33 s). The global setting stays at 150%. Without a resin ID the rating changes
the global setting.

## Updates

**Check for updates** under System queries the latest GitHub release. After confirmation,
the Raspberry Pi installs the firmware using `esptool` and updates its own software using
`get.sh`. Updates are unavailable during a print.

**The pins live on the board** (`board.h`). Your own build (Arduino IDE, arduino-cli) takes the pins from
`config.h` and saves them in the board's flash. A release build (made by GitHub with `-DSPIN_RELEASE=1`)
takes the pins the board saved, so a release over the air also fits a board wired differently, and
the pins stay the board's. A new board with nothing saved takes the release's pins. Only the app is
written (from 0x10000): settings and pins in the board's flash stay. Rewired? Fix `config.h` and flash
your own build from a computer.

**Firmware from a USB stick.** Put a release image (`firmware*.bin`) or a local build
(`board.ino.bin` or `board.ino.merged.bin`) in the root of the stick. **Update firmware**
appears for compatible images. The Raspberry Pi checks the `SPINPINS` string for local builds.

## Source and simulator

- Open [board/board.ino](board/board.ino) in the Arduino IDE. [board/ui.cpp](board/ui.cpp)
  implements the menus and display protocol. [board/motor.cpp](board/motor.cpp) drives the motor.
- In [sim/](sim/), `make virtual_esp` builds the simulator with a virtual serial port for the
  controller. [shots.cpp](sim/shots.cpp) and [make_shots.py](../dev/make_shots.py) generate the
  screenshots in [screens/](screens/).
- [tools/pi_test.py](tools/pi_test.py) emulates the Raspberry Pi to test the board connection.
- `board/qrcodegen.*` contains the Project Nayuki library (MIT). [gen/make_fonts.py](gen/make_fonts.py)
  generates Cyrillic fonts from [Onest](https://fonts.google.com/specimen/Onest) (SIL OFL).
  From `firmware`, run `python gen/make_fonts.py Onest[wght].ttf board/fonts.h`.

## Wiring

The ESP32-C3 SuperMini supports two wiring options for the 2.8″ ILI9341.
Connect VCC and LED to **3V3** and GND to GND.

| Display wiring | GPIO 5 | GPIO 6 | GPIO 7 | GPIO 8 | GPIO 9 |
|---|---|---|---|---|---|
| [Standard](https://v0xeii.github.io/SpinPrinter/flasher/?screen=standard) | SCK | MOSI | RESET | DC | CS |
| [Ribbon cable](https://v0xeii.github.io/SpinPrinter/flasher/?screen=ribbon) | CS | RESET | DC | MOSI | SCK |

Select the wiring in the flasher and leave **Erase device** unchecked.
The board saves the new order on startup. Boards using other GPIO numbers
keep their existing configuration. For future updates, choose “Keep current wiring”.
With the ribbon profile the USB command `TFT` reports `SCL=9 SDA=8 RES=6 DC=7 CS=5`.

| Signal | Standard | Ribbon cable |
|---|---|---|
| Button SW | GPIO3 | GPIO4 |
| DT | GPIO1 | GPIO3 |
| CLK | GPIO0 | GPIO2 |
| Driver STEP | GPIO4 | GPIO0 |

In the ribbon profile the encoder connector runs down the right side from GND in the order **GND, 3V3, SW, DT, CLK**. STEP is at the bottom right. Before switching profiles, disconnect USB and motor power and unplug the encoder. Reconnect it with power off after flashing.

### Display synchronization

With the ribbon profile and STEP on GPIO0, you can add one wire. Disconnect USB and
printer power first. Connect **SDO (MISO)** on the display to **GPIO1**, second from
the bottom on the right with USB-C at the top. **T_DO** belongs to the touch controller.
Modules with an exposed **TE** pad can use it in place of SDO. Use only one signal.
Standard wiring uses GPIO1 for the encoder. Leave the extra wire out if a buzzer or
another device uses the pin.

Under **Settings → System → Board pins**, **SDO** or **TE** next to GPIO1 indicates
a detected signal. The USB command `TFT` reports the boot mode. With no signal the
timer takes over (`sync=timer`). The display reports the current scan line over SDO
using [ILI9341 command 45h](https://robu-prod-media.s3.ap-south-1.amazonaws.com/uploads/2018/02/ILI9341_v1.11.pdf#page=140). Large updates can still span multiple refreshes.

Power the encoder from 3V3 and GND. Connect TMC2209 DIR to GPIO10, EN to GPIO21, VIO to 3V3 and GND to the shared ground. VM needs a separate 12–24 V supply.

Buzzer (optional): a **passive** 3 V buzzer, `+` → GPIO **20**, `−` → GND.

To the Raspberry Pi: a USB cable that carries data (the board's USB-C to any Raspberry USB port).

Set `ENC_REVERSE` to 1 to reverse rotation. Use `ENC_EDGES 2` if two detents move one row.
The `ENC` command over USB shows what the board reads.

## Flashing

**Easiest: from the browser** (Windows, Mac, Linux): https://v0xeii.github.io/SpinPrinter/flasher/ in Chrome or Edge.

**One command** (board on USB, Arduino IDE 2 with the esp32 core installed): `bash firmware/tools/flash.sh`

Or in the Arduino IDE: Boards Manager → **esp32** (Espressif) → Install; Board: **ESP32C3 Dev Module** (`Flash Mode: DIO`);
**USB CDC On Boot: Enabled**; open `board/board.ino`, Upload. Not found: hold BOOT, press and
release RESET, release BOOT, Upload again.

## If the screen looks wrong

All of it is in `config.h`, then flash again:
- Nothing / white: the screen's wires, the BLK backlight, 3V3 power.
- Colours like a negative: `TFT_INVERT 0`.
- Red and blue swapped: `TFT_BGR 1`.
- Upside down: `TFT_ROTATION 3`.
- For stripes or corrupted pixels, check the clock with `TFT`. The default in `config.h` is 40 MHz. Changing the pin order preserves the saved clock speed.

## Rotation and projection

A 10 MHz hardware timer generates `STEP` pulses independently of the menu. The board calculates
the vial angle from the pulse count, microstep setting and gear ratio. The panel encoder controls
the menu. There is no shaft sensor, so `POS` cannot detect missed motor steps or a slipping vial.

The Raspberry Pi polls `POS`. In angle mode, the [projector program](../projector/README.en.md)
predicts the angle at the next refresh and selects the corresponding projection. `SYNC` reports
the difference between the prediction and board samples in milliseconds. It does not measure
the projector's optical latency.

The ESP32 display refreshes independently of the projector. The first changed area waits
for the panel's frame boundary. Three missed signals switch the driver to a 60 Hz timer.
The UI uses half rate when still or under sustained load. DMA sends changed areas and an
occasional repair band.

## Protocol with the Raspberry Pi (USB, 115200, text lines)

In USB messages, `<board>` stands for the board identifier and `<version>` for the firmware version.
At startup the board sends `READY <board> <version> ili9341_240x320 320x240 encoder`.
The `noscreen` suffix indicates an SPI setup or memory allocation failure. On the `TFT boot`
line, `PWM=ok` confirms PWM setup on the board. With LED wired to 3V3 the backlight stays on.

### Files and print requests

| Direction | Command | Meaning |
|---|---|---|
| ESP → Pi | `EV LIST` | Request the file list. |
| ESP → Pi | `EV LIST offset`, `EV RECENT` | With `ui=2` in `SYS`, request a page or recent jobs. |
| Pi → ESP | `FL BEGIN n delta delay turns angle total offset token recent` | Extended list. The next list supersedes this token. `recent=1` identifies history. |
| Pi → ESP | `FL REC i number date verdict turns rpm pct delay seconds reason [shown total]` | Job record before its file row. Nonzero `reason` means view only. |
| Pi → ESP | `FL VIEWS i frames` | Previewable frames per turn. |
| ESP → Pi | `EV VIEW token i ticket sample` | Zero-based sample or `peak` for combined view. |
| Pi → ESP | `VIEW ticket BEGIN left right [side]`, `VIEW ticket index hex`, `VIEW ticket END` | 96×60 thumbnail in 45 chunks of 4-bit pixels. Failure returns `VIEW ticket ERROR`. |
| Pi → ESP | `FL END token` | End of this page. |
| ESP → Pi | `EV RUN token i turns pct delay auto end` | Start with an absolute exposure percentage. An explicit rpm may replace `auto`. |
| Pi → ESP | `FL BEGIN n delta delay turns angle total` | File count in this batch, rounded exposure change, default delay and turns, angle mode (1/0) and total file count. |
| Pi → ESP | `FL i rpm usb plan tolerance rev_s cadence_ok name` | Zero-based index, source rpm, USB flag, planned turns adjusted for resin, tolerance in %, seconds per turn, even cadence (1/0) and name. |
| Pi → ESP | `FL SPEED i max_rpm` | Speed limit sent after the file row in angle mode. |
| Pi → ESP | `FL FIT i 1` · `FL FIT i 2` | Scaled to the vial or verified at 1:1 with unknown source width. |
| Pi → ESP | `FL BASE i turns` | Reference turns at 100% for a `.spin` without a dose calculation. |
| Pi → ESP | `FL RESIN i factor` | Display multiplier. The `FL` turn count already includes it. |
| Pi → ESP | `FL RESLICE i` | Warning from older services. |
| Pi → ESP | `FL EXPOSURE pct` | Precise exposure default before `FL END`. This line also signals support for `EV PRINT_JOB`. |
| Pi → ESP | `FL END` | End of list. |
| ESP → Pi | `EV PRINT_JOB i turns delta delay` | Automatic speed. Exposure applies only to this job. |
| ESP → Pi | `EV PRINT_RPM i turns delta delay rpm` | Manual speed in angle mode. Exposure and speed apply only to this job. |
| ESP → Pi | `EV PRINT i turns delta delay` | Legacy command. Starts a print and changes the exposure default. |
| Pi → ESP | `ASK turns seconds name` · `ASKW text` · `ASK END` | SpinSlicer confirmation request, up to two warnings, dismissal. |
| ESP → Pi | `EV GO` · `EV NO` | Accept or decline. |
| ESP → Pi | `EV STOP` | Confirmed print stop. |
| ESP → Pi | `EV RESULT under/ok/over [number]` | Print rating. Skipping the rating sends no event. |

`EV RUN` carries an absolute percentage. For example, `EV RUN 52 0 5 103.25 3.0 auto end`
requests a 103.25% exposure. Legacy commands send the difference from 100% as in
`EV PRINT_JOB 0 5 3.25 3`.

`turns` counts whole rotations and `delay` is in seconds. A `plan` or `tolerance` of `-1` means
that value is missing. When `rpm = 0` the file cannot print and `name` includes the reason.

The controller rounds `max_rpm = min(30, 60 × Hz / frames_per_turn)` down to four decimal places.
A limit below 1 rpm leaves no usable speed. The controller checks the job again at startup.

### Exposure default

| Direction | Command | Meaning |
|---|---|---|
| ESP → Pi | `EV EXPOSURE GET` | Read the default from the Raspberry Pi. |
| Pi → ESP | `EXPOSURE pct` | Current value. The controller also sends this after a change to the default. |
| ESP → Pi | `EV EXPOSURE SET pct` | Store a percentage from 30 to 300 inclusive. Use a decimal point. |
| Pi → ESP | `EXPOSURE SAVED pct` | Write confirmation with the stored value. |
| Pi → ESP | `EXPOSURE ERROR` | Invalid value, printer busy or write failed. |

### Projector checks

| Direction | Command | Meaning |
|---|---|---|
| ESP → Pi | `EV OPTICS START mode` | Display one target. Valid modes are `focus`, `center`, `collimation` and `runout`. |
| Pi → ESP | `OPTICS START mode` · `OPTICS ERROR` | Confirm the mode or report an error. |
| ESP → Pi | `EV OPTICS STOP` | Blank the target. |
| Pi → ESP | `OPTICS END` | The check ended or timed out. |

In `runout` mode, the ESP32 firmware controls the motor. The `EV OPTICS START runout`
command only displays the target. Vial fitting uses the separate `FIT` protocol.

### Fit to vial

| Direction | Command | Meaning |
|---|---|---|
| ESP → Pi | `EV FIT START` | Request fitting from the printer screen. |
| Pi → ESP | `VIAL width left right dd.mm hh:mm` | Previous bounds at the current display width. |
| Pi → ESP | `FIT width left right` | Projector frame width and current bounds. |
| ESP → Pi | `EV FIT PREVIEW left right` | Preview without saving. |
| ESP → Pi | `EV FIT SAVE left right` | Save both bounds together. |
| Pi → ESP | `FIT SAVED` | Profile updated and projector blanked. |
| Pi → ESP | `FIT RANGE` | Outside SpinSlicer limits. The editor stays open. |
| ESP → Pi | `EV FIT CANCEL` | Cancel without saving. |
| Pi → ESP | `FIT END` | Cancelled, projector blanked or timed out. |
| Pi → ESP | `FIT ERROR` | Fitting unavailable or interrupted by an error. |
| Pi → ESP | `CAL offset vial` | Notification for older boards. Current firmware reads the bounds from `FIT` and ignores `CAL`. |

The bounds span `[left, right)` in a projector frame of `width` pixels. A preview needs a span
of at least 20 pixels. Saving requires `vial_px = right - left` between 128 and 3840 and
`offset_px = left - (width - vial_px) // 2` within ±2000. Integer division rounds down to match
SpinSlicer placement for odd widths.

### Wi-Fi

The ESP32 supports open and WPA2/WPA3 Personal networks.
Once it gets an IP, it saves the profile in NVS without additional encryption. A failed attempt restores the last working profile.

Open **Connect → Wi-Fi** on the printer, choose a 2.4 GHz network and enter the password once.
After the ESP32 gets an IP address, it asks the Pi to find the same network. The ESP32 sends
the key over USB only if the name and security mode match and the Pi is not already connected.
The Pi saves the profile after getting an IP. Use a trusted network because the printer page
has no password.

The Pi needs Wi-Fi, NetworkManager and printer service 0.8.12 or later. If the service starts
later, the ESP32 waits for it. To retry after an error or ESP32 restart, select the active
network on the screen. The ESP32 can reuse the saved key. For SSH, enable the SSH server on
the Pi and use the Pi address under **Connect**.

When both boards are offline, open **Connect** and scan the QR code to join the printer's
`Spin-…` access point. Stay on that network even if your phone warns that it has no internet.
A second code appears on the display. Scan it to open the [printer page](http://192.168.4.1/).

With the Pi service connected over USB, you can upload jobs and monitor prints without a router.
Without the Pi service, only Wi-Fi setup for the ESP32 is available.

Choose **Connect to Wi-Fi** on the printer page to join your home network. Once the ESP32
connects, the access point shuts down. Rejoin your home network on the phone and scan the
new code under **Connect**.

Setup through the access point page connects the ESP32 only. To connect both boards,
select the same network under **Connect → Wi-Fi** on the printer screen.

**System → Check for updates** installs both components without SSH if the Pi has internet access.
An installed 0.8.12 or 0.8.13 service can also be [updated offline via microSD](../docs/OFFLINE_UPDATE.ru.md).

With 0.8.13 or later on both boards the ESP32 sends `WEB?` over USB. After `WEB READY` it
listens on port 80 and uses its own IP for the QR code. Up to three clients can reach the Pi's
printer page and API. Frames carry data as `WEB id seq hex`, acknowledge it as `WEB id seq -`
and close with `WEB id 0 -`. On the home network, the ESP32 closes the port when the Pi stops responding.
The Pi handles `spinprinter.local` and needs its own internet connection for updates.

In access point mode the ESP32 serves the page and handles `/api/wifi` locally.
It forwards the other API requests over USB. After editing `controller/web/index.html`,
run `python firmware/tools/embed_web.py` from the project root and rebuild the firmware.

The ESP32 checks the selected network on the Pi via USB.

| Direction | Command | Meaning |
|---|---|---|
| ESP → Pi | `EV WIFI SCAN [ssid_hex]` | With `wscan=1` in `SYS`, the ESP32 sends the hex-encoded UTF-8 network name to search the entire scan. Without a name, the Pi returns up to 16 networks. |
| Pi → ESP | `WIFI BEGIN` · `WIFI AP i signal mode active ssid` · `WIFI END` | Signal in percent. Mode 0 is open, 1 WPA Personal, 2 unsupported and 3 SAE. |
| ESP → Pi | `EV WIFI JOIN i hex` | Index from the last scan. Hex-encoded password or `-` for open networks. This message is sensitive and excluded from logs. |
| Pi → ESP | `WIFI OK ip` · `WIFI ERROR code` | New IPv4 address or failure code. The Pi refreshes `URL` and `NET` on success. |

### Motor and print status

| Direction | Command | Meaning |
|---|---|---|
| Pi → ESP | `RPM 9.5000` · `SPIN 1/0` | Target rpm and motor start or stop. |
| Pi → ESP | `POS` | Reply `POS angle_deg rpm at_speed`. The `at_speed` flag is 0 or 1. |
| Pi → ESP | `ZERO` · `SETANGLE 12.5` | Reset or set the angle reference in degrees. Replies `ZEROED` or `ANGLE`. |
| Pi → ESP | `MDIR cw/ccw` | Vial direction as seen from above. |
| ESP → Pi | `EV SPIN 1/0` · `EV RPM 9.5` | Changes on the Motor page. |
| ESP → Pi | `EV CFG DIR 0 GEAR 1.0000` | Direction inversion and gear ratio. |
| Pi → ESP | `STATE PRINT` · `STATE DONE` · `STATE IDLE` · `STATE ERROR text` | Print state or error message. |
| Pi → ESP | `STATE DONE number [shown total]` | Job number. Where available, `shown` counts distinct frames seen at least once over the entire print. |
| Pi → ESP | `TURNS turns seconds pct delay frames rpm`, `WAIT 0 frames decoded` | Job settings and progress while preparing the first turn. `pct` includes the resin multiplier and is zero for unplanned movies. |
| Pi → ESP | `PROG percent left turn`, `DROPS count HDMI` | Current turn and missed display refreshes. |
| Pi → ESP | `FILE name` · `TURNS 6` · `WAIT 30 warm` | Name, turns, seconds until light and phase (`spin`, `warm`, `dark`). |
| Pi → ESP | `PROG 42 80` | 42% complete, 80 seconds left. |
| Pi → ESP | `SYNC 12` · `DROPS 2` | In angle mode, smoothed prediction error in ms and missed display refreshes. In mpv mode, sync error and dropped video frames. |
| Pi → ESP | `SHAPE BEGIN 56 56` · `SHAPE y hex` · `SHAPE END` · `SHAPE -` | Part silhouette, 1 bit per pixel, 8 rows per message. `SHAPE -` clears the image. |

### Connection, diagnostics and updates

| Direction | Command | Meaning |
|---|---|---|
| Pi → ESP | `PING` | Reply `PONG <board> <version>`. |
| Pi → ESP | `GET` | Settings in `CFG RPM … SPIN … DIR … MICRO … STEPS … GEAR … ACCEL … LANG …`. |
| Pi → ESP | `MSG text` | Brief notification. |
| Pi → ESP | `URL …` · `HOST …` · `NET …` | QR address, host name and Wi-Fi network. |
| Pi → ESP | `SYS ip=… wifi=… temp=… sd=… usb=… prints=… proj=… hdmi=…` | System status, `-` for unknown values. |
| Pi → ESP | `ENC` · `TFT` | Encoder state and a repeat of `TFT boot`. |
| Pi → ESP | `PINS` | Replies `SPINPINS pins nvs` and `SPINBUILD release/local/profile`. The `nvs` flag indicates stored pins. |
| Pi → ESP | `STATS` | Reply `STATS 30.0 fps 8.00 ms 1.0 KB draw 6.00 ms scr 1 page 0 sel 0`. |
| Pi → ESP | `KEY u/d/o/b` | Navigation test from a computer. |
| Pi → ESP | `FW version usb/release` · `FW -` | Available firmware or no compatible version. |
| Pi → ESP | `FWUP` · `FWUP END` | Firmware flashing started and finished. |
| Pi → ESP | `UPD CHECKING` · `UPD STEP text` · `UPD NONE` · `UPD AVAIL version` · `UPD ERR text` | Checking, progress, up to date, available version or error. |
| Pi → ESP | `UPD RUN pi` · `UPD IDLE` | Raspberry Pi update started and new version running. |
| ESP → Pi | `EV UPDCHECK` · `EV UPDATE` · `EV FWUPDATE` | Check releases, install a release or flash from USB storage. |
| ESP → Pi | `EV REBOOT` · `EV POWEROFF` | Restart or shut down the Raspberry Pi. |
