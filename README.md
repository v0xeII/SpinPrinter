<h1 align="center">SpinPrinter</h1>

<p align="center">
  An open-source printer for tomographic volumetric 3D printing (CAL / VAM).
</p>

<p align="center">
  <a href="README.ru.md"><img src="https://raw.githubusercontent.com/redbluecarrot/SpinSlicer/main/assets/lang-ru.svg" alt="Русский" height="36"></a>
</p>

<p align="center">
  <a href="https://github.com/v0xeII/SpinPrinter/releases/latest"><img src="https://img.shields.io/github/v/release/v0xeII/SpinPrinter?color=ff8db5&label=release" alt="Latest release"></a>
  <img src="https://img.shields.io/badge/platform-Raspberry%20Pi%20%7C%20ESP32--C3-ff8db5" alt="Raspberry Pi and ESP32-C3">
  <a href="https://github.com/v0xeII/SpinPrinter/stargazers"><img src="https://img.shields.io/github/stars/v0xeII/SpinPrinter?style=social" alt="GitHub stars"></a>
</p>

<p align="center">
  <img src="docs/demo.gif" alt="the printer at work: the printer's screen and the projector image during a print" width="900">
</p>

<p align="center">
  <a href="docs/INSTALL.md"><b>Installation</b></a> ·
  <a href="https://v0xeii.github.io/SpinPrinter/flasher/"><b>Flasher</b></a> ·
  <a href="https://github.com/redbluecarrot/SpinSlicer"><b>SpinSlicer</b></a>
</p>

A projector exposes the resin from different angles as the vial turns. The light adds up inside
the vial and the part cures throughout its volume in one exposure. Prepare the model in
[SpinSlicer](https://github.com/redbluecarrot/SpinSlicer) and send it to the printer over Wi-Fi.

## What the printer is made of

| part | what it does |
|---|---|
| **ESP32 board** | Runs the menu on the screen, reads the rotary encoder and drives the motor that turns the vial. |
| **Raspberry Pi** + **projector** | Store print jobs, expose the resin and provide the printer's web interface. |
| **SpinSlicer** on a computer | turns a model into a `.spin` print file and sends it to the printer |

Supported 64-bit Raspberry Pi models include the 3, 3B+, 4, 400, 5 and Zero 2 W. The control board uses an
ESP32-C3 SuperMini with a 2.8" ILI9341 screen (240×320, `LED → 3V3`),
a 5-pin rotary encoder with a push button, a TMC2209
motor driver, and a USB cable to the Raspberry Pi.

## Getting started

See the **[installation guide](docs/INSTALL.md)** for Windows, macOS and Linux.

1. **The board.** Plug it into your computer and open the
   **[flasher page](https://v0xeii.github.io/SpinPrinter/flasher/)** in Chrome or Edge.
   Select "Flash the board". The screen is ready after flashing.
2. **Raspberry Pi.** Write Raspberry Pi OS Lite to a card with Raspberry Pi Imager. Connect the Pi
   to the internet over Wi-Fi or Ethernet and run the installation command from the guide.
3. Connect the board to the Pi over USB and the projector over HDMI. Switch on the printer
   and wait for the screen to connect to the Pi.

Connect the boards by USB. Under **Connect → Wi-Fi**, choose a 2.4 GHz network and enter the
password once. After the ESP32 gets an IP address, it connects the Raspberry Pi to the same
network. The Pi needs Wi-Fi, NetworkManager and the printer service. The ESP32 waits if the Pi
boots later. To retry, select the active network on the printer screen.

When offline, open **Connect**. Scan the first QR code to join the printer’s access point.
Scan the next code to open the usual printer page with a **Connect to Wi-Fi** button.

[Wi-Fi setup](docs/INSTALL.md#4-connect-to-the-network) · [Offline Pi update (Russian)](docs/OFFLINE_UPDATE.ru.md)

## Printing

1. Install an **empty vial**. Open **Settings → Projector** on the printer
   and select **Fit to vial**. Align the bright lines with the vial edges and select **Save**.
   The web panel offers fitting under **Projector**. Start the other [optical checks](firmware/README.en.md#projector)
   on the printer screen.
2. Load the printer profile in **SpinSlicer → Settings → Printer** for new jobs. The default
   angle player fits existing `.spin` files to the saved edges if the file records the original
   vial width. Without it, the player checks the frames at their original size. If the light
   would extend outside the vial, it stops before exposure. Re-slice that job with the new profile.
3. Send the job from SpinSlicer. Install the vial with resin and confirm the print on the screen.
   To print offline, save the `.spin` to a USB stick, plug it into the Pi and choose the file
   under **Print**.
4. After the print you can rate the result to adjust exposure for future jobs.

Under **Settings → Projector → Exposure**, use the rotary encoder to set 30–300% of the planned
exposure. The Raspberry Pi stores this default. Changes under **Print** apply only to that job.

When starting a file from **Print**, leave the speed on Auto or set it manually for that job.
The speed limit depends on the number of projections per turn and the projector refresh rate.
If the speed is too high, the screen shows the limit and blocks the print.

Scan the QR code under **Connect** to upload jobs from a phone and see print progress.
Enter the displayed IP in SpinSlicer. The name `spinprinter.local` belongs to the Raspberry Pi.

## For developers

| folder | what it is |
|---|---|
| [`firmware/`](firmware/README.en.md) | ESP32-C3 firmware for the display, rotary encoder and motor |
| [`controller/`](controller/README.en.md) | Raspberry Pi service, web interface, file library and HTTP API |
| [`projector/`](projector/README.en.md) | frame selection by vial angle and projector output |
| [`flasher/`](flasher/index.html) | the board's flash and setup page (GitHub Pages) |
| [`dev/`](dev/) | the whole printer on a computer without hardware, and the self-test |
| [`docs/ecosystem.ru.md`](docs/ecosystem.ru.md) | how the slicer and the printer work together, the `.spin` format |
| [`docs/RELEASING.md`](docs/RELEASING.md) | how a release is made: one version, one tag on main |

The ESP32 estimates the vial angle by counting pulses sent to the motor driver. The Raspberry Pi
reads the estimate about 20 times a second and selects a frame for the predicted angle at the next
display refresh. The [strobe test](docs/sync-report.md) can reveal slippage at the vial.

### Run the printer on a PC

The bench runs the Raspberry Pi service on your computer and opens windows for the projector output and the
printer screen. The screen uses the same code as the firmware.

```bash
# Ubuntu / Debian
sudo apt install build-essential pkg-config liblz4-dev libsdl2-dev libdrm-dev ffmpeg python3-serial
# Manjaro / Arch
sudo pacman -S --needed base-devel lz4 sdl2 libdrm ffmpeg python-pyserial

python3 dev/bench.py      # the screen and projector windows + the printer's page in a browser
python3 dev/selftest.py   # self-test, about 2 minutes
```

The self-test runs on every push. A separate bench test used a real ESP32 board with the Raspberry Pi service on
a PC. It recorded zero missed frames and 0.5 ms timing jitter. Sending jobs from SpinSlicer was
also tested. Installation, projector output and motor control on a physical Raspberry Pi still
need testing.
