#!/bin/bash
# SpinPi installer for Raspberry Pi OS Lite.
# Copy the whole SpinPrinter folder to the Raspberry, then:  bash controller/install.sh
set -e
cd "$(dirname "$0")"
echo "== 1/5 packages (ffmpeg, python3-serial, the compiler for SpinProj)"
sudo apt-get update
sudo apt-get install -y --no-install-recommends ffmpeg python3 python3-serial gcc make pkg-config libc6-dev liblz4-dev libdrm-dev avahi-daemon
/usr/bin/python3 -c 'import serial'
# Raspberry Pi OS Bookworm and later already use NetworkManager. Do not replace an
# older image's network stack during a remote install or an offline upgrade.
command -v nmcli >/dev/null || echo "!! Wi-Fi с экрана недоступен. Для него нужен NetworkManager с nmcli."
# the old video player (spinpi.py --engine mpv) is not needed any more:  sudo apt install mpv
# esptool: the board's firmware can be updated from its screen (Settings → System). Not fatal without it.
sudo apt-get install -y --no-install-recommends esptool || echo "!! no esptool: the board's firmware can only be flashed from a computer"
echo "== 2/5 projector (frames by angle)"
if [ -d ../projector ]; then
  make -C ../projector NO_SDL=1 clean spinproj
else
  echo "нет папки projector рядом с controller: скопируй на Raspberry всю папку SpinPrinter" && exit 1
fi
echo "== 3/5 files -> /opt/spinpi"
sudo mkdir -p /opt/spinpi /var/lib/spinpi
sudo cp -r spinpi.py web /opt/spinpi/
sudo install -m 755 ../projector/spinproj /opt/spinpi/spinproj
# mDNS: SpinSlicer finds the printer as _spinprinter._tcp (spinpi.py fills in its own name and id)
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
# A Raspberry whose kernel hangs keeps the last frame on the projector: nothing in SpinPi or SpinProj
# runs any more to put it out. The chip's own watchdog restarts it after 15 s, and the screen goes dark.
sudo mkdir -p /etc/systemd/system.conf.d
printf '[Manager]\nRuntimeWatchdogSec=15\nRebootWatchdogSec=2min\n' | sudo tee /etc/systemd/system.conf.d/spinprinter-watchdog.conf >/dev/null
sudo systemctl daemon-reexec || true
echo "== 5/5 service"
sudo install -m 644 spinpi.service /etc/systemd/system/spinpi.service
sudo systemctl daemon-reload
sudo systemctl enable spinpi
sudo systemctl restart spinpi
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
    raise SystemExit("SpinPi не отвечает на порту 80")
print("ESP:", "на связи" if state["esp"] else "пока нет ответа по USB")
print("SpinProj:", "готов" if state["projector"] else state.get("projector_err") or "проверь HDMI")
PY
then
  sudo journalctl -u spinpi -n 25 --no-pager
  exit 1
fi
IP=$(hostname -I | awk '{print $1}')
echo
echo "Готово! Открой на телефоне или компьютере:  http://$(hostname).local   или   http://$IP"
echo "Логи:  journalctl -u spinpi -f"
echo "Замер проектора (служба должна быть остановлена):"
echo "  sudo systemctl stop spinpi && sudo /opt/spinpi/spinproj bench --rt --cpu 3; sudo systemctl start spinpi"
