# Installing SpinPrinter

[Русский](INSTALL.ru.md) · **English**

You need: a Raspberry Pi (3, 3B+, 4, 5 or Zero 2 W, see below) with its own power supply, an
8–32 GB microSD card, an ESP32-C3 SuperMini board with a 2.8" ILI9341 screen (`LED → 3V3`)
and a 5-pin rotary encoder, a USB cable
that carries data, a projector with HDMI. And a computer with Windows, Mac or Linux.

## Which Raspberry Pi

Any 64-bit Raspberry Pi works: the software and the wiring are the same.

| model | power supply | HDMI to the projector | board by USB cable |
|---|---|---|---|
| Pi 3 / 3B+ | micro-USB, 5 V 2.5 A | full-size HDMI | any USB-A port |
| Pi 4 / 400 | USB-C, 5 V 3 A | micro-HDMI (cable or adapter) | any USB-A port |
| Pi 5 | USB-C, 5 V 5 A (27 W) | micro-HDMI (cable or adapter) | any USB-A port |
| Pi Zero 2 W | micro-USB, 5 V 2.5 A | mini-HDMI (adapter) | USB OTG adapter |

Not supported: the first Raspberry, Pi 2 and the first Pi Zero (32-bit only, the Zero has one core).
The faster the Raspberry, the more images per turn it can keep up with.

## 1. Flash the board

