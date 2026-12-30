# Raspberry Pi side of the SpinSlicer CAL printer

[Русский](README.md) · **English**

The Raspberry Pi service accepts jobs from SpinSlicer, stores files and controls the projector.
On the printer page you can fit the projection to the vial, upload files and start a print.
During printing the page shows the time remaining, rotation speed and current turn.

```
 phone / PC ──Wi-Fi──► Raspberry Pi ──HDMI──► projector
                             │
                             └──USB cable──► ESP32-C3 (screen, encoder, motor)
```

**Frames by angle (since 0.5).** The ESP32 estimates vial angle from motor pulses.
The Raspberry Pi service sends the angle and speed to the [projector program](../projector/README.en.md)
about 20 times a second. It predicts the angle at the next refresh and switches to black once the
estimated angle covers the requested number of turns. The old way (mpv plays the video, the motor
is trimmed to follow it) is still there: `--engine mpv`.

> [Run the printer on a PC](../README.md#run-the-printer-on-a-pc) with `python3 dev/bench.py`.

## Install (once)

Step by step with pictures: [docs/INSTALL.md](../docs/INSTALL.md).

**Linux, one command on the computer** (card in the reader, from the `SpinPrinter` folder):
```
sudo bash controller/make_sd_card.sh
```
It finds the card, asks you to type "yes" and your Wi-Fi, wipes the card, writes Raspberry Pi OS Lite
64-bit, sets up SSH login with this computer's key and keeps the screen black. The Raspberry Pi installs
the printer service and projector player on first boot. This takes 10–20 minutes and needs internet.

**Any OS:**
1. **Raspberry Pi Imager** → your Raspberry model → **Raspberry Pi OS Lite (64-bit)** → settings: hostname
   **spinprinter**, a user and password, your Wi-Fi, **SSH on**. Write, put the card in the Raspberry, power on, wait 3 minutes.
2. Log in from the computer (Windows: PowerShell): `ssh user@spinprinter.local`
3. One command on the Raspberry (10–20 minutes, then it reboots; run again to update):
   ```
   curl -fsSL https://raw.githubusercontent.com/v0xeII/SpinPrinter/main/controller/get.sh | sudo bash
   ```
4. Connect the ESP32 (USB cable, see the [wiring diagram](../docs/wiring.svg)) and the
   projector (HDMI). The ESP screen → **Connect** shows the QR code with the address.

The Raspberry Pi needs internet access over Wi-Fi or Ethernet for installation and updates.
The ESP32 relays printer web and API requests over USB. It does not provide internet access to the Pi.

Connect the boards by USB. Under **Connect → Wi-Fi**, choose a 2.4 GHz network and enter the
password once. After the ESP32 gets an IP address, it connects the Raspberry Pi to the same
network. The Pi needs Wi-Fi, NetworkManager and the printer service. The ESP32 waits if the Pi
boots later. To retry, select the active network on the printer screen.

## Fit to vial

Install an **empty vial with no resin**. Open **Settings → Projector** on the
printer and select **Fit to vial**. The web panel offers it under **Projector**.
Align the bright lines with the vial edges.
The dashed line marks the midpoint. The controller calculates the width and offset when you save.
Use **Back** to leave without saving. The web panel also accepts `Esc`.
After five minutes without changes the controller blanks the projector and
keeps the previous calibration.

Start the other [projector checks](../firmware/README.en.md#projector) on the printer screen.
The web page shows the active mode. During the runout check the ESP32 firmware controls the motor.
Only one interface can control the projector at a time. Printing is unavailable during calibration.

After saving, load the updated profile in SpinSlicer. If an older `.spin` specifies a different
width, the printer shows a warning. **Slice the model again** using the new width. If only
the offset changed, the controller shifts the image by the difference between the current
offset and the one already applied to the file.

## Printing

- **SpinSlicer** discovers the printer over mDNS and sends a `.spin` file. The job waits up to
  10 minutes for confirmation on the printer. Install the vial with resin before confirming.
- **USB storage**. Plug the drive into the Raspberry Pi. The printer lists `.spin` and MP4
  files under **Print**. The service mounts the drive read-only.
- **Web page**. Open `http://spinprinter.local` or scan the QR code under **Connect**.
  Uploaded files appear on both the printer screen and the page. A print started from
  the page needs no confirmation on the board.

### The `.spin` file
One file per print: a plain stored (uncompressed) ZIP with `spin.json` (metadata), `video.mp4`,
`preview.png` and `slicer.json` (the format: [docs/ecosystem.ru.md](../docs/ecosystem.ru.md)).
The printer:
- checks `spin.json` (format, version) and the video's SHA-256; a broken file is refused on
  upload and shown with its error when it is on a stick;
- unpacks the video once into `/var/lib/spinprinter/spin/` (stick files too) and shows the preview on
  the page and in the print sheet;
- takes the turns and tolerance from `plan` (as before from the MP4 tag or `name.spin.json`), and
  `frames_per_rev`, `frame0_angle_deg` and `rotation` from `video`;
- if the video was sliced for the other turning direction than the vial really turns (printer
  profile → "The vial turns"), it plays the frames backwards: the part comes out right, not mirrored;
- warns when the file was sliced for another printer (`printer.profile_id`).

Plain videos, `name.spin.json` beside them and JSON in the MP4 tag keep working.

### Printer profile and print log
**Settings** shows the printer name, irradiance, contrast, vial geometry, glass index and
motor direction. The motor gear ratio follows the board settings. If another client edits
the same field, choose which value to keep before saving.
The projector reports its resolution and refresh rate. Fitting supplies the width and offset.
Before calibration, these fields are `null` in `GET /api/printer`. The profile lives in
`settings.json` and has a stable `id`.

The print log (`GET /api/history`) includes the plan, actual turns, resin, exposure and rating.
When the player reports `presented_frames`, that count covers the whole job. A missed display
refresh and an unseen source frame are different events. A frame skipped in one turn may
appear in the next. Restoring settings opens a draft for review and checks the file and setup.

**Files** updates after an upload from SpinSlicer. The live page keeps its source and search
text in the URL fragment. For `.spin` files, **View projections** samples up to 36 frames from
the first turn. The combined view displays the maximum sampled brightness at each pixel.
The section view combines sample rows at a chosen height. Neither view predicts curing.

### Exposure and speed

Under **Settings → Projector → Exposure**, use the rotary encoder to set 30–300% of the planned
exposure. The Raspberry Pi stores the value as `factor` in `settings.json`. For example, 105%
is stored as `1.05`. Exposure changes made when starting a file under **Print** or on the
web page apply only to that job.

The target light time is `60 × reference_revs / nominal_rpm × factor × resin_factor`.
A slicer plan supplies `reference_revs`. For a `.spin` without a dose calculation it comes
from `default_revs` (initially 5). A 15 rpm job then takes 20 s at 100%, 30 s at 150%
and 33 s if the resin also has a 1.10 multiplier. Only light time counts. Untagged video
files use manual turns and speed. Rating one leaves the exposure settings unchanged.

In angle mode, **Auto** picks a whole number of turns and can adjust the file's nominal speed
by up to 20% to match the target light time. Under **Print** on the printer screen you can
choose a file and set a manual speed for one job. Check the light time and deviation from the
plan before starting. The settings for that job leave the defaults unchanged.

Speed must stay within the motor range of 1–30 rpm and the projector limit. In angle mode the controller
calculates `min(30, 60 × Hz / frames_per_turn)` for each file and checks the resulting speed
after exposure adjustment. A speed above the limit blocks the print. With 360 frames per
turn and 60 Hz the limit is 10 rpm. At 4 rpm the job needs 24 frames per second, so each
frame stays on screen for two or three refreshes. If the limit is below 1 rpm, reduce the
number of frames per turn in the slicer.

SpinSlicer offers a nine-column exposure test for resin calibration. You can also rate the
result after printing. If the resin has an ID, the rating adjusts exposure for that resin.
Otherwise it changes the general setting.

### Synchronization and stopping

- The ESP32 estimates the angle from motor pulses. The projector program selects a frame
  for the predicted angle at the next refresh. It cannot detect a slipping vial or missed steps.
- The default warm-up is five minutes from HDMI connection. The vial spins in the dark
  before exposure to let the resin settle.
- If angle samples stop for one second, the projector program blanks the image. Loss of
  communication with the ESP32 or a speed error over 5% stops the print. If the Raspberry Pi
  stops responding, the board stops the motor.
- After sending a stop, the controller polls the board for speed. It retries the command
  if the link drops or the motor keeps running at the requested speed. While `GET /api/state`
  reports `motor_stopping:true`, Stop remains available and a new print must wait until
  the ESP32 reports zero speed.
- In the print log, `missed_vsync` counts missed display refreshes. A `dose_min` of zero
  means at least one of the loaded projections never appeared on screen.

You can stop a print from the web page or the printer screen.

## The System page on the screen and the board's firmware
Every 10 s the Raspberry sends the screen (Settings → System) its IP, Wi-Fi signal, CPU temperature,
free space on the card and the USB stick, the number of prints and the **projector hours**. The hours
count while HDMI sees the projector (many projectors keep the LED on even for a black picture) and
are kept in `/var/lib/spinprinter/settings.json` (`projector_s`). Nothing of this is sent during a print.

**Updates over the air** (the same page, "Check for updates" → "Update to …"): the Raspberry Pi asks GitHub
for the latest release (`github.com/<repo>/releases/latest`), downloads the release's board firmware to
`/var/lib/spinprinter/fw` and, if it fits the board, writes it with `esptool` (the app only, from 0x10000).
Then it starts the release's `get.sh` as a job of its own (`systemd-run --unit=spinprinter-update`,
`SPINPRINTER_NO_REBOOT=1`): the install restarts the `spinprinter` service, and the updated service says on the screen how it
went. Log: `/var/log/spinprinter-update.log`. State: `GET /api/state` → `update`. Needs the internet,
root (the service is root anyway) and `esptool` (`sudo apt install esptool`, `install.sh` does it).

**Update firmware** appears when the root of a USB stick contains a compatible image
(`firmware*.bin`, `board.ino.bin` or `board.ino.merged.bin`).
The `firmware` field in `GET /api/state` reports progress and errors.

## Troubleshooting

These commands assume a new installation. An offline update of an older card keeps
the existing service name and file paths.

- Logs: `journalctl -u spinprinter -f` · restart: `sudo systemctl restart spinprinter`
- Projector resolution: `--projector auto` (default; asks the HDMI) or e.g. `--projector 1280x800` in
  `/etc/systemd/system/spinprinter.service`, then `sudo systemctl daemon-reload && sudo systemctl restart spinprinter`.
- Can the Raspberry keep up: `sudo systemctl stop spinprinter && sudo /opt/spinprinter/player bench --rt --cpu 3; sudo systemctl start spinprinter`.

## For developers: HTTP API

| Request | Purpose |
|---|---|
| `PUT /api/files/<name>` | upload a `.spin` or a video (body = the file): `curl -T part.spin http://spinprinter.local/api/files/part.spin`. Answer `{"ok":true,"name":…,"info":…}`; a broken `.spin` → 400 `{"ok":false,"error":…}` |
| `GET /api/files` | the library (`id`: `lib/…` uploaded, `usb/…` on a stick): `format` (`spin`/`video`), frames, fps, rpm, `plan`, `plan_revs`, `tolerance_pct`, `rotation`, `frames_per_rev`, `frame0_angle_deg`, `reversed`, `other_printer`, `warnings`, `resin`, `preview`, `error` |
| `GET /api/pins` | Current board pin assignment and optional buzzer. An empty `pins` array means no confirmed layout. |
| `GET /api/frame?id=…&rev=…&sample=0` | Job preview. Send the file revision with a zero-based sample, `peak` or `section&row=0` (rows 0–119). Base64 field `gray` contains the image or sampled rows. HTTP 409 means unavailable. |
| `GET /api/thumb?id=…` | the picture (PNG from the `.spin` or a JPEG frame of the video) |
| `GET /api/printer` | printer profile: `id`, `name`, `projector` (`width`, `height`, `hz`, `irradiance_mw_cm2`, `contrast`), `vial` (`diameter_mm`, `wall_mm`, `n_glass`), `calibration` (`offset_px`, `center_offset_px`, `vial_width_px`), `motor` (`gear`, `direction`), `software.controller`, `software.firmware`; unknown = `null` |
| `POST /api/printer` `{"name":"Lab","vial_diameter_mm":25,"motor_dir":"cw_from_top"}` | edit the profile (also `irradiance_mw_cm2`, `contrast`, `vial_wall_mm`, `vial_n`, `motor_gear`; `null` = unknown) |
| `GET /api/history` | `{"printer_id":…,"factor":…,"prints":[…]}`: every print with `file`, `plan`, `plan_revs`, `revs`, `factor`, `exposure_pct`, `resin`, `result` (under / ok / over / null), `factor_after` |
| `POST /api/print` `{"id":"lib/print.mp4","revs":6,"factor":1.05,"per_job":true,"delay_s":3}` | Start printing at 105% exposure for this job only. Without `revs`, the controller calculates turns or uses the default. A speed above the limit returns `ok:false` and `error`. |
| `POST /api/print` `{"id":"lib/part.spin","confirm":true}` | Request confirmation on the board. The reply and `GET /api/state` include `request.state` with values `waiting_confirm`, `started`, `cancelled`, `expired` (10 minutes unanswered), `replaced` or `error`. A missing screen returns HTTP 409. |
| `POST /api/plan` `{"id":"lib/print.mp4","factor":1.05,"video_revs":1.5}` | Preview without saving. Optional fields include `revs` (whole turns to print) and `video_revs` (turns in the MP4, 0.01 to 100000). A `.spin` ignores `video_revs`. |
| `POST /api/revs` `{"id":"lib/print.mp4","revs":1.5}` | Store the MP4 turn count in the library. The video file stays unchanged. |
| `POST /api/result` `{"result":"under"}` | Rate the last print as `under`, `ok` or `over`. |
| `POST /api/settings` `{"factor":1.05,"warmup_min":5,"delay_s":3}` | Store the exposure default (`factor` from 0.3 to 3), warm-up in minutes and delay in seconds. All fields are optional. |
| `POST /api/stop` `{}` | Stop a print or manual rotation. A request in `waiting_confirm` becomes `cancelled` and a late confirmation cannot start it. |
| `POST /api/request/cancel` `{}` | Cancel a pending request only. Returns `{"ok":false}` if none is pending. |
| `POST /api/motor` `{"on":true,"rpm":4.0}` | Test rotation outside a print. |
| `POST /api/fit` | Fit the projection to the vial edges. See the actions below. |
| `POST /api/projector` `{"pattern":"black"}` | Blank the projector and end fitting without saving. Outside fitting, `white`, `grid`, `focus`, `circle`, `center` and `vial` are also available. |
| `POST /api/calibration` `{"offset_px":12,"vial_px":400}` | Direct calibration for older clients. Unavailable during fitting and printing. |
| `GET /api/state`, `GET /api/events` | State snapshot or SSE stream. During fitting `pattern` is `"fit"` and `fit` identifies the owner (`"web"` or `"screen"`). Otherwise `fit` is `null`. The `optics` field identifies the active check (`focus`, `center`, `collimation` or `runout`) or is `null`. |

### Exposure default and individual jobs

The web page sends `"per_job":true` in `POST /api/print`. The `factor` in that request applies
once, including when `"confirm":true`. For compatibility with older clients, a print request
without `per_job` saves the supplied factor as the new default. The flag only affects exposure.
At automatic speed the controller still remembers the delay before exposure and, for videos
without a plan, the turn count.

Read the default from `GET /api/printer` → `exposure.factor` and change it with `POST /api/settings`.
Changing `factor` returns HTTP 409 during a print, a pending confirmation, fitting, a Wi-Fi
connection attempt or a software update.

### `POST /api/plan` response

In angle mode, `rpm` alone requests a suggested turn count for a planned file. When starting
at a manual speed, send `rpm` and the reviewed `revs` together. Pass the returned `revision`
and `plan_id` back to `POST /api/print` to reject a stale file or setup. For profile edits,
send the `revision` from `GET /api/printer` with only the changed fields. A stale revision
returns HTTP 409. These checks are optional for older clients.

The response includes `revs`, `rpm`, `time_s`, `cadence_ok`, `warnings` and, for files with
an exposure plan, `dose_dev_pct`. In angle mode `max_rpm` sets the speed limit for the file.
In `mpv` mode it is `null`. When `cadence_ok` is `false`, individual frames may stay on screen
for different durations. For calibrated jobs, `vial_fit` reports the source and output
rectangles, whether the source width is known and whether scaling is needed. The player
checks every frame before exposure. A missing width permits only native HDMI size and
1:1 playback within the calibrated bounds. The legacy `vial_mismatch` flag stays false
for resolved plans. The controller rejects an incompatible plan before starting the job.

`effective_pct` is the target relative to the reference time. On feedback, `POST /api/result`
returns the new `effective_pct` and the global `base_pct`. Legacy clients still receive
`factor_pct`, the signed adjustment relative to 100% for the factor that changed.

### Fitting with `POST /api/fit`

Send JSON with `Content-Type: application/json` for each action. These examples use a
1280-pixel frame.

| Request body | Result |
|---|---|
| `{"action":"start"}` | Begin fitting or resume after reloading the page. A sample response is `{"ok":true,"fit":{"width":1280,"left":440,"right":840}}`. |
| `{"action":"preview","left":430,"right":850}` | Preview without saving. Returns the updated `fit` object. |
| `{"action":"save","left":430,"right":850}` | Save both bounds and blank the projector. Returns `{"ok":true,"fit":null}`. |
| `{"action":"cancel"}` | Blank the projector without saving. Returns `{"ok":true,"fit":null}`. |

Both bounds are integers in pixels. The interval `[left, right)` includes the left edge and
excludes the right. It requires `0 <= left`, `right <= width` and `right - left >= 20`.
To save, SpinSlicer requires a width of 128 to 3840 pixels and an offset within ±2000 pixels.
Outside those limits, the controller returns `ok:false`, `code:"fit_range"` and `error`.
Fitting stays open for adjustment. A print or pending confirmation blocks a new fitting session.

### Access and printer discovery

The page and API require no password. Anyone who can reach the printer over the network can control it.

**mDNS:** the printer announces itself as `_spinprinter._tcp` (port 80) with TXT `name`, `id`, `api=1`,
`path=/api/printer`. `server.py` writes the service file `/etc/avahi/services/spinprinter.service`
itself (the installer puts a first copy there). From a PC: `avahi-browse -rt _spinprinter._tcp`.

**Tests without a Raspberry:** `python -m unittest discover tests` (Windows, Mac, Linux; no ESP, no ffmpeg needed).

`fake_esp.py` pretends to be the ESP32; better is the [virtual ESP32](../firmware/sim/virtual_esp.cpp), the real screen UI in a window.
