#!/usr/bin/env python3
"""Автотест всего принтера на компьютере, без окон (минуты две):

    python3 dev/selftest.py

Запускает эмулятор ESP32, службу принтера и плеер с частотой 60 Гц без вывода изображения.
В тест входят семь сценариев.

  1. Четыре мишени в меню проектора, остановка мотора и печать с экрана ESP32.
  2. Печать через HTTP API. Проверяем число оборотов и равномерность дозы без пропуска кадров.
  3. При потере связи с ESP32 проектор гаснет, а печать останавливается с ошибкой.
  4. Печать останавливается кнопкой «Стоп» в браузере.
  5. Проектор загружает тестовые картинки.
  6. Печать из SpinSlicer ждёт подтверждения на экране. Одно нажатие «←» не прерывает печать.
  7. Файл .spin для другого направления вращения приходит по Wi-Fi. Кадры идут в обратном порядке.

Это проверка логики и связи. Для проверки задержек на Raspberry Pi запусти player bench.
"""
import hashlib
import http.client
import json
import os
import shutil
import sys
import time
import urllib.request
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

FILE = "quick_12rpm.mp4"  # 120 frames, 5 s per turn, plan: 2 turns
results = []


def check(name, ok, detail=""):
    results.append((name, ok))
    print(("  ✔ " if ok else "  ✘ ") + name + (f"  ({detail})" if detail else ""), flush=True)
    return ok


class Bench:
    def __init__(self):
        self.dir = os.path.join(common.WORK, "selftest")
        shutil.rmtree(self.dir, ignore_errors=True)
        os.makedirs(self.dir)
        self.usb = os.path.join(common.WORK, "usb")
        common.make_videos(self.usb, only=[FILE])
        self.usb_one = os.path.join(self.dir, "usb")  # a stick with just the quick video
        os.makedirs(self.usb_one)
        for ext in (".mp4", ".spin.json"):
            os.symlink(os.path.join(self.usb, FILE.replace(".mp4", ext)), os.path.join(self.usb_one, FILE.replace(".mp4", ext)))
        data = common.data_dir(os.path.join(self.dir, "data"), warmup_min=0, delay_s=0.5)
        self.inject = os.path.join(self.dir, "inject.txt")
        self.log = open(os.path.join(self.dir, "selftest.log"), "w")
        self.esp, tty = common.start_esp(["--headless", "--inject", self.inject], log=self.log)
        self.port = common.free_port(18080)
        self.pi = common.start_pi(tty, self.port, data, self.usb_one, out="null", projector="640x400", log=self.log)
        self.url = f"http://127.0.0.1:{self.port}"

    def api(self, path, body=None):
        req = urllib.request.Request(self.url + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())

    def state(self):
        return self.api("/api/state")

    def keys(self, *lines, gap=0.6):
        for line in lines:
            # The simulator consumes and unlinks the file every 100 ms. Publish
            # a complete command so it cannot read an empty file during open().
            pending = self.inject + ".tmp"
            with open(pending, "w") as f:
                f.write(line + "\n")
            deadline = time.monotonic() + 3
            while os.path.exists(self.inject):
                if time.monotonic() >= deadline:
                    raise TimeoutError("Эмулятор не прочитал предыдущую команду")
                time.sleep(0.01)
            os.replace(pending, self.inject)
            time.sleep(gap)

    def wait(self, cond, timeout, step=0.2):
        t = time.monotonic()
        s = None
        while time.monotonic() - t < timeout:
            try:
                s = self.state()
            except OSError:  # The controller is still starting.
                s = None
            if s and cond(s):
                return s
            time.sleep(step)
        return s or self.state()

    def close(self):
        for p in (self.pi, self.esp):
            p.terminate()
        for p in (self.pi, self.esp):
            try:
                p.wait(3)
            except Exception:  # noqa: BLE001
                p.kill()


