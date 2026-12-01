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

<p align="center">
  <sub>Sponsored by</sub><br>
  <a href="https://harzlabs.com/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="assets/sponsors/harzlabs-logo-dark.svg">
      <source media="(prefers-color-scheme: light)" srcset="assets/sponsors/harzlabs-logo-light.svg">
      <img src="assets/sponsors/harzlabs-logo-light.svg" alt="HARZ Labs" width="320">
    </picture>
  </a>
</p>

Принтер объёмной печати. Колба со смолой медленно вращается, проектор светит на него
картинки, и деталь застывает внутри целиком, сразу, без слоёв. Модель готовится в бесплатном
слайсере [SpinSlicer](https://github.com/redbluecarrot/SpinSlicer) и уходит на принтер по Wi-Fi.

## Из чего состоит принтер

| часть | что делает |
|---|---|
| **плата с экраном** (ESP32-S3) | экран 2.4" и джойстик: меню; крутит колбу |
| **Raspberry Pi** + **проектор** | хранит печати, показывает картинки на колбу, даёт страницу принтера в браузере |
| **SpinSlicer** на компьютере | превращает модель в файл печати `.spin` и отправляет его на принтер |

Подходит любая 64-битная Raspberry Pi: 3, 3B+, 4, 400, 5, Zero 2 W. Плата собирается одним
способом: ESP32-S3 Super Mini, экран ST7789 2.4" (240×320) и джойстик KY-023 на проводах,
драйвер мотора TMC2209 и USB-кабель к Raspberry.

## Как запустить

Подробно, для Windows, Mac и Linux: **[инструкция](docs/INSTALL.ru.md)**. Коротко:

1. **Плата.** Подключи её к компьютеру и открой
   **[страницу прошивки](https://v0xeii.github.io/SpinPrinter/flasher/)** в Chrome или Edge.
   Нажми «Прошить». Это всё: экран сразу заработает.
2. **Raspberry Pi.** Запиши на карту Raspberry Pi OS Lite через Raspberry Pi Imager, включи Raspberry
   и выполни на ней одну команду из инструкции.
3. **Соедини** плату с Raspberry USB-кабелем, проектор с Raspberry кабелем HDMI, и включи. Когда на экране
   принтера загорится «Raspberry», всё готово.

## Как печатать

1. В SpinSlicer один раз подключи принтер (Настройки → Принтер: слайсер сам найдёт его в сети и
   заберёт проектор, колбу и калибровку). На последнем шаге нажми **«Напечатать»**.
2. Экран принтера спросит **«Печатать?»**: поставь колбу и толкни джойстик вправо. Нет сети?
   **«На флешку»** в SpinSlicer, флешку в Raspberry, и на экране принтера **Печать** → деталь → **ПЕЧАТЬ**.
3. После печати ответь «Недосвет / Норма / Пересвет»: принтер сам поправит выдержку для следующей.

Страница принтера в браузере: **http://spinprinter.local** (или QR-код: экран принтера →
Подключение). С неё можно загрузить печать с телефона и посмотреть, как идёт работа.

## Схема подключения

![схема подключения](docs/wiring.ru.svg)

Плата и Raspberry соединяются USB-кабелем (с данными, не «только для зарядки»). Экран и джойстик
берут питание 3V3 с платы, никогда не 5V.

---

## Для разработчиков

Внутри принтер состоит из нескольких программ:

| папка | что это |
|---|---|
| [`SpinScreen/`](SpinScreen/README.md) | прошивка платы (SpinScreen): экран, управление, мотор, протокол с Raspberry |
| [`SpinPi/`](SpinPi/README.md) | программа на Raspberry Pi (SpinPi): страница принтера, флешки, печать, HTTP API |
| [`SpinProj/`](SpinProj/README.md) | вывод на проектор (SpinProj): кадр по углу колбы на каждом обновлении экрана |
| [`flasher/`](flasher/index.html) | страница прошивки и настройки платы (GitHub Pages) |
| [`dev/`](dev/) | весь принтер на компьютере без железа и автотест |
| [`docs/ecosystem.ru.md`](docs/ecosystem.ru.md) | как слайсер и принтер работают вместе, формат `.spin` |
| [`docs/RELEASING.md`](docs/RELEASING.md) | как выпускать релиз: одна версия, один тег на main |

**Почему картинки не «уплывают».** Плата считает каждый шаг мотора и знает угол колбы.
Raspberry Pi 20 раз в секунду узнаёт угол, и проектор на каждом обновлении показывает картинку
именно для этого угла, а не по времени, как в OpenCAL. Свет гаснет ровно через N оборотов.

**Весь принтер на компьютере.** Без Raspberry, платы и проектора: настоящий интерфейс экрана (тот же
код, что в прошивке), программа Raspberry и проектор в окнах.

```bash
# Ubuntu / Debian
sudo apt install build-essential pkg-config liblz4-dev libsdl2-dev libdrm-dev ffmpeg python3-serial
# Manjaro / Arch
sudo pacman -S --needed base-devel lz4 sdl2 libdrm ffmpeg python-pyserial

python3 dev/bench.py      # окна экрана и проектора + страница принтера в браузере
python3 dev/selftest.py   # автотест, около 2 минут
```

**Что проверено:** на компьютере вся цепочка (автотест на каждый push); настоящая плата с
программой Raspberry на ПК: печать без пропусков, разброс угла 0,5 мс; SpinSlicer → принтер.
**Ещё не проверено на настоящей Raspberry:** вывод на проектор, установка, мотор.
