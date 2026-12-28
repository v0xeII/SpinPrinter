#!/bin/bash
# Build the firmware and put it, with its manifest, next to the browser flasher (flasher/fw/),
# to try the flasher page locally (serve flasher/ over https or localhost):
#     bash firmware/tools/update_flasher.sh
# Nothing here is committed: the published flasher is built by .github/workflows/firmware.yml
# from the latest release tag (docs/RELEASING.md).
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/../.."
CLI="$(command -v arduino-cli || true)"
[ -n "$CLI" ] || CLI="$(ls /var/lib/flatpak/app/cc.arduino.IDE2/x86_64/stable/*/files/arduino-ide/resources/app/lib/backend/resources/arduino-cli 2>/dev/null | head -1 || true)"
[ -n "$CLI" ] || { echo "Нет arduino-cli: поставь Arduino IDE 2 и ядро esp32"; exit 1; }
CFG=()
[ -f "$HOME/.arduinoIDE/arduino-cli.yaml" ] && CFG=(--config-file "$HOME/.arduinoIDE/arduino-cli.yaml")
B="${TMPDIR:-/tmp}/spinscreen-build"
# no paths of this computer (user name, folders) may end up inside the published firmware:
# build a copy from a neutral folder and map the home folder away
SRC="${TMPDIR:-/tmp}/spinscreen-src"
rm -rf "$B" "$SRC" && mkdir -p "$SRC" && cp -r firmware/board "$SRC/"
MAP="-ffile-prefix-map=$HOME=/build -ffile-prefix-map=$SRC=/src"
FQBN="esp32:esp32:esp32c3:CDCOnBoot=cdc,FlashMode=dio,FlashFreq=80,FlashSize=4M,PartitionScheme=default"
"$CLI" "${CFG[@]}" compile --fqbn "$FQBN" --build-path "$B" \
	--build-property "compiler.c.extra_flags=$MAP" --build-property "compiler.cpp.extra_flags=$MAP -DSPIN_RELEASE=1" \
	"$SRC/board"
if strings -n 6 "$B/board.ino.bin" | grep -qE "$HOME|$(whoami)"; then
	echo "the firmware still contains paths of this computer, not copying it"; exit 1
fi
VER=$(sed -n 's/^#define FW_VERSION "\([^"]*\)".*/\1/p' firmware/board/config.h)
mkdir -p flasher/fw
cp "$B/board.ino.bootloader.bin" flasher/fw/bootloader.bin
cp "$B/board.ino.partitions.bin" flasher/fw/partitions.bin
cp "$B/board.ino.bin" flasher/fw/spinscreen.bin
cp "$(find "$HOME/.arduino15/packages/esp32/hardware/esp32" -name boot_app0.bin | head -1)" flasher/fw/boot_app0.bin
cp docs/wiring.svg docs/wiring.ru.svg flasher/
python3 dev/version.py --tag "v$VER"
python3 firmware/tools/build_profiles.py --cli "$CLI" "${CFG[@]}" --fqbn "$FQBN" --sketch "$SRC/board" --build "$B/profiles" --site flasher
echo "flasher/: SpinScreen $VER"
