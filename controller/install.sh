#!/bin/bash
# SpinPrinter installer for Raspberry Pi OS Lite.
# Copy the whole SpinPrinter folder to the Raspberry, then:  bash controller/install.sh
set -e
cd "$(dirname "$0")"
echo "== 1/5 packages (ffmpeg, python3-serial, C compiler)"
sudo apt-get update
sudo apt-get install -y --no-install-recommends ffmpeg python3 python3-serial gcc make pkg-config libc6-dev liblz4-dev libdrm-dev avahi-daemon
/usr/bin/python3 -c 'import serial'
# Raspberry Pi OS Bookworm and later already use NetworkManager. Do not replace an
# older image's network stack during a remote install or an offline upgrade.
command -v nmcli >/dev/null || echo "!! Wi-Fi с экрана недоступен. Для него нужен NetworkManager с nmcli."
# The optional video engine (server.py --engine mpv) needs the mpv package.
# esptool: the board's firmware can be updated from its screen (Settings → System). Not fatal without it.
sudo apt-get install -y --no-install-recommends esptool || echo "!! no esptool: the board's firmware can only be flashed from a computer"
echo "== 2/5 projector (frames by angle)"
if [ -d ../projector ]; then
  make -C ../projector NO_SDL=1 clean player
else
  echo "нет папки projector рядом с controller: скопируй на Raspberry всю папку SpinPrinter" && exit 1
fi
echo "== 3/5 files -> /opt/spinprinter"
sudo bash prepare_data.sh /var/lib
sudo mkdir -p /opt/spinprinter
sudo cp -r server.py web /opt/spinprinter/
sudo install -m 755 ../projector/player /opt/spinprinter/player
# SpinSlicer discovers the printer via mDNS. The server fills in its name and ID.
sudo mkdir -p /etc/avahi/services
[ -f /etc/avahi/services/spinprinter.service ] || sudo install -m 644 spinprinter.avahi.service /etc/avahi/services/spinprinter.service
sudo systemctl enable --now avahi-daemon || true
echo "== 4/5 no login text on the projector (tty1)"
sudo bash pi_setup.sh
sudo systemctl disable --now getty@tty1.service || true
if systemctl is-active --quiet display-manager 2>/dev/null || pgrep -x 'lightdm|wayfire|labwc' >/dev/null 2>&1; then
  echo "!! WARNING: Raspberry Pi OS Desktop (display-manager) is running and holds DRM master."
  echo "!! The projector needs console boot:  sudo systemctl set-default multi-user.target && sudo reboot"
fi
# If the kernel hangs, the last frame stays lit until the watchdog restarts the Pi.
sudo mkdir -p /etc/systemd/system.conf.d
printf '[Manager]\nRuntimeWatchdogSec=15\nRebootWatchdogSec=2min\n' | sudo tee /etc/systemd/system.conf.d/spinprinter-watchdog.conf >/dev/null
sudo systemctl daemon-reexec || true
echo "== 5/5 service"
sudo install -m 644 spinprinter.service /etc/systemd/system/spinprinter.service
sudo systemctl daemon-reload
sudo systemctl enable spinprinter
if [ -f /etc/systemd/system/spinpi.service ]; then
  sudo systemctl --quiet disable --now spinpi.service
fi
sudo systemctl restart spinprinter
if ! /usr/bin/python3 - <<'PY'
import json, time, urllib.request

for attempt in range(20):
    try:
        with urllib.request.urlopen("http://127.0.0.1/api/state", timeout=1) as response:
            state = json.load(response)
        if "esp" in state and "projector" in state and (state["esp"] or attempt >= 5):
            break
    except (OSError, ValueError):
        pass
    time.sleep(1)
else:
    raise SystemExit("Служба принтера не отвечает на порту 80")
print("ESP32 на связи" if state["esp"] else "ESP32 пока не отвечает по USB")
print("Проектор готов" if state["projector"] else state.get("projector_err") or "Проверь HDMI")
PY
then
  sudo journalctl -u spinprinter -n 25 --no-pager
  exit 1
fi
IP=$(hostname -I | awk '{print $1}')
echo
echo "Готово! Открой http://$(hostname).local или http://$IP"
echo "Журнал службы"
echo "  journalctl -u spinprinter -f"
echo "Проверка скорости проектора с остановкой службы"
echo "  sudo systemctl stop spinprinter && sudo /opt/spinprinter/player bench --rt --cpu 3; sudo systemctl start spinprinter"
