"""The controller on a PC, no Pi, no ESP32, no ffmpeg:  python -m unittest discover tests

.spin files (reading, checking, unpacking, the library, uploads), the turning direction, the
printer profile, the print log and the mDNS service file.
"""
import contextlib
import hashlib
import http.client
import io
import json
import math
import os
import queue
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from urllib.parse import quote
import zipfile
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "controller"))
import server  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32  # enough for "is it a PNG"
VIDEO = b"\0\0\0\x18ftypisom" + os.urandom(4000)  # the controller never decodes it in these tests


def rb(p):
    with open(p, "rb") as f:
        return f.read()


def wb(p, data):
    with open(p, "wb") as f:
        f.write(data)


def rt(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def spin_meta(video=VIDEO, **over):
    meta = {
        "format": "spin", "version": 1, "created": "2026-11-07T21:40:00Z", "generator": "SpinSlicer 0.7.0",
        "name": "lattice_cube",
        "video": {"file": "video.mp4", "sha256": hashlib.sha256(video).hexdigest(), "frames": 1200, "fps": 30,
                  "width": 1280, "height": 800, "frames_per_rev": 1200, "rotation": "ccw_from_top",
                  "frame0_angle_deg": 0.0},
        "plan": {"revolutions": 5.35, "tolerance_pct": 6.0, "revolution_s": 40.0, "print_time_s": 214.0, "rpm": 1.5,
                 "warnings": ["thin wall"]},
        "resin": {"name": "Anycubic Clear", "alpha_per_mm": 0.08, "gel_dose_mj_cm3": 12.0},
        "printer": {"profile_id": "spinslicer-3f2a", "vial_diameter_mm": 25.0},
        "something_new": {"from": "a newer slicer"},
    }
    for k, v in over.items():
        if k.startswith("video_"):
            meta["video"][k[6:]] = v
        else:
            meta[k] = v
    return meta


def make_spin(path, meta=None, video=VIDEO, preview=PNG, slicer=True, skip=()):
    meta = spin_meta(video) if meta is None else meta
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as z:
        if "spin.json" not in skip:
            z.writestr("spin.json", meta if isinstance(meta, (str, bytes)) else json.dumps(meta))
        if "video.mp4" not in skip:
            z.writestr("video.mp4", video)
        if preview is not None:
            z.writestr("preview.png", preview)
        if slicer:
            z.writestr("slicer.json", json.dumps({"layer": 1}))
    return path


def spin_bytes(**kw):
    buf = io.BytesIO()
    make_spin(buf, **kw)
    return buf.getvalue()


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="printer-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self._probe = server.probe
        server.probe = self.fake_probe  # no ffprobe on a PC
        self.addCleanup(setattr, server, "probe", self._probe)
        self.probed = []

    def fake_probe(self, path):
        self.probed.append(path)
        info = {"frames": 120, "fps": 24.0, "width": 640, "height": 400}
        if os.path.basename(path).startswith("tagged"):  # the SpinSlicer JSON in the MP4 comment tag
            info["plan"] = {"format": "spinslicer-print", "version": 1, "revolutions": 3.0, "tolerance_pct": 4.0,
                            "frames_per_rev": 60, "rotation": "cw_from_top", "frame0_angle_deg": 45.0}
        return info

    def path(self, *p):
        return os.path.join(self.tmp, *p)


# ------------------------------------------------------------------------------------------ format
class SpinFormat(Tmp):
    def test_good_file(self):
        meta = server.read_spin(make_spin(self.path("a.spin")))
        self.assertEqual(meta["name"], "lattice_cube")
        plan = server.spin_plan(meta)
        self.assertEqual(plan["revolutions"], 5.35)
        self.assertEqual(plan["frames_per_rev"], 1200)
        self.assertEqual(plan["rotation"], "ccw_from_top")
        self.assertEqual(plan["printer_profile_id"], "spinslicer-3f2a")
        self.assertEqual(plan["resin"]["gel_dose_mj_cm3"], 12.0)
        self.assertEqual(plan["format"], "spin")

    def test_extreme_numbers_do_not_reach_playback_or_overflow_the_dial(self):
        for speed in (1e-305, 1e306):
            self.bad("fps", meta=spin_meta(video_fps=speed))
        self.bad("frames_per_rev", meta=spin_meta(video_frames_per_rev=2**31))
        for turns in (1e-300, 1e306):
            self.bad("revolutions", meta=spin_meta(plan={"revolutions": turns}))

    def test_damaged_deflate_stream(self):
        path = self.path("broken.spin")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("spin.json", json.dumps(spin_meta()))
            z.writestr("video.mp4", VIDEO)
        data = bytearray(rb(path))
        data[30 + len("spin.json")] = 7  # reserved DEFLATE block type
        wb(path, data)
        with self.assertRaises(server.SpinError):
            server.read_spin(path)
        with self.assertRaises(server.SpinError):
            server.extract_spin(path, self.path("out"))

    def test_spin_json_first_and_stored(self):
        with zipfile.ZipFile(make_spin(self.path("a.spin"))) as z:
            self.assertEqual(z.namelist()[0], "spin.json")
            self.assertTrue(all(i.compress_type == zipfile.ZIP_STORED for i in z.infolist()))

    def bad(self, msg, **kw):
        p = make_spin(self.path("bad.spin"), **kw)
        with self.assertRaises(server.SpinError) as c:
            server.read_spin(p)
        self.assertIn(msg, str(c.exception))

    def test_rejects(self):
        self.bad("format", meta=spin_meta(format="gcode"))
        self.bad("версии 2", meta=spin_meta(version=2))
        self.bad("версии", meta=spin_meta(version="1"))
        self.bad("направление", meta=spin_meta(video_rotation="sideways"))
        self.bad("frames_per_rev", meta=spin_meta(video_frames_per_rev=0))
        self.bad("fps", meta=spin_meta(video_fps=-30))
        self.bad("SHA-256", meta=spin_meta(video_sha256="xyz"))
        self.bad("plan.revolutions", meta=spin_meta(plan={"revolutions": -1}))
        self.bad("нет spin.json", skip=("spin.json",))
        self.bad("нет видео", skip=("video.mp4",))
        self.bad("не JSON", meta="{not json")

    def test_not_a_zip(self):
        p = self.path("x.spin")
        wb(p, b"this is no zip")
        with self.assertRaises(server.SpinError):
            server.read_spin(p)

    def test_null_plan_is_fine(self):  # no resin data in the slicer: no plan, the user picks turns
        meta = spin_meta(plan={"revolutions": None, "print_time_s": None, "tolerance_pct": 6.0})
        server.read_spin(make_spin(self.path("a.spin"), meta=meta))

    def test_extract_checks_sha(self):
        meta = spin_meta(video=b"other bytes")
        p = make_spin(self.path("a.spin"), meta=meta)
        with self.assertRaises(server.SpinError) as c:
            server.extract_spin(p, self.path("out"))
        self.assertIn("SHA-256", str(c.exception))
        self.assertFalse(os.path.exists(self.path("out", "video.mp4")))

    def test_extract(self):
        server.extract_spin(make_spin(self.path("a.spin")), self.path("out"))
        self.assertEqual(rb(self.path("out", "video.mp4")), VIDEO)
        self.assertEqual(rb(self.path("out", "preview.png")), PNG)
        self.assertTrue(os.path.exists(self.path("out", "slicer.json")))

    def test_safe_name_keeps_spin(self):
        self.assertEqual(server.safe_name("part%20one.spin"), "part one.spin")
        self.assertEqual(server.safe_name("../../etc/x.spin"), "x.spin")
        self.assertEqual(server.safe_name("clip"), "clip.mp4")
        name = server.safe_name("Пример" * 50 + "-03164b2a1fe9.spin")
        self.assertTrue(name.endswith("-03164b2a1fe9.spin"))
        self.assertLessEqual(len(name), 120)
        self.assertEqual(server.safe_name(name), name)

    def test_metadata_size_limit_matches_slicer(self):
        blob = json.dumps(spin_meta(note=" " * (4 << 20)))
        with self.assertRaisesRegex(server.SpinError, "spin.json"):
            server.read_spin(make_spin(self.path("oversize.spin"), meta=blob))


# ------------------------------------------------------------------------------------------ library
class LibraryTest(Tmp):
    def setUp(self):
        super().setUp()
        self.usb = self.path("usb", "STICK")
        os.makedirs(self.usb)
        self.lib = server.Library(self.path("data"), lambda: [self.usb])

    def test_zero_rpm_and_unusable_sidecars_do_not_hide_another_file(self):
        for name in ("err_0rpm.mp4", "bad.mp4", "bad2.mp4", "correct_6rpm.mp4"):
            wb(os.path.join(self.usb, name), VIDEO)
        wb(os.path.join(self.usb, "bad.spin.json"), b'{"revolutions": 1e305}')
        wb(os.path.join(self.usb, "bad2.spin.json"), b'{"frames_per_rev": 1e305}')
        with mock.patch.object(server, "probe", return_value={"frames": 600, "fps": 60}), \
                mock.patch.object(self.lib, "_thumb_from_video"):
            files = {f["name"]: f for f in self.lib.list()}
            self.assertEqual(len(files), 4)
            self.assertEqual(files["correct_6rpm.mp4"]["rpm"], 6)
            for name in ("err_0rpm.mp4", "bad.mp4", "bad2.mp4"):
                f = files[name]
                self.assertIn("error", f)
                self.assertNotIn("rpm", f)
                self.assertIn("error", self.lib.resolve(f["id"])[0])

    def test_usb_mount_preserves_fat_unicode(self):
        opts = server.UsbWatcher._mount_options
        for fs, extra in [(b"vfat", ",utf8=1"), (b"exfat", ",iocharset=utf8"), (b"ext4", "")]:
            with self.subTest(fs=fs), mock.patch.object(subprocess, "run") as run:
                run.return_value = subprocess.CompletedProcess([], 0, stdout=fs + b"\n")
                self.assertEqual(opts("/dev/sdb1"), "ro,noatime" + extra)
                self.assertIn("/dev/sdb1", run.call_args.args[0])
        with mock.patch.object(subprocess, "run", side_effect=FileNotFoundError):
            self.assertEqual(opts("/dev/sdb1"), "ro,noatime")

    def test_usb_display_title_if_filename_already_lost(self):
        meta = {"format": "spin", "title": "Ёжик\nв тумане.spin"}
        fid = "usb/STICK/????.spin"
        with mock.patch.object(self.lib, "_info", return_value=meta):
            entry = self.lib._entry(fid, "????.spin", "usb")
            self.assertEqual(entry["name"], "Ёжик в тумане.spin")
            self.assertEqual(entry["id"], fid)
            self.assertEqual(self.lib._entry("usb/STICK/Куб.spin", "Куб.spin", "usb")["name"], "Куб.spin")

    def test_spin_on_usb_unpacked_once(self):
        make_spin(os.path.join(self.usb, "cube.spin"))
        calls = []
        real = server.extract_spin
        server.extract_spin = lambda *a: (calls.append(a), real(*a))[1]
        self.addCleanup(setattr, server, "extract_spin", real)
        f = self.lib.list()[0]
        self.lib.list()
        self.lib.list()
        self.assertEqual(len(calls), 1)
        self.assertEqual(f["id"], "usb/STICK/cube.spin")
        self.assertEqual(f["format"], "spin")
        self.assertEqual(f["source"], "usb")
        self.assertEqual(f["plan_revs"], 5.35)
        self.assertEqual(f["tolerance_pct"], 6.0)
        self.assertAlmostEqual(f["rev_s"], 40.0)
        self.assertAlmostEqual(f["rpm"], 1.5)
        self.assertEqual(f["frames_per_rev"], 1200)
        self.assertEqual(f["warnings"], ["thin wall"])
        self.assertTrue(f["preview"])
        self.assertNotIn("video", f)  # no file system paths in the API
        self.assertEqual(self.probed, [])  # spin.json had everything
        thumb, ctype = self.lib.thumb_file(f["id"])
        self.assertEqual(ctype, "image/png")
        self.assertEqual(rb(thumb), PNG)
        entry, play = self.lib.resolve(f["id"])
        self.assertEqual(rb(play), VIDEO)  # the player plays the unpacked video

    def test_changed_spin_unpacked_again(self):
        p = make_spin(os.path.join(self.usb, "cube.spin"))
        self.lib.list()
        v2 = VIDEO + b"more"
        make_spin(p, meta=spin_meta(video=v2, plan={"revolutions": 7.0}), video=v2)
        os.utime(p, (time.time() + 5, time.time() + 5))
        f = self.lib.list()[0]
        self.assertEqual(f["plan_revs"], 7.0)
        self.assertEqual(rb(self.lib.resolve(f["id"])[1]), v2)

    def test_broken_spin_listed_with_error(self):
        make_spin(os.path.join(self.usb, "broken.spin"), meta=spin_meta(video=b"x"))  # wrong SHA
        f = self.lib.list()[0]
        self.assertIn("SHA-256", f["error"])
        self.assertIsNone(f.get("rpm"))

    def test_replacing_usb_file_does_not_inherit_the_old_picture(self):
        path = make_spin(os.path.join(self.usb, "x.spin"))
        fid = self.lib.list()[0]["id"]
        self.assertEqual(self.lib.thumb_file(fid)[1], "image/png")
        make_spin(path, video=b"new", preview=None, slicer=False)
        with mock.patch.object(self.lib, "_thumb_from_video") as generate:
            row, _ = self.lib.resolve(fid)
            generate.assert_called_once()
        self.assertFalse(row.get("preview"))
        self.assertEqual(self.lib.thumb_file(fid)[1], "image/jpeg")
        self.assertFalse(os.path.exists(os.path.join(self.lib.spin_dir(fid), "slicer.json")))

    def test_parallel_readers_share_one_extract(self):
        path = make_spin(os.path.join(self.usb, "sample.spin"))
        first, release = threading.Event(), threading.Event()
        unpack = server.extract_spin
        rows = []

        def delayed(*args):
            first.set()
            release.wait(3)
            return unpack(*args)

        def read():
            rows.extend(self.lib.list())

        with mock.patch.object(server, "extract_spin", side_effect=delayed) as extractor:
            readers = [threading.Thread(target=read) for _ in range(5)]
            for worker in readers:
                worker.start()
            self.assertTrue(first.wait(2))
            release.set()
            for worker in readers:
                worker.join(3)
        self.assertEqual(extractor.call_count, 1)
        self.assertEqual(len(rows), 5)
        self.assertTrue(all(r["revision"] == rows[0]["revision"] for r in rows))
        self.assertEqual(rb(self.lib.resolve(rows[0]["id"])[1]), VIDEO)
        self.assertTrue(os.path.isfile(path))

    def test_planning_checks_only_the_selected_file_and_the_current_mount(self):
        path = make_spin(os.path.join(self.usb, "x.spin"))
        make_spin(os.path.join(self.usb, "y.spin"))
        row = self.lib.list()[0]
        with mock.patch.object(self.lib, "list", side_effect=AssertionError("unexpected full scan")):
            self.assertEqual(self.lib.resolve(row["id"])[0]["revision"], row["revision"])
            make_spin(path, video=b"new file")
            self.assertNotEqual(self.lib.resolve(row["id"])[0]["revision"], row["revision"])
            self.lib.usb_dirs_fn = lambda: []
            self.assertEqual(self.lib.resolve(row["id"]), (None, None))

    def test_spin_without_numbers_asks_ffprobe(self):
        meta = spin_meta()
        for k in ("frames", "fps", "width", "height", "frames_per_rev"):
            del meta["video"][k]
        make_spin(os.path.join(self.usb, "c.spin"), meta=meta)
        f = self.lib.list()[0]
        self.assertEqual(f["frames"], 120)
        self.assertAlmostEqual(f["rev_s"], 5.0)  # one video = one turn
        self.assertEqual(len(self.probed), 1)

    def test_plain_video_and_sidecar_still_work(self):
        wb(os.path.join(self.usb, "quick_12rpm.mp4"), VIDEO)
        wb(os.path.join(self.usb, "side.mp4"), VIDEO)
        wb(os.path.join(self.usb, "side.spin.json"),
           json.dumps({"format": "spinslicer-print-1", "revolutions": 2, "tolerance_pct": 5.0}).encode())
        wb(os.path.join(self.usb, "tagged.mp4"), VIDEO)
        files = {f["name"]: f for f in self.lib.list()}
        self.assertEqual(set(files), {"quick_12rpm.mp4", "side.mp4", "tagged.mp4"})  # the .spin.json is no print
        self.assertAlmostEqual(files["quick_12rpm.mp4"]["rpm"], 12.0)  # OpenCAL name
        self.assertEqual(files["side.mp4"]["plan_revs"], 2.0)
        self.assertEqual(files["side.mp4"]["format"], "video")
        t = files["tagged.mp4"]  # MP4 tag with the new fields
        self.assertEqual(t["plan_revs"], 3.0)
        self.assertEqual(t["rotation"], "cw_from_top")
        self.assertEqual(t["frame0_angle_deg"], 45.0)
        self.assertAlmostEqual(t["rev_s"], 2.5)  # 60 frames per turn at 24 fps
        self.assertAlmostEqual(t["revs"], 2.0)  # the video holds two turns

    def test_remove_lib_spin(self):
        make_spin(self.lib.lib_path("cube.spin"))
        f = self.lib.added("cube.spin")
        d = self.lib.spin_dir(f["id"])
        self.assertTrue(os.path.isdir(d))
        self.assertTrue(self.lib.remove(f["id"]))
        self.assertFalse(os.path.exists(d))
        self.assertEqual([x for x in self.lib.list() if x["source"] == "lib"], [])


# ------------------------------------------------------------------------------------------ fakes
class FakeEsp:
    def __init__(self):
        self.sent, self.connected, self.version, self.greeting = [], True, "0.8.1-test", []
        self.rpm, self.angle = 0.0, 0.0

    def send(self, line):
        self.sent.append(line)
        if line.startswith("RPM "):
            self.rpm = float(line[4:])
        return True

    def hello(self):
        pass

    def query_pos(self, timeout=0.15):
        time.sleep(0.005)
        self.angle += 1.0
        return self.angle, self.rpm, True, time.monotonic(), 0.001


class FakePlayer:
    """Answers like the player: LOAD -> LOADED, ARM -> LIGHT and, a moment later, DONE."""
    engine = "angle"
    can_fit = True
    finished = "600 0 5 5 5.0 1.0"  # also exercise older projector binaries

    def __init__(self):
        self.sent, self.events, self.ok, self.err, self.hz, self.stat = [], queue.Queue(), True, "", 60.0, None
        self.size = (1280, 800)

    def send(self, line):
        self.sent.append(line)
        if line.startswith(("LOAD ", "LOADFIT ")):
            frames = line.split()[1]
            mark = " FIT" if line.startswith("LOADFIT ") else ""
            self.events.put(("LOADED", f"{frames} 1280 800 1.0 0.5 0.1{mark}"))
        elif line.startswith("ARM "):
            self.events.put(("LIGHT", "123.5000"))
            threading.Timer(0.2, lambda: self.events.put(("DONE", self.finished))).start()
        return True

    def drain(self):
        while not self.events.empty():
            self.events.get_nowait()

    black = lambda self: self.send("BLACK")  # noqa: E731
    stop = lambda self: self.send("STOP")  # noqa: E731
    show_image = lambda self, p: self.send("IMAGE " + p)  # noqa: E731
    image_ready = lambda self: True  # noqa: E731
    load = server.AngleProjector.load
    angle = server.AngleProjector.angle
    arm = server.AngleProjector.arm


class FakeMpv(FakePlayer):
    engine = "mpv"


class FakeWarm:
    connected = True
    on_s = 0.0

    def left(self, minutes):
        return 0.0

    def take_on_s(self):
        s, self.on_s = self.on_s, 0.0
        return s


def make_printer(tmp, proj=None, **settings):
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    s = {"warmup_min": 0, "delay_s": 0}
    s.update(settings)
    wb(os.path.join(data, "settings.json"), json.dumps(s).encode())
    usb = os.path.join(tmp, "usb", "STICK")
    os.makedirs(usb, exist_ok=True)
    lib = server.Library(data, lambda: [usb])
    esp = FakeEsp()
    pr = server.Printer(esp, proj or FakePlayer(), lib, data, 1280, 800, FakeWarm())
    return pr, usb


def job_over(pr, timeout=10.0):
    """Wait for the final settings write before the temporary data directory disappears."""
    end = time.monotonic() + timeout
    while pr.state not in ("done", "error") and time.monotonic() < end:
        time.sleep(0.02)
    for worker in threading.enumerate():
        if worker.name == "printer-job":
            worker.join(max(0, end - time.monotonic()))
            if worker.is_alive():
                raise AssertionError("Print thread did not finish")
    return pr.state


# ------------------------------------------------------------------------------------------ turning direction
class Direction(Tmp):
    def print_one(self, motor_dir, rotation, frame0=0.0, proj=None):
        pr, usb = make_printer(self.tmp, proj, profile={"motor_dir": motor_dir})
        make_spin(os.path.join(usb, "cube.spin"),
                  meta=spin_meta(video_rotation=rotation, video_frame0_angle_deg=frame0, video_frames_per_rev=600))
        fid = pr.lib.list()[0]["id"]
        return pr, fid, pr.start(fid, revs=2)

    def test_same_direction_plays_forward(self):
        pr, fid, err = self.print_one("ccw_from_top", "ccw_from_top")
        self.assertIsNone(err)
        self.assertEqual(job_over(pr), "done", pr.msg)
        sent = pr.proj.sent
        self.assertIn("REVERSE 0", sent)
        self.assertIn("PHASE 0.0000", sent)
        load = next(x for x in sent if x.startswith("LOAD "))
        self.assertTrue(load.startswith("LOAD 600 "), load)  # frames_per_rev, not all 1200 frames
        self.assertIn("ARM 2", sent)
        self.assertFalse(pr.history[-1]["reversed"])

    def test_other_direction_plays_backwards(self):
        pr, fid, err = self.print_one("cw_from_top", "ccw_from_top", frame0=90.0)
        f = pr.annotate(pr.lib.list())[0]
        self.assertTrue(f["reversed"])
        self.assertIsNone(err)
        self.assertEqual(job_over(pr), "done", pr.msg)
        self.assertIn("REVERSE 1", pr.proj.sent)
        self.assertIn("PHASE 90.0000", pr.proj.sent)
        h = pr.history[-1]
        self.assertTrue(h["reversed"])
        self.assertEqual(h["frame0_angle_deg"], 90.0)
        self.assertEqual(h["angle0"], 123.5)  # where the player switched the light on
        # the order of commands: direction and phase before the frames are unpacked
        s = pr.proj.sent
        self.assertLess(s.index("REVERSE 1"), next(i for i, x in enumerate(s) if x.startswith("LOAD ")))

    def test_unknown_direction_plays_forward(self):  # an old video: no rotation field
        pr, usb = make_printer(self.tmp, profile={"motor_dir": "cw_from_top"})
        wb(os.path.join(usb, "old.mp4"), VIDEO)
        f = pr.annotate(pr.lib.list())[0]
        self.assertFalse(f["reversed"])

    def test_mpv_refuses_reversed(self):
        pr, fid, err = self.print_one("cw_from_top", "ccw_from_top", proj=FakeMpv())
        self.assertIn("angle", err)
        self.assertEqual(pr.state, "idle")

    def test_fl_lines_carry_the_plan(self):
        pr, usb = make_printer(self.tmp)
        make_spin(os.path.join(usb, "cube.spin"))
        make_spin(os.path.join(usb, "broken.spin"), meta=spin_meta(video=b"x"))
        pr.send_list()
        fl = [x for x in pr.esp.sent if x.startswith("FL ")]
        self.assertTrue(fl[0].startswith("FL BEGIN 2 "), fl)  # the broken one too, after the good ones
        # The default 5-turn correction makes 2.14 refreshes/frame, not the video's 2.
        self.assertEqual(fl[1].split()[:8], ["FL", "0", "1.50000", "1", "5.35000", "6.0", "40.000", "0"])
        self.assertTrue(fl[1].endswith(" cube.spin"))
        self.assertEqual(fl[2], "FL SPEED 0 3.0000")
        self.assertTrue(fl[3].startswith("FL 1 0.00 ") and "broken.spin: " in fl[3])  # rpm 0 + why
        self.assertEqual(fl[4:], ["FL EXPOSURE 100", "FL END"])  # no speed for an unprintable file

    def test_print_log_and_feedback(self):
        pr, fid, err = self.print_one("ccw_from_top", "ccw_from_top")
        job_over(pr)
        h = pr.history[-1]
        self.assertEqual(h["file"], "cube.spin")
        self.assertEqual(h["format"], "spin")
        self.assertEqual(h["revs"], 2)
        self.assertEqual(h["plan_revs"], 5.35)
        self.assertEqual(h["plan"]["revolutions"], 5.35)
        self.assertEqual(h["resin"]["name"], "Anycubic Clear")
        self.assertEqual(h["printer_id"], pr.settings["printer_id"])
        self.assertIsNone(h["result"])
        pr.result("under")
        h = pr.history[-1]
        self.assertEqual(h["result"], "under")
        self.assertGreater(h["factor_after"], 1.0)
        on_disk = json.loads(rt(pr.history_path))
        self.assertEqual(on_disk[-1]["result"], "under")


# ------------------------------------------------------------------------------------------ HTTP API
class Api(Tmp):
    def setUp(self):
        super().setUp()
        self.pr, self.usb = make_printer(self.tmp)
        app = server.App()
        app.lib, app.printer, app.proj = self.pr.lib, self.pr, self.pr.proj
        server.Handler.app = app
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def req(self, method, path, body=None, raw=False):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=10)
        data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
        c.request(method, path, body=data, headers={"Content-Type": "application/json"} if data else {})
        r = c.getresponse()
        out = r.read()
        c.close()
        return r.status, (out if raw else json.loads(out)), r.getheader("Content-Type")

    def raw_req(self, method, path, data, headers):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=10)
        c.request(method, path, body=data, headers=headers)
        r = c.getresponse()
        out = r.read()
        c.close()
        return r.status, json.loads(out)

    @mock.patch.object(server, "free_gb", new=lambda _: 10.0)  # unrelated disk writes must not change the expected profile
    def test_esp_web_frames(self):
        outgoing = queue.Queue()
        web = server.PrinterWeb(lambda msg: outgoing.put(msg) or True, server.Handler)
        self.addCleanup(web.reset)
        web.receive("WEB?")
        self.assertEqual(outgoing.get(timeout=1), "WEB READY")
        web.receive("WEB 7 2 00")  # missing first packet
        self.assertEqual(outgoing.get(timeout=1), "WEB 7 0 -")
        request = b"GET /api/printer HTTP/1.0\r\nHost: 192.0.2.9\r\n\r\n"
        web.receive("WEB 9 1 " + request.hex())
        reply = bytearray()
        seq = 0
        while True:
            msg = outgoing.get(timeout=2)
            self.assertLess(len(msg), 160)
            prefix, key, number, chunk = msg.split()
            self.assertEqual((prefix, key), ("WEB", "9"))
            if number == "0":
                break
            if chunk != "-":
                seq += 1
                self.assertEqual(int(number), seq)
                reply.extend(bytes.fromhex(chunk))
                web.receive(f"WEB 9 {seq} -")
        self.assertEqual(json.loads(reply.split(b"\r\n\r\n", 1)[1]), self.pr.profile())

    def test_suggest_turns_at_manual_speed_is_preview_only(self):
        make_spin(self.pr.lib.lib_path("sample.spin"))
        body = {"id": self.pr.lib.list()[0]["id"], "factor": 1.0, "rpm": 1.8}
        code, plan, _ = self.req("POST", "/api/plan", body)
        self.assertEqual((code, plan["revs"], plan["rpm"]), (200, 6, 1.8))
        self.assertEqual(self.req("POST", "/api/plan", dict(body, factor=1.1))[1]["revs"], 7)
        self.assertEqual(self.req("POST", "/api/plan", dict(body, revs=4))[1]["revs"], 4)
        self.assertFalse(self.req("POST", "/api/print", body)[1].get("ok"))
        self.assertEqual(self.pr.state, "idle")
        self.assertFalse(self.pr.proj.sent)

    def test_esp_early_reply_survives_late_post_body(self):
        # A handler can reject the headers while ESP is still buffering the body.
        # The reverse stream must finish even when the write side is closed.
        header = b"POST /api/printer HTTP/1.1\r\nHost: 192.0.2.1\r\nContent-Length: 2\r\n\r\n"
        response = b"HTTP/1.1 400 Bad Request\r\nContent-Length: 160\r\nConnection: close\r\n\r\n" + b"x" * 160
        outgoing, returned = queue.Queue(), threading.Event()

        def reject(sock, *_):
            with sock:
                body = bytearray()
                while len(body) < len(header):
                    part = sock.recv(len(header) - len(body))
                    if not part:
                        return
                    body.extend(part)
                if body == header:
                    sock.sendall(response)
            returned.set()

        web = server.PrinterWeb(lambda msg: outgoing.put(msg) or True, reject)
        self.addCleanup(web.reset)
        web.receive("WEB 7 1 " + header.hex())
        self.assertTrue(returned.wait(2))
        ack, first = sorted(outgoing.get(timeout=2) for _ in range(2))
        self.assertEqual(ack, "WEB 7 1 -")
        self.assertTrue(first.startswith("WEB 7 1 "))
        chunks = bytearray.fromhex(first.split()[-1])
        client = web.clients[7]
        web.receive("WEB 7 2 7b7d")
        client.closed.wait(.1)
        web.receive("WEB 7 1 -")
        while True:
            msg = outgoing.get(timeout=2)
            if msg == "WEB 7 0 -":
                break
            _, _, seq, chunk = msg.split()
            if chunk != "-":
                chunks.extend(bytes.fromhex(chunk))
                web.receive(f"WEB 7 {seq} -")
        self.assertEqual(chunks, response)
        self.assertNotIn(7, web.clients)

    @mock.patch.object(server, "free_gb", new=lambda _: 10.0)
    def test_board_http_link(self):
        self.board_web()

    @mock.patch.object(server, "free_gb", new=lambda _: 10.0)
    def test_ap_shared_web(self):
        self.board_web("ap")

    def test_ap_without_pi(self):
        self.board_web("offline")

    def board_web(self, mode=None):
        exe = os.path.join(os.path.dirname(__file__), "..", "firmware", "sim", "web_test")
        if not os.path.isfile(exe):
            self.skipTest("build firmware/sim/web_test for the ESP transport")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        proc = subprocess.Popen([exe, str(port)] + ([mode] if mode else []), stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        ready, lock = threading.Event(), threading.Lock()

        def send(msg):
            with lock:
                if proc.poll() is not None:
                    return False
                proc.stdin.write((msg + "\n").encode())
                proc.stdin.flush()
                return True

        web = server.PrinterWeb(send, server.Handler)

        def receive():
            for row in proc.stdout:
                if row == b"LISTEN\n":
                    ready.set()
                else:
                    web.receive(row.decode().strip())

        rx = threading.Thread(target=receive, daemon=True)
        rx.start()
        try:
            self.assertTrue(ready.wait(5))
            with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=12)) as c:
                import gzip
                import re
                # Both board routes stream the same page as the Pi except for
                # the optional body font. A slow font must not defer live state.
                c.request("GET", "/", headers={"Accept-Encoding": "gzip"})
                page = c.getresponse()
                self.assertEqual(page.getheader("Content-Encoding"), "gzip")
                self.assertEqual(page.getheader("Connection"), "close")
                html = self.req("GET", "/", raw=True)[1].replace(b"\r\n", b"\n")
                html, removed = re.subn(rb'<style id="onest">.*?</style>\n', b"", html, flags=re.S)
                self.assertEqual(removed, 1)
                self.assertEqual(gzip.decompress(page.read()).replace(b"\r\n", b"\n"), html)
                if not mode:
                    c.request("GET", "/api/wifi")
                    self.assertEqual(json.loads(c.getresponse().read()), {"ap": False, "bridge": True})
                if mode:
                    import urllib.parse
                    c.request("GET", "/api/wifi")
                    status = json.loads(c.getresponse().read())
                    self.assertTrue(status["ap"])
                    self.assertEqual(status["web"], mode != "offline")
                    self.assertEqual(status["state"], "idle")
                    self.assertEqual(self.req("GET", "/api/wifi")[1], {"ap": False})
                    c.request("GET", "/api/pins")
                    board = json.loads(c.getresponse().read())
                    self.assertEqual(board["pins"][:5], [5, 6, 7, 8, 9])
                    self.assertEqual(board["pins"][-3:], [4, 10, 21])
                    self.assertEqual(board["buzzer"], 20)
                    if mode == "offline":
                        c.request("GET", "/api/printer")
                        self.assertEqual(c.getresponse().status, 503)
                    else:
                        c.request("GET", "/api/events")
                        with c.getresponse() as events:
                            self.assertEqual(events.getheader("Connection"), "close")
                            self.assertTrue(events.readline().startswith(b"data: "))
                        c.close()

                    def submit(token, origin):
                        form = urllib.parse.urlencode(dict(n="Studio + 1", k="demo&pass", m=1, t=token))
                        c.request("POST", "/api/wifi", form, {
                            "Origin": origin, "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"})
                        response = c.getresponse()
                        self.assertNotIn(b"demo", response.read())
                        return response.status

                    local = f"http://127.0.0.1:{port}"
                    self.assertEqual(submit("wrong", local), 403)
                    self.assertEqual(submit(status["token"], "https://example.org"), 400)
                    self.assertEqual(submit(status["token"], local), 202)
                    self.assertEqual(submit(status["token"], local), 409)
                    c.request("GET", "/api/wifi")
                    self.assertEqual(json.loads(c.getresponse().read())["state"], "joining")
                    if mode == "offline":
                        return
                c.request("GET", "/api/printer")
                self.assertEqual(json.loads(c.getresponse().read()), self.pr.profile())
                data = spin_bytes()
                c.request("PUT", "/api/files/board.spin", data)
                self.assertTrue(json.loads(c.getresponse().read())["ok"])
                self.assertEqual(rb(self.pr.lib.lib_path("board.spin")), data)
                c.request("POST", "/api/stop", "{}", {"Content-Type": "application/json", "Origin": "https://example.org"})
                self.assertEqual(c.getresponse().status, 403)
        finally:
            web.reset()
            proc.terminate()
            proc.wait(3)
            rx.join(2)
            proc.stdin.close()
            proc.stdout.close()

    def test_fit_web_preview_then_save_uses_slicer_placement(self):
        def fit(action, **bounds):
            return self.req("POST", "/api/fit", dict(action=action, **bounds))[1]

        before = rb(self.pr.settings_path)
        self.assertEqual(fit("start"), {"ok": True, "fit": {"width": 1280, "left": 440, "right": 840}})
        state = self.req("GET", "/api/state")[1]
        self.assertEqual((state["fit"], state["pattern"]), ("web", "fit"))
        path = self.pr.proj.sent[-1].split(" ", 1)[1]
        first = rb(path)
        self.assertEqual(fit("preview", left=1100, right=1229)["fit"], {"width": 1280, "left": 1100, "right": 1229})
        self.assertEqual(self.pr.proj.sent[-1], "IMAGE " + path)
        self.assertNotEqual(rb(path), first)
        self.assertEqual(fit("start")["fit"]["left"], 1100)  # resume after a page reload
        self.assertEqual(rb(self.pr.settings_path), before)
        self.assertIsNone(self.pr.profile()["calibration"]["vial_width_px"])
        self.assertEqual(self.pr.esp.sent, [])
        self.assertEqual(fit("save", left=1100, right=1229), {"ok": True, "fit": None})
        self.assertEqual(self.pr.proj.sent[-1], "BLACK")
        self.assertEqual(self.pr.esp.sent, ["CAL 525 129"])
        self.assertIsNone(self.req("GET", "/api/state")[1]["fit"])
        cal = self.req("GET", "/api/printer")[1]["calibration"]
        self.assertEqual((cal["vial_width_px"], cal["center_offset_px"]), (129, [525, 0]))
        self.assertEqual((1280 - cal["vial_width_px"]) // 2 + cal["offset_x_px"], 1100)
        saved = json.loads(rt(self.pr.settings_path))
        self.assertTrue(saved["calibrated"])
        self.assertEqual((saved["vial_px"], saved["offset_px"]), (129, 525))
        self.assertFalse(fit("preview", left=100, right=500)["ok"])  # stale drag after save
        self.assertEqual(self.pr.proj.sent[-1], "BLACK")

    def test_fit_web_ownership_validation_and_cancel(self):
        def post(path, **body):
            return self.req("POST", "/api/" + path, body)[1]

        self.assertFalse(post("fit", action="save", left=0, right=300)["ok"])
        self.assertTrue(post("fit", action="start")["ok"])
        self.pr.on_esp_event("FIT START")
        self.pr.on_esp_event("FIT CANCEL")
        self.pr.on_esp_event("OFFSET -100")
        self.assertEqual(self.pr.esp.sent, ["FIT ERROR", "FIT ERROR"])
        self.assertFalse(post("calibration", offset_px=99, show="white")["ok"])
        self.assertFalse(post("projector", pattern="white")["ok"])
        self.assertFalse(post("print", id="lib/no-file.spin")["ok"])
        for left, right in [(-1, 200), (0, 1281), (10, 29), (10, 0), (False, 400), (0, 400.5), (None, 400)]:
            self.assertFalse(post("fit", action="preview", left=left, right=right)["ok"])
        self.assertEqual(len(self.pr.proj.sent), 1)
        self.assertTrue(post("fit", action="preview", left=0, right=20)["ok"])
        self.assertEqual(post("fit", action="save", left=0, right=20)["code"], "fit_range")
        self.assertEqual(self.pr.fit_owner, "web")
        self.assertEqual(post("fit", action="cancel"), {"ok": True, "fit": None})
        self.assertEqual(self.pr.proj.sent[-1], "BLACK")
        self.assertEqual((self.pr.settings["offset_px"], self.pr.settings["vial_px"]), (0, 400))
        self.assertFalse(self.pr.settings["calibrated"])

    def test_optics_screen_ownership_and_emergency_controls(self):
        def post(path, **body):
            return self.req("POST", "/api/" + path, body)[1]
        for path, body in (("projector", {"pattern": "black"}), ("motor", {"on": False}), ("stop", {})):
            self.pr.on_esp_event("OPTICS START runout")
            state = self.req("GET", "/api/state")[1]
            self.assertEqual((state["optics"], state["pattern"], state["fit"]), ("runout", "runout", None))
            for name in ("focus", "center", "collimation", "runout", "white", "grid", "fit"):
                self.assertFalse(post("projector", pattern=name)["ok"])
            self.assertFalse(post("motor", on=True, rpm=5)["ok"])
            self.assertFalse(post("fit", action="start")["ok"])
            self.assertFalse(post("calibration", offset_px=200)["ok"])
            self.assertFalse(post("settings", factor=1.2)["ok"])
            self.assertFalse(post("printer", motor_gear=2)["ok"])
            self.assertFalse(post("print", id="lib/missing.spin")["ok"])
            self.assertEqual(self.pr.esp.sent[-1], "OPTICS START runout")
            self.assertTrue(post(path, **body)["ok"])
            state = self.req("GET", "/api/state")[1]
            self.assertEqual((state["optics"], state["pattern"]), (None, "black"))
            self.assertEqual(self.pr.proj.sent[-1], "BLACK")
        self.assertEqual(self.pr.esp.sent.count("OPTICS END"), 3)
        self.assertNotIn("SPIN 1", self.pr.esp.sent)

    def test_exposure_settings_and_screen_share_one_value(self):
        self.pr.on_esp_event("EXPOSURE SET 103.25")
        self.assertEqual(self.req("GET", "/api/state")[1]["settings"]["factor"], 1.0325)
        code, r, _ = self.req("POST", "/api/settings", {"factor": 1.1185, "delay_s": 2})
        self.assertEqual((code, r["ok"], r["settings"]["factor"]), (200, True, 1.1185))
        self.assertEqual(self.pr.esp.sent[-1], "EXPOSURE 111.85")
        self.pr.request = {"state": "waiting_confirm"}
        code, r, _ = self.req("POST", "/api/settings", {"factor": 1.23, "delay_s": 3})
        self.assertEqual((code, r["ok"], r["code"]), (409, False, "busy"))
        self.assertEqual(self.pr.settings["delay_s"], 2)
        self.assertEqual(self.pr.settings["factor"], 1.1185)
        self.pr.request = None
        with mock.patch.object(self.pr, "save_settings", side_effect=OSError("disk full")):
            code, r, _ = self.req("POST", "/api/settings", {"factor": 1.2, "delay_s": 3,
                                                            "resin_factor": {"resin_id": "clear", "value": 1.3}})
        self.assertEqual((code, r["ok"]), (500, False))
        self.assertEqual(self.pr.settings["delay_s"], 2)
        self.assertNotIn("resin_factors", self.pr.settings)
        self.assertEqual(self.pr.profile()["exposure"]["factor"], 1.1185)
        self.assertEqual(self.pr.esp.sent, ["EXPOSURE SAVED 103.25", "EXPOSURE 111.85"])

    def test_per_job_exposure_survives_confirmation_but_does_not_replace_defaults(self):
        self.req("PUT", "/api/files/part.spin", spin_bytes())
        self.pr.on_esp_event("EXPOSURE SET 103.25")
        body = {"id": "lib/part.spin", "revs": 6, "factor": 1.12}
        self.assertEqual(self.req("POST", "/api/print", dict(body, per_job="false"))[0], 400)
        for confirm in (False, True):
            code, r, _ = self.req("POST", "/api/print", dict(body, per_job=True, confirm=confirm))
            self.assertEqual((code, r["ok"]), (200, True))
            if confirm:
                self.assertEqual(r["request"]["state"], "waiting_confirm")
                self.pr.on_esp_event("EXPOSURE SET 135")
                self.assertEqual(self.pr.esp.sent[-1], "EXPOSURE ERROR")
                self.pr.on_esp_event("GO")
            job_over(self.pr)
            self.assertEqual(self.pr.state, "done", self.pr.msg)
            self.assertEqual(self.pr.history[-1]["factor"], 1.12)
            self.assertEqual(self.pr.settings["factor"], 1.0325)
        self.assertTrue(self.req("POST", "/api/print", body)[1]["ok"])
        job_over(self.pr)
        self.assertEqual(self.pr.settings["factor"], 1.12)  # legacy API clients remember the change

    def test_other_sites_and_bad_input_are_answered(self):
        body = json.dumps({"pattern": "white"}).encode()
        code, r = self.raw_req("POST", "/api/projector", body, {"Content-Type": "text/plain"})
        self.assertEqual(code, 415)
        code, r = self.raw_req("POST", "/api/projector", body,
                               {"Content-Type": "application/json", "Origin": "http://evil.example"})
        self.assertEqual(code, 403)
        self.assertEqual(self.pr.pattern, "black")  # the light stayed off
        code, r, _ = self.req("POST", "/api/print", [1, 2])
        self.assertEqual(code, 400)
        code, r, _ = self.req("POST", "/api/print", {"id": "x", "revs": "many"})
        self.assertEqual((code, r["error"]), (400, "revs: нужно число"))
        code, r, _ = self.req("POST", "/api/settings", {"delay_s": "soon"})
        self.assertEqual(code, 400)
        code, r, _ = self.req("POST", "/api/print", b"{not json")
        self.assertEqual(code, 400)
        code, r, _ = self.req("POST", "/api/projector", {"pattern": "black"})  # the page itself still works
        self.assertEqual(code, 200)

    def test_cyrillic_upload_preserved_on_screen(self):
        name = "Кубик_ёж.spin"
        code, result, _ = self.req("PUT", "/api/files/" + quote(name), spin_bytes())
        self.assertEqual(code, 200, result)
        self.assertEqual(result["name"], name)
        self.pr.send_list()
        self.assertTrue(any(x.startswith("FL 0 ") and x.endswith(" " + name) for x in self.pr.esp.sent))

    def test_upload_spin(self):
        code, r, _ = self.req("PUT", "/api/files/lattice%20cube.spin", spin_bytes())
        self.assertEqual(code, 200, r)
        self.assertTrue(r["ok"])
        self.assertEqual(r["name"], "lattice cube.spin")
        self.assertEqual(r["info"]["plan_revs"], 5.35)
        self.assertTrue(r["info"]["other_printer"])  # sliced for "spinslicer-3f2a", not for this printer
        code, files, _ = self.req("GET", "/api/files")
        f = next(x for x in files if x["id"] == "lib/lattice cube.spin")
        self.assertEqual(f["format"], "spin")
        self.assertTrue(f["preview"])
        code, png, ctype = self.req("GET", "/api/thumb?id=lib/lattice%20cube.spin", raw=True)
        self.assertEqual((code, ctype, png), (200, "image/png", PNG))
        code, plan, _ = self.req("POST", "/api/plan", {"id": f["id"], "factor": 1.0})
        self.assertEqual(plan["revs"], 5)
        self.assertEqual(plan["warnings"], ["thin wall"])

    def test_pins_are_the_active_board_only(self):
        esp = self.pr.esp
        self.assertEqual(self.req("GET", "/api/pins")[1], {"pins": []})
        esp.pins = "9,8,6,7,5,-1,1,40,0,0,1,2,3,4,0,0,0,0,10,21"
        esp.buzzer = 20
        self.assertEqual(self.req("GET", "/api/pins")[1],
                         {"pins": [9, 8, 6, 7, 5, -1, 1, 40, 0, 0, 1, 2, 3, 4, 0, 0, 0, 0, 10, 21], "buzzer": 20})
        esp.connected = False
        self.assertEqual(self.req("GET", "/api/pins")[1], {"pins": []})

    def test_frame_is_on_demand_and_revision_bound(self):
        path = "/api/frame?id=lib%2Fjob.spin&rev=abc&sample="
        self.assertEqual(self.req("GET", path + "0")[0], 409)
        self.assertEqual(self.req("GET", path + "-1")[0], 400)
        self.assertEqual(self.req("GET", path + "peak")[0], 409)
        self.assertEqual(self.req("GET", path + "peaks")[0], 400)
        for bad in ("", "-1", "x", "0.", "120", "600"):
            self.assertEqual(self.req("GET", path + "section&row=" + bad)[0], 400)
        self.assertEqual(self.req("GET", path + "section&row=119")[0], 409)
        output = {"left": 65, "right": 120, "gray": b"\x00\x7f\xff", "number": 23, "views": 36, "total": 792}
        with mock.patch.object(self.pr, "frame", return_value=output) as get:
            status, data, kind = self.req("GET", path + "1")
            get.assert_called_once_with("lib/job.spin", "abc", 1)
        self.assertEqual(status, 200)
        self.assertEqual(data["gray"], "AH//")
        self.assertIn("application/json", kind)

    def test_panel_reduces_events_and_preserves_full_http_api(self):
        make_spin(os.path.join(self.usb, "куб.spin"))
        f = self.req("GET", "/api/files")[1][0]
        short = self.req("GET", "/api/files?view=panel")[1][0]
        self.assertIn("plan", f)
        self.assertNotIn("plan", short)
        self.assertEqual(short["id"], f["id"])
        plan = self.req("POST", "/api/plan", {"id": short["id"]})[1]
        self.assertEqual(short["suggested"], {"rpm": plan["rpm"], "time_s": plan["time_s"]})
        self.assertIsNone(self.pr.start(f["id"], revs=1))
        self.assertEqual(job_over(self.pr), "done")
        entry = self.pr.history[-1]
        self.pr.history = [dict(entry, n=n) for n in range(1, 21)]
        records = self.req("GET", "/api/history?view=panel")[1]["prints"]
        self.assertEqual(len(records), 20)
        self.assertNotIn("plan", records[0])
        self.assertEqual(records[0]["setup"], self.pr.job_setup())
        full = self.req("GET", "/api/state")[1]
        self.assertEqual(len(full["history"]), 8)
        client = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=5)
        self.addCleanup(client.close)
        client.request("GET", "/api/events?view=panel")
        with client.getresponse() as events:
            line = events.readline()
            self.assertTrue(line.startswith(b"data: "))
            live = json.loads(line[6:])
        self.assertEqual(live["history"], [{"n": 20, "file": "куб.spin", "result": None}])
        self.assertEqual(live["state"], full["state"])
        self.assertLess(len(line), 800)
        self.assertLess(len(line)*5, len(json.dumps(full, ensure_ascii=False).encode()))

    def test_web_compression_explicit_opt_in(self):
        import gzip

        page = self.req("GET", "/", raw=True)[1]
        for accept, compressed in [("br, gzip, deflate", True), ("gzip;q=0", False), ("", False)]:
            c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=5)
            self.addCleanup(c.close)
            c.request("GET", "/", headers={"Accept-Encoding": accept})
            with c.getresponse() as r:
                body = r.read()
                self.assertEqual(int(r.getheader("Content-Length")), len(body))
                self.assertEqual(r.getheader("Content-Encoding"), "gzip" if compressed else None)
                if compressed:
                    self.assertLess(len(body), len(page)//2)
                self.assertEqual(gzip.decompress(body) if compressed else body, page)

    def test_optional_webfont_matches_the_standalone_page(self):
        import base64

        page = self.req("GET", "/", raw=True)[1]
        code, css, mime = self.req("GET", "/api/type.css", raw=True)
        self.assertEqual(code, 200)
        self.assertIn("text/css", mime)
        self.assertIn(b'<style id="onest">' + css + b"</style>", page)
        data = css.split(b"data:font/woff2;base64,", 1)[1].split(b'"', 1)[0]
        self.assertTrue(base64.b64decode(data, validate=True).startswith(b"wOF2"))
        self.assertLess(len(data), 65536)

    def test_preview_video_turns_matches_saved_override_without_writing(self):
        wb(os.path.join(self.usb, "tagged.mp4"), VIDEO)
        f = self.pr.lib.list()[0]  # 120 frames, two turns in the original MP4 tag
        body = {"id": f["id"], "revs": 3}
        before = rb(self.pr.lib.meta_path)
        code, plan, _ = self.req("POST", "/api/plan", dict(body, video_revs=1.5))
        self.assertEqual(code, 200)
        self.assertEqual((plan["rpm"], plan["time_s"]), (18, 10))
        self.assertEqual(rb(self.pr.lib.meta_path), before)
        self.assertEqual(self.pr.lib.list()[0]["revs"], 2)
        self.req("POST", "/api/revs", {"id": f["id"], "revs": 1.5})
        self.assertEqual(self.pr.lib.list()[0]["frames_per_rev"], 80)
        self.assertEqual(self.req("POST", "/api/plan", body)[1], plan)

    def test_plan_guard_blocks_changed_file_geometry_and_speed(self):
        make_spin(os.path.join(self.usb, "cube.spin"))
        self.pr.angle_mode = True
        body = {"id": self.pr.lib.list()[0]["id"], "factor": 1.05, "revs": 4, "rpm": 1.8, "delay_s": 0}
        plan = self.req("POST", "/api/plan", body)[1]
        args = dict(body, revision=plan["revision"], plan_id=plan["plan_id"])
        self.assertEqual(self.req("POST", "/api/print", dict(args, rpm=1.6))[1]["code"], "stale")
        self.pr.settings["offset_px"] += 1
        self.assertEqual(self.req("POST", "/api/print", args)[1]["code"], "stale")
        self.pr.settings["offset_px"] -= 1
        self.assertEqual(self.req("POST", "/api/print", dict(args, revision="old"))[1]["code"], "stale")
        self.assertEqual(self.pr.state, "idle")
        self.assertEqual(self.pr.history, [])
        self.assertTrue(self.req("POST", "/api/print", args)[1]["ok"])
        self.assertEqual(job_over(self.pr), "done")
        entry = self.pr.history[-1]
        self.assertEqual(entry["rpm"], 1.8)
        self.assertFalse(self.req("POST", "/api/result", {"result": "under", "n": entry["n"] + 1})[1]["ok"])
        self.assertIsNone(entry["result"])
        self.assertTrue(self.req("POST", "/api/result", {"result": "ok", "n": entry["n"]})[1]["ok"])

    def test_video_turns_do_not_override_spin_manifest(self):
        make_spin(os.path.join(self.usb, "cube.spin"))
        body = {"id": self.pr.lib.list()[0]["id"]}
        before = self.req("POST", "/api/plan", body)[1]
        self.assertEqual(self.req("POST", "/api/plan", dict(body, video_revs=3))[1], before)

    def test_upload_spin_for_this_printer(self):
        pid = self.pr.settings["printer_id"]
        code, r, _ = self.req("PUT", "/api/files/mine.spin", spin_bytes(meta=spin_meta(printer={"profile_id": pid})))
        self.assertFalse(r["info"]["other_printer"])

    def test_upload_bad_spin(self):
        code, r, _ = self.req("PUT", "/api/files/x.spin", b"not a zip at all")
        self.assertEqual(code, 400)
        self.assertFalse(r["ok"])
        code, r, _ = self.req("PUT", "/api/files/y.spin", spin_bytes(meta=spin_meta(video=b"x")))
        self.assertEqual(code, 400)
        self.assertIn("SHA-256", r["error"])
        code, files, _ = self.req("GET", "/api/files")
        self.assertEqual([x for x in files if x["source"] == "lib"], [])
        self.assertEqual(sorted(os.listdir(self.pr.lib.root)), [])

    def test_upload_same_name_twice(self):
        first = self.req("PUT", "/api/files/c.spin", spin_bytes())[1]["info"]
        code, r, _ = self.req("PUT", "/api/files/c.spin", spin_bytes(meta=spin_meta(plan={"revolutions": 9.0})))
        self.assertEqual(r["info"]["plan_revs"], 9.0)
        url = "/api/files?id=lib/c.spin&rev="
        self.assertEqual(self.req("DELETE", url + first["revision"])[1]["code"], "stale")
        self.assertEqual(self.pr.lib.list()[0]["plan_revs"], 9)
        self.assertTrue(self.req("DELETE", url + r["info"]["revision"])[1]["ok"])

    def test_bad_replacement_leaves_the_previous_job_intact(self):
        src = spin_bytes()
        status, reply, _ = self.req("PUT", "/api/files/keep.spin", src)
        self.assertEqual(status, 200)
        before = reply["info"]
        bad = spin_bytes(meta=spin_meta(video=b"wrong"), video=b"damaged")
        self.assertEqual(self.req("PUT", "/api/files/keep.spin", bad)[0], 400)
        self.assertEqual(rb(self.pr.lib.lib_path("keep.spin")), src)
        after, play = self.pr.lib.resolve(before["id"])
        self.assertEqual(before["revision"], after["revision"])
        self.assertEqual(rb(play), VIDEO)
        self.assertEqual(os.listdir(self.pr.lib.root), ["keep.spin"])

    def test_active_file_is_protected_but_another_upload_can_finish(self):
        self.req("PUT", "/api/files/c.spin", spin_bytes())
        self.assertIsNone(self.pr.ask("lib/c.spin"))
        for state in ("waiting_confirm", "print"):
            if state == "print":
                self.pr.cancel_request()
                self.pr.job = {"id": "lib/c.spin"}
                self.pr.state = "print"
            for method, url, data in [("PUT", "/api/files/c.spin", spin_bytes(video=b"new")),
                                      ("DELETE", "/api/files?id=lib/c.spin", None)]:
                code, r, _ = self.req(method, url, data)
                self.assertEqual((code, r.get("code")), (409, "busy"))
            self.assertEqual(self.req("PUT", "/api/files/other.spin", spin_bytes())[0], 200)
            self.assertEqual(rb(self.pr.lib.resolve("lib/c.spin")[1]), VIDEO)
        self.pr.state = "idle"
        self.assertFalse(self.req("DELETE", "/api/files?id=lib/nested/c.spin")[1]["ok"])
        self.assertTrue(self.req("DELETE", "/api/files?id=lib/c.spin")[1]["ok"])

    def test_printer_profile(self):
        code, p, _ = self.req("GET", "/api/printer")
        self.assertEqual(code, 200)
        self.assertEqual(p["api"], 1)
        self.assertTrue(p["id"].startswith("printer-"))
        self.assertEqual((p["projector"]["width"], p["projector"]["height"]), (1280, 800))
        self.assertEqual(p["motor"]["direction"], "ccw_from_top")
        self.assertIn("confirm", p["features"])
        self.assertIn("job_seq", p["features"])
        # not calibrated yet: the defaults (offset 0, width 400) are not offered as measurements
        self.assertIsNone(p["calibration"]["vial_width_px"])
        self.assertIsNone(p["calibration"]["center_offset_px"])
        self.req("POST", "/api/calibration", {"vial_px": 400, "offset_px": -3})
        code, p, _ = self.req("GET", "/api/printer")
        self.assertEqual(p["calibration"]["vial_width_px"], 400)
        self.assertEqual(p["calibration"]["offset_x_px"], -3)
        self.assertEqual(p["software"]["controller"], server.VERSION)
        self.assertEqual(p["software"]["firmware"], "0.8.1-test")
        # Slicers predating the rename still read the old fields.
        self.assertEqual(p["software"]["spinpi"], p["software"]["controller"])
        self.assertEqual(p["software"]["spinscreen"], p["software"]["firmware"])
        pid = p["id"]
        code, r, _ = self.req("POST", "/api/printer", {"name": "Шкаф", "irradiance_mw_cm2": "4.1", "vial_diameter_mm": 25,
                                                      "vial_wall_mm": 1.2, "vial_n": 1.47, "contrast": 1000,
                                                      "motor_gear": 3, "motor_dir": "cw_from_top"})
        self.assertTrue(r["ok"], r)
        code, p, _ = self.req("GET", "/api/printer")
        self.assertEqual(p["id"], pid)  # stable
        self.assertEqual(p["name"], "Шкаф")
        self.assertEqual(p["projector"]["irradiance_mw_cm2"], 4.1)
        self.assertEqual(p["vial"], {"diameter_mm": 25.0, "wall_mm": 1.2, "n_glass": 1.47})
        self.assertEqual(p["motor"], {"gear": 3.0, "direction": "cw_from_top"})
        saved = json.loads(rt(self.pr.settings_path))
        self.assertEqual(saved["profile"]["vial_n"], 1.47)
        code, r, _ = self.req("POST", "/api/printer", {"motor_dir": "up"})
        self.assertEqual(code, 400)
        code, r, _ = self.req("POST", "/api/printer", {"vial_n": 9})
        self.assertEqual(code, 400)
        code, r, _ = self.req("POST", "/api/printer", {"irradiance_mw_cm2": None})
        self.assertIsNone(r["printer"]["projector"]["irradiance_mw_cm2"])
        # a new start keeps the id
        again = server.Printer(FakeEsp(), FakePlayer(), self.pr.lib, self.pr.data, 1280, 800, FakeWarm())
        self.assertEqual(again.settings["printer_id"], pid)

    # ---- a print sent from SpinSlicer starts only after a yes on the printer's screen
    def ask(self):
        self.req("PUT", "/api/files/c.spin", spin_bytes())
        code, r, _ = self.req("POST", "/api/print", {"id": "lib/c.spin", "confirm": True})
        self.assertEqual(code, 200, r)
        self.assertTrue(r["ok"], r)
        return r

    def test_print_waits_for_the_screen(self):
        r = self.ask()
        self.assertEqual(r["request"]["state"], "waiting_confirm")
        self.assertEqual(self.pr.state, "idle")  # nothing turns or shines yet
        ask = [x for x in self.pr.esp.sent if x.startswith("ASK ")]
        # 5 whole turns, a little slower than the video's 40 s each: the plan's 5.35 turns of dose, 214 s
        self.assertEqual(ask, ["ASK 5 214 c.spin"])
        code, st, _ = self.req("GET", "/api/state")
        self.assertEqual(st["request"]["state"], "waiting_confirm")
        self.assertEqual(st["request"]["name"], "c.spin")
        self.pr.on_esp_event("GO")
        self.assertEqual(job_over(self.pr), "done", self.pr.msg)
        code, st, _ = self.req("GET", "/api/state")
        self.assertEqual(st["request"]["state"], "started")

    def test_print_refused_on_the_screen(self):
        self.ask()
        self.pr.on_esp_event("NO")
        self.assertEqual(self.pr.request["state"], "cancelled")
        self.pr.on_esp_event("GO")  # a late yes starts nothing
        time.sleep(0.1)
        self.assertEqual(self.pr.state, "idle")

    def test_stop_cancels_pending_confirmation_even_if_go_arrives_late(self):
        self.ask()
        self.assertTrue(self.req("POST", "/api/stop", {})[1]["ok"])
        self.assertEqual(self.pr.request["state"], "cancelled")
        self.assertIn("ASK END", self.pr.esp.sent)
        self.pr.on_esp_event("GO")
        self.assertIsNone(self.pr.job)
        self.assertEqual(self.pr.state, "idle")

    def test_unanswered_request_expires(self):
        self.ask()
        self.pr.ASK_TIMEOUT_S = 0.0
        self.pr.expire_request()
        self.assertEqual(self.pr.request["state"], "expired")
        self.assertIn("ASK END", self.pr.esp.sent)

    def test_confirm_needs_the_screen(self):
        self.req("PUT", "/api/files/c.spin", spin_bytes())
        self.pr.esp.connected = False
        code, r, _ = self.req("POST", "/api/print", {"id": "lib/c.spin", "confirm": True})
        self.assertEqual(code, 409)
        self.assertFalse(r["ok"])

    def test_old_firmware_is_not_asked(self):
        # a board before 0.8.0 ignores ASK: the slicer would wait 10 minutes for a question never shown
        self.req("PUT", "/api/files/c.spin", spin_bytes())
        self.pr.esp.version = "0.7.1"
        code, r, _ = self.req("POST", "/api/print", {"id": "lib/c.spin", "confirm": True})
        self.assertFalse(r["ok"])
        self.assertIn("0.8.0", r["error"])
        self.assertFalse([x for x in self.pr.esp.sent if x.startswith("ASK ")])

    def test_state_says_which_print(self):
        # the slicer follows its own print: the request names the job it started
        self.ask()
        self.pr.on_esp_event("GO")
        code, st, _ = self.req("GET", "/api/state")
        self.assertEqual(st["request"]["state"], "started")
        self.assertEqual(st["request"]["job_seq"], st["job"]["seq"])
        self.assertIn(st["state"], ("wait", "print", "done"))  # never "idle" or the last print's "done"
        self.assertEqual(job_over(self.pr), "done", self.pr.msg)
        first = st["job"]["seq"]
        self.ask()
        self.pr.on_esp_event("GO")
        code, st, _ = self.req("GET", "/api/state")
        self.assertEqual(st["request"]["job_seq"], first + 1)
        self.assertEqual(st["job"]["seq"], first + 1)
        job_over(self.pr)

    def test_bad_request_is_refused_at_once(self):
        code, r, _ = self.req("POST", "/api/print", {"id": "lib/nothing.spin", "confirm": True})
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], "no such video")

    def test_history(self):
        self.req("PUT", "/api/files/c.spin", spin_bytes())
        code, r, _ = self.req("POST", "/api/print", {"id": "lib/c.spin", "revs": 3, "factor": 1.1})
        self.assertTrue(r["ok"], r)
        self.assertEqual(job_over(self.pr), "done", self.pr.msg)
        self.req("POST", "/api/result", {"result": "over"})
        code, h, _ = self.req("GET", "/api/history")
        self.assertEqual(code, 200)
        self.assertEqual(h["printer_id"], self.pr.settings["printer_id"])
        e = h["prints"][-1]
        self.assertEqual((e["file"], e["revs"], e["result"], e["exposure_pct"]), ("c.spin", 3, "over", 10.0))
        self.assertEqual(e["plan"]["revolutions"], 5.35)
        self.assertEqual(e["n"], 1)


