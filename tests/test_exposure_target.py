"""Dial, playback and feedback must agree on what 100% and the next target mean."""
from pathlib import Path

from test_controller import Tmp, VIDEO, job_over, make_printer, make_spin, spin_meta


class ExposureTarget(Tmp):
    def job(self, *, turns=None, resin=True, default=5):
        p, usb = make_printer(self.tmp, default_revs=default)
        make_spin(Path(usb) / "old.spin", spin_meta(
            video_frames=120, video_frames_per_rev=120, video_fps=30,
            plan={"revolutions": turns, "tolerance_pct": 10},
            resin={"id": "clear"} if resin else {}))
        p.on_esp_event("EXPOSURE SET 150")
        self.assertEqual(p.settings["factor"], 1.5)
        return p, p.lib.list()[0]

    def test_unplanned_legacy_file_from_dial_to_second_print(self):
        p, f = self.job()
        self.assertEqual(f["rpm"], 15)
        self.assertFalse(f.get("plan_revs"))
        p.send_list(0)
        self.assertIn("FL BASE 0 5", p.esp.sent)
        self.assertIn("FL EXPOSURE 150", p.esp.sent)
        plan = p.plan_for(f)
        self.assertEqual((plan["reference_revs"], plan["revs"], plan["effective_pct"]), (5, 7, 150))
        self.assertAlmostEqual(plan["time_s"], 30)
        p.on_esp_event(f"RUN {p.list_generation} 0 7 150.00 0.0 auto end")
        self.assertEqual(job_over(p), "done", p.esp.sent)
        self.assertTrue(any(line.startswith("TURNS 7 30.00 150.00 ") for line in p.esp.sent))
        self.assertEqual(p.history[-1]["effective_pct"], 150)
        p.on_esp_event("RESULT under 1")
        self.assertIn("MSG Цель 165% (общая 150%)", p.esp.sent)
        self.assertAlmostEqual(p.resin_factor(f), 1.10)
        self.assertEqual(p.settings["factor"], 1.5)
        self.assertEqual(p.submit_result("under", 1)["code"], "already")
        p.esp.sent.clear()
        p.send_list(0)
        self.assertIn("FL BASE 0 5", p.esp.sent)
        self.assertIn("FL RESIN 0 1.1000", p.esp.sent)
        self.assertTrue(any(line.startswith("FL 0 15.00000 1 5.50000 ") for line in p.esp.sent))
        self.assertEqual(p.plan_for(f)["effective_pct"], 165)
        p.on_esp_event(f"RUN {p.list_generation} 0 8 150.00 0.0 auto end")
        self.assertEqual(job_over(p), "done", p.esp.sent)
        self.assertTrue(any(line.startswith("TURNS 8 33.00 165.00 ") for line in p.esp.sent))
        self.assertAlmostEqual(p.history[-1]["time_s"], 33)
        self.assertEqual(p.settings["default_revs"], 5)
        self.assertAlmostEqual(p.plan_for(f)["time_s"], 33)

    def test_slicer_plan_wins_over_manual_default(self):
        p, f = self.job(turns=5, default=20)
        p.send_list(0)
        self.assertFalse(any(line.startswith("FL BASE") for line in p.esp.sent))
        self.assertIsNone(p.start(f["id"]))
        self.assertEqual(job_over(p), "done")
        self.assertAlmostEqual(p.history[-1]["time_s"], 30)
        result = p.submit_result("under", 1)
        self.assertAlmostEqual(result["factor_pct"], 10)  # legacy signed adjustment
        self.assertEqual((result["base_pct"], result["effective_pct"]), (150, 165))
        self.assertAlmostEqual(p.plan_for(f)["time_s"], 33)
        self.assertEqual(p.settings["default_revs"], 20)

    def test_without_resin_feedback_adjusts_only_the_base(self):
        p, f = self.job(resin=False)
        self.assertIsNone(p.start(f["id"]))
        self.assertEqual(job_over(p), "done")
        result = p.submit_result("over", 1)
        self.assertEqual((result["base_pct"], result["effective_pct"]), (135, 135))
        self.assertAlmostEqual(p.plan_for(f)["time_s"], 27)
        self.assertEqual(p.resin_factor(f), 1)

    def test_one_job_override_and_fixed_rpm(self):
        p, f = self.job()
        preview = p.plan_for(f, rpm=12, suggest_turns=True)
        self.assertEqual((preview["revs"], preview["time_s"], preview["dose_exact"]), (6, 30, True))
        locked = p.plan_for(f, revs=4, rpm=12)
        self.assertFalse(locked["dose_exact"])
        self.assertAlmostEqual(locked["dose_dev_pct"], -100 / 3)
        self.assertIsNone(p.start(f["id"], factor=2, per_job=True))
        self.assertEqual(job_over(p), "done")
        self.assertEqual(p.history[-1]["effective_pct"], 200)
        self.assertAlmostEqual(p.history[-1]["time_s"], 40)
        self.assertEqual(p.settings["factor"], 1.5)
        self.assertAlmostEqual(p.plan_for(f)["time_s"], 30)

    def test_stale_dial_settings_cannot_start(self):
        p, _ = self.job()
        for change in ({"factor": 1.7}, {"default_revs": 9}):
            p.send_list(0)
            p.save_settings(change)
            p.on_esp_event(f"RUN {p.list_generation} 0 7 150.00 0.0 auto end")
            self.assertFalse(p.history)
            self.assertFalse(any(line == "SPIN 1" for line in p.esp.sent))

    def test_plain_video_rating_does_not_change_spin_exposure(self):
        p, usb = make_printer(self.tmp, factor=1.5)
        (Path(usb) / "manual_12rpm.mp4").write_bytes(VIDEO)
        f = p.lib.list()[0]
        self.assertIsNone(p.plan_for(f)["effective_pct"])
        self.assertIsNone(p.start(f["id"], revs=3))
        self.assertEqual(job_over(p), "done")
        self.assertAlmostEqual(p.history[-1]["time_s"], 15)
        self.assertIsNone(p.submit_result("under", 1)["effective_pct"])
        self.assertEqual(p.history[-1]["result"], "under")
        self.assertEqual(p.settings["factor"], 1.5)
