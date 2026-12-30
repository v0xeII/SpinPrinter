#!/usr/bin/env python3
"""Exercise the actual HTTP service and offline C++ UI in a local Chromium.

Optional developer test, requires Playwright and its Chromium binary.
The HTTP listener binds only to loopback. Motors, files, screens, projector,
clock and network on the printer are never touched.
"""
import argparse
import contextlib
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
from unittest import mock
from urllib.parse import urlencode, urlparse

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from test_controller import make_printer, make_spin, server, spin_meta  # noqa: E402


@contextlib.contextmanager
def local_printer():
    with tempfile.TemporaryDirectory() as tmp:
        printer, usb = make_printer(tmp, printer_name="Workshop")
        make_spin(Path(usb) / "Решётка O'Neil.spin", spin_meta(printer={"profile_id": printer.settings["printer_id"]}))
        make_spin(Path(printer.lib.lib_path("О'Брайен.spin")), spin_meta(name="O'Brien"))
        app = server.App()
        app.lib, app.printer, app.proj = printer.lib, printer, printer.proj

        class Handler(server.Handler):
            pass

        Handler.app = app
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as httpd:
            task = threading.Thread(target=httpd.serve_forever, daemon=True)
            task.start()
            try:
                yield f"http://127.0.0.1:{httpd.server_port}/", printer
            finally:
                httpd.shutdown()
                task.join()
                if printer.fit_tmp is not None:
                    printer.fit_tmp.cleanup()


def viewport(page, w=1260, h=840):
    page.set_viewport_size({"width": w, "height": h})


def no_scroll(frame, scenario):
    width, content = frame.evaluate("() => [innerWidth,document.documentElement.scrollWidth]")
    assert width >= content, (scenario, width, content)


def verify_logo(frame):
    import base64
    import hashlib
    logo = frame.locator("#brandMark")
    logo.evaluate("img => img.decode()")
    src = logo.get_attribute("src")
    assert src == frame.locator("#brandIcon").get_attribute("href")
    assert src.startswith("data:image/svg+xml;base64,")
    # SpinSlicer/assets/spinslicer.svg and website/logo.svg, without re-drawing its S or arrow.
    assert hashlib.sha256(base64.b64decode(src.split(",", 1)[1])).hexdigest() == (
        "c5be1bb8e8292cfd0d33e21c941f031add1bf66294ff20d4897e5ce7fbb68fc3")


def verify_projection_geometry(frame):
    # A lit point at (+9, +6) seen from above. Synthesize its horizontal
    # positions analytically. Test two directions, a shifted optical axis and
    # unevenly spaced sampled frame numbers on a 37-frame turn.
    result = frame.evaluate("""() => {
      const cases=[];
      for(const total of [37,360,1200]) for(const dir of [-1,1]){
        const rows=new Uint8Array(36*192);
        for(let i=0;i<36;i++){
          const a=Math.floor(i*total/36)*2*Math.PI/total;
          const u=108 + 9*Math.cos(a)-dir*6*Math.sin(a);
          for(let x=0;x<192;x++) rows[i*192+x]=Math.round(250*Math.exp(-.5*((x-u)/.85)**2));
        }
        const data=meanSection(rows,{direction:dir,left:78,right:139,total,views:36},61);
        const idx=data.indexOf(Math.max(...data));
        cases.push([idx%61-30,30-Math.floor(idx/61),Math.round(data[idx])]);
      }
      return cases;
    }""")
    assert all(x == 9 and y == 6 and v > 200 for x,y,v in result), result
    print("Sections: all 6 positions match (+9, +6), both directions and uneven angles OK")


def verify_interruption(page, url, pr):
    """The printer has several independent clients, none owns the whole UI."""
    viewport(page, 375, 640)
    loc = page.locator
    page.goto(url)
    expect(loc("#files .go")).to_have_count(2)
    loc("#files .go").last.click()
    expect(loc("#shGo")).to_be_enabled()
    loc("#shFrames").click()
    expect(loc("#film")).to_be_visible()
    with pr.lock:
        pr.job = dict(file="С экрана.spin", time_s=30, rpm=4, revs=2, progress=0,
                      frames_per_rev=1200, decoded_frames=390)
        pr.state, pr.wait = "wait", (0, "frames")
    expect(loc("#context")).to_have_text("Подготовка кадров")
    expect(loc("#sheet")).to_be_hidden()
    expect(loc("#leftTime")).to_have_text("390 / 1200")
    expect(loc("#fraction")).to_have_text("32%")
    expect(loc("#turn")).to_be_hidden()
    expect(loc("#track")).to_have_attribute("aria-label", "Подготовка кадров")
    with pr.lock:
        pr.wait, pr.job["progress"] = None, .27
        pr.state = "print"
    expect(loc("#fraction")).to_have_text("27%")
    expect(loc("#turn")).to_be_visible()
    expect(loc('#heroBtns [data-act="stop"]')).to_have_count(1)
    expect(loc("#sheet")).to_be_hidden()
    expect(loc('[data-act="stop"]')).to_be_in_viewport()
    assert not page.evaluate("document.querySelector('.wrap').inert")
    assert page.evaluate("!filmRequest && !prepared && !original")
    expect(loc("#files .go").first).to_be_disabled()
    loc('[data-act="stop"]').click()
    page.wait_for_function("() => !submitting")
    assert pr.stop_flag.wait(1)
    with pr.lock:
        pr.state, pr.job = "idle", None
        pr.stop_flag.clear()
    expect(loc("#files .go").first).to_be_enabled()
    loc("#files .go").first.click()
    expect(loc("#shGo")).to_be_enabled()
    fid = pr.lib.list()[0]["id"]
    with mock.patch.object(pr, "send_shape"):
        assert pr.ask(fid) is None
    expect(loc("#sheet")).to_be_hidden()
    loc('[data-act="decline"]').click()
    expect(loc('[data-act="decline"]')).to_have_count(0)
    assert pr.request["state"] == "cancelled"
    assert not pr.history
    with pr.lock:
        pr.request = None
        pr.state, pr.motor_requested, pr.motor_rpm = "done", True, 3.2
        pr.warm.connected = False
    expect(loc('[data-act="motorOff"]')).to_be_in_viewport()
    expect(loc("#files .go").first).to_be_disabled()
    loc('[data-act="motorOff"]').click()
    expect(loc('[data-act="motorOff"]')).to_have_count(0)
    assert not pr.motor_requested and "SPIN 0" in pr.esp.sent
    with pr.lock:
        pr.state, pr.msg, pr.motor_rpm = "error", pr.ANGLE_LOST, 12
        pr.esp.sent.clear()
    expect(loc("#notice")).to_contain_text("ESP32 не передаёт угол колбы")
    loc("#lang").click()
    expect(loc("#notice")).to_contain_text("No vial angle data from ESP32")
    loc("#lang").click()
    expect(loc("#mOn")).to_be_disabled()
    expect(loc("#mOff")).to_be_enabled()
    expect(loc("#files .go").first).to_be_disabled()
    expect(loc('[data-act="stop"]')).to_be_in_viewport()
    with page.expect_response("**/api/stop"):
        loc('[data-act="stop"]').click()
    assert "SPIN 0" in pr.esp.sent
    with mock.patch.object(pr.esp, "query_pos", return_value=None):
        pr._poll_motor()
    with pr.lock:
        pr.motor_rpm = 0  # an old value does not acknowledge the stop
    page.wait_for_function("() => S.motor_stopping && S.motor_rpm===0")
    expect(loc("#mOff")).to_be_enabled()
    expect(loc("#mOn")).to_be_disabled()
    with mock.patch.object(pr.esp, "query_pos", return_value=(12, 0, False)):
        pr._poll_motor()
    expect(loc('[data-act="stop"]')).to_have_count(0)
    with pr.lock:
        pr.state, pr.msg, pr.motor_rpm, pr.warm.connected = "idle", "", 0, True
    viewport(page)
    print("Web: remote start, stop from viewer, remote confirmation and manual rotation OK")