# ------------------------------------------------------------------------------------------ ESP link
class EspLink(unittest.TestCase):
    """Prints stopped by themselves: a line from the ESP read in two halves crashed the reader,
    the port was closed and the print ended with "ESP не отвечает"."""

    def test_lines_come_whole(self):
        r = server.Lines()
        self.assertEqual(r.feed(b"POS 12.5 1.5"), [])
        self.assertEqual(r.feed(b"00 1\r\nPONG SpinScreen 0.8.1\nEV ST"), ["POS 12.5 1.500 1", "PONG SpinScreen 0.8.1"])
        self.assertEqual(r.feed(b"OP\n"), ["EV STOP"])

    def test_endless_line_is_dropped(self):
        r = server.Lines()
        self.assertEqual(r.feed(b"x" * 5000), [])
        self.assertEqual(r.feed(b"\nPONG a\n"), ["PONG a"])

    def test_bad_line_does_not_drop_the_port(self):
        esp = server.Esp.__new__(server.Esp)  # no reader thread
        esp.pos_cv, esp.pos, esp.connected, esp.greeting = threading.Condition(), None, False, []
        esp.on_event, esp.port, esp.ser, esp.lock = (lambda ev: None), "/dev/ttyACM0", None, threading.Lock()
        for bad in ("POS 12.5", "POS a b c", "POS", "PONG"):
            esp.on_line(bad)  # must not raise
        esp.on_line("POS 1.0 2.0 1")
        self.assertEqual(esp.pos[:3], (1.0, 2.0, True))

    def test_usb_only(self):
        esp = server.Esp.__new__(server.Esp)
        esp.port_hint = ""
        real_glob, real_exists = server.glob.glob, server.os.path.exists
        server.glob.glob = lambda pat: ["/dev/ttyACM0"] if "ttyACM" in pat else []
        server.os.path.exists = lambda p: True
        try:
            self.assertEqual(esp._candidates(), ["/dev/ttyACM0"])
        finally:
            server.glob.glob, server.os.path.exists = real_glob, real_exists