def check_calibration(b):
    def keys(sequence):
        b.keys(*("KEY " + k for k in sequence.split()), gap=0.32)

    keys("DOWN DOWN OK DOWN OK")  # Settings -> Projector
    for mode, name in (("focus", "Фокус"), ("fit", "Подгонка под колбу"),
                       ("collimation", "Коллимация"), ("runout", "Биение колбы")):
        keys("OK")
        s = b.wait(lambda s: s["pattern"] == mode, 4)
        owner = s["fit"] == "screen" if mode == "fit" else s["optics"] == mode
        if not check(name, owner and s["pattern"] == mode and s["motor_rpm"] == 0):
            raise RuntimeError(f"Мишень {mode} не появилась, журнал {b.log.name}")
        if mode == "runout":
            keys("OK")
            s = b.wait(lambda s: s["motor_rpm"] > 0, 3)
            check("Мотор запущен отдельно, границы на месте", s["motor_rpm"] > 0 and s["pattern"] == mode)
            b.api("/api/stop", {})
            s = b.wait(lambda s: s["motor_rpm"] == 0 and s["pattern"] == "black", 5)
            check("Стоп со страницы гасит мишень и останавливает колбу",
                  s["motor_rpm"] == 0 and s["pattern"] == "black" and not s["optics"])
        else:
            keys("BACK")
            s = b.wait(lambda s: s["pattern"] == "black", 4)
            check(f"Выход из режима «{name}» гасит мишень",
                  s["pattern"] == "black" and not s["optics"] and not s["fit"])
            keys("DOWN")
    keys("DOWN OK")  # exposure is immediately below the last target
    check("экспозиция открывается без засветки", b.state()["pattern"] == "black")
    keys("BACK BACK BACK UP UP")  # edit -> Projector -> Settings -> home -> Print