def verify_web(page, url, pr):
    page.goto(url)
    verify_logo(page)
    verify_projection_geometry(page)
    loc = page.locator
    expect(loc("#printer")).to_be_visible()
    expect(loc("#files .go")).to_have_count(2)
    assert page.evaluate("document.querySelectorAll('template#mascot').length===1")
    assert page.evaluate("document.querySelectorAll('[data-i]').length===Array.from(document.querySelectorAll('[data-i]')).filter(e=>e.textContent && !e.textContent.includes('undefined')).length")
    loc("#query").fill("решёт")
    expect(loc("#files .go")).to_have_count(1)
    loc("#query").fill("пусто")
    expect(loc("[data-clear]")).to_be_visible()
    loc("[data-clear]").click()
    loc('#source [data-src="lib"]').click()
    expect(loc("#files .go")).to_have_count(1)
    loc("#files .go").click()
    expect(loc("#shName")).to_have_text("О_Брайен.spin")  # local upload normalizes the apostrophe
    expect(loc("#shGo")).to_be_enabled()
    page.keyboard.press("Escape")
    expect(loc("#sheet")).to_be_hidden()
    assert page.evaluate("document.activeElement.classList.contains('go')")
    loc('#source [data-src=""]').click()
    loc("#files .go").filter(has_text="Решётка").click()
    expect(loc("#shGo")).to_be_enabled()
    # Invalid demo MP4, then a controlled decoder. Closing either way keeps
    # the edited form, and Start is never actionable from the viewer.
    with mock.patch.object(pr, "frame", return_value=None):
        loc("#shFrames").click()
        expect(loc("#retryFrame")).to_be_visible()
        expect(loc("#shGo")).to_be_hidden()
        expect(loc("#shGo")).to_be_disabled()
    def decoded(preview):
        with preview.cv:
            preview.frames = [bytes([i + 50]) * (192 * 120) for i in range(len(preview.indices))]
            preview.finished = True
            preview.cv.notify_all()
    with mock.patch.object(server.FramePreview, "_decode", decoded):
        loc("#retryFrame").click()
        expect(loc("#counter")).to_have_text("Кадр 1 / 1200")
        expect(loc("#guide")).to_be_hidden()
        expect(loc("#section")).to_be_hidden()
        pr.settings["calibrated"] = True
        loc("#sweep").click()
        expect(loc("#counter")).to_have_text("В выборке · 36")
        expect(loc("#spill")).to_have_text("Свет за обоими краями")
        assert page.evaluate("""() => {
            const [r,g,b]=$("frameCanvas").getContext("2d").getImageData(0,0,1,1).data;
            return r===85 && r>g && g>b;
        }""")
        loc("#section").click()
        expect(loc("#sectionView")).to_be_visible()
        expect(loc("#sectionMap")).to_have_css("opacity","1")
        expect(loc("#shGo")).to_be_hidden()
        expect(loc("#counter")).to_have_text("Высота в кадре 50%")
        loc("#sectionHeight").press("Home")
        expect(loc("#counter")).to_have_text("Высота в кадре 0%")
        loc("#sectionHeight").press("End")
        expect(loc("#counter")).to_have_text("Высота в кадре 100%")
        page.wait_for_function('() => $("sectionMap").style.opacity==="1"')
        assert page.evaluate("""() => {
            const c=$("sectionMap").getContext("2d").getImageData(112,112,1,1).data;
            return c[3]===255 && c[0]>c[2] && c[2]>c[1];
        }""")
        loc("#sectionFace").click()
        expect(loc("#counter")).to_have_text("Высота в кадре 50%")
        loc("#section").click()
        expect(loc("#sectionView")).to_be_hidden()
        expect(loc("#seek")).to_be_visible()
        pr.settings["calibrated"] = False
        loc("#seek").press("End")
        expect(loc("#sweep")).to_have_attribute("aria-pressed", "false")
        expect(loc("#counter")).to_have_text("Кадр 1167 / 1200")
        expect(loc("#spill")).to_be_hidden()
        assert page.evaluate("document.querySelector('#frameCanvas').getContext('2d').getImageData(0,0,1,1).data[0]") == 85
        page.keyboard.press("Escape")
        expect(loc("#shFrames")).to_be_focused()
        expect(loc("#shGo")).to_be_enabled()
    assert pr.state == "idle" and not pr.proj.sent
    # The printer does not start on preview, even while the speed is edited.
    loc("#shRpm").fill("4")
    expect(loc("#shSum")).to_contain_text("Предел")
    expect(loc("#shGo")).to_be_disabled()
    loc("#shRpm").fill("1.8")
    expect(loc("#shTurns")).to_have_value("6")
    expect(loc("#autoTurns")).to_have_attribute("aria-pressed", "true")
    loc("#shTurns").fill("4")
    expect(loc("#shGo")).to_be_enabled()
    assert pr.state == "idle"
    loc("#autoTurns").click()
    expect(loc("#shGo")).to_be_enabled()
    expect(loc("#shTurns")).to_have_value("6")
    expect(loc("#autoRpm")).to_have_attribute("aria-pressed", "false")
    expect(loc("#shRpm")).to_have_value("1,8")
    loc("#shTurns").fill("4")
    loc("#shFactor").fill("110")
    expect(loc("#shTurns")).to_have_value("7")
    expect(loc("#autoTurns")).to_have_attribute("aria-pressed", "true")
    loc("#shFactor").fill("100")
    loc("#autoRpm").click()
    expect(loc("#shGo")).to_be_enabled()
    expect(loc("#autoRpm")).to_have_attribute("aria-pressed", "true")
    loc("#shRpm").fill("1.8")
    loc("#shTurns").fill("4")
    loc("#shFrames").click()
    expect(loc("#shGo")).to_be_hidden()
    loc("#frameBack").click()
    expect(loc("#shTurns")).to_have_value("4")
    expect(loc("#shRpm")).to_have_value("1,8")
    loc("#delay").fill("")
    expect(loc("#shGo")).to_be_disabled()
    loc("#delay").fill("0")
    expect(loc("#shGo")).to_be_enabled()
    pr.settings["offset_px"] += 1
    loc("#shGo").click()
    expect(loc("#shSum")).to_contain_text("изменились")
    expect(loc("#shGo")).to_be_disabled()
    assert pr.state == "idle" and not pr.history
    loc("#shBack").click()
    loc("#files .go").filter(has_text="Решётка").click()
    expect(loc("#shGo")).to_be_enabled()
    loc("#shRpm").fill("1.8")
    loc("#shTurns").fill("4")
    expect(loc("#shGo")).to_be_enabled()
    pr.proj.finished = "4798 2 0 5 4.0 1.0 1198"
    loc("#shGo").click()
    expect(loc("#state")).to_have_text("Печать завершена", timeout=14000)
    expect(loc("#notice")).to_contain_text("1198 / 1200")
    assert len(pr.history) == 1 and pr.history[0]["rpm"] == 1.8 and pr.history[0]["revs"] == 4
    loc('[data-result="ok"]').click()
    expect(loc('[data-result="ok"]')).to_have_count(0)
    assert pr.history[0]["result"] == "ok"
    loc('[data-tab="log"]').click()
    expect(loc("#hist .w").first).to_contain_text("1198 / 1200")
    expect(loc("#hist .w").first).to_contain_text("Задержки HDMI 2")
    loc("#hist button").first.click()
    expect(loc("#shGo")).to_be_enabled()
    expect(loc("#shRpm")).to_have_value("1,8")
    expect(loc("#shTurns")).to_have_value("4")
    expect(loc("#fromLog")).to_contain_text("#1")
    assert len(pr.history) == 1 and pr.state == "done"
    loc("#shBack").click()
    loc('[data-tab="projector"]').click()
    loc("#expN").fill("110")
    loc("#expN").press("Tab")
    page.wait_for_function("() => S.settings.factor===1.1")
    assert pr.settings["factor"] == 1.1
    loc("#fitStart").click()
    expect(loc("#fitEditor")).to_be_visible()
    loc("#fitLeft").press("ArrowLeft")
    loc("#fitRight").press("ArrowRight")
    before = page.evaluate("[fit.left,fit.right]")
    expect(loc("#fit [role=slider]")).to_have_count(2)
    expect(loc("#fit [data-edge=width], #fit [data-edge=band]")).to_have_count(0)
    expect(loc("#projector #pDiam")).to_be_disabled()
    loc('.fit-jog [data-edge=left][data-step="-1"]').click()
    assert page.evaluate("[fit.left,fit.right]") == [before[0]-1, before[1]]
    loc("#fitRight").press("Shift+ArrowLeft")
    assert page.evaluate("[fit.left,fit.right]") == [before[0]-1, before[1]-10]
    loc("#memory summary").click()
    loc("#previous button").first.click()
    assert page.evaluate("[fit.left,fit.right]") == [before[0]+1, before[1]-1]
    expect(loc("#fitLeft")).to_be_focused()
    loc("#fitLeft").press("ArrowRight")
    loc("#fitRight").press("ArrowRight")
    loc("#fitSave").click()
    expect(loc("#fitEditor")).to_be_hidden()
    assert pr.settings["calibrated"] and not pr.fit_owner
    loc("#fitStart").click()
    expect(loc("#fitEditor")).to_be_visible()
    loc("#fitLeft").press("Shift+ArrowLeft")
    loc("#fitSave").click()
    expect(loc("#fitEditor")).to_be_hidden()
    saved = pr.settings["vial_px"]
    loc("#fitStart").click()
    expect(loc("#fitEditor")).to_be_visible()
    loc("#memory summary").click()
    loc("#previous button").nth(1).click()
    assert page.evaluate("fit.right-fit.left") == saved - 10
    loc("#fitBack").click()
    expect(loc("#fitEditor")).to_be_hidden()
    assert pr.settings["vial_px"] == saved and not pr.fit_owner
    loc('[data-tab="settings"]').click()
    loc("#wiring summary").click()
    expect(loc("#wireRetry")).to_be_visible()
    pr.esp.pins = "9,8,6,7,5,-1,1,40,0,0,1,2,3,4,0,0,0,0,10,21"
    pr.esp.buzzer = 20
    loc("#wireRetry").click()
    expect(loc("#pinout li")).to_have_count(16)
    expect(loc("#pinout li").first).to_have_text("CS5")
    expect(loc("#pinout li").last).to_have_text("STEP0")
    expect(loc("#pinout .dial")).to_have_count(3)
    original_size = page.viewport_size
    for width in (320, 375, 416, 768, 1366):
        page.set_viewport_size({"width": width, "height": 740})
        left, right = (row.bounding_box() for row in loc("#pinout ol").all())
        assert right["x"] - (left["x"] + left["width"]) >= 50, (width, left, right)
        assert right["x"] + right["width"] <= width and left["y"] == right["y"]
    page.set_viewport_size(original_size)
    loc("#pName").fill("Мастерская")
    loc("#pSave").click()
    expect(loc("#context")).to_have_text("Мастерская")
    loc('[data-tab="log"]').click()
    loc("#hist button").first.click()
    expect(loc("#shSum")).to_contain_text("изменились")
    expect(loc("#shGo")).to_be_disabled()
    loc("#shBack").click()
    for lang in ("ru", "en"):
        if page.evaluate("document.documentElement.lang") != lang:
            loc("#lang").click()
        for tab in ("settings", "projector", "log", "library"):
            loc("[data-tab="+tab+"]").click()
            for width in (320, 375, 414, 544, 553, 705, 861, 1024, 1440):
                viewport(page, width)
                no_scroll(page, tab+" "+lang)
        loc("#theme").click()
        loc("#files .go").first.click()
        expect(loc("#shGo")).to_be_enabled()
        for width in (320, 375, 768, 1024):
            viewport(page, width, 610)
            no_scroll(page, "dialog "+lang)
            assert page.evaluate("document.querySelector('.box').scrollWidth<=document.querySelector('.box').clientWidth")
        loc("#shBack").click()
    assert len(pr.history)==1
    print("Web: plans, starts, feedback, restore, calibration, stale data and RU/EN widths OK")
    print("Test stream size:", len(json.dumps(pr.panel_status(), separators=(",", ":"), ensure_ascii=False).encode()))
    viewport(page)