class SlicerSeams(Tmp):
    """Where SpinSlicer and the controller meet: the centering shift, the frame size, the question on the screen."""

    def test_the_shift_in_the_frames_is_not_applied_again(self):
        # SpinSlicer 0.8 put the printer's calibration into the frames and wrote it to printer.projector;
        # the controller then shifted the picture by the calibration once more (12 px became 24)
        pr, usb = make_printer(self.tmp, offset_px=12, calibrated=True)
        make_spin(os.path.join(usb, "old.spin"),
                  meta=spin_meta(printer={"profile_id": "x", "projector": {"offset_px": [12, 0]}}))
        make_spin(os.path.join(usb, "new.spin"), meta=spin_meta(video_offset_px=[5, -3]))
        make_spin(os.path.join(usb, "plain.spin"))
        files = {f["name"]: f for f in pr.lib.list()}
        self.assertEqual(pr.offset_for(files["old.spin"]), 0)  # all of it is in the frames already
        self.assertEqual(pr.offset_for(files["new.spin"]), 7)  # only the rest
        self.assertEqual(pr.offset_for(files["plain.spin"]), 12)  # nothing baked: the whole calibration
        self.assertIsNone(pr.start(files["old.spin"]["id"], revs=1))
        self.assertEqual(pr.job["offset_px"], 0)
        job_over(pr)
        self.assertIn("OFFSET 0", pr.proj.sent)

    def test_new_calibration_fits_old_width_without_requesting_a_new_slice(self):
        pr, usb = make_printer(self.tmp)
        meta = spin_meta(printer={"projector": {"vial_width_px": 401, "offset_px": [20, 0]}})
        make_spin(os.path.join(usb, "old.spin"), meta=meta)
        f = pr.lib.list()[0]
        self.assertFalse(pr.plan_for(f)["vial_mismatch"])
        pr.calibrate(12, 401)
        self.assertFalse(pr.plan_for(f)["vial_mismatch"])
        self.assertEqual(pr.offset_for(f), -8)
        pr.calibrate(12, 400)
        plan = pr.plan_for(f)
        self.assertFalse(plan["vial_mismatch"])
        self.assertTrue(plan["vial_fit"]["scaled"])
        self.assertEqual((plan["vial_fit"]["source_left"], plan["vial_fit"]["left"]), (459, 452))
        self.assertIn("колбу", pr.ask_warnings(f, plan)[0])
        pr.send_list()
        self.assertIn("FL FIT 0 1", pr.esp.sent)
        self.assertNotIn("FL RESLICE 0", pr.esp.sent)

    def test_mp4_tag_offset(self):
        self.assertEqual(server.baked_offset_x({"offset_px": [9, 0]}), 9)
        self.assertEqual(server.baked_offset_x({"offset_px": 4}), 4)
        self.assertEqual(server.baked_offset_x({"offset_px": "a"}), 0)
        self.assertEqual(server.baked_offset_x({}), 0)

    def test_frames_of_another_size_are_named(self):
        pr, usb = make_printer(self.tmp)
        make_spin(os.path.join(usb, "fhd.spin"), meta=spin_meta(video_width=1920, video_height=1080))
        make_spin(os.path.join(usb, "ok.spin"))
        files = {f["name"]: f for f in pr.annotate(pr.lib.list())}
        self.assertTrue(files["fhd.spin"]["size_mismatch"])
        self.assertFalse(files["ok.spin"]["size_mismatch"])
        plan = pr.plan_for(files["fhd.spin"], 1, 1.0)
        self.assertTrue(any("1920×1080" in w and "1280×800" in w for w in plan["warnings"]), plan["warnings"])
        self.assertIsNone(pr.start(files["fhd.spin"]["id"], revs=1))  # it still prints, but says so
        self.assertTrue(any(x.startswith("MSG Кадры 1920×1080") for x in pr.esp.sent))
        job_over(pr)

    def test_the_question_comes_back_after_the_board_restarts(self):
        pr, usb = make_printer(self.tmp)
        make_spin(os.path.join(usb, "cube.spin"))
        pr.esp.version = "0.8.8"
        fid = pr.lib.list()[0]["id"]
        self.assertIsNone(pr.ask(fid, revs=2))
        ask = [x for x in pr.esp.sent if x.startswith("ASK")]
        self.assertEqual(len([x for x in ask if x.startswith("ASK ")]), 1)
        pr.esp.sent.clear()
        pr.esp.on_hello()  # the board says READY again
        self.assertEqual([x for x in pr.esp.sent if x.startswith("ASK")], ask)
        self.assertNotIn("line", pr.request_view())
        pr.answer(False)
        pr.esp.sent.clear()
        pr.esp.on_hello()  # answered: nothing to ask any more
        self.assertEqual([x for x in pr.esp.sent if x.startswith("ASK")], [])


