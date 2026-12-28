#!/bin/bash
# Raspberry Pi OS settings for the printer (installed system or mounted SD boot partition):
#   * the projector stays black: no rainbow splash, no boot text, no blinking cursor
#   * CPU 3 is kept free for the projector (isolcpus=3)
set -euo pipefail
BOOT="${1:-/boot/firmware}"
if [ "$#" = 0 ] && [ ! -f "$BOOT/cmdline.txt" ]; then BOOT=/boot; fi
CMD="$BOOT/cmdline.txt"
CFG="$BOOT/config.txt"
[ -s "$CMD" ] && [ -f "$CFG" ] || { echo "Missing Pi boot files in $BOOT" >&2; exit 1; }
cp -n "$CMD" "$CMD.before-spinprinter" 2>/dev/null || true
cp -n "$CFG" "$CFG.before-spinprinter" 2>/dev/null || true

line="$(head -n1 "$CMD" | tr -d '\r')"
[ -n "$line" ] || exit 1
line="$(printf '%s\n' "$line" | awk '{
    for (i=1; i<=NF; i++)
        if ($i !~ /^(console=tty[01](,.*)?|splash|quiet|logo\.nologo)$/ &&
            $i !~ /^(loglevel|vt\.global_cursor_default|consoleblank|isolcpus)=/)
            printf "%s ", $i
}')"
printf '%s\n' "${line}quiet loglevel=0 logo.nologo vt.global_cursor_default=0 consoleblank=0 isolcpus=3" >"$CMD"

if ! grep -q "^# SpinPrinter" "$CFG"; then
	cat >>"$CFG" <<'CFGEOF'

[all]
# SpinPrinter: the projector stays black from power-on (the ESP32 is on the USB cable)
disable_splash=1
boot_delay=0
dtparam=audio=off
CFGEOF
fi
echo "pi_setup: done (reboot to apply)"