def verify_legacy_exposure(page):
    with local_printer() as (url, pr):
        make_spin(Path(pr.lib.lib_path("legacy.spin")), spin_meta(
            name="legacy", video_frames=120, video_frames_per_rev=120, video_fps=30,
            plan={"revolutions": None, "tolerance_pct": 10},
            resin={"id": "test-clear", "name": "Clear"},
            printer={"projector": {"vial_width_px": 720}}))
        pr.on_esp_event("EXPOSURE SET 150")
        pr.on_esp_event("FIT START")
        pr.on_esp_event("FIT SAVE 520 760")
        page.goto(url)
        loc = page.locator
        job = loc("#files .go").filter(has_text="legacy")
        job.click()
        expect(loc("#shGo")).to_be_enabled()
        expect(loc("#shFactor")).to_be_visible()
        expect(loc("#shFactor")).to_have_value("150")
        expect(loc("#shTurns")).to_have_value("7")
        expect(loc("#shPlan")).to_contain_text("100% = 20")
        expect(loc("#shPlan")).to_contain_text("30")
        expect(loc("#shSum")).to_contain_text("колб")
        loc("#shGo").click()
        expect(loc("#state")).to_have_text("Печать завершена", timeout=14000)
        assert pr.history[-1]["effective_pct"] == 150
        assert abs(pr.history[-1]["time_s"] - 30) < .001
        loc('[data-result="under"]').click()
        expect(loc("#toast")).to_contain_text("165%")
        expect(loc("#toast")).to_contain_text("150%")
        loc('[data-tab="library"]').click()
        job.click()
        expect(loc("#shGo")).to_be_enabled()
        expect(loc("#shFactor")).to_have_value("150")
        expect(loc("#shTurns")).to_have_value("8")
        expect(loc("#shPlan")).to_contain_text("33")
        expect(loc("#shSum")).to_contain_text("165%")
        for width in (320, 375, 1024):
            viewport(page, width, 610)
            no_scroll(page, "legacy target")
        viewport(page)
        loc("#shBack").click()
        assert len(pr.history) == 1 and pr.settings["factor"] == 1.5
    print("Web: legacy .spin, fitted width and 150% base -> 165% after feedback OK")