class WholeTurns(Tmp):
    """The light goes off on a whole turn; with frames by angle the speed makes up the fraction."""

    def plan(self, pr, plan_revs, rpm=4.0, **kw):
        f = {"plan_revs": plan_revs, "rpm": rpm, "rev_s": 60.0 / rpm, "fps": 24, "tolerance_pct": 6.0}
        return pr.plan_for(f, **kw)

    def test_automatic_count_obeys_the_same_limit_as_a_manual_print(self):
        pr, usb = make_printer(self.tmp, factor=2)
        make_spin(os.path.join(usb, "long.spin"), meta=spin_meta(plan={"revolutions": 80000}))
        f = pr.panel_files()[0]
        self.assertNotIn("suggested", f)
        self.assertIn("100 000", pr.start(f["id"]))
        self.assertFalse(pr.proj.sent)
        pr.send_list(0)
        self.assertTrue(any(line.startswith("FL END ") for line in pr.esp.sent))
        self.assertEqual(pr.plan_for(pr.lib.resolve(f["id"])[0], factor=1)["revs"], 80000)

    def test_the_fraction_goes_into_the_speed(self):
        pr, _ = make_printer(self.tmp)
        p = self.plan(pr, 5.35, factor=1.0)
        self.assertEqual(p["revs"], 5)
        self.assertAlmostEqual(p["rpm"], 4.0 * 5 / 5.35)  # 3.74 rpm
        self.assertAlmostEqual(p["dose_dev_pct"], 0.0)
        self.assertTrue(p["dose_exact"])
        self.assertAlmostEqual(p["time_s"], 5.35 * 15.0)  # the plan's light time
        p = self.plan(pr, 5.35, factor=1.1)  # a correction is made up the same way
        self.assertAlmostEqual(p["dose_dev_pct"], 0.0)

    def test_neighbour_when_the_nearest_is_out_of_range(self):
        pr, _ = make_printer(self.tmp)
        # 1.4 turns: 1 turn would need 4 * 1 / 1.4 = 2.86 rpm (-29 %), 2 turns 5.71 rpm (+43 %): neither
        p = self.plan(pr, 1.4)
        self.assertEqual(p["revs"], 1)
        self.assertFalse(p["dose_exact"])
        self.assertLess(p["dose_dev_pct"], -25)
        # 29.5 rpm video: faster than 30 is not possible, so 2 turns of 2.4 (not 3 at 36.9 rpm)
        p = self.plan(pr, 2.4, rpm=29.5)
        self.assertEqual(p["revs"], 2)
        self.assertTrue(p["dose_exact"])

    def test_turns_chosen_by_hand(self):
        pr, _ = make_printer(self.tmp)
        p = self.plan(pr, 5.35, revs=6)  # 6 turns: faster, still the plan's dose
        self.assertAlmostEqual(p["rpm"], 4.0 * 6 / 5.35)
        self.assertAlmostEqual(p["dose_dev_pct"], 0.0)
        p = self.plan(pr, 5.35, revs=12)  # far off: the speed cannot, the deviation is shown
        self.assertEqual(p["rpm"], 4.0)
        self.assertGreater(p["dose_dev_pct"], 100)

    def test_auto_respects_the_actual_projector_for_all_turns(self):
        pr, usb = make_printer(self.tmp)
        pr.proj.hz = 60.0
        meta = spin_meta(video_fps=60, plan={"revolutions": 5.55})
        make_spin(os.path.join(usb, "near.spin"), meta=meta)
        f = pr.lib.list()[0]
        p = pr.plan_for(f)
        self.assertEqual(p["revs"], 5)  # six would need 3.24 rpm on a 3 rpm display
        self.assertAlmostEqual(p["rpm"], 3 * 5 / 5.55)
        self.assertAlmostEqual(p["time_s"], 111)
        self.assertTrue(p["dose_exact"])
        self.assertIsNone(pr._check(f["id"])[0])
        # A manual choice stays visible with its error instead of being silently replaced.
        self.assertIn("предел", pr._check(f["id"], revs=6)[0])
        self.assertIn("предел", pr._check(f["id"], revs=5, rpm=3.1)[0])
        # A 66 fps source on a 60 Hz projector can need several fewer turns.
        p = pr.plan_for(dict(f, rpm=3.3, plan_revs=32.4))
        self.assertEqual(p["revs"], 29)
        self.assertLessEqual(p["rpm"], 3)
        self.assertAlmostEqual(p["dose_dev_pct"], 0)
        # No exact solution in the allowed range. Keep the existing start interlock.
        pr.proj.hz = 35
        self.assertIn("предел", pr._check(f["id"])[0])

    def test_turn_ties_match_the_screen_and_respect_the_motor_minimum(self):
        pr, _ = make_printer(self.tmp)
        self.assertEqual(self.plan(pr, 4.5)["revs"], 4)
        self.assertEqual(self.plan(pr, 5.5)["revs"], 5)
        self.assertEqual(self.plan(pr, 5.5, rpm=1.0)["revs"], 6)

    def test_auto_picks_the_nearest_feasible_turn(self):
        pr, _ = make_printer(self.tmp)
        # Compare the interval shortcut to trying every possible whole-turn setting.
        for hz in (24, 50, 59.94, 60, 120):
            pr.proj.hz = hz
            for frames in (120, 360, 720, 1200, 3600):
                for rpm in (0.9, 1, 1.5, 2.98, 3, 5, 9.99, 24, 30, 31):
                    f = {"frames_per_rev": frames, "rpm": rpm}
                    limit = pr.max_rpm(f)
                    for target in (0.4, 1, 2.5, 4.5, 5.35, 5.55, 9.9, 32.4, 99.8):
                        allowed = [n for n in range(1, 121)
                                   if (pr.speed_for(rpm, n, target) or math.inf) <= limit + 1e-9]
                        if allowed:
                            self.assertEqual(pr.best_turns(f, target),
                                             min(allowed, key=lambda n: (abs(n - target), n)),
                                             (hz, frames, rpm, target, limit))

    def test_the_video_player_keeps_its_speed(self):
        pr, _ = make_printer(self.tmp, proj=FakeMpv())  # mpv: the video's clock drives the light
        p = self.plan(pr, 5.35)
        self.assertEqual((p["revs"], p["rpm"]), (5, 4.0))
        self.assertLess(p["dose_dev_pct"], -6)

    def test_the_job_runs_at_that_speed(self):
        pr, usb = make_printer(self.tmp)
        make_spin(os.path.join(usb, "cube.spin"))  # 5.35 turns of 40 s (1.5 rpm), 1200 frames a turn
        fid = pr.lib.list()[0]["id"]
        self.assertIsNone(pr.start(fid))
        self.assertAlmostEqual(pr.job["rpm"], 1.5 * 5 / 5.35)
        self.assertEqual(pr.job["video_rev_s"], 40.0)  # the frames of a turn come from the video
        job_over(pr)
        self.assertIn(f"RPM {1.5 * 5 / 5.35:.4f}", pr.esp.sent)
        self.assertTrue(any(x.startswith("LOAD 1200 ") for x in pr.proj.sent), pr.proj.sent)


class PrintSpeed(Tmp):
    def test_projector_silence_while_motor_is_alive(self):
        pr, _ = make_printer(self.tmp)
        pr.last_pos = (0, 3, True, 0, 12.1)
        with mock.patch.object(pr, "_proj_event", return_value=(None, "")), \
                mock.patch.object(server.time, "monotonic", side_effect=[10.0, 12.1]):
            with self.assertRaisesRegex(server.PrintError, "проектор не отвечает"):
                pr._watch_light({"revs": 2, "rpm": 3}, threading.Event())

    def test_old_projector_reporting_a_short_turn_never_gets_armed(self):
        pr, usb = make_printer(self.tmp)
        make_spin(os.path.join(usb, "a.spin"))
        pr.proj.load = lambda *a, **k: pr.proj.events.put(("LOADED", "300 1280 800 1.0 0.5 0.1"))
        self.assertIsNone(pr.start(pr.lib.list()[0]["id"]))
        self.assertEqual(job_over(pr), "error")
        self.assertIn("300 из 1200", pr.msg)
        self.assertFalse(any(s.startswith("ARM ") for s in pr.proj.sent))
        self.assertIn("SPIN 0", pr.esp.sent)

    def test_position_reply_after_shutdown_is_discarded(self):
        pr, _ = make_printer(self.tmp)
        done = threading.Event()

        def late_reply():
            done.set()
            return 2.0, 3.0, True, 12.0, 0.001

        pr.esp.query_pos = late_reply
        pr._feed_angles(done, threading.Lock())
        self.assertEqual(pr.proj.sent, [])
        self.assertIsNone(pr.last_pos)

    def test_projector_exit_interrupts_light_even_after_restart(self):
        pr, usb = make_printer(self.tmp)
        make_spin(os.path.join(usb, "a.spin"))
        def arm(turns):
            pr.proj.events.put(("LIGHT", "0"))
            # A second process may already be available when the job reads its events.
            previous = mock.Mock(stdout=io.StringIO(""), wait=lambda: 1)
            pr.proj.proc, pr.proj.lock = object(), threading.Lock()
            with mock.patch.object(server.time, "sleep"):
                server.AngleProjector._read(pr.proj, previous, threading.Event())
        pr.proj.arm = arm
        self.assertIsNone(pr.start(pr.lib.list()[0]["id"]))
        job_over(pr)
        self.assertEqual(pr.state, "error")
        self.assertIn("пропала связь", pr.msg)
        self.assertIn("SPIN 0", pr.esp.sent)
        self.assertEqual(pr.proj.sent[-1], "BLACK")

    def test_fitting_blocks_print_and_request(self):
        pr, usb = make_printer(self.tmp)
        make_spin(os.path.join(usb, "a.spin"))
        fid = pr.lib.list()[0]["id"]
        pr.fit_owner = "screen"
        self.assertEqual(pr.start(fid, revs=1, rpm=1), "busy")
        self.assertEqual(pr.ask(fid), "busy")
        self.assertIsNone(pr.job)
        self.assertIsNone(pr.request)

    def test_limit_uses_live_hz_and_the_same_frame_count_as_load(self):
        pr, usb = make_printer(self.tmp, display_fps=48)
        pr.proj.hz = 59.94
        make_spin(os.path.join(usb, "a.spin"), meta=spin_meta(video_frames_per_rev=720))
        wb(os.path.join(usb, "b.mp4"), VIDEO)  # no frames_per_rev: 5 s at 24 fps
        pr.send_list()
        limits = [x for x in pr.esp.sent if x.startswith("FL SPEED")]
        self.assertEqual(limits, ["FL SPEED 0 4.9950", "FL SPEED 1 29.9700"])
        f = pr.lib.list()[1]
        self.assertEqual(pr.frames_per_turn(f), 120)
        pr.proj.hz = None
        self.assertEqual(pr.max_rpm(f), 24)  # last measurement
        pr.settings["display_fps"] = None
        self.assertEqual(pr.max_rpm(f), 30)
        pr.proj.hz = 120
        self.assertEqual(pr.max_rpm(f), 30)  # motor limit
        self.assertEqual(pr.max_rpm({"frames_per_rev": 670}), 10.7462)  # round down, not up

    def test_manual_speed_controls_only_this_job(self):
        pr, usb = make_printer(self.tmp, resin_factors={"clear": 1.2})
        make_spin(os.path.join(usb, "a.spin"), meta=spin_meta(resin={"id": "clear"}))
        pr.send_list()
        pr.on_esp_event("PRINT_RPM 0 6 10 0 2.0000")
        job_over(pr)
        self.assertEqual(pr.state, "done", pr.msg)
        self.assertIn("RPM 2.0000", pr.esp.sent)
        self.assertIn("ARM 6", pr.proj.sent)
        self.assertEqual(pr.history[-1]["time_s"], 180)
        self.assertAlmostEqual(pr.job["dose_dev_pct"], 100 * (180 / (214 * 1.1 * 1.2) - 1))
        self.assertFalse(pr.job["dose_exact"])
        self.assertFalse(pr.job["cadence_ok"])  # 40 fps on 60 Hz
        self.assertEqual(pr.settings["factor"], 1.0)
        pr.on_esp_event("PRINT 0 6 0 0")
        job_over(pr)
        self.assertEqual(pr.state, "done", pr.msg)
        self.assertAlmostEqual(pr.job["rpm"], 1.5 * 6 / (5.35 * 1.2))
        self.assertAlmostEqual(pr.job["dose_dev_pct"], 0)

    def test_manual_speed_keeps_whole_turns_without_a_dose_plan(self):
        pr, usb = make_printer(self.tmp)
        wb(os.path.join(usb, "a.mp4"), VIDEO)
        pr.send_list()
        pr.on_esp_event("PRINT_RPM 0 3 0 0 30")
        job_over(pr)
        self.assertEqual(pr.state, "done", pr.msg)
        self.assertEqual((pr.job["revs"], pr.job["time_s"]), (3, 6))
        self.assertTrue(pr.job["cadence_ok"])
        self.assertNotIn("dose_dev_pct", pr.job)
        self.assertEqual(pr.settings["default_revs"], 5)
        self.assertTrue(any(x.startswith("LOAD 120 ") for x in pr.proj.sent))

    def test_invalid_manual_command_never_starts_an_auto_print(self):
        pr, usb = make_printer(self.tmp)
        make_spin(os.path.join(usb, "a.spin"))
        pr.send_list()
        for args in ("0 5 0 0", "1 5 0 0 2", "0 5.5 0 0 2", "0 0 0 0 2", "0 5 nan 0 2", "0 5 0 inf 2",
                     "0 5 0 0 nan", "0 5 0 0 inf", "0 5 0 0 0.99", "0 5 0 0 31", "0 5 0 0 3.0001"):
            with self.subTest(args=args):
                pr.esp.sent.clear()
                pr.on_esp_event("PRINT_RPM " + args)
                self.assertTrue(pr.esp.sent[-1].startswith("STATE ERROR "), pr.esp.sent)
                self.assertIsNone(pr.job)
        self.assertIn("3.0000", pr.esp.sent[-1])

    def test_mpv_neither_offers_nor_accepts_manual_speed(self):
        pr, usb = make_printer(self.tmp, proj=FakeMpv())
        make_spin(os.path.join(usb, "a.spin"))
        pr.send_list()
        self.assertFalse(any(x.startswith("FL SPEED") for x in pr.esp.sent))
        pr.on_esp_event("PRINT_RPM 0 5 0 0 2")
        self.assertIn("angle", pr.esp.sent[-1])
        self.assertIsNone(pr.job)

    def test_auto_speed_checked_after_dose_correction_before_ask_and_start(self):
        pr, usb = make_printer(self.tmp)
        make_spin(os.path.join(usb, "a.spin"), meta=spin_meta(
            video_frames=360, video_frames_per_rev=360, video_fps=60, plan={"revolutions": 1.8}))
        pr.send_list()
        f = pr.lib.list()[0]
        p = pr.plan_for(f)
        self.assertAlmostEqual(p["rpm"], 10 * 2 / 1.8)
        self.assertFalse(p["cadence_ok"])
        self.assertIn("10.0000", pr.ask(f["id"]))
        pr.on_esp_event("PRINT 0 2 0 0")
        self.assertIn("10.0000", pr.esp.sent[-1])
        self.assertIsNone(pr.request)
        self.assertIsNone(pr.job)
        self.assertNotIn("SPIN 1", pr.esp.sent)
        self.assertEqual(pr.proj.sent, [])

    def test_auto_speed_outside_motor_range_is_not_clamped(self):
        pr, usb = make_printer(self.tmp)
        wb(os.path.join(usb, "slow_0.5rpm.mp4"), VIDEO)
        wb(os.path.join(usb, "fast_40rpm.mp4"), VIDEO)
        for f in pr.lib.list():
            with self.subTest(name=f["name"]):
                self.assertIn("от 1 до 30", pr.start(f["id"]))
                self.assertIsNone(pr.job)