**In the browser (Windows, Mac, Linux, nothing to install):**
1. Plug the board into the computer with a USB cable **that carries data**.
2. Open **https://v0xeii.github.io/SpinPrinter/flasher/** in Chrome or Edge.
3. Check the display, encoder and STEP against both tables in step 3. For two ribbon cables, open
   [the ribbon cable flasher](https://v0xeii.github.io/SpinPrinter/flasher/?screen=ribbon).
   For routine updates, choose “Keep current wiring”.
4. Select “Flash the board”, pick `USB JTAG/serial debug unit` (`COM…` on Windows) and select “Install”.
   Leave **Erase device** unchecked to keep your settings.
   The printer opens the main menu after flashing.

**Black screen?** Check the screen's wires against the picture in step 3 (and VCC on 3V3).

No port in the list: the cable only charges, use another one. Flashing fails: hold **BOOT**,
press and release **RESET**, release BOOT and try again.

**For developers (Linux, Arduino IDE 2 with the esp32 core):** `bash firmware/tools/flash.sh`

## 2. Set up the Raspberry Pi

The Raspberry Pi needs internet access for the initial installation. Set up Wi-Fi when writing
the card or connect the Pi to your router with an Ethernet cable.

### Way A: any OS (Raspberry Pi Imager)
1. Install [Raspberry Pi Imager](https://www.raspberrypi.com/software/).
2. Device: **your Raspberry Pi model**. OS: **Raspberry Pi OS (other) → Raspberry Pi OS Lite (64-bit)**. Storage: your microSD.
3. "Edit settings":
   - hostname: `spinprinter`
   - a user name and password (remember them)
   - Wi-Fi: network name, password, your country
   - "Services": enable SSH (password)
4. "Write". Put the card in the Raspberry, power it and wait 3 minutes.
5. On the computer open a terminal (Windows: **PowerShell**) and log in to the Raspberry:
   ```
   ssh user@spinprinter.local
   ```
   Answer `yes` to the "yes/no" question, then type the password (it does not show, that is normal).
6. One command on the Raspberry (10–20 minutes, the Raspberry reboots at the end):
   ```bash
   curl -fsSL https://raw.githubusercontent.com/v0xeII/SpinPrinter/main/controller/get.sh | sudo bash
   ```
   It installs the printer software, keeps the projector black until a print and gets the Raspberry ready
   for the board. It takes the latest release, the same version the flasher puts on the board.
   Run the same command to update the Raspberry Pi if the on-screen update fails.
   The installer also supports older release archives, including 0.8.11.

### Way B: Linux, one command on the computer
With the card in the reader, from the SpinPrinter folder:
```bash
sudo bash controller/make_sd_card.sh
```
It finds the card and asks you to type "yes", wipes it, writes Raspberry Pi OS Lite, asks for your Wi-Fi
(only you see the password) and sets up SSH login with this computer's key, no password. The Raspberry
installs the printer software by itself on the first start: 10–20 minutes, keep it powered meanwhile.

## 3. Wire it up

![wiring](wiring.svg)

With the components facing you and USB-C at the top, the first five pins on the left drive the display.

| Display wiring | GPIO 5 | GPIO 6 | GPIO 7 | GPIO 8 | GPIO 9 |
|---|---|---|---|---|---|
| Standard | SCK | MOSI | RESET | DC | CS |
| Ribbon cable | CS | RESET | DC | MOSI | SCK |

| Signal | Standard | Ribbon cable |
|---|---|---|
| Button SW | GPIO3 | GPIO4 |
| DT | GPIO1 | GPIO3 |
| CLK | GPIO0 | GPIO2 |
| Driver STEP | GPIO4 | GPIO0 |

In the ribbon profile the encoder connector runs down the right side from GND in the order **GND, 3V3, SW, DT, CLK**. Leave GPIO1 free. STEP is at the bottom right. Before switching profiles, disconnect USB and motor power and unplug the encoder. Reconnect it with power off after flashing.

- **Board ↔ Raspberry Pi:** a USB cable (the board's USB-C to any Raspberry Pi USB port).
- **ILI9341 2.8″ screen.** Connect VCC and LED to 3V3 and GND to GND. See the table for the signal pins.
- **Rotary encoder (5-pin):** VCC→3V3 (not 5V!), GND.
- **Motor:** TMC2209 driver: DIR→10, EN→21, common GND; the motor has its own 12–24 V supply.
- **Buzzer (optional, passive 3V):** `+`→20, `−`→GND (see `firmware/board/config.h`).
- **Projector:** HDMI to the Raspberry Pi.
- **Raspberry Pi power:** the supply for your model (table above). A phone charger with a thin cable often gives "Undervoltage".

Wire everything with the power off.

## 4. Connect to the network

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
An installed 0.8.12 or 0.8.13 service can also be [updated offline via microSD](OFFLINE_UPDATE.ru.md).

To change the language, open **Settings → Display & input → Language**.

To upload jobs via the ESP32, update both boards to 0.8.13 or later and connect them with a
USB data cable. The Pi needs internet access for installation from GitHub, for example over
Ethernet. Once installed, the printer can use the ESP32 even with Wi-Fi off on the Pi.

Scan the QR code in **Connect** from a phone on the same network. Enter the displayed IP in
SpinSlicer. The ESP32 address takes priority as soon as the Pi service responds over USB.
Otherwise the printer shows the Pi address if available. The name `spinprinter.local` belongs
to the Pi. Large uploads via the ESP32 are slower than a direct connection to the Pi.

## 5. Fit the projection and print

Open **Settings → Projector** on the printer. Choose **Focus**, project the grid onto a screen
and bring the fine lines into focus.

1. Install an **empty vial with no resin**. Select **Fit to vial** on the printer or the web
   page. Align the bright lines with the edges of the vial.
   Choose **Save**. The printer calculates the width and midpoint from those two edges.
   Use **Back** to leave without saving. The web panel also accepts `Esc`.
   You can check [collimation and vial runout](../firmware/README.en.md#projector) on the printer.
   The **Projector** tab in the web panel includes fitting, exposure, warm-up and the optics profile.
2. In **SpinSlicer → Settings → Printer**, load the updated profile. In the default `angle`
   mode, the Pi scales existing projections uniformly if the file records the source vial
   width. Without it, the video must match the HDMI resolution and fit the saved edges at 1:1.
   If a check fails, re-slice the model. Fit the edges again after changing HDMI resolution.
3. Set **Settings → Projector → Exposure** to 30–300%. A `.spin` without a calculated dose
   uses the default turns at the file's nominal speed as 100%. The default is five turns.
   The printer applies your percentage and any resin adjustment once each.
4. Send the job from SpinSlicer. Install the vial with resin and confirm the print on the
   printer. You can also transfer the `.spin` on a USB stick or upload it on the printer page.
5. When starting a file under **Print**, check the turn count and light time. Exposure changes
   here apply only to this job. Angle mode also offers manual speed. If the projector cannot
   show all frames in a turn, the screen shows the limit. Set the speed at or below that limit
   and check the light time again.
6. During printing the screen shows time remaining, a progress bar, speed and turn number.
   Afterwards you can rate the result to adjust future exposure.

## Troubleshooting

These commands assume a new installation. An offline update of an older card keeps
the existing service name and file paths.


| you see | do this |
|---|---|
| black screen after flashing | check the screen's wires (step 3) and that VCC is on 3V3; long wires: try a shorter cable |
| no "Raspberry connected" | wait 20 minutes after the first start; check that the USB cable carries data |
| "Undervoltage" on a monitor | the right supply for your model (table above), a short thick cable without adapters |
| `spinprinter.local` does not open | are the PC and the Raspberry on the same network? On Windows without Bonjour use the IP from the printer's screen |
| way B: the Raspberry did not come up | put the card in a computer: the `bootfs` partition holds a boot diary, `spinprinter-log.txt` |
| service log | `ssh pi@spinprinter.local journalctl -u spinprinter -n 50` |
| can the Raspberry keep up with the frames | `sudo systemctl stop spinprinter && sudo /opt/spinprinter/player bench --rt --cpu 3; sudo systemctl start spinprinter` |
