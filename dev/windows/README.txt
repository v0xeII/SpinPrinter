SpinPrinter @VERSION@ для Windows

Распакуй архив целиком. Нужен Python 3.9 или новее в PATH.
Дождись конца печати и сохрани резервную копию microSD.

Raspberry Pi

Если у Pi есть интернет, открой «Настройки → Система → Проверить обновления» на принтере.
Так обновятся служба, веб-панель, плеер проектора и совместимая плата ESP32.

Если у Pi нет сети, прочитай docs/OFFLINE_UPDATE.ru.md. Для обновления через microSD
нужна установленная служба SpinPrinter от 0.8.12 на Raspberry Pi OS Bookworm или Trixie.
Выключи Pi через меню. После завершения работы отключи питание и вставь карту в ПК.
Если Windows предлагает форматирование, откажись. Запусти «Raspberry Pi.cmd», выбери
букву раздела bootfs и подтверди версию. Безопасно извлеки карту, вставь её в выключенную Pi,
подключи питание и дождись автоматической перезагрузки. ESP32 обнови отдельно.

ESP32

Открой «ESP32.cmd». Для загрузки ESP Web Tools компьютеру нужен интернет.
Используй Chrome или Edge. Проверь версию @VERSION@. На работающей плате оставь
«Сохранить текущую». На новой плате выбери подходящую распиновку.
Оставь Erase device выключенным, чтобы сохранить настройки.

Соедини платы USB-кабелем с передачей данных. В «Подключение → Wi-Fi» выбери сеть
2,4 ГГц и введи пароль один раз. Если ESP32 уже в нужной сети, выбери её снова.

English

Extract the entire archive. Python 3.9 or later must be on PATH.
Finish the current print and back up your SD card. Use Settings → System on a printer
with internet access. See docs/INSTALL.md for installation and wiring.
ESP32.cmd opens the flasher. Use Chrome or Edge with internet access for ESP Web Tools.
Keep the existing pin layout on a working board. Leave Erase device unchecked.
Raspberry Pi.cmd updates the existing service, web panel and projector player from microSD.
The card updater and docs/OFFLINE_UPDATE.ru.md are in Russian. They require a standard
SpinPrinter installation from 0.8.12 onwards on Raspberry Pi OS Bookworm or Trixie.

https://github.com/v0xeII/SpinPrinter/tree/v@VERSION@