class Exposure(Tmp):
    def test_get_set_and_reconnect_use_absolute_percent(self):
        pr, usb = make_printer(self.tmp, resin_factors={"clear": 1.2})
        make_spin(os.path.join(usb, "a.spin"), meta=spin_meta(resin={"id": "clear"}))
        pr.on_esp_event("EXPOSURE GET")
        self.assertEqual(pr.esp.sent[-1], "EXPOSURE 100")
        for value in ("30", "300", "103.25"):
            pr.on_esp_event("EXPOSURE SET " + value)
            self.assertEqual(pr.esp.sent[-1], "EXPOSURE SAVED " + value)
        self.assertEqual(json.loads(rt(pr.settings_path))["factor"], 1.0325)
        self.assertEqual(pr.profile()["exposure"]["factor"], 1.0325)
        self.assertEqual(pr.settings["resin_factors"], {"clear": 1.2})
        pr.esp.sent.clear()
        pr.esp.on_hello()
        self.assertIn("EXPOSURE 103.25", pr.esp.sent)
        pr.send_list()
        self.assertEqual(pr.esp.sent[-2:], ["FL EXPOSURE 103.25", "FL END"])
        self.assertTrue(any(x.startswith("FL BEGIN 1 3 ") for x in pr.esp.sent))
        row = next(x for x in pr.esp.sent if x.startswith("FL 0 "))
        self.assertEqual(row.split()[4], f"{5.35 * 1.2:.5f}")  # the file row includes resin only

    def test_invalid_busy_and_write_failure_leave_defaults_and_plan_alone(self):
        pr, _ = make_printer(self.tmp, factor=1.0325)
        pr.job = {"factor": 1.15, "revs": 6}
        for body in ("", "GET extra", "SET", "SET -1", "SET 29.99", "SET 300.01", "SET 10_0", "SET inf",
                     "SET nan", "SET 120 extra", "SET 1e2", "SET 120.", "UNKNOWN"):
            pr.on_esp_event("EXPOSURE " + body)
            self.assertEqual(pr.esp.sent[-1], "EXPOSURE ERROR", body)
        for state, fit, joining, request in (("wait", None, False, None), ("print", None, False, None),
                                             ("idle", "web", False, None), ("idle", None, True, None),
                                             ("idle", None, False, {"state": "waiting_confirm"})):
            pr.state, pr.fit_owner, pr.wifi_busy, pr.request = state, fit, joining, request
            pr.on_esp_event("EXPOSURE SET 125")
            self.assertEqual(pr.esp.sent[-1], "EXPOSURE ERROR")
        pr.request = None
        def fail_rename(source, destination):
            self.assertEqual(destination, pr.settings_path)
            self.assertEqual(pr.profile()["exposure"]["factor"], 1.0325)
            raise OSError("disk full")
        with mock.patch.object(server.os, "replace", side_effect=fail_rename):
            pr.on_esp_event("EXPOSURE SET 110")
        self.assertEqual(pr.esp.sent[-1], "EXPOSURE ERROR")
        pr.on_esp_event("EXPOSURE GET")
        self.assertEqual(pr.esp.sent[-1], "EXPOSURE 103.25")
        self.assertEqual(json.loads(rt(pr.settings_path))["factor"], 1.0325)
        self.assertEqual(pr.job, {"factor": 1.15, "revs": 6})

    def test_auto_and_manual_are_one_job_legacy_print_remembers(self):
        pr, usb = make_printer(self.tmp, factor=1.0325, resin_factors={"clear": 1.2})
        make_spin(os.path.join(usb, "a.spin"), meta=spin_meta(resin={"id": "clear"}))
        pr.send_list()
        for command in ("PRINT_JOB 0 7 10.25 0", "PRINT_RPM 0 7 10.25 0 1.5"):
            pr.on_esp_event(command)
            job_over(pr)
            self.assertEqual(pr.state, "done", pr.msg)
            self.assertAlmostEqual(pr.job["factor"], 1.1025)
            self.assertAlmostEqual(pr.history[-1]["factor"], 1.1025)
            if command.startswith("PRINT_JOB"):
                self.assertAlmostEqual(pr.job["time_s"], 214 * 1.2 * 1.1025)
                self.assertAlmostEqual(pr.job["dose_dev_pct"], 0)
            self.assertEqual(pr.settings["factor"], 1.0325)
            self.assertEqual(json.loads(rt(pr.settings_path))["factor"], 1.0325)
        pr.on_esp_event("PRINT 0 7 10 0")
        job_over(pr)
        self.assertEqual(pr.settings["factor"], 1.1)
        self.assertIn("EXPOSURE 110", pr.esp.sent)

    def test_bad_per_job_command_cannot_start_or_change_settings(self):
        pr, usb = make_printer(self.tmp, factor=1.0325)
        make_spin(os.path.join(usb, "a.spin"))
        pr.send_list()
        for body in ("", "0 5 0", "0 5 nan 0", "0 5 0 0 2", "1 5 0 0", "0 0 10 0"):
            pr.on_esp_event("PRINT_JOB " + body)
            self.assertTrue(pr.esp.sent[-1].startswith("STATE ERROR "))
            self.assertIsNone(pr.job)
        with mock.patch.object(pr, "save_settings", side_effect=OSError("disk full")):
            pr.on_esp_event("PRINT 0 5 10 0")
            self.assertTrue(pr.esp.sent[-1].startswith("STATE ERROR "))
            self.assertIsNone(pr.job)
        self.assertEqual(pr.settings["factor"], 1.0325)

    def test_feedback_updates_screen_only_for_global_correction(self):
        pr, _ = make_printer(self.tmp)
        pr.history.append({"resin_id": "clear", "tolerance_pct": 5})
        pr.result("under")
        self.assertEqual(pr.settings["resin_factors"], {"clear": 1.05})
        self.assertEqual(pr.esp.sent, [])
        pr.history.append({"resin_id": None, "tolerance_pct": 5})
        pr.result("over")
        self.assertEqual(pr.settings["factor"], 0.95)
        self.assertEqual(pr.esp.sent, ["EXPOSURE 95"])


class FrameReview(Tmp):
    def setUp(self):
        super().setUp()
        self.pr, usb = make_printer(self.tmp, calibrated=True, offset_px=40, vial_px=400)
        self.archive = os.path.join(usb, "Решётка.spin")

    def clip(self, video=VIDEO, **params):
        meta = spin_meta(video, video_frames=80, video_frames_per_rev=72, **params)
        make_spin(self.archive, meta, video)
        return self.pr.panel_files()[0]

    def test_only_a_listed_unchanged_source_can_be_decoded(self):
        p = self.pr
        f = self.clip()
        fid, rev = f["id"], f["revision"]
        self.assertEqual(f["views"], 36)
        with mock.patch.object(subprocess, "Popen", side_effect=AssertionError):
            for name, revision, sample in [("lib/../cut.spin", rev, 0), (fid, "", 0), (fid, rev, -1), (fid, rev, 36)]:
                self.assertIsNone(p.frame(name, revision, sample))
            for state in ("wait", "print"):
                p.state = state
                self.assertIsNone(p.frame(fid, rev, 0))
            p.state, p.motor_requested = "idle", True
            self.assertIsNone(p.frame(fid, rev, 0))
            p.motor_requested = False
            os.unlink(self.archive)
            self.assertIsNone(p.frame(fid, rev, 0))
            self.assertIsNone(p.preview)

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_real_movie_ordinals_centering_and_cache(self):
        # 80 distinct luminances, one turn of 72 frames. Ordinals must not
        # drift towards the last frame or begin repeating a second turn.
        path = os.path.join(self.tmp, "tiny.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-s", "64x40", "-pix_fmt", "gray", "-r", "30",
                        "-i", "-", "-c:v", "mpeg4", "-q:v", "1", path], check=True,
                       input=b"".join(bytes([20 + i * 2]) * 64 * 40 for i in range(80)))
        f = self.clip(rb(path), video_offset_px=0)
        p = self.pr
        def get(index):
            return p.frame(f["id"], f["revision"], index)
        first = get(0)
        self.assertIsNotNone(first)
        deck = p.preview
        for index in [35, 18, 8, 0]:
            frame = get(index)
            self.assertIs(p.preview, deck)
            self.assertEqual((frame["number"], frame["total"], frame["views"]), (index * 2 + 1, 72, 36))
            self.assertEqual((frame["left"], frame["right"]), (72, 132))
            self.assertEqual(len(frame["gray"]), 192 * 120)
            self.assertEqual(frame["gray"][:6], bytes(6))
            self.assertAlmostEqual(frame["gray"][80], 20 + 4 * index, delta=3)
        peak = get("peak")
        self.assertEqual((peak["outside"], peak["number"]), (3, 0))
        self.assertAlmostEqual(peak["gray"][80], 160, delta=3)
        self.assertEqual(first["outside"], 0)  # quiet dark background
        row = p.frame(f["id"], f["revision"], "section", row=68)
        self.assertIs(p.preview, deck)
        self.assertEqual((row["row"], row["views"], row["total"]), (68, 36, 72))
        self.assertEqual(len(row["gray"]), 36 * 192)
        for i in [0, 9, 26, 35]:
            self.assertEqual(row["gray"][192*i:192*(i+1)], get(i)["gray"][192*68:192*69])
        self.assertTrue(next(server.FramePreview.lines(7, peak)).endswith("BEGIN 72 132 3"))
        p.settings["offset_px"] = -40
        self.assertEqual(get(0)["gray"][-6:], bytes(6))
        self.assertFalse(p.proj.sent or p.esp.sent)
        # Replacing the archive under the same name invalidates the contact sheet.
        with open(self.archive, "ab") as out:
            out.write(b"more")
        self.assertIsNone(get(0))

    def test_sections_follow_file_angles_and_require_current_calibration(self):
        def decode(deck):
            with deck.cv:
                deck.frames = [b"".join(bytes([(y*13 + i) % 256]) * 192 for y in range(120))
                               for i in range(len(deck.indices))]
                deck.finished = True
                deck.cv.notify_all()
        p = self.pr
        f = self.clip(video_rotation="ccw_from_top", video_offset_px=0)
        def cut(row):
            return p.frame(f["id"], f["revision"], "section", row=row)
        with mock.patch.object(server.FramePreview, "_decode", decode):
            for bad in [None, False, -1, 120, 0.1, "10"]:
                self.assertIsNone(cut(bad))
            self.assertIsNone(p.preview)
            for y in (119, 60, 0):
                result = cut(y)
                self.assertEqual((result["left"], result["right"], result["direction"]), (72, 132, 1))
                self.assertEqual(result["gray"][:6], bytes(6))
                self.assertEqual(result["gray"][80::192], bytes((13*y+i) % 256 for i in range(36)))
            p.settings["calibrated"] = False
            self.assertIsNone(cut(0))
            p.settings["calibrated"] = True
            p.settings["vial_px"] = 20  # not enough samples across this vial
            self.assertIsNone(cut(0))
            p.settings["vial_px"] = 400
            p.state = "wait"
            self.assertIsNone(cut(0))
            self.assertFalse(p.proj.sent or p.esp.sent)

    def test_sweep_requires_a_complete_set_and_suppresses_edge_noise(self):
        film = server.FramePreview
        with mock.patch.object(film, "_decode", lambda _: None):
            preview = film("test", None, 3)
        preview.finished = True
        preview.frames = [bytes((48, 0, 7)), bytes((16, 200, 3))]
        self.assertIsNone(preview.read("peak"))
        preview.frames.append(bytes((0, 90, 250)))
        self.assertEqual(preview.read("peak"), bytes((48, 200, 250)))
        preview.cancel()
        self.assertIsNone(preview.read("peak"))
        line = bytearray(film.W)
        line[39:101] = bytes([255]) * 62
        line[104] = 60
        self.assertEqual(film.outside(line, 40, 100), 0)
        line[9:12] = bytes((70, 50, 80))
        self.assertEqual(film.outside(line, 40, 100), 1)
        line[133:135] = bytes((70, 200))
        self.assertEqual(film.outside(line, 40, 100), 3)
        self.assertEqual(film.outside(line, 1, 100), 2)
        self.assertEqual(film.outside(line, -1, -1), 0)

    def test_bad_mp4_and_short_clips(self):
        p = self.pr
        f = self.clip()
        self.assertIsNone(p.frame(f["id"], f["revision"], 0))
        self.assertEqual(p.frame_count(dict(f, frames_per_rev=2)), 2)
        self.assertEqual(p.frame_count(dict(f, frames_per_rev=81)), 0)
        self.assertFalse(p.proj.sent or p.esp.sent)

    def test_serial_latest_ticket_and_no_start(self):
        p = self.pr
        self.clip()
        p.send_list(0)
        self.assertIn("FL VIEWS 0 72", p.esp.sent)
        page = p.list_generation
        p.esp.sent.clear()
        started, allow = threading.Event(), threading.Event()

        def view(fid, rev, index, stale):
            started.set()
            allow.wait(2)
            return dict(left=70, right=130, gray=bytes([255, 255, 0, 0]) * (192 * 30))

        with mock.patch.object(p, "frame", side_effect=view):
            p.on_esp_event(f"VIEW {page} 0 11 0")
            self.assertTrue(started.wait(1))
            p.on_esp_event(f"VIEW {page} 0 12 1")
            p.on_esp_event(f"VIEW {page} 0 13 2")
            allow.set()
            for _ in range(200):
                if not p.view_running:
                    break
                time.sleep(0.005)
        lines = p.esp.sent
        self.assertEqual(lines[0], "VIEW 13 BEGIN 70 130")
        self.assertEqual(lines[-1], "VIEW 13 END")
        self.assertEqual(len(lines), 47)
        for i, line in enumerate(lines[1:-1]):
            self.assertEqual(line, f"VIEW 13 {i} " + "f0" * 64)
            self.assertLess(len(line), 160)
        p.on_esp_event(f"VIEW {page - 1} 0 14 2")
        self.assertEqual(lines[-1], "VIEW 14 ERROR")
        self.assertFalse(p.proj.sent or p.busy())

    def test_print_preempts_background_decoder(self):
        p = self.pr
        f = self.clip()
        p.preview = mock.Mock()
        running = p.preview
        with mock.patch.object(threading.Thread, "start"):
            self.assertIsNone(p.start(f["id"]))
        running.cancel.assert_called_once_with()
        self.assertIsNone(p.preview)
        self.assertTrue(p.busy())


class DisplayLibrary(Tmp):
    def setUp(self):
        super().setUp()
        self.pr, self.usb = make_printer(self.tmp)
        self.path = os.path.join(self.usb, "куб.spin")
        self.fid = "usb/STICK/куб.spin"
        make_spin(self.path)

    def send(self, command):
        self.pr.esp.sent.clear()
        self.pr.on_esp_event(command)
        return self.pr.esp.sent.copy()

    def test_frame_coverage_and_feedback_are_bound_to_the_completed_job(self):
        pr = self.pr
        pr.proj.finished = "1198 2 0 2 1.0 1.0 1198"
        reported = []
        send = pr.esp.send

        def observe(line):
            if line.startswith("STATE DONE"):
                # The completed record is visible before a fast answer can arrive.
                reported.append((line, pr.state, pr.history[-1].copy() if pr.history else {}))
            return send(line)

        pr.esp.send = observe
        self.assertIsNone(pr.start(self.fid, revs=1))
        self.assertEqual(job_over(pr), "done")
        line, state, h = reported[0]
        self.assertEqual((line, state), ("STATE DONE 1 1198 1200", "done"))
        self.assertEqual(h["presented_frames"], 1198)
        self.assertEqual(pr.panel_history()[-1]["missed_vsync"], 2)
        self.assertEqual(pr.panel_history()[-1]["presented_frames"], 1198)
        self.assertEqual(pr.panel_status()["history"][0]["frames_per_rev"], 1200)
        self.assertTrue(any(x.startswith("FL REC ") and x.endswith(" 1198 1200") for x in self.send("RECENT")))
        # The next job can cover all angles with exactly as many late flips.
        pr.proj.finished = "2398 2 1 3 2.0 1.0 1200"
        self.assertIsNone(pr.start(self.fid, revs=2))
        self.assertEqual(job_over(pr), "done")
        self.assertEqual(reported[1][0], "STATE DONE 2 1200 1200")
        for number in ("1", "2x", "2 x"):
            self.assertEqual(self.send("RESULT under " + number), [])
        self.assertIsNone(pr.history[-1]["result"])
        self.assertEqual(pr.settings["factor"], 1.0)
        self.send("RESULT ok 2")
        self.assertEqual(pr.history[-1]["result"], "ok")

    def test_unavailable_or_invalid_coverage_is_not_guessed(self):
        for suffix in ("", " ?", " -1", " 1201", " 1200x"):
            self.pr.proj.events.put(("DONE", "600 0 5 5 5.0 1.0" + suffix))
            result = self.pr._watch_light({"frames_per_rev": 1200, "rpm": 4, "revs": 1}, threading.Event())
            self.assertNotIn("presented_frames", result)

    def test_paged_files_and_stale_selection(self):
        for i in range(34):
            make_spin(os.path.join(self.usb, f"{i:02}.spin"))
        first = self.send("LIST 0")
        self.assertIn(" 35 0 ", first[0])
        self.assertEqual(len(self.pr.list_selection), self.pr.PAGE_SIZE)
        token = first[-1].split()[-1]
        last = self.send("LIST 24")
        self.assertIn(" 35 24 ", last[0])
        self.assertTrue(any("куб.spin" in row for row in last))
        self.assertLessEqual(max(map(lambda s: len(s.encode()), last)), 158)
        self.assertNotEqual(token, last[-1].split()[-1])
        self.assertIn(self.pr.STALE_LIST, self.send(f"RUN {token} 0 1 100 0 auto end")[0])
        self.assertTrue(self.send("PRINT_JOB 0 2 0 0")[0].startswith("STATE ERROR"))
        self.assertEqual(self.pr.state, "idle")

    def test_history_preview_then_restore_exact_settings(self):
        token = self.send("LIST 0")[-1].split()[-1]
        self.send(f"RUN {token} 0 3 107.25 0 1.7777 end")
        self.assertEqual(job_over(self.pr), "done")
        self.assertTrue(any(row.startswith("TURNS 3 ") and row.endswith("1200 1.7777")
                            for row in self.pr.esp.sent))
        self.assertIn(self.pr.STALE_LIST, self.send(f"RUN {token} 0 3 107.25 0 1.7777 end")[0])
        self.assertEqual(self.pr.history[-1]["delay_s"], 0)
        self.assertEqual(self.pr.result("ok"), 0)
        self.assertIsNone(self.pr.result("under"))  # no second correction
        recent = self.send("RECENT")
        info = next(row for row in recent if row.startswith("FL REC ")).split()
        self.assertEqual(info[5:], ["2", "3", "1.7777", "107.25", "0.0", "101.3", "0"])
        self.assertEqual(len(self.pr.history), 1)
        self.assertFalse(any(row.startswith(("SPIN", "RPM", "STATE")) for row in recent))
        self.send(f"RUN {recent[-1].split()[-1]} 0 3 107.25 0 1.7777 end")
        self.assertEqual(job_over(self.pr), "done")
        self.assertEqual(len(self.pr.history), 2)
        for key in ("rpm", "revs", "factor", "time_s", "delay_s", "setup"):
            self.assertEqual(self.pr.history[-1][key], self.pr.history[-2][key])
        self.assertEqual(self.pr.settings["factor"], 1)

    def test_legacy_missing_changed_and_recalibrated(self):
        def reason():
            result = self.send("RECENT")
            self.assertIsNone(self.pr.list_selection[0])
            return next(row for row in result if row.startswith("FL REC ")).split()[-1]

        self.assertIsNone(self.pr.start(self.fid, revs=1))
        self.assertEqual(job_over(self.pr), "done")
        record = self.pr.history[-1]
        rev = record.pop("revision")
        self.assertEqual(reason(), "3")
        record["revision"] = rev
        self.pr.settings["offset_px"] += 1
        self.assertEqual(reason(), "4")
        self.pr.settings["offset_px"] -= 1
        make_spin(self.path, spin_meta(name="another model"))
        self.assertEqual(reason(), "2")
        os.unlink(self.path)
        self.assertEqual(reason(), "1")

    def test_current_page_changed_after_opening(self):
        token = self.send("LIST 0")[-1].split()[-1]
        for opts in ["0 1 100 0", "0 1 100 0 1.7", "0 1 100 0 auto", "0 1 100 0 1.7 en",
                     "0 1 100 0 nan end", "0 0 100 0 auto end", "0 1 100 0 99 end",
                     "2 4 100 0 auto end", "0 1 100 0 1e0 end", "0 1 100 0 auto end extra"]:
            self.assertTrue(self.send(f"RUN {token} " + opts)[0].startswith("STATE ERROR"))
        self.pr.settings["vial_px"] += 1
        self.assertIn(self.pr.STALE_LIST, self.send(f"RUN {token} 0 1 100 0 auto end")[0])
        self.pr.settings["vial_px"] -= 1
        make_spin(self.path, spin_meta(name="replacement"))
        self.assertIn(self.pr.STALE_FILE, self.send(f"RUN {token} 0 1 100 0 auto end")[0])
        self.assertEqual(self.pr.state, "idle")
        self.assertFalse(self.pr.history)

    def test_confirm_rejects_replaced_file(self):
        self.assertIsNone(self.pr.ask(self.fid))
        make_spin(self.path, spin_meta(name="replacement"))
        self.pr.answer(True)
        self.assertEqual(self.pr.request["error"], self.pr.STALE_FILE)
        self.assertEqual(self.pr.state, "idle")


class ScreenTalk(Tmp):
    """What the controller tells the printer's screen, and what it hears back."""

    def test_cyrillic_usb_name_to_esp_bytes(self):
        pr, usb = make_printer(self.tmp)
        name = "Ёлочка 2.spin"
        make_spin(os.path.join(usb, name))
        pr.esp.version = "0.8.8"
        pr.send_list()
        self.assertIsNone(pr.ask(pr.esp_list[0], revs=5))
        serial = server.Esp.__new__(server.Esp)
        serial.ser, serial.lock = io.BytesIO(), threading.Lock()
        for prefix in ("FL 0 ", "ASK "):
            line = next(s for s in pr.esp.sent if s.startswith(prefix))
            self.assertTrue(serial.send(line))
        rows = serial.ser.getvalue().splitlines()
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(line.endswith(name.encode("utf-8")) and len(line) < 160 for line in rows))
        self.assertEqual(server.screen_text("x" + "ё" * 31 + ".spin"), "x" + "ё" * 29)
        self.assertEqual(server.screen_text("Куб\nцентр.spin"), "Куб центр.spin")
        display = server.screen_name("Калибровка № " * 7 + " 42.spin")
        self.assertLessEqual(len(display.encode()), 60)
        self.assertTrue(display.endswith(" 42.spin") and "…" in display)

    def test_print_question_says_what_is_off(self):
        pr, usb = make_printer(self.tmp)
        pr.esp.version = "0.8.8"
        make_spin(os.path.join(usb, "fhd.spin"), meta=spin_meta(video_width=1920, video_height=1080))
        fid = pr.lib.list()[0]["id"]
        self.assertIsNone(pr.ask(fid, revs=5))
        warn = [x for x in pr.esp.sent if x.startswith("ASKW ")]
        self.assertIn("ASKW кадры 1920×1080, проектор 1280×800", warn)
        self.assertIn("ASKW файл нарезан для другого принтера", warn)
        self.assertLess(pr.esp.sent.index(next(x for x in pr.esp.sent if x.startswith("ASK "))),
                        pr.esp.sent.index(warn[0]))  # the question first, then its warnings
        pr.esp.sent.clear()
        pr.esp.on_hello()  # a restarted board hears all of it again
        self.assertEqual([x for x in pr.esp.sent if x.startswith("ASK")][1:], warn)

    def test_print_from_a_list_never_sent_prints_nothing(self):
        # the controller restarted after the screen got its list: the number means nothing now. It used to
        # print the last printed file instead.
        pr, _ = make_printer(self.tmp)
        pr.settings["last_id"] = "lib/old.spin"
        started = []
        pr.start = lambda fid, **kw: started.append(fid)
        pr.on_esp_event("PRINT 0 5 0 3")
        pr.on_esp_event("PRINT")
        pr.on_esp_event("PRINT x y z w")
        self.assertEqual(started, [])
        errs = [x for x in pr.esp.sent if x.startswith("STATE ERROR")]
        self.assertEqual(len(errs), 3)
        self.assertIn("устарел", errs[0])
        pr.esp_list = ["lib/a.spin"]
        pr.on_esp_event("PRINT 0 5 0 3")
        self.assertEqual(started, ["lib/a.spin"])

    def test_a_flip_on_the_screen_flips_the_direction(self):
        pr, _ = make_printer(self.tmp)
        self.assertEqual(pr.motor_dir, "ccw_from_top")
        pr.on_esp_event("CFG RPM 4.0000 SPIN 0 DIR 0 MICRO 16 STEPS 200 GEAR 1.00 ACCEL 6 LANG ru")  # GET
        self.assertEqual(pr.motor_dir, "ccw_from_top")  # the first answer only says what goes with it
        pr.on_esp_event("CFG DIR 1 GEAR 2.5000")  # flipped in Service → Motor
        self.assertEqual(pr.motor_dir, "cw_from_top")
        self.assertEqual(pr.settings["profile"]["motor_gear"], 2.5)
        self.assertEqual(pr.esp.sent[-1], "MDIR cw")
        pr.on_esp_event("CFG DIR 1 GEAR 2.5000")  # the same again: nothing changes
        self.assertEqual(pr.motor_dir, "cw_from_top")
        pr.on_esp_event("CFG DIR 0 GEAR 2.5000")
        self.assertEqual(pr.motor_dir, "ccw_from_top")
        # set on the web page: it goes with the board's setting of that moment
        self.assertIsNone(pr.set_profile({"motor_dir": "cw_from_top"}))
        pr.on_esp_event("CFG DIR 0 GEAR 2.5000")
        self.assertEqual(pr.motor_dir, "cw_from_top")
        self.assertEqual(pr.profile()["motor"]["direction"], "cw_from_top")

    def test_files_that_cannot_print_are_listed_with_why(self):
        pr, usb = make_printer(self.tmp)
        make_spin(os.path.join(usb, "good.spin"))
        make_spin(os.path.join(usb, "bad.spin"), skip=("video.mp4",))
        pr.send_list()
        rows = [x for x in pr.esp.sent if x.startswith("FL ")]
        self.assertTrue(rows[0].startswith("FL BEGIN 2 "))
        self.assertTrue(rows[0].endswith(" 1 2"))  # frames by angle; 2 files in all
        bad = next(x for x in rows if "bad.spin" in x)
        self.assertTrue(bad.startswith("FL 1 0.00 "))  # rpm 0: the screen greys it and says why
        self.assertIn("bad.spin: ", bad)