def verify_optics(page):
    loc = page.locator
    with tempfile.TemporaryDirectory() as tmp:
        for mode in ("fit", "focus", "center", "collimation", "runout"):
            if mode == "center":
                # The older board can still request this mask, the new menu needs no separate centering.
                expect(loc('#more option[value="center"], #more option[value="width"]')).to_have_count(0)
            else:
                if mode == "fit":
                    loc('#choices [data-value="fit"]').click()
                else:
                    loc("#more").select_option(mode)
                assert page.evaluate("s=>boards.every(b=>b.projector.mode===s)", mode)
            for left, right in ((440, 840), (395, 885), (0, 129), (505, 1280)):
                path = (server.fit_pattern(tmp, 1280, 800, left, right) if mode == "fit" else
                        server.optics_pattern(tmp, mode, 1280, 800, left, right))
                blocks = page.evaluate("""([mode,l,r])=>{
                    let blocks=[];opticalMask(mode,l,r,(...rect)=>blocks.push(rect));return blocks;
                }""", [mode, left, right])
                pixels = bytearray(1280*800)
                for x, y, w, h, value in blocks:
                    assert 0 <= x < x+w <= 1280 and 0 <= y < y+h <= 800
                    for row in range(y, y+h):
                        start = row*1280+x
                        pixels[start:start+w] = bytes([value])*w
                assert pixels == Path(path).read_bytes().split(b"\n", 1)[1], (mode, left, right)
    loc("#more").select_option("memory")
    expect(loc(".future .projector-output strong")).to_have_text("Метки совпали")
    assert page.evaluate("boards[1].left===440 && boards[1].projector.left===395")
    for w in (320, 375, 721, 850, 1024, 1440):
        viewport(page, w)
        no_scroll(page, "virtual vial")
    viewport(page)
    loc("#link button[data-value=one]").click()
    loc(".future .back").click()
    expect(loc(".future .projector-output strong")).to_have_text("Поле уже колбы")
    assert page.evaluate("boards[1].projector.left===440 && boards[1].projector.right===840")
    loc(".future .back").click()
    expect(loc(".future .projector-output")).to_be_hidden()
    expect(loc(".base .projector-output")).to_be_visible()
    loc("#link button[data-value=both]").click()
    print("Optics: 20 controller masks match offline masks. Draft preview, Back and blackout OK")


def verify_wifi_handoff(page):
    """Run the actual WASM UI against the Pi worker. Replace only the radio and nmcli."""
    page.select_option("#more", "wifi")
    scan = page.evaluate("""() => {
      const b=boards[1];
      b.events=[];
      b.onEvent=cmd=>b.events.push(cmd.join(" "));
      for (const key of [2,3,...Array(8).fill(3),1,1,3]) {b.key(key); b.advance(340);}
      b.advance(500);
      return b.events.splice(0);
    }""")
    assert scan == ["WIFI SCAN " + b"Studio".hex()], scan

    def receive(lines):
        return page.evaluate("""lines=>{
          const b=boards[1];
          for (const line of lines) b.send(line);
          b.advance(500);
          return b.events.splice(0);
        }""", lines)

    with tempfile.TemporaryDirectory() as tmp:
        pr, _ = make_printer(tmp)
        reply = threading.Event()

        def capture(line):
            pr.esp.sent.append(line)
            if line.startswith(("WIFI END", "WIFI OK ", "WIFI ERROR ")):
                reply.set()
            return True

        pr.esp.send = capture
        rows = "".join(f"no:99:WPA2:{f'Lab {i}'.encode().hex()}\n" for i in range(24))
        rows += f"no:20:WPA2:{b'Studio'.hex()}\n"
        responses = ["wlan0:wifi:disconnected\n", rows, "", "", "192.0.2.12/24\n", ""]
        with mock.patch.object(server, "_nmcli", side_effect=responses) as nmcli:
            pr.on_esp_event(scan[0])
            assert reply.wait(2)
            assert pr.esp.sent == ["WIFI BEGIN", "WIFI AP 0 20 1 0 Studio", "WIFI END"]
            join = receive(pr.esp.sent)
            # The demo substitutes a known key. No user's input leaves the UI.
            assert join == ["WIFI JOIN 0 " + b"example1".hex()]
            reply.clear()
            pr.esp.sent.clear()
            pr.on_esp_event(join[0])
            assert reply.wait(2)
            assert pr.esp.sent[-2:] == ["NET Studio", "WIFI OK 192.0.2.12"]
            assert receive(pr.esp.sent) == []
            assert nmcli.call_args_list[3].kwargs["password"] == b"example1"
            assert nmcli.call_args_list[-1].args[-2:] == ("connection.autoconnect", "yes")
    print("Wi-Fi: single dial choice, ESP and Pi, 24 stronger networks, saved after DHCP OK")


