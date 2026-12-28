#!/usr/bin/env python3
"""Весь принтер на компьютере, без железа.

    python3 dev/bench.py

В окне «Экран принтера» открывается меню прошивки, в окне «Проектор» виден кадр
для текущего угла колбы. В браузере откроется страница принтера.
На виртуальной флешке лежат тестовые видео. Стрелка в углу проекции показывает угол кадра.

↑ и ↓ перемещают курсор, → или Enter подтверждают выбор, ← или Esc возвращают назад.
Для отладочной панели запусти virtual_esp --panel. Чтобы завершить работу, нажми Ctrl+C
в этом терминале.
"""
import argparse
import os
import signal
import sys
import time
import webbrowser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--headless", action="store_true", help="без окон (ESP и проектор невидимы)")
    ap.add_argument("--no-browser", action="store_true", help="не открывать браузер")
    ap.add_argument("--port", type=int, default=0, help="порт страницы (по умолчанию первый свободный с 8080)")
    a = ap.parse_args()

    common.say("собираю плеер проектора и эмулятор ESP32")
    common.build()
    usb = os.path.join(common.WORK, "usb")
    common.make_videos(usb, only=[v[0] for v in common.VIDEOS[:2]])
    data = common.data_dir(os.path.join(common.WORK, "data"), warmup_min=0.1, delay_s=2)
    port = a.port or common.free_port()
    logf = open(os.path.join(common.WORK, "bench.log"), "w")

    esp, tty = common.start_esp(["--headless"] if a.headless else [], log=logf)
    common.say("виртуальный ESP32 на порту", tty)
    pi = common.start_pi(tty, port, data, usb, out="null" if a.headless else "sdl", log=logf)
    url = f"http://localhost:{port}"
    time.sleep(1.5)
    if pi.poll() is not None:
        sys.exit("Служба принтера не запустилась. Подробности в " + logf.name)
    common.say("страница принтера:", url)
    common.say("журнал:", logf.name)
    if not a.no_browser:
        webbrowser.open(url)
    print("""
  В окне эмулятора F имитирует потерю связи с платой. Повторное нажатие восстанавливает связь.
  Ctrl+C завершает работу эмулятора.
""", flush=True)
    try:
        while esp.poll() is None and pi.poll() is None:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    for p in (pi, esp):
        if p.poll() is None:
            p.send_signal(signal.SIGTERM)
    for p in (pi, esp):
        try:
            p.wait(3)
        except Exception:  # noqa: BLE001
            p.kill()
    common.say("остановлено")


if __name__ == "__main__":
    main()