class Optics(Tmp):
    def rows(self, mode, w, h, left, right):
        path = server.optics_pattern(self.tmp, mode, w, h, left, right)
        header, pixels = rb(path).split(b"\n", 1)
        self.assertEqual(header, f"P5 {w} {h} 255".encode())
        self.assertEqual(len(pixels), w * h)
        rows = [pixels[i:i + w] for i in range(0, len(pixels), w)]
        for row in rows:
            self.assertFalse(any(row[:left] + row[right:]))
        self.assertIn(255, pixels)
        return rows

    def test_targets_stay_inside_odd_and_edge_aligned_vials(self):
        for w, h, left, right in ((1280, 81, 422, 823), (401, 200, 0, 401), (340, 99, 212, 340), (20, 20, 0, 20)):
            self.rows("focus", w, h, left, right)
            center = self.rows("center", w, h, left, right)
            for y, row in enumerate(center):
                self.assertEqual(row[(left + right) // 2], 255)
                self.assertEqual(row.count(255) > 1, y == h // 2)
            frame = self.rows("collimation", w, h, left, right)
            self.assertEqual(frame[h // 8].count(255), right - left)
            self.assertEqual(frame[h // 8], frame[h - 1 - h // 8])
            self.assertEqual(frame[0], bytes(w))
            self.assertGreater(frame[h // 2].count(255), 2)
            self.assertEqual(frame[h // 2][(left + right) // 2], 0)
            rails = self.rows("runout", w, h, left, right)
            for row in rails:
                self.assertEqual(row[left:left + 2], b"\xff\xff")
                self.assertEqual(row[right - 2:right], b"\xff\xff")
                self.assertEqual(row.count(255), 4)

    def test_focus_resolves_one_two_and_three_pixels_in_both_orientations(self):
        rows = self.rows("focus", 1280, 800, 440, 840)
        for n in (1, 2, 3):
            y = 320 + (n - 1) * 56
            expected = (b"\xff" * n + b"\x00" * n) * (24 // n)
            for x in (448, 588, 728):
                self.assertEqual(rows[y][x:x + 48], expected)
                self.assertEqual(bytes(row[x + 56] for row in rows[y:y + 48]), expected)

    def test_static_modes_follow_fit_and_never_drive_the_motor(self):
        pr, _ = make_printer(self.tmp, offset_px=-17, vial_px=401)
        before = rb(pr.settings_path)
        for mode in ("focus", "center", "collimation", "runout"):
            pr.on_esp_event("OPTICS START " + mode)
            self.assertEqual(pr.esp.sent[-1], "OPTICS START " + mode)
            self.assertTrue(pr.proj.sent[-1].startswith("IMAGE "))
            self.assertEqual((pr.optics, pr.pattern, pr.fit_owner), (mode, mode, None))
            wanted = server.optics_pattern(self.tmp, mode, 1280, 800, 422, 823)
            self.assertEqual(rb(pr.proj.sent[-1][6:]), rb(wanted))
            if mode == "runout":
                pr.motor_rpm = 2  # the ESP alone controls that one turn
                pr.pattern_timeout()
                self.assertEqual(pr.optics, "runout")
                pr.motor_rpm = 0
            pr.on_esp_event("OPTICS STOP")
            self.assertEqual(pr.esp.sent[-1], "OPTICS END")
            self.assertEqual(pr.proj.sent[-1], "BLACK")
            self.assertIsNone(pr.optics)
        self.assertEqual(len(pr.esp.sent), 8)
        self.assertEqual(rb(pr.settings_path), before)

    def test_only_the_owner_can_replace_a_target(self):
        pr, _ = make_printer(self.tmp)
        self.assertTrue(pr.fit("web", "start")["ok"])
        for cmd in ("OPTICS START focus", "OPTICS STOP"):
            pr.on_esp_event(cmd)
            self.assertEqual(pr.fit_owner, "web")
            self.assertEqual(pr.pattern, "fit")
        pr.fit("web", "cancel")
        pr.show_pattern("grid")
        pr.on_esp_event("OPTICS START center")
        self.assertEqual(pr.esp.sent[-1], "OPTICS ERROR")
        pr.on_esp_event("OPTICS STOP")
        self.assertEqual(pr.pattern, "grid")
        pr.show_pattern("black")
        pr.on_esp_event("OPTICS START focus")
        for cmd in ("FIT START", "FIT CANCEL", "OFFSET 20", "PATTERN white", "EXPOSURE SET 130",
                    "OPTICS START center", "OPTICS STOP extra", "WIFI SCAN"):
            pr.on_esp_event(cmd)
            self.assertEqual(pr.optics, "focus")
        self.assertEqual(pr.esp.sent[-1], "WIFI ERROR BUSY")
        self.assertEqual(pr.settings["offset_px"], 0)
        self.assertEqual(pr.start("missing"), "busy")
        self.assertEqual(pr.ask("missing"), "busy")
        pr.update = {"version": "1", "fw": False, "pi": True}
        pr.run_update(run=lambda *a: self.fail("update interfered with target"))
        pr.check_updates(latest=lambda: self.fail("check interfered with target"))
        self.assertFalse(pr.firmware_update(f={"version": "1"}))
        self.assertEqual(pr.upd_state["state"], "idle")
        pr.stop()
        self.assertEqual(pr.esp.sent[-1], "OPTICS END")

    def test_busy_or_moving_printer_and_malformed_commands_never_light_up(self):
        pr, _ = make_printer(self.tmp)
        for cmd in ("OPTICS", "OPTICS START", "OPTICS START runout extra", "OPTICS START white",
                    "OPTICS START ../center", "OPTICS START CENTER"):
            pr.on_esp_event(cmd)
            self.assertEqual(pr.esp.sent[-1], "OPTICS ERROR")
        for attr, value in (("state", "print"), ("state", "wait"), ("wifi_busy", True),
                            ("request", {"state": "waiting_confirm"}), ("motor_rpm", 2),
                            ("upd_state", {"state": "checking"}), ("upd_state", {"state": "updating"}),
                            ("fw_state", {"state": "flashing"})):
            with mock.patch.object(pr, attr, value):
                pr.on_esp_event("OPTICS START runout")
                self.assertEqual(pr.esp.sent[-1], "OPTICS ERROR")
        pr.motor(True)
        pr.on_esp_event("OPTICS START focus")
        self.assertEqual(pr.esp.sent[-1], "OPTICS ERROR")
        pr.motor(False)
        pr.esp.rpm = 0.1  # still coasting despite the stop command
        pr.on_esp_event("OPTICS START center")
        self.assertEqual(pr.esp.sent[-1], "OPTICS ERROR")
        self.assertEqual(pr.proj.sent, [])

    def test_display_rejection_no_ack_and_absent_hardware(self):
        pr, _ = make_printer(self.tmp)
        for obj, attr in ((pr.warm, "connected"), (pr.esp, "connected"), (pr.proj, "ok")):
            with mock.patch.object(obj, attr, False):
                pr.on_esp_event("OPTICS START runout")
                self.assertEqual(pr.esp.sent[-1], "OPTICS ERROR")
        self.assertEqual(pr.proj.sent, [])
        for failure in (False, OSError("no output")):
            with mock.patch.object(pr.proj, "show_image", side_effect=[failure]):
                pr.on_esp_event("OPTICS START center")
                self.assertEqual(pr.esp.sent[-1], "OPTICS ERROR")
                self.assertEqual(pr.proj.sent[-1], "BLACK")
                self.assertIsNone(pr.optics)
        with mock.patch.object(pr.proj, "image_ready", create=True, return_value=False):
            pr.on_esp_event("OPTICS START runout")
            self.assertEqual(pr.esp.sent[-1], "OPTICS ERROR")
        with mock.patch.object(pr.esp, "send", return_value=False):
            pr.on_esp_event("OPTICS START runout")
        self.assertEqual(pr.proj.sent[-1], "BLACK")
        self.assertIsNone(pr.optics)

    def test_image_read_error_before_pong_cannot_authorize_motion(self):
        pr, _ = make_printer(self.tmp)
        proj = pr.proj
        proj.image_ping = threading.Event()
        proj.image_ready = lambda: server.AngleProjector.image_ready(proj)
        send = proj.send
        def commands(line):
            if line == "PING":
                self.assertTrue(proj.sent[-1].startswith("IMAGE "))
                self.assertFalse(proj.image_ping.is_set())
                if reject:
                    proj.events.put(("ERR", "cannot read PGM"))
                proj.image_ping.set()
            return send(line)
        proj.send = commands
        for reject in (True, False):
            pr.on_esp_event("OPTICS START runout")
            self.assertEqual(pr.esp.sent[-1], "OPTICS ERROR" if reject else "OPTICS START runout")
            self.assertEqual(pr.optics, None if reject else "runout")
        pr.on_esp_event("OPTICS STOP")

    def test_timeout_and_projector_or_usb_loss_end_runout(self):
        pr, _ = make_printer(self.tmp)
        for obj, attr in ((pr.warm, "connected"), (pr.proj, "ok"), (pr.esp, "connected")):
            pr.on_esp_event("OPTICS START runout")
            with mock.patch.object(obj, attr, False):
                pr.pattern_timeout()
            self.assertIsNone(pr.optics)
            self.assertEqual(pr.esp.sent[-1], "OPTICS END")
            self.assertEqual(pr.proj.sent[-1], "BLACK")
        pr.esp.sent.clear()
        pr.board_hello()
        self.assertEqual(pr.esp.sent[0], "OPTICS END")
        for timeout in (True, False):
            pr.on_esp_event("OPTICS START runout")
            if timeout:
                pr.pattern_t -= 301
            else:
                pr.proj.events.put(("ERR", "output lost"))
            pr.pattern_timeout()
            self.assertEqual(pr.esp.sent[-1], "OPTICS END")
            self.assertEqual(pr.proj.sent[-1], "BLACK")
            self.assertIsNone(pr.optics)

    def test_auto_size_and_resolution_change_mid_session(self):
        pr, _ = make_printer(self.tmp, vial_px=401)
        pr.proj.size = (1921, 1081)
        pr.proj.auto_size = False
        pr.on_esp_event("OPTICS START center")
        self.assertEqual(pr.esp.sent[-1], "OPTICS ERROR")
        pr.proj.auto_size = True
        pr.on_esp_event("OPTICS START center")
        header, pixels = rb(pr.proj.sent[-1][6:]).split(b"\n", 1)
        self.assertEqual(header, b"P5 1921 1081 255")
        self.assertEqual(pixels[960], 255)
        pr.proj.size = (1280, 800)
        pr.pattern_timeout()
        self.assertEqual(pr.esp.sent[-1], "OPTICS END")
        self.assertEqual(pr.proj.sent[-1], "BLACK")
        pr.proj.size = (320, 240)  # too small for the saved vial, no silent shift or crop
        pr.on_esp_event("OPTICS START runout")
        self.assertEqual(pr.esp.sent[-1], "OPTICS ERROR")
        self.assertEqual(pr.settings["vial_px"], 401)
        pr.on_esp_event("FIT START")
        self.assertEqual(pr.esp.sent[-1], "FIT 320 0 320")
        pr.on_esp_event("FIT CANCEL")


class FitToVial(Tmp):
    def test_exact_half_open_boundaries_and_dim_center(self):
        for left, right in [(0, 1280), (12, 412), (51, 452), (1260, 1280)]:
            path = server.fit_pattern(self.tmp, 1280, 80, left, right)
            header, pixels = rb(path).split(b"\n", 1)
            self.assertEqual(header, b"P5 1280 80 255")
            self.assertEqual(len(pixels), 1280 * 80)
            cx = (left + right) // 2
            for y in range(80):
                row = pixels[1280 * y:1280 * (y + 1)]
                self.assertEqual(row[left:left + 2], b"\xff\xff")
                self.assertEqual(row[right - 2:right], b"\xff\xff")
                self.assertEqual(row.count(255), 4)
                self.assertFalse(any(row[:left] + row[right:]))
                self.assertLessEqual(max(row[left + 2:right - 2]), 64)
                if y == 40:
                    self.assertTrue(all(row[cx - 3:cx + 4]))
            self.assertIn(0, pixels[cx::1280])
            self.assertIn(64, pixels[cx::1280])
        self.assertEqual(os.listdir(os.path.dirname(path)), ["fit.pgm"])

    def test_screen_fit_and_original_settings_on_timeout_or_cancel(self):
        pr, _ = make_printer(self.tmp, offset_px=-17, vial_px=401)
        before = rb(pr.settings_path)
        pr.on_esp_event("FIT START")
        pr.on_esp_event("FIT PREVIEW 0 300")
        self.assertEqual(pr.esp.sent, ["FIT 1280 422 823"])
        self.assertEqual(pr.status()["fit"], "screen")
        for action in ("start", "preview", "save", "cancel"):
            self.assertFalse(pr.fit("web", action, 0, 400)["ok"])
        pr.on_esp_event("FIT SAVE 0 127")
        self.assertEqual(pr.esp.sent[-1], "FIT RANGE")
        self.assertEqual(pr.fit_owner, "screen")
        pr.pattern_t -= pr.PATTERN_OFF_S + 1
        pr.pattern_timeout()
        self.assertIsNone(pr.fit_owner)
        self.assertIn("FIT END", pr.esp.sent)
        self.assertEqual(pr.proj.sent[-1], "BLACK")
        pr.on_esp_event("FIT SAVE 0 300")
        self.assertEqual(pr.esp.sent[-1], "FIT ERROR")
        pr.on_esp_event("FIT START")
        pr.on_esp_event("FIT CANCEL")
        self.assertEqual(pr.esp.sent[-1], "FIT END")
        self.assertEqual(rb(pr.settings_path), before)
        pr.on_esp_event("FIT START")
        pr.on_esp_event("FIT SAVE 0 300")
        self.assertEqual(pr.esp.sent[-2:], ["CAL -490 300", "FIT SAVED"])
        self.assertEqual((pr.fit_owner, pr.pattern), (None, "black"))
        pr.on_esp_event("FIT START")
        self.assertEqual(pr.esp.sent[-1], "FIT 1280 0 300")
        pr.show_pattern("black")
        self.assertEqual(pr.esp.sent[-1], "FIT END")
        self.assertIsNone(pr.fit_owner)

    def test_fit_memory_filters_modes_and_saves_only_explicitly(self):
        pr, usb = make_printer(self.tmp)
        for i in range(5):
            self.assertTrue(pr.fit("web", "start")["ok"])
            self.assertTrue(pr.fit("web", "save", 203+i, 602+i)["ok"])
        self.assertEqual(len(pr.settings["fit_history"]), 4)
        before = rb(pr.settings_path)
        items = pr.fit("web", "start")["fit"]["previous"]
        self.assertEqual([(i["left"], i["right"]) for i in items], [(206,605),(205,604),(204,603)])
        self.assertTrue(pr.fit("web", "preview", 205, 604)["ok"])
        self.assertTrue(pr.fit("web", "cancel")["ok"])
        self.assertEqual(rb(pr.settings_path), before)
        again = server.Printer(FakeEsp(), FakePlayer(), pr.lib, pr.data, 1280, 800, FakeWarm())
        again.on_esp_event("FIT START")
        self.assertTrue(again.esp.sent[0].startswith("FIT 1280 207 606"))
        self.assertEqual(len(again.esp.sent), 4)
        self.assertRegex(again.esp.sent[1], r"^VIAL 1280 206 605 \d\d\.\d\d \d\d:\d\d$")
        again.on_esp_event("FIT PREVIEW 206 605")
        self.assertEqual(again.settings["vial_px"], 399)
        again.on_esp_event("FIT SAVE 206 605")
        again.proj.size = (1920,1080)
        self.assertNotIn("previous", again.fit("web","start")["fit"])
        self.assertTrue(again.fit("web","save",700,1199)["ok"])
        again.proj.size = (1280,800)
        fit = again.fit("web","start")["fit"]
        self.assertEqual(fit["previous"][0]["left"], 206)
        again.fit("web","cancel")

    def test_fit_memory_ignores_corruption_and_rolls_back_storage_failure(self):
        pr, usb = make_printer(self.tmp)
        for record in (None, {}, [{"mode": [1280, 800], "date": "invalid", "left": -1, "right": 300}]):
            pr.settings["fit_history"] = record
            self.assertNotIn("previous", pr.fit("web", "start")["fit"])
            self.assertTrue(pr.fit("web", "cancel")["ok"])
        pr.fit("web", "start")
        previous = dict(pr.settings)
        with mock.patch.object(server, "save_json", side_effect=OSError("read only")):
            self.assertFalse(pr.fit("web", "save", 1, 200)["ok"])
        self.assertEqual(previous, pr.settings)
        self.assertEqual(pr.fit_owner, "web")
        self.assertTrue(pr.fit("web", "cancel")["ok"])

    def test_fit_and_print_exclude_each_other(self):
        pr, usb = make_printer(self.tmp)
        make_spin(os.path.join(usb, "a.spin"))
        fid = pr.lib.list()[0]["id"]
        pr.state = "wait"
        self.assertFalse(pr.fit("web", "start")["ok"])
        pr.state = "print"
        pr.on_esp_event("FIT START")
        self.assertEqual(pr.esp.sent[-1], "FIT ERROR")
        self.assertEqual(pr.proj.sent, [])
        pr.state = "idle"
        self.assertIsNone(pr.ask(fid))
        self.assertFalse(pr.fit("web", "start")["ok"])
        self.assertTrue(pr.cancel_request())
        self.assertTrue(pr.fit("screen", "start")["ok"])
        self.assertEqual(pr.ask(fid), "busy")
        self.assertEqual(pr.start(fid), "busy")
        self.assertEqual(pr.motor(True), "busy")
        self.assertIsNone(pr.motor(False))
        self.assertEqual(pr.esp.sent[-1], "SPIN 0")
        self.assertNotIn("SPIN 1", pr.esp.sent)

    def test_native_size_and_interrupted_screen_edit(self):
        pr, _ = make_printer(self.tmp)
        pr.proj.size = (1920, 1080)  # monitor detected after startup
        pr.on_esp_event("FIT START")
        self.assertEqual(pr.esp.sent[-1], "FIT 1920 760 1160")
        self.assertEqual(pr.profile()["projector"]["width"], 1920)
        pr.on_esp_event("FIT SAVE 120")
        self.assertEqual(pr.esp.sent[-1], "FIT ERROR")
        self.assertEqual(pr.proj.sent[-1], "BLACK")
        self.assertIsNone(pr.fit_owner)
        self.assertFalse(pr.settings["calibrated"])
        pr.warm.connected = False
        self.assertFalse(pr.fit("web", "start")["ok"])
        self.assertEqual(pr.proj.sent[-1], "BLACK")

    def test_failed_save_keeps_original_calibration(self):
        pr, _ = make_printer(self.tmp, offset_px=5, vial_px=321)
        self.assertTrue(pr.fit("web", "start")["ok"])
        with mock.patch.object(pr, "save_settings", side_effect=OSError("no space")):
            self.assertFalse(pr.fit("web", "save", 0, 512)["ok"])
        self.assertEqual((pr.settings["offset_px"], pr.settings["vial_px"]), (5, 321))
        self.assertEqual(pr.esp.sent, [])
        self.assertTrue(pr.fit("web", "cancel")["ok"])


class PageSafety(Tmp):
    def test_a_forgotten_test_picture_goes_dark(self):
        pr, _ = make_printer(self.tmp)
        self.assertIsNone(pr.show_pattern("white"))
        pr.pattern_timeout()
        self.assertEqual(pr.pattern, "white")  # not yet
        pr.pattern_t -= pr.PATTERN_OFF_S + 1
        pr.pattern_timeout()
        self.assertEqual(pr.pattern, "black")
        self.assertIn("MSG Тестовая картинка погашена", pr.esp.sent)

    def test_the_page_cancels_a_waiting_print(self):
        pr, usb = make_printer(self.tmp)
        pr.esp.version = "0.8.8"
        make_spin(os.path.join(usb, "cube.spin"))
        self.assertFalse(pr.cancel_request())  # nothing waits
        self.assertIsNone(pr.ask(pr.lib.list()[0]["id"], revs=5))
        self.assertTrue(pr.cancel_request())
        self.assertEqual(pr.request["state"], "cancelled")
        self.assertEqual(pr.esp.sent[-1], "ASK END")
        pr.answer(True)  # a late yes on the screen does nothing now
        self.assertEqual(pr.state, "idle")

    def test_the_page_needs_no_internet(self):
        import re

        with open(os.path.join(os.path.dirname(server.__file__), "web", "index.html"), encoding="utf-8") as src:
            html = src.read()
        self.assertNotIn("googleapis", html)
        # License comments include author URLs. They must never initiate network requests.
        head = re.sub(r"/\*.*?\*/", "", html.split("<body", 1)[0], flags=re.S)
        self.assertNotRegex(head, r"https?://")


class ResinCorrection(Tmp):
    """"How did it come out?" moves the correction of the resin that was printed, not every resin's."""

    def two_resins(self):
        pr, usb = make_printer(self.tmp)
        clear = {"name": "Clear", "alpha_per_mm": 0.08, "n_resin": 1.5, "gel_dose_mj_cm3": 12.0}
        grey = {"id": "grey-1", "alpha_per_mm": 0.3, "n_resin": 1.52, "gel_dose_mj_cm3": 20.0}
        make_spin(os.path.join(usb, "a.spin"), meta=spin_meta(resin=clear))
        make_spin(os.path.join(usb, "b.spin"), meta=spin_meta(resin=grey))
        files = {f["name"]: f for f in pr.lib.list()}
        return pr, files

    def print_and_answer(self, pr, f, verdict):
        self.assertIsNone(pr.start(f["id"]))
        job_over(pr)
        return pr.result(verdict)

    def test_only_that_resins_correction_moves(self):
        pr, files = self.two_resins()
        a, b = files["a.spin"], files["b.spin"]
        self.assertTrue(a["resin_id"].startswith("r-"))  # no id in the file: one from its optics
        self.assertEqual(b["resin_id"], "grey-1")
        pct = self.print_and_answer(pr, a, "under")
        self.assertGreater(pct, 0)
        self.assertGreater(pr.resin_factor(a), 1.0)
        self.assertEqual(pr.resin_factor(b), 1.0)  # the other resin is not touched
        self.assertEqual(pr.settings["factor"], 1.0)  # nor the general correction
        self.assertAlmostEqual(pr.plan_for(a)["revs"] * 0 + pr.plan_for(a, revs=5)["resin_factor"], pr.resin_factor(a))
        h = pr.history[-1]
        self.assertEqual((h["resin_id"], h["result"]), (a["resin_id"], "under"))

    def test_the_screen_gets_the_plan_with_it(self):
        pr, files = self.two_resins()
        pr.settings["resin_factors"] = {files["a.spin"]["resin_id"]: 1.1}
        pr.send_list()
        row = next(x for x in pr.esp.sent if x.startswith("FL ") and x.endswith(" a.spin"))
        self.assertEqual(row.split()[4], f"{5.35 * 1.1:.5f}")

    def test_slicer_resets_it(self):
        pr, files = self.two_resins()
        pr.settings["resin_factors"] = {"grey-1": 1.2}
        pr.reset_resin_factor("grey-1")
        self.assertEqual(pr.resin_factor(files["b.spin"]), 1.0)

    def test_without_resin_the_general_one_moves(self):
        pr, usb = make_printer(self.tmp)
        make_spin(os.path.join(usb, "plain.spin"), meta=spin_meta(resin={}))
        f = pr.lib.list()[0]
        self.assertIsNone(f["resin_id"])
        self.print_and_answer(pr, f, "over")
        self.assertLess(pr.settings["factor"], 1.0)


class ForeignRequests(unittest.TestCase):
    """A page from elsewhere, open in a browser on the same network, must not drive the printer."""

    def test_rules(self):
        f = server.foreign_request
        json_ct = {"Content-Type": "application/json"}
        self.assertIsNone(f("POST", dict(json_ct, Host="192.168.1.13")))  # SpinSlicer: no Origin
        self.assertIsNone(f("POST", dict(json_ct, Host="spinslicer.local", Origin="http://spinslicer.local")))
        self.assertIsNone(f("POST", dict(json_ct, Host="192.168.1.13", **{"Sec-Fetch-Site": "same-origin"})))
        self.assertIsNone(f("PUT", {"Host": "[fe80::1]:8080", "Content-Type": "application/zip"}))
        self.assertTrue(f("POST", dict(json_ct, Host="192.168.1.13", Origin="https://evil.example")))
        self.assertTrue(f("POST", dict(json_ct, Host="192.168.1.13", **{"Sec-Fetch-Site": "cross-site"})))
        self.assertTrue(f("POST", dict(json_ct, Host="192.168.1.13", Origin="null")))
        self.assertTrue(f("POST", {"Host": "192.168.1.13", "Content-Type": "text/plain"}))  # a "simple" request
        self.assertTrue(f("POST", dict(json_ct, Host="evil.example")))  # DNS rebinding
        self.assertTrue(f("DELETE", {"Host": "192.168.1.13", "Origin": "http://evil.example"}))
        self.assertIsNone(f("POST", dict(json_ct, Host="printer:80"), own_names=("printer",)))


class OneStartAtATime(Tmp):
    def test_busy_as_soon_as_start_returns(self):
        pr, usb = make_printer(self.tmp)
        make_spin(os.path.join(usb, "cube.spin"))
        fid = pr.lib.list()[0]["id"]
        self.assertIsNone(pr.start(fid, revs=1))
        self.assertTrue(pr.busy())  # before the job thread has run
        self.assertEqual(pr.start(fid, revs=1), "busy")
        job_over(pr)

    def test_two_starts_at_once(self):
        # a yes on the screen and Print on the page at the same moment: one print, not two
        pr, usb = make_printer(self.tmp)
        make_spin(os.path.join(usb, "cube.spin"))
        fid = pr.lib.list()[0]["id"]
        go, results = threading.Barrier(4), []
        def press():
            go.wait()
            results.append(pr.start(fid, revs=1))
        threads = [threading.Thread(target=press) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count(None), 1, results)
        self.assertEqual(results.count("busy"), 3, results)
        job_over(pr)


class EspEvents(unittest.TestCase):
    def make(self, on_event):
        esp = server.Esp.__new__(server.Esp)  # no reader thread
        esp.on_event, esp.events = on_event, queue.Queue()
        threading.Thread(target=esp._events, daemon=True).start()
        return esp

    def test_in_the_order_sent(self):
        got = []
        def on_event(ev):
            time.sleep(0.002 if int(ev.split()[1]) % 2 else 0.0)
            got.append(ev)
        esp = self.make(on_event)
        sent = [f"OFFSET {i}" for i in range(30)]  # the stick held on "Centering"
        for ev in sent:
            esp._handle("EV " + ev)
        t = time.monotonic()
        while len(got) < 30 and time.monotonic() - t < 5:
            time.sleep(0.01)
        self.assertEqual(got, sent)

    def test_stop_does_not_wait(self):
        got, slow = [], threading.Event()
        def on_event(ev):
            if ev == "LIST":
                slow.wait(5)  # a big USB stick being read
            got.append(ev)
        esp = self.make(on_event)
        esp._handle("EV LIST")
        esp._handle("EV STOP")
        t = time.monotonic()
        while "STOP" not in got and time.monotonic() - t < 2:
            time.sleep(0.01)
        self.assertEqual(got, ["STOP"])
        slow.set()


class Wifi(Tmp):
    """Only a fake nmcli is used, including for errors and timeouts."""
    def setUp(self):
        super().setUp()
        self.pr, _ = make_printer(self.tmp)
        patcher = mock.patch.object(server.subprocess, "run")
        self.run = patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def result(out="", code=0, err=""):
        return server.subprocess.CompletedProcess([], code, out.encode(), err.encode())

    @staticmethod
    def row(ssid, signal=70, security="WPA2", active="no"):
        return f"{active}:{signal}:{security}:{ssid.encode().hex()}\n"

    def event(self, args):
        self.pr.esp.sent.clear()
        self.pr.on_esp_event("WIFI " + args)
        end = time.monotonic() + 2
        while time.monotonic() < end:
            if self.pr.esp.sent and self.pr.esp.sent[-1].startswith(("WIFI END", "WIFI OK ", "WIFI ERROR ")):
                break
            time.sleep(0.005)
        self.assertFalse(self.pr.wifi_busy)
        return self.pr.esp.sent.copy()

    def scan(self, rows, target=None):
        self.run.side_effect = [self.result("eth0:ethernet:connected\nwlan0:wifi:connected\nwlan1:wifi:disconnected\n"),
                                self.result(rows)]
        return self.event("SCAN" + (" " + target.encode().hex() if target is not None else ""))

    def test_screen_selection_outside_strongest_sixteen(self):
        target = "Моя: сеть 2.4"
        rows = "".join(self.row(f"Lab {i}", 95-i) for i in range(32))
        rows += self.row(target + "a", 97) + self.row(target, 27) + self.row(target, 19, active="yes")
        self.assertEqual(self.scan(rows, target), ["WIFI BEGIN", f"WIFI AP 0 27 1 1 {target}", "WIFI END"])
        self.assertEqual(self.scan(rows + self.row(target, 31, ""), target)[1], f"WIFI AP 0 31 2 1 {target}")
        self.assertEqual(self.event("JOIN 0 -"), ["WIFI ERROR UNSUPPORTED"])
        self.assertEqual(self.scan(rows, target.upper()), ["WIFI BEGIN", "WIFI END"])
        self.assertEqual(self.event("JOIN 0 -"), ["WIFI ERROR STALE"])

    def test_invalid_target_clears_previous_network_list(self):
        self.scan(self.row("Guest", security=""))
        with mock.patch.object(server, "_nmcli") as nmcli:
            for value in ("0", "gg", "ff", "00", "20", "0a", "66"*33):
                self.assertEqual(self.event("SCAN " + value), ["WIFI ERROR STALE"])
                self.assertEqual(self.event("JOIN 0 -"), ["WIFI ERROR STALE"])
            nmcli.assert_not_called()

    def test_scan_strongest_duplicate_security_and_utf8(self):
        rows = (self.row("Дом: 1\\2", 53, "WPA2 WPA3", "yes") + self.row("Дом: 1\\2", 91)
                + self.row("Open space", 84, "") + self.row("Corp", 60, "WPA2 802.1X")
                + self.row("Legacy", 55, "WEP") + self.row("SAE", 49, "WPA3")
                + self.row("Ambiguous", 39, "--") + self.row("Ambiguous", 42, "WPA2")
                + self.row("") + self.row("bad\nEV STOP") + self.row("a" * 33)
                + "bad row\nno:98:WPA2:ff\nno:100:WPA2:zz\n")
        self.assertEqual(self.scan(rows), ["WIFI BEGIN", "WIFI AP 0 91 1 1 Дом: 1\\2",
                                           "WIFI AP 1 84 0 0 Open space", "WIFI AP 2 60 2 0 Corp",
                                           "WIFI AP 3 55 2 0 Legacy", "WIFI AP 4 49 3 0 SAE",
                                           "WIFI AP 5 42 2 0 Ambiguous", "WIFI END"])
        self.assertEqual(self.run.call_count, 2)
        self.assertEqual(self.run.call_args.args[0][-7:], ["device", "wifi", "list", "ifname", "wlan0",
                                                             "--rescan", "yes"])
        self.assertEqual(self.run.call_args.kwargs["env"]["LC_ALL"], "C.UTF-8")

    def test_scan_cap_and_failed_rescan_invalidates_indices(self):
        sent = self.scan("".join(self.row(str(i), i) for i in range(24)))
        self.assertEqual(len(sent), 18)
        self.assertEqual(sent[1], "WIFI AP 0 23 1 0 23")
        self.assertEqual(sent[-2], "WIFI AP 15 8 1 0 8")
        self.assertEqual(self.event("JOIN 16 -"), ["WIFI ERROR STALE"])
        self.run.side_effect = [FileNotFoundError()]
        self.assertEqual(self.event("SCAN"), ["WIFI ERROR UNAVAILABLE"])
        self.assertEqual(self.event("JOIN 0 -"), ["WIFI ERROR STALE"])
        self.run.side_effect = [self.result("wlan0:wifi:unavailable\n")]
        self.assertEqual(self.event("SCAN"), ["WIFI ERROR UNAVAILABLE"])
        self.assertEqual(self.scan(""), ["WIFI BEGIN", "WIFI END"])

    def test_secret_only_on_stdin_and_networkmanager_persists_after_ipv4(self):
        self.pr.http_port = 8080
        self.pr.esp.greeting = ["URL http://127.0.0.1", "HOST pi.local", "NET old", "CAL 0 400"]
        self.scan(self.row("Моя: сеть") + self.row("Next", 40))
        password = b"abc 123:$\\&!"
        encoded = password.hex().upper()
        ok = self.result()
        self.run.side_effect = [ok, ok, self.result("192.168.3.8/24\n"), ok]
        with mock.patch.object(server, "log") as log:
            self.assertEqual(self.event("JOIN 0 " + encoded), ["URL http://192.168.3.8:8080", "NET Моя: сеть",
                                                               "WIFI OK 192.168.3.8"])
        self.assertEqual(self.pr.esp.greeting, ["URL http://192.168.3.8:8080", "NET Моя: сеть",
                                                "HOST pi.local", "CAL 0 400"])
        add, up, address, save = self.run.call_args_list[2:]
        uid = add.args[0][add.args[0].index("connection.uuid") + 1]
        self.assertIn("save no", " ".join(add.args[0]))
        self.assertIn("ssid Моя: сеть", " ".join(add.args[0]))
        self.assertEqual(add.args[0][-4:], ["wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk-flags", "0"])
        self.assertEqual(up.args[0][-6:], ["uuid", uid, "ifname", "wlan0", "passwd-file", "/dev/stdin"])
        self.assertEqual(up.kwargs["input"], b"802-11-wireless-security.psk:" + password + b"\n")
        self.assertEqual(address.args[0][-4:], ["IP4.ADDRESS", "device", "show", "wlan0"])
        self.assertEqual(save.args[0][-6:], ["connection", "modify", "uuid", uid, "connection.autoconnect", "yes"])
        with open(self.pr.settings_path, encoding="utf-8") as settings:
            public = str((self.pr.status(), self.pr.profile(), settings.read(), log.call_args_list, self.pr.esp.sent,
                          [call.args[0] for call in self.run.call_args_list]))
        for secret in (encoded, password.decode()):
            self.assertNotIn(secret, public)

    def test_open_sae_and_bad_keys(self):
        self.scan(self.row("Open", 97, "") + self.row("S", 82, "WPA3") + self.row("Corp", 65, "WPA2 802.1X")
                  + self.row("Regular", 54))
        for args in ("0 63", "1 -", "1 00", "1 6G", "1 63F", "3 01", "3 616263646566670A", "3 " + "78" * 64):
            self.assertEqual(self.event("JOIN " + args), ["WIFI ERROR AUTH"])
        self.assertEqual(self.event("JOIN 2 -"), ["WIFI ERROR UNSUPPORTED"])
        self.assertEqual(self.event("JOIN -1 -"), ["WIFI ERROR STALE"])
        self.assertEqual(self.run.call_count, 2)
        ok = self.result()
        self.run.side_effect = [ok, ok, self.result("10.0.0.5/24"), ok] * 2
        self.assertEqual(self.event("JOIN 0 -")[-1], "WIFI OK 10.0.0.5")
        self.assertNotIn("wifi-sec.key-mgmt", self.run.call_args_list[2].args[0])
        self.assertNotIn("passwd-file", self.run.call_args_list[3].args[0])
        self.assertEqual(self.run.call_args_list[3].kwargs["input"], b"")
        self.assertEqual(self.event("JOIN 1 61")[-1], "WIFI OK 10.0.0.5")
        self.assertIn("sae", self.run.call_args_list[6].args[0])
        self.assertEqual(server.Wifi._password(1, "66" * 64), b"f" * 64)

    def test_auth_failure_and_timeout_clean_up_only_new_profile(self):
        self.scan(self.row("A"))
        password = "safe-example"
        encoded = password.encode().hex()
        for error, code in ((self.result(code=4, err="No secrets " + password), "AUTH"),
                            (server.subprocess.TimeoutExpired("nmcli", 30, stderr=password.encode()), "TIMEOUT"),
                            (self.result(code=10), "STALE")):
            self.run.side_effect = [self.result(), error, self.result()]
            with mock.patch.object(server, "log") as log:
                self.assertEqual(self.event("JOIN 0 " + encoded), ["WIFI ERROR " + code])
                self.assertNotIn(password, str(log.call_args_list))
                self.assertNotIn(encoded, str(log.call_args_list))
            add, _, delete = self.run.call_args_list[-3:]
            uid = add.args[0][add.args[0].index("connection.uuid") + 1]
            self.assertEqual(delete.args[0][-4:], ["connection", "delete", "uuid", uid])
        self.run.side_effect = [self.result(), self.result(), self.result("169.254.0.8/16\n"), self.result()]
        self.assertEqual(self.event("JOIN 0 " + encoded), ["WIFI ERROR FAILED"])
        self.assertNotIn("modify", self.run.call_args.args[0])

    def test_serial_errors_do_not_log_partial_credentials(self):
        secret = "EXAMPLE_PASSWORD".encode().hex()
        esp = server.Esp.__new__(server.Esp)
        esp.pos_cv = threading.Condition()
        esp.events = queue.Queue()
        esp.events.put("WIFI JOIN 0 " + secret)
        esp.events.put(None)
        def fail(ev):
            if ev is None:
                raise SystemExit
            raise ValueError(ev)
        esp.on_event = fail
        with mock.patch.object(server, "log") as log:
            esp.on_line("POS " + secret)
            with self.assertRaises(SystemExit):
                esp._events()
            self.assertNotIn(secret, str(log.call_args_list))

    def test_timeout_removes_command_output_from_exception_chain(self):
        self.run.side_effect = server.subprocess.TimeoutExpired("nmcli", 3, stderr=b"secret placeholder")
        with self.assertRaises(server.WifiError) as caught:
            server._nmcli("connection", "up", password=b"secret placeholder")
        self.assertEqual(str(caught.exception), "TIMEOUT")
        self.assertIsNone(caught.exception.__context__)

    def test_busy_and_stop_during_join(self):
        pr = self.pr
        for state, fit, request in (("print", None, None), ("wait", None, None), ("idle", "screen", None),
                                    ("idle", None, {"state": "waiting_confirm"})):
            pr.state, pr.fit_owner, pr.request = state, fit, request
            self.assertEqual(self.event("SCAN"), ["WIFI ERROR BUSY"])
            self.assertEqual(self.event("JOIN 0 -"), ["WIFI ERROR BUSY"])
        self.run.assert_not_called()
        pr.request = None
        self.scan(self.row("Guest", security=""))
        entered, release = threading.Event(), threading.Event()
        def slow(cmd, **kwargs):
            if "up" in cmd:
                entered.set()
                release.wait(3)
                return self.result(code=3)
            return self.result()
        self.run.side_effect = slow
        pr.on_esp_event("WIFI JOIN 0 -")
        self.assertTrue(entered.wait(1))
        try:
            self.assertTrue(pr.wifi_busy)
            self.assertEqual(pr.start("file"), "busy")
            self.assertEqual(pr.ask("file"), "busy")
            self.assertEqual(pr.fit("screen", "start")["error"], "busy")
            pr.on_esp_event("WIFI SCAN")
            self.assertEqual(pr.esp.sent[-1], "WIFI ERROR BUSY")
            pr.on_esp_event("STOP")
            self.assertTrue(pr.stop_flag.is_set())
            self.assertTrue(pr.wifi_busy)
        finally:
            release.set()
        end = time.monotonic() + 2
        while time.monotonic() < end and pr.esp.sent[-1] != "WIFI ERROR TIMEOUT":
            time.sleep(0.005)
        self.assertEqual(pr.esp.sent[-1], "WIFI ERROR TIMEOUT")
        self.assertFalse(pr.wifi_busy)


class StopReason(Tmp):
    def test_stop_from_the_screen_is_said(self):
        pr, _ = make_printer(self.tmp)
        pr.job, pr.state = {"file": "x"}, "print"
        pr.on_esp_event("STOP")
        self.assertTrue(pr.stop_flag.is_set())
        self.assertIn("экран", pr.stop_reason)


# ------------------------------------------------------------------------------------------ mDNS
class MdnsTest(Tmp):
    def test_spinprinter_local_on_an_older_host_name(self):
        d = self.path("avahi", "services")
        os.makedirs(d)
        hosts = self.path("avahi", "hosts")
        wb(hosts, b"192.168.1.5 nas.local\n")
        m = server.Mdns(80, d)
        with mock.patch.object(server.subprocess, "run"):
            self.assertTrue(m.alias("192.168.1.13", "spinslicer"))  # set up before the name was SpinPrinter
            self.assertFalse(m.alias("192.168.1.13", "spinslicer"))  # once
            self.assertTrue(m.alias("192.168.1.20", "spinslicer"))  # a new address replaces the old line
            self.assertFalse(m.alias("192.168.1.20", "spinprinter"))  # already its own name
        self.assertEqual(rt(hosts).splitlines(), ["192.168.1.5 nas.local", "192.168.1.20 spinprinter.local"])

    def test_service_file(self):
        d = self.path("avahi", "services")
        os.makedirs(os.path.dirname(d))
        m = server.Mdns(80, d)
        self.assertTrue(m.publish("Принтер <1>", "printer-1234abcd"))
        text = rt(os.path.join(d, "spinprinter.service"))
        self.assertIn("<type>_spinprinter._tcp</type>", text)
        self.assertIn("<port>80</port>", text)
        for t in ("name=Принтер &lt;1&gt;", "id=printer-1234abcd", "api=1"):
            self.assertIn(f"<txt-record>{t}</txt-record>", text)
        self.assertFalse(m.publish("Принтер <1>", "printer-1234abcd"))  # nothing changed
        self.assertTrue(m.publish("Другое", "printer-1234abcd"))

    def test_no_avahi_no_file(self):
        m = server.Mdns(80, self.path("no", "avahi", "services"))
        self.assertFalse(m.publish("x", "y"))
        self.assertFalse(os.path.exists(self.path("no")))

    def test_shipped_file_matches(self):  # the installer's first copy, before the controller rewrites it
        here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "controller", "spinprinter.avahi.service")
        text = rt(here)
        self.assertIn("<type>_spinprinter._tcp</type>", text)
        self.assertIn("<txt-record>api=1</txt-record>", text)


# ------------------------------------------------------------------------------------------ System page, firmware
PINS = "43,44,1,2,3,4,1,40,3,1,0,13,11,12,0,0,0,5,6,7"
MINE = "43,44,1,2,3,4,1,40,3,1,0,13,11,12,0,0,0,8,9,10"


def esp_app(strings):
    """A tiny but well-formed ESP32 app image: header, one segment holding the strings, checksum, SHA-256."""
    seg = strings + b"\x00" * (-len(strings) % 4)
    head = bytearray(24)
    head[0], head[1], head[23] = 0xE9, 1, 1
    body = bytes(head) + (0x3C000000).to_bytes(4, "little") + len(seg).to_bytes(4, "little") + seg
    body += b"\x00" * (16 - len(body) % 16)
    return body + hashlib.sha256(body).digest()


def fake_firmware(path, version, pins=PINS, merged=True, build="local"):
    """Bytes shaped like a firmware image: the strings the Raspberry looks for; merged = a whole
    flash image with a partition table at 0x8000 and the app at 0x10000."""
    s = b"PONG SpinScreen " + version.encode() + b"\x00"
    s += b"SPINPINS %s nvs\x00"  # the answer's format string comes first in a real firmware
    if pins:
        s += b"SPINPINS " + pins.encode() + b"\x00"
    if build:
        s += b"SPINBUILD " + build.encode() + b"\x00"
    app = esp_app(s)
    if merged:
        img = bytearray(b"\xff" * 0x10000)
        img[0] = 0xE9
        img[0x8000:0x8002] = b"\xaa\x50"
        data = bytes(img) + app + b"\xff" * 4096
    else:
        data = app
    wb(path, data)
    return app


class SystemPage(Tmp):
    def test_display_profile_and_unwired_backlight(self):
        ribbon = "9,8,6,7,5,-1,1,40,0,0,1,2,3,4,0,0,0,0,10,21"
        standard = "5,6,7,8,9,-1,1,40,0,0,1,0,1,3,0,0,0,4,10,21"
        self.assertEqual(server.PINS_RE.fullmatch("SPINPINS " + ribbon + " nvs").groups(), (ribbon, " nvs"))
        for bad in (ribbon[:-3], ribbon.replace("-1", "-2"), standard + ",0", "-1" + standard[1:]):
            self.assertIsNone(server.PINS_RE.fullmatch("SPINPINS " + bad + " nvs"))
        path = self.path("firmware.bin")
        for build, pins in (("release", standard), ("profile", ribbon)):
            fake_firmware(path, "0.8.12", pins=pins, build=build)
            info = server.firmware_info(path, "usb")
            self.assertEqual(info["pins"], pins)
            for existing in (standard, ribbon):
                self.assertEqual(server.firmware_fits(info, existing, True), build == "release")

    def test_sys_line(self):
        info = {"ip": "192.168.1.42", "wifi": 72, "temp": 48.26, "sd_free_gb": 12.44, "usb_free_gb": None,
                "prints": 14, "projector_h": 3.21}
        self.assertEqual(server.sys_line(info),
                         "SYS ip=192.168.1.42 wifi=72 temp=48 sd=12.4 usb=- prints=14 proj=3.2 hdmi=-")
        self.assertEqual(server.sys_line({}), "SYS ip=- wifi=- temp=- sd=- usb=- prints=- proj=- hdmi=-")

    def test_counters(self):
        pr, _ = make_printer(self.tmp)
        pr.warm.on_s = 1800
        pr.tick_counters()
        pr.warm.on_s = 1800
        pr.tick_counters()
        info = pr.system_info()
        self.assertAlmostEqual(info["projector_h"], 1.0)
        self.assertEqual(info["prints"], 0)
        self.assertIsNotNone(info["sd_free_gb"])
        self.assertIsNotNone(info["usb_free_gb"])  # the fake stick is a folder on this disk
        self.assertTrue(server.sys_line(info).startswith("SYS ip="))

    def test_firmware_info_finds_the_app(self):
        app = fake_firmware(self.path("a.bin"), "0.8.5", build="release")
        fake_firmware(self.path("b.bin"), "0.8.6-test", pins=None, merged=False, build=None)
        a = server.firmware_info(self.path("a.bin"), "release")
        b = server.firmware_info(self.path("b.bin"), "usb")
        self.assertEqual((a["version"], a["pins"], a["merged"], a["build"]), ("0.8.5", PINS, True, "release"))
        self.assertEqual((a["app_offset"], a["app_len"]), (0x10000, len(app)))  # not the 0xFF after it
        self.assertEqual((b["version"], b["pins"], b["merged"], b["build"], b["app_offset"]),
                         ("0.8.6-test", None, False, "local", 0))
        wb(self.path("junk.bin"), b"\x00" * 100)
        self.assertIsNone(server.firmware_info(self.path("junk.bin"), "usb"))

    def test_firmware_names_on_sticks(self):
        os.makedirs(self.path("stick"))
        fake_firmware(self.path("stick", "SpinScreen.ino.merged.bin"), "0.8.5-mine")
        fake_firmware(self.path("stick", "board.ino.merged.bin"), "0.8.6")
        fake_firmware(self.path("stick", "board.ino.bin"), "0.8.7", merged=False)
        fake_firmware(self.path("stick", "firmware-v0.8.14-merged.bin"), "0.8.14")
        fake_firmware(self.path("stick", "other.bin"), "9.9.9")
        files = server.firmware_files([self.path("stick")])
        self.assertCountEqual([(f["source"], f["version"]) for f in files],
                              [("usb", "0.8.5-mine"), ("usb", "0.8.6"), ("usb", "0.8.7"), ("usb", "0.8.14")])

    def test_release_urls(self):
        self.assertTrue(server.release_firmware_url("v0.8.13").endswith("/spinscreen-v0.8.13-merged.bin"))
        self.assertTrue(server.release_firmware_url("v0.8.14").endswith("/firmware-v0.8.14-merged.bin"))

    def test_what_fits_the_board(self):
        mine = {"build": "local", "pins": MINE}
        stock = {"build": "local", "pins": PINS}
        release = {"build": "release", "pins": PINS}
        self.assertTrue(server.firmware_fits(mine, MINE, False))  # a build for these very pins
        self.assertFalse(server.firmware_fits(stock, MINE, True))  # stock pins compiled in: never
        self.assertTrue(server.firmware_fits(release, MINE, True))  # a release keeps the board's wiring
        self.assertFalse(server.firmware_fits(release, MINE, False))  # ...if the board keeps one
        self.assertFalse(server.firmware_fits(release, None, True))  # the board did not say (before 0.8.5)

    def test_stick_offer(self):
        usb = {"source": "usb", "version": "0.8.4-mine", "pins": MINE, "build": "local"}
        self.assertEqual(server.pick_firmware([usb], "0.8.5", MINE), usb)  # put there on purpose
        self.assertIsNone(server.pick_firmware([dict(usb, version="0.8.5")], "0.8.5", MINE))  # the same one
        self.assertIsNone(server.pick_firmware([usb], "0.8.5", PINS))  # other pins

    def test_stick_update_from_the_screen(self):
        pr, stick = make_printer(self.tmp)
        esp = pr.esp
        esp.version, esp.pins = "0.8.5", PINS
        paused = []
        esp.pause = lambda: paused.append("pause") or "/dev/ttyACM0"
        def resume():
            paused.append("resume")
            esp.version = "0.8.6"
        esp.resume = resume
        fake_firmware(os.path.join(stick, "firmware.bin"), "0.8.6")
        pr.refresh_firmware()
        self.assertEqual(esp.sent[-1], "FW 0.8.6 usb")
        self.assertEqual(pr.status()["firmware"]["offer"], {"version": "0.8.6", "source": "usb"})
        wrote = []
        pr.firmware_update(flash=lambda f, port: wrote.append((f["path"], port)) or (True, "ok"))
        self.assertEqual(wrote, [(os.path.join(stick, "firmware.bin"), "/dev/ttyACM0")])
        self.assertEqual(paused, ["pause", "resume"])
        self.assertIn("FWUP", esp.sent)
        self.assertIn("FWUP END", esp.sent)
        self.assertEqual(pr.fw_state["state"], "ok")
        self.assertIsNone(pr.fw_offer)

    def test_no_update_while_printing(self):
        pr, _ = make_printer(self.tmp)
        pr.fw_offer = {"version": "0.8.6", "source": "usb", "path": "x", "merged": True}
        pr.state = "print"
        pr.firmware_update(flash=lambda f, port: self.fail("must not flash during a print"))
        self.assertEqual(pr.fw_state["state"], "idle")
        pr.check_updates(latest=lambda: self.fail("must not check during a print"))
        self.assertTrue(pr.esp.sent[-1].startswith("UPD ERR"))

    def test_esp_reports_pins(self):
        esp = server.Esp.__new__(server.Esp)  # no reader thread
        esp.pos_cv, esp.pos, esp.connected, esp.greeting = threading.Condition(), None, True, []
        esp.on_event, esp.port, esp.ser, esp.lock = (lambda ev: None), "/dev/ttyACM0", None, threading.Lock()
        esp.version, esp.pins, esp.pins_asked, esp.nvs = "0.8.5", None, None, False
        esp.on_line("SPINPINS " + MINE + " nvs")
        self.assertEqual((esp.pins, esp.nvs), (MINE, True))
        esp.on_line("SPINPINS " + PINS)  # a firmware before the wiring was kept on the board
        self.assertEqual((esp.pins, esp.nvs), (PINS, False))
        esp.on_line("PONG SpinScreen 0.8.6")  # another firmware: ask again
        self.assertIsNone(esp.pins)

    def test_reboot_same_version_invalidates_pin_mapping(self):
        esp = server.Esp.__new__(server.Esp)
        esp.greeting, esp.web, esp.events, esp.version = [], None, queue.Queue(), "0.8.14"
        esp.on_line("SPINPINS " + MINE + " nvs")
        esp.on_line("CFG RPM 4.00 BUZZ 20")
        self.assertEqual((esp.pins, esp.nvs, esp.buzzer), (MINE, True, 20))
        esp.on_line("READY SpinPrinter 0.8.14")
        self.assertIsNone(esp.pins)
        self.assertIsNone(esp.buzzer)
        self.assertFalse(esp.nvs)

    def test_cut_lines_change_nothing(self):
        # boards up to 0.8.5 lose the end of a line now and then; the next line ("OK") sticks to it.
        # Seen on a real printer: a quarter of the PONGs read "PONG SpinScreOK", "PONG SpinScreen 0.8.OK"...
        esp = server.Esp.__new__(server.Esp)
        esp.pos_cv, esp.pos, esp.connected, esp.greeting = threading.Condition(), None, True, []
        esp.on_event, esp.port, esp.ser, esp.lock = (lambda ev: None), "/dev/ttyACM0", None, threading.Lock()
        esp.version, esp.pins, esp.pins_asked, esp.nvs = "", None, None, False
        esp.on_line("PONG SpinScreen 0.8.4")
        esp.on_line("SPINPINS " + MINE + " nvs")
        for bad in ("PONG SpinScreOK", "PONG SpinScreen 0.8.OK", "PONG SpinScreen 0.8.4OK", "PONG OK", "PONGOK"):
            esp.last_pong = 0
            esp.on_line(bad)
            self.assertEqual(esp.version, "0.8.4", bad)
            self.assertGreater(esp.last_pong, 0, "still a sign of life")
        self.assertEqual((esp.pins, esp.nvs), (MINE, True), "a cut PONG must not make the wiring unknown")
        for bad in ("SPINPINS 43,44OK", "SPINPINS " + MINE + " nvsOK", "SPINPINS OK"):
            esp.on_line(bad)
            self.assertEqual((esp.pins, esp.nvs), (MINE, True), bad)


class OverTheAir(Tmp):
    """Settings → System → "Check for updates" → "Update to …": GitHub is faked."""

    def setUp(self):
        super().setUp()
        # These fixtures exercise upgrades from the last 0.8 controller.
        installed = mock.patch.object(server, "VERSION", "0.8.15")
        installed.start()
        self.addCleanup(installed.stop)
        self.pr, _ = make_printer(self.tmp)
        self.esp = self.pr.esp
        self.esp.version, self.esp.pins, self.esp.nvs = "0.8.4", MINE, True
        self.esp.pause = lambda: "/dev/ttyACM0"
        self.esp.resume = lambda: None
        self.downloads = []

    def fetch(self, build="release", pins=PINS):
        def f(url, dst):
            self.downloads.append(url)
            fake_firmware(dst, url.split("/")[-2].lstrip("v"), pins=pins, build=build)
        return f

    def flash(self, f, port):
        self.esp.version = f["version"]
        return True, "ok"

    def test_nothing_new(self):
        self.esp.version = server.VERSION
        self.pr.check_updates(latest=lambda: "v" + server.VERSION, fetch=self.fetch())
        self.assertEqual(self.esp.sent[-1], "UPD NONE")
        self.assertEqual(self.downloads, [])

    def test_no_internet(self):
        def down():
            raise OSError("no route to host")
        self.pr.check_updates(latest=down)
        self.assertEqual(self.esp.sent[-3:], ["UPD CHECKING", "UPD STEP Спрашиваю GitHub…", "UPD ERR Нет связи с GitHub"])
        self.assertEqual(self.pr.status()["update"]["state"], "error")

    def test_upgrade_both_from_0815_to_090(self):
        self.esp.version = "0.8.15"
        self.pr.check_updates(latest=lambda: "v0.9.0", fetch=self.fetch())
        self.assertEqual(self.esp.sent[-1], "UPD AVAIL 0.9.0")
        self.assertEqual(self.downloads, [server.release_firmware_url("v0.9.0")])
        self.assertEqual(self.pr.status()["update"]["available"], {"version": "0.9.0", "raspberry": True, "board": True})
        flashed, ran = [], []
        self.pr.run_update(flash=lambda f, port: flashed.append(f["version"]) or self.flash(f, port),
                           run=lambda cmd, **kw: ran.append(cmd), watch=False)
        self.assertEqual(flashed, ["0.9.0"])  # the board first, while the controller can still write it
        self.assertEqual(len(ran), 1)
        self.assertEqual(ran[0][:2], ["systemd-run", "--unit=spinprinter-update"])  # outside server.service
        self.assertIn("/v0.9.0/controller/get.sh", ran[0][-1])
        self.assertIn("SPINPRINTER_REF=v0.9.0 SPINPRINTER_NO_REBOOT=1", ran[0][-1])
        self.assertEqual(self.esp.sent[-1], "UPD RUN pi")
        self.assertEqual(self.pr.settings["update_pending"], "v0.9.0")
        # the new controller starts: it says how it went, once
        again = server.Printer(FakeEsp(), FakePlayer(), self.pr.lib, self.pr.data, 1280, 800, FakeWarm())
        self.assertEqual(again.update_done, "v0.9.0")
        self.assertNotIn("update_pending", again.settings)

    def test_board_with_its_own_pins_and_an_old_release(self):
        # a release from before the wiring was kept on the board has the stock pins compiled in
        self.pr.check_updates(latest=lambda: "v0.9.0", fetch=self.fetch(build=None))
        self.assertEqual(self.esp.sent[-1], "UPD AVAIL 0.9.0")  # the Raspberry still gets it
        self.assertIsNone(self.pr.update["fw"])  # the board does not
        self.esp.version = "0.9.0"  # board already new, Raspberry too: nothing
        self.pr.update = None

    def test_wiring_asked_when_unknown(self):
        # the answer to PINS got lost: the check asks again instead of saying "does not fit"
        self.esp.pins, self.esp.nvs = None, False
        send = self.esp.send

        def answer(line):
            send(line)
            if line == "PINS":
                self.esp.pins, self.esp.nvs = MINE, True
        self.esp.send = answer
        self.pr.check_updates(latest=lambda: "v0.9.0", fetch=self.fetch())
        self.assertIn("PINS", self.esp.sent)
        self.assertEqual(self.esp.sent[-1], "UPD AVAIL 0.9.0")
        self.assertTrue(self.pr.update["fw"])

    def test_broken_download_fetched_again(self):
        path = os.path.join(self.pr.data, "fw", "firmware-v0.9.0-merged.bin")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(b"half a file")  # a download cut short
        self.pr.check_updates(latest=lambda: "v0.9.0", fetch=self.fetch())
        self.assertEqual(self.downloads, [server.release_firmware_url("v0.9.0")])
        self.assertTrue(self.pr.update["fw"])

    def test_firmware_only(self):
        self.pr.check_updates(latest=lambda: "v" + server.VERSION, fetch=self.fetch())
        if version_newer(server.VERSION, "0.8.4"):
            self.assertEqual(self.esp.sent[-1], "UPD AVAIL " + server.VERSION)
            self.pr.run_update(flash=self.flash, run=lambda *a, **k: self.fail("no Raspberry update"))
            self.assertEqual(self.esp.sent[-1], "UPD IDLE")

    def test_a_failed_firmware_stops_there(self):
        # only the board needed it: the error stays on the screen
        self.pr.check_updates(latest=lambda: "v" + server.VERSION, fetch=self.fetch())
        if self.pr.update and self.pr.update["fw"] and not self.pr.update["pi"]:
            self.pr.run_update(flash=lambda f, port: (False, "timeout"), run=lambda *a, **k: self.fail("must stop"))
            self.assertEqual(self.esp.sent[-1], "UPD ERR Прошивка платы не записана")

    def test_a_failed_firmware_does_not_hold_the_raspberry(self):
        # seen on a real printer: the controller 0.8.5 with Debian's esptool could not write the board, and so
        # never updated itself either (the newer controller that could write it never came)
        self.pr.check_updates(latest=lambda: "v0.9.0", fetch=self.fetch())
        ran = []
        self.pr.run_update(flash=lambda f, port: (False, "stub_flasher"), run=lambda cmd, **kw: ran.append(cmd),
                           watch=False)
        self.assertEqual(len(ran), 1)
        self.assertEqual(self.esp.sent[-1], "UPD RUN pi")

    def test_esptool_without_stubs(self):
        fake_firmware(self.path("fw.bin"), "0.9.0")
        fw = server.firmware_info(self.path("fw.bin"), "usb")
        calls = []

        class R:
            def __init__(self, code, out):
                self.returncode, self.stdout, self.stderr = code, out, ""

        def debian(args, **kw):  # apt's esptool: no stub files
            calls.append(args)
            if "--no-stub" in args:
                return R(0, "Hash of data verified.")
            return R(2, "FileNotFoundError: [Errno 2] No such file or directory: "
                        "'/usr/lib/python3/dist-packages/esptool/targets/stub_flasher/stub_flasher_32s3.json'")
        cmd = server.esptool_cmd
        server.esptool_cmd = lambda: ["esptool"]
        try:
            self.assertEqual(server.flash_firmware(fw, "/dev/ttyACM0", run=debian), (True, "ok"))
            self.assertEqual(len(calls), 2)
            self.assertNotIn("--no-stub", calls[0])
            self.assertLess(calls[1].index("--no-stub"), calls[1].index("write_flash"))
            calls.clear()
            busy = lambda args, **kw: calls.append(args) or R(2, "Could not open /dev/ttyACM0, the port is busy")
            ok, msg = server.flash_firmware(fw, "/dev/ttyACM0", run=busy)
            self.assertFalse(ok)
            self.assertEqual(len(calls), 1)  # another failure: no second try
            self.assertIn("busy", msg)
        finally:
            server.esptool_cmd = cmd


class PartShape(Tmp):
    """The part's silhouette for the print screen (SHAPE lines from the .spin preview)."""

    @staticmethod
    def image(w, h, inside, bg=(20, 20, 30, 255), fg=(200, 120, 160, 255)):
        return b"".join(bytes(fg if inside(x, y) else bg) for y in range(h) for x in range(w))

    @staticmethod
    def decode(lines):
        """What the screen does with the lines: back to rows of 0/1."""
        size = int(lines[0].split()[2])
        bpr = (size + 7) // 8
        bits = bytearray(size * bpr)
        for ln in lines[1:-1]:
            _, y, hx = ln.split()
            raw = bytes.fromhex(hx)
            bits[int(y) * bpr:int(y) * bpr + len(raw)] = raw
        return [[(bits[y * bpr + x // 8] >> (7 - x % 8)) & 1 for x in range(size)] for y in range(size)]

    def test_solid_background(self):
        # a 20 x 40 bar in a 128 x 128 picture: cut out, fitted to 56 high, centred
        rgba = self.image(128, 128, lambda x, y: 50 <= x < 70 and 30 <= y < 70)
        lines = server.shape_lines(server.shape_mask(rgba, 128, 128))
        self.assertEqual(lines[0], "SHAPE BEGIN 56 56")
        self.assertEqual(lines[-1], "SHAPE END")
        self.assertEqual(len(lines), 2 + 7)  # 8 rows a line
        self.assertTrue(all(len(ln) < 160 for ln in lines))  # the board's line limit
        rows = self.decode(lines)
        cols = [x for x in range(56) if any(r[x] for r in rows)]
        self.assertEqual(sum(1 for r in rows if any(r)), 56)  # the full height
        self.assertEqual((cols[0], cols[-1]), (14, 41))  # 28 wide, in the middle

    def test_transparent_background(self):
        rgba = self.image(64, 64, lambda x, y: (x - 32) ** 2 + (y - 32) ** 2 < 400,
                          bg=(255, 255, 255, 0), fg=(255, 255, 255, 255))
        rows = self.decode(server.shape_lines(server.shape_mask(rgba, 64, 64)))
        self.assertEqual(rows[28][28], 1)  # the middle of the disc
        self.assertEqual(rows[0][0], 0)  # a corner is background

    def test_nothing_to_draw(self):
        self.assertIsNone(server.shape_lines(server.shape_mask(self.image(32, 32, lambda x, y: False), 32, 32)))

    def test_sent_before_the_print(self):
        pr, _ = make_printer(self.tmp)
        pr.lib.thumb_file = lambda fid: (self.path("p.png"), "image/png" if fid == "spin" else "image/jpeg")
        made = []
        shape = ["SHAPE BEGIN 56 56", "SHAPE 0 FF", "SHAPE END"]
        pr.send_shape("spin", make=lambda png: made.append(png) or shape)
        pr.send_shape("spin", make=lambda png: self.fail("made once, then kept"))
        self.assertEqual(pr.esp.sent[-3:], shape)
        self.assertEqual(made, [self.path("p.png")])
        pr.send_shape("video", make=lambda png: self.fail("a plain video has no silhouette"))
        self.assertEqual(pr.esp.sent[-1], "SHAPE -")


def version_newer(a, b):
    return server.version_tuple(a) > server.version_tuple(b)


if __name__ == "__main__":
    unittest.main()