def verify_comparison(page, path):
    page.goto(path.resolve().as_uri())
    verify_logo(page)
    loc = page.locator
    expect(loc("#warning")).to_be_empty()
    page.keyboard.press("Enter")
    assert page.evaluate("boards.every(b=>b.outputs.at(-1).startsWith('LIST'))")
    loc("#reset").click()
    loc(".future canvas").hover()
    page.mouse.wheel(0, 100)
    page.wait_for_function("() => boards.every(b=>b.rotation===20)")
    loc("#link button[data-value=one]").click()
    loc("#reset").click()
    loc(".future .knob").click()
    assert page.evaluate("!boards[0].outputs.length && boards[1].outputs.at(-1)==='LIST 0'")
    loc("#link button[data-value=both]").click()
    count = page.evaluate("""() => {
      for (const [mode, en] of [['dark',false],['light',true]]) {
        theme=mode;english=en;
        for (const name of Object.keys(screens)) {
          sceneName=name;
          refresh();
          for (const b of boards) {
            let contrast=false;
            for (let i=0;i<b.image.data.length;i+=4) if (b.image.data[i] > 170) {contrast=true;break;}
            if (!contrast) throw Error("Blank frame in "+name);
          }
        }
      }
      theme='dark'; english=false;sceneName='home';refresh();
      return Object.keys(screens).length;
    }""")
    verify_optics(page)
    loc("#more").select_option("wifi")
    # One screen selection joins the guest AP on the ESP and sends a single join to the Pi.
    commands, network = page.evaluate("""() => {
      const b=boards[1];
      for (const key of [2,2,3,3]) {b.key(key); b.advance(340);}
      b.advance(1000);
      return [b.outputs,b.piNetwork];
    }""")
    assert network == 2 and commands == ["WIFI SCAN", "WIFI JOIN"], (network, commands)
    loc('#choices [data-value="connect"]').click()
    assert page.evaluate("boards[1].image.data.slice(0,3).every(v=>v===0)")
    verify_wifi_handoff(page)
    loc("#more").select_option("incomplete")
    assert page.evaluate("boards[1].log[0].shown===358 && boards[1].log[0].total===360")
    loc(".future .knob").click()
    assert page.evaluate("boards[1].log[0].verdict===0")
    loc('#choices [data-value="frames"]').click()
    assert page.evaluate("boards[1].outputs.at(-1).startsWith('VIEW ')")
    before = page.evaluate("boards[1].canvas.toDataURL()")
    loc(".future canvas").hover()
    page.mouse.wheel(0, 100)
    page.wait_for_function("prior=>boards[1].canvas.toDataURL()!==prior", arg=before)
    for w in (320, 360, 375, 420, 721, 850, 1024, 1440):
        viewport(page, w)
        no_scroll(page, "compare")
    viewport(page)
    loc("#webTab").click()
    for version in ("base", "next"):
        loc(f'#webVersions [data-value="{version}"]').click()
        for state in ("ready", "confirm", "preparing", "print", "incomplete", "ap", "offline"):
            loc("#webState").select_option(state)
            frame = page.frames[-1]
            frame.wait_for_function("v=>window.__scenario===v && typeof wifi!=='undefined' && !!wifi", arg=state)
            if state != "offline":
                expect(frame.locator("#printer")).to_be_visible()
            assert frame.locator("#wifi").is_visible() == (state in ("ap", "offline"))
            assert frame.locator("#printer").is_visible() == (state != "offline")
            if state == "confirm" and version=="next":
                expect(frame.locator("#state")).to_have_text("Решётка.spin")
                expect(frame.locator("#meta")).to_have_text("Подтверди запуск на экране принтера")
                expect(frame.locator("#files .go").first).to_be_disabled()
                frame.locator('[data-act="decline"]').click()
                expect(frame.locator("#state")).to_have_text("Готов к печати")
                expect(frame.locator("#files .go").first).to_be_enabled()
            if state == "preparing" and version=="next":
                expect(frame.locator("#context")).to_have_text("Подготовка кадров")
                expect(frame.locator("#leftTime")).to_have_text("120 / 360")
                expect(frame.locator("#fraction")).to_have_text("33%")
                frame.locator('[data-act="stop"]').click()
                expect(frame.locator("#state")).to_have_text("Готов к печати")
            if state == "incomplete" and version=="next":
                expect(frame.locator("#notice")).to_contain_text("358 / 360")
                frame.locator('[data-tab="log"]').click()
                expect(frame.locator(".logrow .w").first).to_contain_text("358 / 360")
                for w in (320, 400, 960):
                    viewport(page, w)
                    no_scroll(frame, "web log")
                viewport(page)
            if state in ("ready", "ap") and version=="next":
                verify_logo(frame)
                expect(frame.locator("#vial,#knot,.brand svg")).to_have_count(0)
                recent = frame.locator("#heroBtns .recent button")
                expect(recent.locator("b")).to_have_text("Решётка.spin")
                expect(recent.locator("small")).to_contain_text("OpenCAL")
                assert recent.locator(":scope > span").evaluate("e => e.scrollWidth <= e.clientWidth")
                recent.click()
                expect(frame.locator("#shName")).to_have_text("Решётка.spin")
                expect(frame.locator("#shMeta")).to_contain_text("24 кадр/с")
                for percent, target in (("100", "96 с"), ("150", "144 с"), ("80", "76,8 с")):
                    frame.locator("#shFactor").fill(percent)
                    expect(frame.locator("#shGo")).to_be_enabled()
                    expect(frame.locator("#shPlan")).to_contain_text("План засветки " + target)
                    expect(frame.locator("#shSum .section-head b").last).to_have_text(target)
                frame.locator("#shTurns").fill("3")
                frame.locator("#shRpm").fill("4")
                expect(frame.locator("#shSum .section-head b").last).to_have_text("45 с")
                expect(frame.locator("#shSum")).to_contain_text("41,4% меньше")
                expect(frame.locator("#shPlan")).to_contain_text("76,8 с")
                expect(frame.locator("#state")).to_have_text("Готов к печати")
                frame.locator("#shBack").click()
                frame.locator("#files .go").first.click()
                frame.locator("#shFrames").click()
                expect(frame.locator("#counter")).to_have_text("Кадр 1 / 360")
                expect(frame.locator("#edgeGuide")).to_be_visible()
                frame.locator("#guide").click()
                expect(frame.locator("#edgeGuide")).to_be_hidden()
                frame.locator("#seek").press("ArrowRight")
                expect(frame.locator("#counter")).to_have_text("Кадр 11 / 360")
                frame.locator("#frameBack").click()
                frame.locator("#shRpm").fill("5")
                expect(frame.locator("#shTurns")).to_have_value("8")
                expect(frame.locator("#shGo")).to_be_enabled()
                frame.locator("#shBack").click()
            if state == "offline":
                if version == "next":
                    frame.locator("#offlineBoard summary").click()
                    expect(frame.locator("#pinout li").last).to_have_text("STEP0")
                frame.locator("#wifiToggle").click()
                expect(frame.locator("#wifiForm")).to_be_visible()
                frame.locator("#ssid").fill("Workshop")
                frame.locator("#wifiMode").select_option("0")
                expect(frame.locator("#wifiKey")).to_be_disabled()
                frame.locator("#wifiJoin").click()
                expect(frame.locator("#wifiTitle")).to_contain_text("подключ")
    print(f"Compare: {count} scenes on each board, both themes, controls, Wi-Fi AP and web modes OK")
    if page.evaluate("!!sampleData"):
        verify_local_file(page)


