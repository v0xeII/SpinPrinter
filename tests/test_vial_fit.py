"""Vial geometry, old SpinSlicer exports and the controller/player contract."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest import mock
import zipfile

from test_controller import FakeMpv, FakePlayer, Tmp, job_over, make_printer, make_spin, server, spin_meta


def manifest(**overrides):
    info = dict(complete=True, frame_count=1200, frame_size=[720, 346],
                slice_parameters=dict(output_res=720, num_frames=1200))
    return dict(info, **overrides)


class VialFit(Tmp):
    def setUp(self):
        super().setUp()
        self.p, self.usb = make_printer(self.tmp)
        self.archive = Path(self.usb) / "old cylinder.spin"

    def clip(self, width=720, sliced=None, offset=0, **video):
        meta = spin_meta(printer={"projector": {"vial_width_px": width, "offset_px": [offset, 0]}}, **video)
        make_spin(self.archive, meta, slicer=False)
        if sliced is not None:
            with zipfile.ZipFile(self.archive, "a") as z:
                z.writestr("slicer.json", json.dumps(sliced))
        return self.p.lib.list()[0]

    def save(self, left=590, right=830):
        self.p.on_esp_event("FIT START")
        self.p.on_esp_event(f"FIT PREVIEW {left} {right}")
        self.p.on_esp_event(f"FIT SAVE {left} {right}")
        self.assertIn("FIT SAVED", self.p.esp.sent)
        self.assertEqual(self.p._vial_bounds(), (left, right))

    def test_scale_from_old_vial_not_video_or_silhouette(self):
        f = self.clip(offset=14)
        p = self.p
        original = p.plan_for(f)
        self.assertIsNone(original["vial_fit"])
        self.save()
        plan = p.plan_for(f)
        fit = plan["vial_fit"]
        self.assertEqual(fit, dict(width=1280, height=800, video_width=1280, video_height=800,
                                   source_left=294, source_width=720, left=590, vial_width=240,
                                   scaled=True, known=True))
        self.assertFalse(plan["vial_mismatch"])
        for key in ("rpm", "revs", "time_s", "reversed", "cadence_ok"):
            self.assertEqual(plan[key], original[key])
        p.send_list()
        self.assertIn("FL FIT 0 1", p.esp.sent)
        self.assertNotIn("FL RESLICE 0", p.esp.sent)
        self.assertIsNone(p.start(f["id"], revs=1))
        self.assertEqual(job_over(p), "done", p.msg)
        self.assertIn("OFFSET 0", p.proj.sent)
        self.assertTrue(any(x.startswith("LOADFIT 1200 1280 800 1280 800 294 720 590 240 ")
                            for x in p.proj.sent))
        self.assertEqual(p.history[-1]["vial_fit"], fit)

    def test_slicer_run_beats_export_panel_in_cached_package_and_at_arm(self):
        # 0.8.4: changing the panel after slicing did not change the PNGs.
        self.save()
        f = self.clip(width=240, sliced=manifest())
        p, fid = self.p, f["id"]
        self.assertEqual(f["plan"]["vial_width_px"], 720)
        self.assertEqual(p.lib.meta[fid]["plan"]["vial_width_px"], 240)
        del p.lib.meta[fid]["sliced_width_px"]  # existing 0.8.15 index
        with mock.patch.object(p.lib, "_spin_info", side_effect=AssertionError("unnecessary unpack")):
            cached = p.lib.list()[0]
            self.assertEqual(cached["revision"], f["revision"])
            self.assertEqual(p.projection_fit(cached)["source_width"], 720)
            self.assertIsNone(p.start(fid, revs=1, revision=cached["revision"]))
            self.assertEqual(job_over(p), "done", p.msg)
        self.assertTrue(any(line.startswith("ARM ") for line in p.proj.sent))

    def test_missing_export_width_is_recoverable_from_a_complete_run(self):
        self.save()
        fit = self.p.projection_fit(self.clip(None, sliced=manifest()))
        self.assertEqual((fit["known"], fit["scaled"], fit["source_width"]), (True, True, 720))

    def test_incomplete_or_conflicting_run_cannot_relabel_video(self):
        self.save()
        for bad in (dict(complete=False), dict(frame_count=1201), dict(frame_size=[240, 346]),
                    dict(frame_size=None), dict(slice_parameters={"output_res": 720, "num_frames": 300})):
            with self.subTest(bad=bad):
                f = self.clip(240, sliced=manifest(**bad))
                self.assertIn("SpinSlicer", self.p.start(f["id"], revs=1))
        self.assertFalse(any(c.startswith(("LOAD", "ARM")) for c in self.p.proj.sent))

    def test_unknown_width_only_supports_verified_native_playback(self):
        self.save()
        f = self.clip(None)
        fit = self.p.projection_fit(f)
        self.assertFalse(fit["known"] or fit["scaled"])
        self.assertEqual((fit["source_left"], fit["source_width"], fit["left"]), (520, 240, 590))
        self.p.send_list()
        self.assertIn("FL FIT 0 2", self.p.esp.sent)
        with self.assertRaisesRegex(server.PrintError, "SpinSlicer"):
            self.p.plan_for(dict(f, width=1920, height=1080))

    def test_geometry_rejections_before_any_motor_or_player_request(self):
        self.save()
        f = self.clip()
        for field, value in (("vial_width_px", 1400), ("vial_width_px", 0), ("vial_width_px", 720.2),
                             ("offset_px", [-281, 0]), ("offset_px", "not a shift")):
            with self.subTest(field=field, value=value), self.assertRaises(server.PrintError):
                self.p.plan_for(dict(f, plan={**f["plan"], field: value}))
        self.p.settings["offset_px"] = -530
        self.assertIn("края", self.p.start(f["id"], revs=1))
        self.assertFalse(any(c.startswith(("LOAD", "ARM")) for c in self.p.proj.sent))

    def test_other_video_resolution_known_scale_and_baked_offset_once(self):
        self.save(0, 241)
        f = self.clip(721, video_width=1920, video_height=1080, video_offset_px=[-20, 0], offset=100)
        plan = self.p.plan_for(f)
        fit = plan["vial_fit"]
        self.assertEqual((fit["source_left"], fit["left"], fit["vial_width"]), (579, 0, 241))
        self.assertFalse(any("растянется" in w for w in plan["warnings"]))

    def test_invalidate_plan_when_saving_even_default_edges(self):
        f = self.clip()
        p = self.p
        plan = p.plan_id(f, p.plan_for(f, revs=1))
        self.save(440, 840)
        self.assertEqual(p.start(f["id"], revs=1, plan_id=plan), p.STALE_PLAN)
        self.assertNotEqual(p.plan_id(f, p.plan_for(f, revs=1)), plan)

    def test_hdmi_change_requires_a_new_measurement_including_on_0815_upgrade(self):
        old = [dict(mode=[1920, 1080], left=910, right=1150, date="28.12 15:10")]
        self.p, _ = make_printer(self.tmp, vial_px=240, offset_px=70, calibrated=True, fit_history=old)
        f = self.clip()
        p = self.p
        self.assertIsNone(p.profile()["calibration"]["vial_width_px"])
        self.assertIn("HDMI", p.start(f["id"], revs=1))
        self.save()
        self.assertEqual(p.profile()["calibration"]["vial_width_px"], 240)
        self.assertEqual(p.projection_fit(f)["left"], 590)
        p.proj.size = (1024, 768)
        self.assertIn("HDMI", p.start(f["id"], revs=1))

    def test_older_player_and_mpv_cannot_silently_bypass_calibration(self):
        self.save()
        f = self.clip()
        p = self.p
        p.proj.can_fit = False
        self.assertIn("Raspberry", p.start(f["id"], revs=1))
        self.assertFalse(any(c.startswith("LOAD") for c in p.proj.sent))
        legacy, _ = make_printer(self.tmp, FakeMpv(), vial_px=240, calibrated=True)
        with self.assertRaisesRegex(server.PrintError, "angle"):
            legacy.plan_for(f)

    def test_wrong_or_missing_fit_ack_never_arms(self):
        class WrongPlayer(FakePlayer):
            def send(self, line):
                if line.startswith("LOADFIT "):
                    self.sent.append(line)
                    self.events.put(("LOADED", self.reply))
                    return True
                return super().send(line)

        f = self.clip()
        for reply in ("1200 1280 800 0 0 0", "1200 1024 768 0 0 0 FIT"):
            with self.subTest(reply=reply):
                proj = WrongPlayer()
                proj.reply = reply
                p, _ = make_printer(self.tmp, proj, vial_px=240, calibrated=True)
                self.assertIsNone(p.start(f["id"], revs=1))
                self.assertEqual(job_over(p), "error")
                self.assertIn("подгонку", p.msg)
                self.assertFalse(any(c.startswith("ARM") for c in proj.sent))

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs FFmpeg")
    def test_preview_uses_the_same_pitch_for_frame_peak_and_section(self):
        self.save()
        out = self.path("test.mp4")
        # A 160-wide part within a 320-wide vial. Target width is 240.
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=320x200:r=4",
                        "-vf", "drawbox=x=80:y=60:w=160:h=80:color=white:t=fill", "-frames:v", "12",
                        "-c:v", "mpeg4", "-threads", "1", out], check=True)
        video = Path(out).read_bytes()
        meta = spin_meta(video, video_width=320, video_height=200, video_frames=12, video_frames_per_rev=12,
                         video_fps=4, printer={"projector": {"vial_width_px": 320}})
        make_spin(self.archive, meta, video)
        f = self.p.panel_files()[0]
        width = server.FramePreview.W
        for sample in (0, "peak", "section"):
            row = 60 if sample == "section" else None
            result = self.p.frame(f["id"], f["revision"], sample, row=row)
            self.assertIsNotNone(result)
            self.assertEqual((result["left"], result["right"]), (88, 124))
            start = 0 if row else width*60
            line = result["gray"][start:start + width]
            xs = [i for i, level in enumerate(line) if level > 127]
            self.assertEqual(len(xs), 18)
            self.assertLessEqual(abs((min(xs) + max(xs) + 1)/2 - 106.5), 1)
            self.assertFalse(result.get("outside"))
        self.p.preview.cancel()