def main():
    common.say("собираю")
    common.build()
    b = Bench()
    try:
        common.say("запускаю эмулятор ESP32, службу принтера и плеер. Журнал в", b.log.name)
        s = b.wait(lambda s: s["esp"] and s["projector"], 15)
        check("Служба принтера видит ESP32 и проектор", s["esp"] and s["projector"], f"движок: {s.get('engine')}")
        files = b.api("/api/files")
        f = next((x for x in files if x["name"] == FILE), None)
        check("видео с «флешки» в списке", bool(f), f and f"{f['frames']} кадров, {f['rpm']:.1f} об/мин, план {f.get('plan_revs')} об")
        fid = f["id"]

        print("\n1. Калибровка и печать с экрана ESP32")
        time.sleep(max(0, 3.2 - 0))  # the boot screen leaves by itself after 2.6 s
        check_calibration(b)
        b.keys("KEY OK", gap=0.2)  # Печать: the list comes from the Pi (ffprobe on a fresh library can take a while)
        t_list = time.monotonic()
        while "PI > FL END" not in open(b.log.name).read() and time.monotonic() - t_list < 30:
            time.sleep(0.2)
        time.sleep(0.8)
        b.keys("KEY OK", "KEY OK", gap=1.0)  # first video → ПЕЧАТЬ
        s = b.wait(lambda s: s["state"] in ("print", "error"), 30)
        check("кнопка ПЕЧАТЬ на экране запустила печать", s["state"] == "print", s["msg"])
        s = b.wait(lambda s: s["state"] in ("done", "error", "idle"), 30)
        h = s["history"][-1] if s["history"] else {}
        check("печать закончилась сама после 2 оборотов", s["state"] == "done" and h.get("revs") == 2, s["msg"])
        # A click queued on the progress view must not rate the job. The
        # firmware accepts feedback 450 ms after DONE reaches the screen.
        time.sleep(0.65)
        b.keys("KEY OK", gap=0.1)  # «Как получилось?» → Норма
        s = b.wait(lambda v: v["history"] and v["history"][-1].get("result") is not None, 3, step=.1)
        h = s["history"][-1]
        check("ответ «Как получилось?» с экрана записан", h.get("result") == "ok", str(h.get("result")))

        print("\n2. Печать со страницы: 3 оборота, проверка дозы")
        t0 = time.monotonic()
        r = b.api("/api/print", {"id": fid, "revs": 3, "delay_s": 0.5})
        check("страница запустила печать", r["ok"], r.get("error") or "")
        s = b.wait(lambda s: s["state"] in ("done", "error", "idle"), 40)
        took = time.monotonic() - t0
        h = s["history"][-1]
        exp_flips = 3 * 5.0 * 60  # 3 turns x 5 s x 60 Hz
        check("ровно 3 оборота", s["state"] == "done" and h["revs"] == 3, f"{took:.1f} с с разгоном")
        check("свет горел 3 × 5 с (±2 кадра)", abs(h.get("flips", 0) - exp_flips) <= 2, f"{h.get('flips')} кадров, ждали {exp_flips:.0f}")
        check("ни одного пропущенного vsync", h.get("missed_vsync") == 0, str(h.get("missed_vsync")))
        # 60 Hz / 24 fps = 2.5: each frame stays up 2 or 3 refreshes per turn (as with any video
        # player), so 6..9 over 3 turns. The frame where the light came on is lit in pieces in the
        # first and the last turn: it may get one refresh more or less. No frame may be skipped.
        check("все кадры дошли до выхода", 0 < h.get("presented_frames", 0) == h.get("frames_per_rev"),
              f"{h.get('presented_frames')} из {h.get('frames_per_rev')}")
        lo, hi = h.get("dose_min", 0), h.get("dose_max", 99)
        check("каждый кадр показан 2–3 обновления за оборот, ни один не пропущен", lo >= 3 * 2 - 1 and hi <= 3 * 3 + 1,
              f"за 3 оборота от {lo} до {hi} обновлений экрана, среднее {h.get('dose_mean')}")

        print("\n3. ESP32 завис посреди печати")
        r = b.api("/api/print", {"id": fid, "revs": 4, "delay_s": 0.5})
        s = b.wait(lambda s: s["state"] in ("print", "error"), 30)
        check("до обрыва мотор вращается", r["ok"] and s["state"] == "print" and s["motor_rpm"] > 0,
              r.get("error") or s["msg"])
        time.sleep(1.5)
        t_f = time.monotonic()
        b.keys("FAULT freeze", gap=0)
        s = b.wait(lambda s: s["state"] in ("error", "done", "idle"), 6, step=0.05)
        check("печать остановлена с ошибкой", s["state"] == "error", f"«{s['msg']}» через {time.monotonic() - t_f:.1f} с")
        log = open(b.log.name).read()
        check("Проектор погас, когда перестали поступать данные об угле", "угол от ESP не приходит" in log)
        b.keys("FAULT ok", gap=0.15)  # recover before the independent board timeout
        s = b.wait(lambda s: s["esp"] and s["motor_rpm"] == 0 and not s.get("motor_stopping"), 8, step=0.1)
        check("после восстановления связи мотор остановился без нажатия кнопки",
              s["esp"] and s["state"] == "error" and s["motor_rpm"] == 0 and not s.get("motor_stopping"),
              f"{s['motor_rpm']} об/мин")

        print("\n4. Стоп со страницы")
        r = b.api("/api/print", {"id": fid, "revs": 4, "delay_s": 0.5})
        s = b.wait(lambda s: s["state"] in ("print", "error"), 30)
        check("после сбоя запустилась новая печать", r["ok"] and s["state"] == "print", r.get("error") or s["msg"])
        time.sleep(1.0)
        b.api("/api/stop", {})
        s = b.wait(lambda s: s["state"] != "print" and s["motor_rpm"] == 0, 7, step=0.05)
        check("«Стоп» остановил печать и мотор", s["state"] == "idle" and s["motor_rpm"] == 0,
              f"{s['state']}, {s['motor_rpm']} об/мин")

        print("\n5. Тестовые картинки проектора")
        for pat in ("grid", "center", "black"):
            r = b.api("/api/projector", {"pattern": pat})
            check(f"картинка «{pat}»", r["ok"], r.get("error") or "")
        time.sleep(0.5)
        check("Плеер прочитал тестовые изображения", "не читается картинка" not in open(b.log.name).read())

        print("\n6. Печать из SpinSlicer: «да» на экране принтера")
        r = b.api("/api/print", {"id": fid, "revs": 3, "delay_s": 0.5, "confirm": True})
        check("задание принято и ждёт экрана", r["ok"] and r["request"]["state"] == "waiting_confirm", r.get("error") or "")
        time.sleep(1.5)
        s = b.state()
        check("пока нет «да», ничего не крутится", s["state"] == "idle" and s["motor_rpm"] == 0)
        check("экран спросил «Печатать?»", "PI > ASK 3 " in open(b.log.name).read())
        b.keys("KEY OK", gap=0.2)  # → да
        s = b.wait(lambda s: s["state"] in ("print", "error"), 30)
        check("«да» на экране запустило печать", s["state"] == "print" and s["request"]["state"] == "started", s["msg"])
        time.sleep(1.0)
        b.keys("KEY BACK", gap=1.0)  # one ← only asks
        check("одно «←» не остановило печать", b.state()["state"] == "print", b.state()["state"])
        b.keys("KEY BACK", gap=0)  # the second one within 3 s stops
        s = b.wait(lambda s: s["state"] != "print" and s["motor_rpm"] == 0, 7, step=0.05)
        check("второе «←» остановило печать и мотор, и сказано кто",
              s["state"] == "idle" and s["motor_rpm"] == 0 and "экрана" in s["msg"], s["msg"])
        b.api("/api/print", {"id": fid, "confirm": True})
        time.sleep(1.0)
        b.keys("KEY BACK", gap=1.0)  # ← нет
        s = b.state()
        check("«нет» на экране отменило задание", s["request"]["state"] == "cancelled" and s["state"] == "idle",
              s["request"]["state"])

        print("\n7. Файл .spin по сети, нарезан для вращения в другую сторону")
        spin = os.path.join(b.dir, "reverse.spin")
        video = open(os.path.join(b.usb, FILE), "rb").read()
        meta = {"format": "spin", "version": 1, "name": "reverse",
                "video": {"file": "video.mp4", "sha256": hashlib.sha256(video).hexdigest(), "frames": 120, "fps": 24,
                          "width": 640, "height": 400, "frames_per_rev": 120, "rotation": "cw_from_top",
                          "frame0_angle_deg": 30.0},
                "plan": {"revolutions": 2.0, "tolerance_pct": 5.0}}
        with zipfile.ZipFile(spin, "w", zipfile.ZIP_STORED) as z:
            z.writestr("spin.json", json.dumps(meta))
            z.writestr("video.mp4", video)
        c = http.client.HTTPConnection("127.0.0.1", b.port, timeout=30)
        c.request("PUT", "/api/files/reverse.spin", body=open(spin, "rb").read())
        r = json.loads(c.getresponse().read())
        check(".spin загружен", r.get("ok") and r["info"].get("reversed"), r.get("error") or "обратный ход")
        r = b.api("/api/print", {"id": "lib/reverse.spin", "delay_s": 0.5})
        check("печать .spin запущена", r["ok"], r.get("error") or "")
        s = b.wait(lambda s: s["state"] in ("done", "error", "idle"), 40)
        h = s["history"][-1]
        check("2 оборота по расчёту, кадры в обратном порядке", s["state"] == "done" and h["revs"] == 2 and h.get("reversed"),
              s["msg"] or f"{h.get('flips')} кадров")
        check("все кадры дошли до выхода", 0 < h.get("presented_frames", 0) == h.get("frames_per_rev"),
              f"{h.get('presented_frames')} из {h.get('frames_per_rev')}")
        lo, hi = h.get("dose_min", 0), h.get("dose_max", 99)
        check("в обратном порядке каждый кадр тоже показан 2–3 обновления за оборот", lo >= 2 * 2 - 1 and hi <= 2 * 3 + 1,
              f"от {lo} до {hi}")
        check("журнал для SpinSlicer", b.api("/api/history")["prints"][-1]["file"] == "reverse.spin")
        check("профиль принтера для SpinSlicer", b.api("/api/printer")["projector"]["width"] == 640)

        print("\n8. Старый .spin без расчёта, подгонка кадра и оценка засветки")
        # Exercise the real LOADFIT pipeline, not just the control messages.
        # The whole 640 px test image represents the old vial. Use narrower,
        # off-centre edges so an offset applied twice would change the result.
        meta.update(name="legacy", plan={"revolutions": None, "tolerance_pct": 10},
                    printer={"projector": {"vial_width_px": 640}}, resin={"id": "test-clear"})
        with zipfile.ZipFile(spin, "w", zipfile.ZIP_STORED) as z:
            z.writestr("spin.json", json.dumps(meta))
            z.writestr("video.mp4", video)
        c.request("PUT", "/api/files/legacy.spin", body=open(spin, "rb").read())
        r = json.loads(c.getresponse().read())
        c.close()
        check("старый файл принят", r.get("ok"), r.get("error") or "")
        b.api("/api/fit", {"action": "start"})
        r = b.api("/api/fit", {"action": "save", "left": 210, "right": 450})
        check("границы колбы сохранены", r.get("ok"), r.get("error") or "")
        b.api("/api/settings", {"factor": 1.5})
        legacy = {"id": "lib/legacy.spin"}
        plan = b.api("/api/plan", legacy)
        fit = plan.get("vial_fit") or {}
        check("640 пикселей вписаны в 240 со сдвигом",
              (fit.get("source_width"), fit.get("left"), fit.get("vial_width")) == (640, 210, 240))
        check("при 150 % время выросло с 25 до 37,5 с",
              plan["reference_revs"] == 5 and abs(plan["time_s"] - 37.5) < 0.001)
        r = b.api("/api/print", dict(legacy, plan_id=plan["plan_id"], revision=plan["revision"]))
        check("печать с подгонкой запущена", r.get("ok"), r.get("error") or "")
        s = b.wait(lambda s: s["state"] in ("done", "error", "idle"), 65)
        h = s["history"][-1]
        check("плеер подтвердил подгонку и завершил печать",
              s["state"] == "done" and h.get("vial_fit") == fit and h.get("effective_pct") == 150 and
              h.get("presented_frames") == 120, s["msg"])
        feedback = b.api("/api/result", {"n": h["n"], "result": "under"})
        after = b.api("/api/plan", legacy)
        check("после недосвета цель 165 %, общая экспозиция 150 %",
              feedback.get("base_pct") == 150 and feedback.get("effective_pct") == 165 and
              abs(after["time_s"] - 41.25) < 0.001)
    finally:
        b.close()
    bad = [n for n, ok in results if not ok]
    print(f"\nИтог: {len(results) - len(bad)} из {len(results)} проверок прошли.", "Всё хорошо!" if not bad else "Не прошли: " + "; ".join(bad))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