def verify_local_file(page):
    loc = page.locator
    loc("#lcdTab").click()
    loc("#openSpin").click()
    loc("#trySample").click()
    expect(loc("#localName")).to_have_text("Трилистник.spin")
    expect(loc("#localPng")).to_be_visible()
    assert page.evaluate("boards.every(b=>b.rows[0]===b.own)")
    for w in (320, 375, 414, 540, 720, 768, 980, 1366):
        viewport(page, w)
        no_scroll(page, "local print")
    # Cross a lot of samples during a seek. Only the last requested one may reach the TFT.
    page.evaluate("()=>{for(let k=0;k<8;k++) press(1,2)}")
    page.wait_for_function("() => openedFilm.frames.has(80)")
    assert page.evaluate("""async() => {
      const a=await openedFilm.frame(0,440,840);
      const b=await openedFilm.frame(8,440,840);
      const c=await openedFilm.frame(0,540,940);
      return a.number===1 && b.number===81 && a.left===66 && a.right===126 &&
        a.gray.some((p,i)=>Math.abs(p-b.gray[i])>50) && c.left===81 &&
        a.gray.every((p,i)=>p===0 || p===c.gray[i+15]);
    }""")
    loc("#more").select_option("detail")
    assert page.evaluate("boards.every(b=>b.job.id===b.own && Math.abs(b.job.duration-83.25)<1e-6)")
    loc("#openSpin").click()
    # An unreadable new archive must leave the open sample intact.
    loc("#localFile").set_input_files({"name":"Ошибка.spin", "mimeType":"application/zip", "buffer":b"bad zip"})
    expect(loc("#fileError")).not_to_be_empty()
    page.keyboard.press("Escape")
    expect(loc("#importer")).to_be_hidden()
    expect(loc("#localName")).to_have_text("Трилистник.spin")
    loc("#webTab").click()
    loc("#webState").select_option("ready")
    f = page.frames[-1]
    expect(f.locator("#files .go").first).to_contain_text("Трилистник.spin")
    f.locator("#files .go").first.click()
    f.locator("#shFrames").click()
    expect(f.locator("#counter")).to_have_text("Кадр 1 / 360")
    f.locator("#seek").press("End")
    expect(f.locator("#counter")).to_have_text("Кадр 351 / 360")
    assert page.evaluate("openedFilm.frames.has(350)")
    f.locator("#sweep").click()
    # A cold CFR seek on modest CPUs can take several seconds for 36 samples.
    # Stay inside the actual 28-second controller deadline.
    expect(f.locator("#counter")).to_have_text("В выборке · 36", timeout=27000)
    assert page.evaluate("openedFilm.frames.size===36")
    expect(f.locator("#spill")).to_be_hidden()
    f.locator("#section").click()
    expect(f.locator("#sectionView")).to_be_visible()
    f.wait_for_function('() => $("sectionMap").style.opacity==="1"')
    before=f.evaluate('$("sectionMap").toDataURL()')
    f.locator("#sectionHeight").press("PageUp")
    f.wait_for_function('() => $("sectionMap").style.opacity==="1"')
    assert before != f.evaluate('$("sectionMap").toDataURL()')
    for w in (320,375,720,1280):
        viewport(page,w)
        no_scroll(f,"local section")
        assert f.evaluate('() => {const e=$("film");return e.scrollWidth<=e.clientWidth}')
    viewport(page)
    loc("#closeFilm").click()
    expect(loc("#sourceLine")).to_be_hidden()
    expect(page.frames[-1].locator("#files .go").first).to_contain_text("Решётка.spin")
    assert page.evaluate("!openedFilm && boards.every(b=>!b.film)")
    print("Local .spin: sample, PNG, changed angles, guides, rapid seek, failed load, web and close OK")


def verify_type(frame):
    fonts = frame.evaluate("""async() => {
      await document.fonts.ready;
      return [...document.fonts].filter(f=>f.status==="loaded").map(f=>f.family);
    }""")
    assert set(fonts) == {"Onest", "Syne"}, fonts
    assert frame.locator(".brand").evaluate("b=>getComputedStyle(b).fontFamily").startswith("Syne")
    assert frame.locator("#state").evaluate("h=>getComputedStyle(h).fontFamily").startswith("Onest")


