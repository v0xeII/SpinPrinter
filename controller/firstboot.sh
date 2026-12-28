#!/bin/bash
# Runs once, on the Pi's first start (spinprinter-firstboot.service, made by make_sd_card.sh):
# waits for the internet, installs the printer service, then switches itself off.
set -u
echo "=== $(date '+%F %T') SpinPrinter first start"
for i in $(seq 120); do  # up to an hour without internet: keep trying, the Wi-Fi may come late
	# apt otherwise returns success even when it could not download the indexes.
	if apt-get -o APT::Update::Error-Mode=any update -q; then break; fi
	if [ "$i" = 120 ]; then echo "Не удалось обновить списки пакетов"; exit 1; fi
	echo "нет интернета, жду ($i)…"
	sleep 30
done
if bash /opt/spinprinter-src/controller/install.sh; then
	mkdir -p /var/lib/spinprinter
	touch /var/lib/spinprinter/installed
	systemctl disable spinprinter-firstboot.service
	echo "=== $(date '+%F %T') готово"
else
	echo "=== $(date '+%F %T') установка не удалась, попробую при следующем включении"
	exit 1
fi
