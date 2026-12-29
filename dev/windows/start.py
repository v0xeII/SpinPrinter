"""Launch either operation from an extracted SpinPrinter Windows kit."""
import re
import sys
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE / "controller"))
import offline_update  # noqa: E402


def flash_page():
    handler = partial(SimpleHTTPRequestHandler, directory=str(BASE / "site"))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print("Открой в Chrome или Edge", url, flush=True)
        print("После прошивки закрой это окно.", flush=True)
        webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def prepare_card():
    version = offline_update.RELEASE_VERSION
    print(f"Обновление Raspberry Pi до {version}. Нужна установленная служба SpinPrinter от 0.8.12.")
    print("Сохрани резервную копию карты. Если Windows предлагает форматирование, откажись.")
    letter = input("Буква раздела bootfs, например E (Enter для выхода) > ").strip().upper()
    if not re.fullmatch("[D-Z]", letter):
        sys.exit("Карта не изменена.")
    drive = Path(letter + ":/")
    if not drive.is_absolute() or not (drive / "config.txt").is_file():
        sys.exit("Загрузочный раздел не найден.")
    print("Будут записаны файлы обновления и изменён cmdline.txt на", drive)
    if input(f"Для подтверждения введи {version} > ").strip() != version:
        sys.exit("Карта не изменена.")
    try:
        offline_update.prepare(drive, BASE / "controller" / "server.py")
    except (OSError, ValueError, SyntaxError) as err:
        sys.exit(str(err))
    print("Карта готова для обновления до", version)
    print("Безопасно извлеки карту, вставь в выключенную Raspberry Pi и включи питание.")
    print("Дождись автоматической перезагрузки. Результат в spinprinter-update/result.txt на карте.")


if __name__ == "__main__":
    if sys.argv[1:] == ["esp"]:
        flash_page()
    elif sys.argv[1:] == ["pi"]:
        prepare_card()
    else:
        sys.exit("Запусти ESP32.cmd или Raspberry Pi.cmd.")