def verify_edits(page):
    """Check what is actually sent to the printer, not just the input labels."""
    with local_printer() as (url, pr):
        loc = page.locator
        viewport(page, 1340, 830)
        page.goto(url)
        expect(loc("#files .go")).to_have_count(2)
        loc("#files .go").first.hover()
        metric = loc(".file-main .metric").first
        assert metric.evaluate("m=>getComputedStyle(m).color===getComputedStyle(m.closest('button').querySelector('.n')).color")
        for width in (1340, 1201, 1150, 840, 720):
            viewport(page, width, 830)
            for index in (1, 2, 3):
                label = loc("#headings span").nth(index).bounding_box()
                value = loc(".file-main").first.locator(".metric,.size").nth(index-1).bounding_box()
                if label or value:
                    assert label and value and abs(label["x"]+label["width"]-value["x"]-value["width"]) < .1, (
                        width, index, label, value)
        viewport(page)
        loc("#source [data-src=usb]").click()
        loc("#query").fill("Решёт")
        expect(page).to_have_url(url + "#" + urlencode({"source":"usb","q":"Решёт"}))
        page.reload()
        expect(loc("#files .go")).to_have_count(1)
        expect(loc("#query")).to_have_value("Решёт")
        expect(loc("#source [data-src=usb]")).to_have_attribute("aria-pressed","true")
        loc("#query").fill("")
        loc('#source [data-src=""]').click()
        expect(page).to_have_url(url)
        expect(loc("#files .go")).to_have_count(2)
        loc("#files .go").last.click()
        expect(loc("#shGo")).to_be_enabled()
        rpm = loc("#shRpm")
        for typed in ("2,1", "2.1"):
            with page.expect_request(lambda r:r.url.endswith("/api/plan") and
                                     r.post_data_json.get("rpm") == 2.1):
                rpm.focus()
                rpm.press("Control+a")
                rpm.press_sequentially(typed)
            expect(rpm).to_have_value("2,1")
            expect(loc("#shGo")).to_be_enabled()
        for bad in ("2,,1", "3,75.2", "30,1", "0.999", "6e999", " "):
            rpm.fill(bad)
            expect(loc("#shGo")).to_be_disabled()
            expect(rpm).to_have_attribute("aria-invalid","true")
        rpm.fill("1,8")
        expect(loc("#shGo")).to_be_enabled()
        assert pr.lib.remove(page.evaluate("sel"))
        expect(loc("#blockReason")).to_contain_text("изменились")
        expect(loc("#shGo")).to_be_disabled()
        expect(loc("#shFrames")).to_be_hidden()
        rpm.fill("2,1")
        expect(loc("#shGo")).to_be_disabled()
        loc("#shBack").click()
        loc("[data-tab=projector]").click()
        # Several rapid changes on a slow link must save the final value.
        base = pr.settings["warmup_min"]
        page.evaluate("""() => {
          const up=id=>document.querySelector('[aria-controls="'+id+'"][data-jog="1"]').click();
          up("warmN");up("warmN");up("expN");up("warmN");
        }""")
        page.wait_for_function("() => !writingSettings && S.settings.factor===1.01")
        assert pr.settings["warmup_min"] == base + 3 and pr.settings["factor"] == 1.01
        loc("[data-tab=settings]").click()
        expect(loc("#mOff")).to_be_disabled()
        loc("#rpmSet").fill("2,1")
        with page.expect_request("**/api/motor") as motor:
            loc("#mOn").click()
        assert motor.value.post_data_json == dict(on=True, rpm=2.1)
        expect(loc("#mOn")).to_have_text("Изменить скорость")
        loc("#mOff").click()
        expect(loc("#mOff")).to_be_disabled()
        loc("#lang").click()
        expect(loc("#rpmSet")).to_have_value("2.1")
        loc("[data-tab=projector]").click()
        loc("#pWall").fill("1,25")
        expect(loc("#pWall")).to_have_value("1.25")
        loc("#calSave").click()
        expect(loc("#calSave")).to_have_text("Saved")
        assert pr.profile()["vial"]["wall_mm"] == 1.25
        loc("#lang").click()
        expect(loc("#pWall")).to_have_value("1,25")
        assert not pr.history
    print("Web: aligned metrics, persistent filters, decimal entry, motor, warmup and stale file OK")


def verify_board_queue(page):
    """Keep control of the printer while the ESP relay is busy with a preview."""
    import base64
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
    with local_printer() as (url, pr):
        for i in range(5):
            make_spin(Path(pr.lib.lib_path(f"Кольцо {i}.spin")), preview=png)
        viewport(page, 1260, 960)
        for ap in (True, False):
            before = []
            release = threading.Event()
            started = threading.Event()

            def preview(handler, path, mime):
                if not release.is_set():
                    before.append(path)
                    started.set()
                    release.wait(5)
                handler._content(png, mime)

            def connection(route):
                route.fulfill(json=({"ap": True, "token": "test", "web": True, "state": "idle"}
                                    if ap else {"ap": False, "bridge": True}))

            page.route(url+"api/wifi", connection)
            try:
                with mock.patch.object(server.Handler, "_file", preview):
                    page.goto(url, wait_until="domcontentloaded")
                    expect(page.locator("#files .go")).to_have_count(7)
                    assert started.wait(2)
                    with pr.lock:
                        pr.job = dict(file="Из слайсера.spin", time_s=30, rpm=4, revs=2, progress=.2)
                        pr.state = "print"
                    page.locator('[data-act="stop"]').click()
                    assert pr.stop_flag.wait(1), "Stop queued behind a thumbnail"
                    assert len(before) == 1, before
                    release.set()
                    with pr.lock:
                        pr.state, pr.job = "idle", None
                        pr.stop_flag.clear()
                    page.wait_for_function("""() => [...document.querySelectorAll('#files img')]
                        .filter(i=>i.complete && i.naturalWidth===1).length===7""")
            finally:
                release.set()
                page.unroute(url+"api/wifi", connection)
                page.goto("about:blank")
    print("Web: thumbnails use one relay slot and never block Stop in AP or station mode")


