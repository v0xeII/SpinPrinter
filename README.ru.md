<h1 align="center">SpinPrinter</h1>

<p align="center">
  Открытый проект принтера для томографической объёмной 3D-печати (CAL / VAM).
</p>

<p align="center">
  <a href="README.md"><img src="https://raw.githubusercontent.com/redbluecarrot/SpinSlicer/main/assets/lang-en.svg" alt="English" height="36"></a>
</p>

<p align="center">
  <a href="https://github.com/v0xeII/SpinPrinter/releases/latest"><img src="https://img.shields.io/github/v/release/v0xeII/SpinPrinter?color=ff8db5&label=release" alt="Latest release"></a>
  <img src="https://img.shields.io/badge/platform-Raspberry%20Pi%20%7C%20ESP32--S3-ff8db5" alt="Raspberry Pi and ESP32-S3">
  <a href="https://github.com/v0xeII/SpinPrinter/stargazers"><img src="https://img.shields.io/github/stars/v0xeII/SpinPrinter?style=social" alt="GitHub stars"></a>
</p>

<p align="center">
  <img src="docs/demo.ru.gif" alt="принтер в работе: экран принтера и картинка проектора во время печати" width="900">
</p>

<p align="center">
  <a href="docs/INSTALL.ru.md"><b>Установка</b></a> ·
  <a href="https://v0xeii.github.io/SpinPrinter/flasher/"><b>Прошивка</b></a> ·
  <a href="https://github.com/redbluecarrot/SpinSlicer"><b>SpinSlicer</b></a>
</p>

Проектор засвечивает смолу под разными углами, пока колба вращается. Свет складывается внутри
колбы, и деталь отверждается по всему объёму за одну засветку. Подготовьте модель в
[SpinSlicer](https://github.com/redbluecarrot/SpinSlicer) и отправьте её на принтер по Wi-Fi.

## Из чего состоит принтер

| часть | что делает |
|---|---|
| **Плата ESP32** | Показывает меню на экране, считывает энкодер и управляет мотором колбы. |
| **Raspberry Pi** + **проектор** | Хранят задания, засвечивают смолу и дают доступ к принтеру через браузер. |
| **SpinSlicer** на компьютере | превращает модель в файл печати `.spin` и отправляет его на принтер |

Поддерживаются 64-битные Raspberry Pi 3, 3B+, 4, 400, 5 и Zero 2 W. Для платы управления нужны
ESP32-S3 Super Mini с экраном ST7789 2,4″ (240×320) — или ESP32-C3 SuperMini с экраном ILI9341 2,8″ —
5-пиновый энкодер на проводах (поворот — выбор, нажатие — OK, двойное нажатие или удержание 0,8 с — Назад),
драйвер мотора TMC2209 и USB-кабель к Raspberry Pi.

## Как запустить

Пошаговая **[инструкция по установке](docs/INSTALL.ru.md)** подходит для Windows, macOS и Linux.

1. **Плата.** Подключите её к компьютеру и откройте
   **[страницу прошивки](https://v0xeii.github.io/SpinPrinter/flasher/)** в Chrome или Edge.
   Нажмите «Прошить плату». После прошивки экран готов к работе.
2. **Raspberry Pi.** Запишите Raspberry Pi OS Lite на карту через Raspberry Pi Imager, включите Pi
   и выполните на ней команду установки из инструкции.
3. Соедините плату с Pi по USB, а проектор с Pi по HDMI. Включите принтер и дождитесь,
   пока на экране появится индикатор «Raspberry».

## Как печатать

1. В SpinSlicer откройте «Настройки → Принтер» и подключитесь к принтеру. Слайсер прочитает
   параметры проектора, колбы и калибровки. На последнем шаге нажмите **«Напечатать»**.
2. Когда на экране принтера появится **«Печатать?»**, поставьте колбу и нажмите кнопку энкодера (двойное нажатие или удержание — отмена).
   Для печати без сети выберите **«На флешку»** в SpinSlicer, вставьте флешку в Pi и запустите
   нужную деталь из меню **«Печать»**.
3. По окончании выберите «Недосвет / Норма / Пересвет». По этой оценке принтер скорректирует
   выдержку для следующей печати.

На странице **http://spinprinter.local** можно загрузить задание с телефона и следить за печатью.
QR-код для этой страницы есть в меню «Подключение» на экране принтера.

## Схема подключения

![схема подключения](docs/wiring.ru.svg)

Плата и Raspberry Pi соединяются USB-кабелем (с данными, не «только для зарядки»). Экран и энкодер
берут питание 3V3 с платы, никогда не 5V.

---

## Для разработчиков

| папка | что это |
|---|---|
| [`SpinScreen/`](SpinScreen/README.md) | прошивка платы (SpinScreen): экран, управление, мотор, протокол с Raspberry Pi |
| [`SpinPi/`](SpinPi/README.md) | служба на Raspberry Pi (`SpinPi/`): страница принтера, флешки, печать, HTTP API |
| [`SpinProj/`](SpinProj/README.md) | вывод на проектор (SpinProj): кадр по углу колбы на каждом обновлении экрана |
| [`flasher/`](flasher/index.html) | страница прошивки и настройки платы (GitHub Pages) |
| [`dev/`](dev/) | весь принтер на компьютере без железа и автотест |
| [`docs/ecosystem.ru.md`](docs/ecosystem.ru.md) | как слайсер и принтер работают вместе, формат `.spin` |
| [`docs/RELEASING.md`](docs/RELEASING.md) | как выпускать релиз: одна версия, один тег на main |

ESP32 считает шаги мотора, чтобы отслеживать угол колбы. Raspberry Pi опрашивает плату 20 раз
в секунду. При каждом обновлении проектор показывает кадр для текущего угла. Засветка
заканчивается после заданного числа оборотов. OpenCAL выбирает кадры по прошедшему времени.

### Запуск на компьютере

Стенд запускает службу Raspberry Pi локально и открывает окна экрана принтера и проектора. Для экрана используется
тот же код, что и в прошивке.

```bash
# Ubuntu / Debian
sudo apt install build-essential pkg-config liblz4-dev libsdl2-dev libdrm-dev ffmpeg python3-serial
# Manjaro / Arch
sudo pacman -S --needed base-devel lz4 sdl2 libdrm ffmpeg python-pyserial

python3 dev/bench.py      # окна экрана и проектора + страница принтера в браузере
python3 dev/selftest.py   # автотест, около 2 минут
```

Автотест проходит всю цепочку на компьютере при каждом push. На стенде с реальной платой
ESP32 и службой Raspberry Pi на ПК кадры не пропускались, временной разброс составил 0,5 мс. Отправку
из SpinSlicer тоже проверяли. Установку, вывод на проектор и управление мотором на настоящей
Raspberry Pi ещё предстоит проверить.