def verify_controls(page):
    # Exercise the actual copy sent by the ESP. Only the optional text face should
    # be obtained from the Pi after the two initial API requests.
    import gzip
    import re
    header = (ROOT / "firmware/board/web_page.h").read_text(encoding="ascii")
    embedded = gzip.decompress(bytes.fromhex(" ".join(re.findall(r"0x([0-9a-f]{2})", header))))
    assert b'<style id="onest">' not in embedded
    with local_printer() as (url, pr):
        loc = page.locator
        viewport(page)
        page.route(url, lambda route: route.fulfill(status=200, content_type="text/html; charset=utf-8", body=embedded))
        page.goto(url)
        expect(loc("#printer")).to_be_visible()
        expect(loc("#onest")).to_have_attribute("href", "/api/type.css")
        page.wait_for_function("() => Array.from(document.fonts).filter(f=>f.status==='loaded').length===2")
        verify_type(page)
        page.unroute(url)
        expect(loc("body")).to_have_css("background-color", "rgb(0, 0, 0)")
        loc("#theme").click()
        expect(loc("#theme")).to_have_attribute("aria-checked","false")
        expect(loc("html")).to_have_attribute("data-theme","light")
        expect(loc("body")).not_to_have_css("background-color", "rgb(0, 0, 0)")
        loc("#theme").click()
        expect(loc("body")).to_have_css("background-color", "rgb(0, 0, 0)")
        loc("#files .go").first.click()
        expect(loc("#shGo")).to_be_enabled()
        value = float(loc("#shRpm").input_value().replace(",", "."))
        loc('[aria-controls="shRpm"][data-jog="-1"]').click()
        expect(loc("#autoRpm")).to_have_attribute("aria-pressed", "false")
        assert abs(float(loc("#shRpm").input_value().replace(",", ".")) - (value - .1)) < .000001
        expect(loc("#shGo")).to_be_enabled()
        loc("#shRpm").press("ArrowUp")
        assert abs(float(loc("#shRpm").input_value().replace(",", ".")) - value) < .000001
        loc("#autoRpm").click()
        expect(loc("#autoRpm")).to_have_attribute("aria-pressed", "true")
        loc("#shTurns").fill("1")
        loc('[aria-controls="shTurns"][data-jog="-1"]').click()
        expect(loc("#shTurns")).to_have_value("1")
        loc('[aria-controls="shTurns"][data-jog="1"]').click()
        expect(loc("#shTurns")).to_have_value("2")
        loc("#shBack").click()
        loc('[data-tab="projector"]').click()
        loc('[aria-controls="expN"][data-jog="1"]').click()
        page.wait_for_function("() => !writingSettings && S.settings.factor===1.01")
        assert pr.settings["factor"] == 1.01
        loc('[data-tab="settings"]').click()
        expect(loc("#pSave")).to_be_disabled()
        expect(loc("#pGear")).to_have_count(1)
        assert loc("#pGear").evaluate("e=>e.tagName==='OUTPUT'")
        loc("#pName").fill("Из браузера")
        # A profile change independent of the draft should merge without any dialog.
        assert pr.set_profile({"vial_diameter_mm":24}) is None
        expect(loc("#pDiam")).to_have_value("24")
        expect(loc("#pName")).to_have_value("Из браузера")
        expect(loc("#conflict")).to_be_hidden()
        assert pr.set_profile({"name":"Со слайсера"}) is None
        expect(loc("#conflict")).to_be_visible()
        expect(loc("#conflictValues")).to_contain_text("Со слайсера")
        expect(loc("#pSave")).to_be_disabled()
        # A conflicting name must not block or leak into a calibration edit.
        loc("[data-tab=projector]").click()
        expect(loc("#projector #pIrr, #projector #pContrast, #projector #pDiam, #projector #pWall, #projector #pN")).to_have_count(5)
        loc("#pWall").fill("1,25")
        assert pr.set_profile({"vial_wall_mm":1.5}) is None
        expect(loc("#calConflict")).to_be_visible()
        expect(loc("#calSave")).to_be_disabled()
        loc("#calKeep").click()
        with page.expect_request(lambda r:r.url.endswith("/api/printer") and r.method=="POST") as update:
            loc("#calSave").click()
        payload=update.value.post_data_json
        assert set(payload)=={"revision","vial_wall_mm"} and payload["vial_wall_mm"]==1.25
        expect(loc("#calSave")).to_have_text("Сохранено")
        assert pr.profile()["name"]=="Со слайсера"
        loc("[data-tab=settings]").click()
        expect(loc("#conflict")).to_be_visible()
        expect(loc("#pName")).to_have_value("Из браузера")
        loc("#pKeep").click()
        expect(loc("#pSave")).to_be_enabled()
        loc("#pSave").click()
        expect(loc("#context")).to_have_text("Из браузера")
        assert pr.profile()["vial"]["diameter_mm"] == 24
        loc("#pName").fill("Второе имя")
        assert pr.set_profile({"name":"Новое имя"}) is None
        expect(loc("#conflict")).to_be_visible()
        loc("#pReset").click()
        expect(loc("#pName")).to_have_value("Новое имя")
        expect(loc("#pSave")).to_be_disabled()
        assert not pr.history
    print("Web: exact ESP page, both fonts, theme, jog controls and concurrent profile edits OK")


def verify_slicer_handoff(page, source, sample):
    """Use the actual desktop HTTP client on loopback with an isolated fake printer."""
    sys.path.insert(0, str(source.resolve()))
    from spinslicer import printer_link as slicer

    with local_printer() as (url, pr):
        loc = page.locator
        target = slicer.PrinterAddress("127.0.0.1", urlparse(url).port)
        viewport(page, 390, 710)
        page.goto(url)
        expect(loc("#files .go")).to_have_count(2)
        expect(loc("#context")).to_have_text("Workshop")
        verify_type(page)
        assert slicer.get_printer_profile(target)["id"] == pr.settings["printer_id"]
        with tempfile.TemporaryDirectory() as tmp:
            if not sample:
                sample = Path(tmp) / "Деталь 4.spin"
                make_spin(sample)
            loc("#query").fill("фильтр")
            expect(loc("[data-clear]")).to_be_visible()
            slicer.upload(target, str(sample))
            expect(loc("#heroBtns .recent b")).to_have_text(sample.name)
            expect(loc("#heroBtns .recent>span")).to_have_text("Получен файл")
            expect(loc("#query")).to_have_value("фильтр")
            loc("#heroBtns button").click()
            expect(loc("#shName")).to_have_text(sample.name)
            expect(loc("#shGo")).to_be_enabled()
            with mock.patch.object(pr, "send_shape"):
                req = slicer.start_print(target, sample.name)
            assert req["state"] == "waiting_confirm"
            expect(loc("#sheet")).to_be_hidden()
            expect(loc('[data-act="decline"]')).to_be_in_viewport()
            expect(loc("#state")).to_have_text(sample.name)
            assert not pr.history and not pr.job
            loc('[data-act="decline"]').click()
            expect(loc('[data-act="decline"]')).to_have_count(0)
            assert slicer.get_state(target)["request"]["state"] == "cancelled"
            assert not pr.history and not pr.job
            loc("[data-clear]").click()
            expect(loc("#files .go")).to_have_count(3)
            slicer.write_profile(target, {"vial_diameter_mm": 32, "vial_wall_mm": 2})
            loc('[data-tab="projector"]').click()
            expect(loc("#pDiam")).to_have_value("32")
            expect(loc("#pWall")).to_have_value("2")
            loc("#pDiam").fill("36")
            loc("#calSave").click()
            expect(loc("#calSave")).to_be_disabled()
            page.wait_for_function("() => !savingProfile && PROF.vial.diameter_mm===36")
            assert slicer.get_printer_profile(target)["vial"]["diameter_mm"] == 36
    print("SpinSlicer: upload, live library, physical confirmation, decline and two-way profile OK")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare", type=Path, help="Also test an offline Compare.html file")
    parser.add_argument("--slicer", type=Path, help="Local SpinSlicer checkout for end-to-end handoff tests")
    parser.add_argument("--sample", type=Path, help="Optional test .spin to pass through the real desktop client")
    args = parser.parse_args()
    errors = []
    with sync_playwright() as pw, local_printer() as (url, pr):
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(locale="ru-RU", color_scheme="dark", viewport={"width":1260,"height":840})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda r: errors.append(r.url[:100]) if urlparse(r.url).scheme in
                    ("http", "https") and urlparse(r.url).hostname!="127.0.0.1" else None)
            page.set_default_timeout(6500)
            verify_edits(page)
            verify_board_queue(page)
            verify_controls(page)
            if args.slicer:
                verify_slicer_handoff(page, args.slicer, args.sample)
            verify_interruption(page, url, pr)
            verify_web(page, url, pr)
            verify_legacy_exposure(page)
            if args.compare:
                verify_comparison(page, args.compare)
        finally:
            browser.close()
        assert not errors, errors


if __name__ == "__main__":
    main()
