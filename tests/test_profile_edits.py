"""Profile edits over the real HTTP parser, with in-memory streams and a fake ESP."""
import copy
import io
import json
import os
import threading
import time
from types import SimpleNamespace
from unittest import mock

from test_controller import Tmp, make_printer, make_spin, rb, server


class ProfileEdits(Tmp):
    def setUp(self):
        super().setUp()
        self.p, self.usb = make_printer(self.tmp, printer_name="Мастерская", factor=1.05)
        self.p.save_settings()
        self.p.on_profile = mock.Mock()
        self.p.send_shape = mock.Mock()

    def post(self, path, **body):
        request = server.Handler.__new__(server.Handler)
        request.app = SimpleNamespace(printer=self.p, lib=self.p.lib)
        request.client_address = ("esp32", 1)
        raw = json.dumps(body).encode()
        request.rfile = io.BytesIO((f"POST /api/{path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n"
                                    f"Content-Type: application/json\r\nContent-Length: {len(raw)}\r\n\r\n").encode() + raw)
        request.wfile = io.BytesIO()
        request.handle_one_request()
        header, data = request.wfile.getvalue().split(b"\r\n\r\n", 1)
        result = json.loads(data)
        json.dumps(result, allow_nan=False)
        return int(header.split()[1]), result

    def refused(self, path, status=400, code="bad_request", **body):
        actual, reply = self.post(path, **body)
        self.assertEqual((actual, reply["ok"], reply.get("code")), (status, False, code), reply)
        self.assertTrue(reply["error"])
        return reply

    def question(self):
        make_spin(os.path.join(self.usb, "part.spin"))
        self.assertIsNone(self.p.ask(self.p.lib.list()[0]["id"]))
        self.assertEqual(self.p.request["state"], "waiting_confirm")

    def test_invalid_last_field_cannot_rename_the_printer_now_or_on_next_save(self):
        p = self.p
        before = copy.deepcopy(p.settings)
        reply = self.refused("printer", name="Новое", vial_diameter_mm=30, motor_dir="wrong")
        self.assertEqual(reply["printer"]["name"], "Мастерская")
        self.assertEqual(p.settings, before)
        p.save_settings({"warmup_min": 2})
        self.assertEqual(json.loads(rb(p.settings_path)), dict(before, warmup_min=2))
        p.on_profile.assert_not_called()
        self.assertFalse(p.esp.sent)

    def test_no_uncommitted_profile_settings_or_calibration_are_visible(self):
        p = self.p
        before, disk = copy.deepcopy(p.settings), rb(p.settings_path)
        revision = p.profile_revision()

        def fail(tmp, target):
            self.assertEqual(target, p.settings_path)
            self.assertEqual(p.settings, before)
            self.assertEqual(p.profile()["revision"], revision)
            self.assertEqual(p.status()["settings"], before)
            raise OSError("read-only")

        with mock.patch.object(server.os, "replace", side_effect=fail):
            self.refused("printer", 500, "store", name="Другая", motor_dir="cw_from_top", contrast=1234)
            self.refused("settings", 500, "store", warmup_min=11, factor=1.1, delay_s=2,
                         resin_factor={"resin_id": "clear", "value": 1.12})
            self.refused("calibration", 500, "store", offset_px=16, vial_px=430)
        self.assertFalse(p.esp.sent)
        self.assertFalse(p.proj.sent)
        p.on_profile.assert_not_called()
        self.assertEqual((p.settings, rb(p.settings_path)), (before, disk))

    def test_slicer_partial_edits_and_browser_revision(self):
        p = self.p
        rev = p.profile()["revision"]
        # Current SpinSlicer sends these flat keys in two separate requests, with no revision.
        status, reply = self.post("printer", vial_diameter_mm=26.5, vial_wall_mm=1.5, vial_n=1.51,
                                  irradiance_mw_cm2=5.0, contrast=0)
        self.assertEqual(status, 200)
        profile = reply["printer"]
        self.assertNotEqual(profile["revision"], rev)
        self.assertEqual(profile["vial"], {"diameter_mm": 26.5, "wall_mm": 1.5, "n_glass": 1.51})
        self.assertEqual(profile["projector"]["contrast"], 0)
        self.assertEqual(profile["projector"]["irradiance_mw_cm2"], 5)
        self.assertEqual(self.post("calibration", vial_px=415, offset_px=-17)[0], 200)
        for stale in (rev, profile["revision"], None):
            result = self.refused("printer", 409, "stale", revision=stale, name="Затёрто")
            self.assertEqual(result["error"], "Профиль изменился")
            self.assertEqual(result["printer"]["revision"], p.profile_revision())
            self.assertEqual(result["printer"]["calibration"]["center_offset_px"], [-17, 0])
        self.assertEqual(self.post("printer", revision=p.profile_revision(), name="Кювета 2")[0], 200)
        self.assertEqual(p.settings["profile"]["vial_n"], 1.51)
        self.assertEqual(p.settings["printer_name"], "Кювета 2")
        status, r = self.post("settings", resin_factor={"resin_id": "r-abc", "value": 1.0})
        self.assertEqual((status, r["settings"]["resin_factors"]["r-abc"]), (200, 1.0))
        self.assertEqual(json.loads(rb(p.settings_path)), p.settings)

    def test_two_browser_forms_can_commit_only_once(self):
        rev = self.p.profile_revision()
        start = threading.Barrier(2)
        replies = []
        def submit(name):
            start.wait(timeout=2)
            replies.append(self.post("printer", revision=rev, name=name))
        workers = [threading.Thread(target=submit, args=(name,)) for name in ("А", "Б")]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=3)
            self.assertFalse(worker.is_alive())
        self.assertEqual(sorted(status for status, _ in replies), [200, 409])
        for _, reply in replies:
            self.assertEqual(reply["printer"]["name"], self.p.settings["printer_name"])
        self.p.on_profile.assert_called_once()

    def test_invalid_fields_and_impossible_vial_geometry_are_rejected_together(self):
        self.assertEqual(self.post("printer", vial_diameter_mm=20, vial_wall_mm=2)[0], 200)
        before = copy.deepcopy(self.p.settings)
        for bad in ({"vial_diameter_mm": 4}, {"vial_wall_mm": 10}, {"motor_dir": []}, {"name": []},
                    {"vial_n": True}, {"contrast": "nan"}, {"vial_diameter_mm": 10**400},
                    {"vial_n": 0.9}, {"vial": {"n_glass": 1.2}}, {"motor_gear": "inf"}):
            with self.subTest(bad=bad):
                self.refused("printer", **{"name": "Другое", **bad})
                self.assertEqual(self.p.settings, before)
        self.assertEqual(self.post("printer", vial_diameter_mm=24, vial_wall_mm=10)[0], 200)
        self.assertEqual(self.post("printer", vial_diameter_mm=None)[0], 200)
        self.assertIsNone(self.p.profile()["vial"]["diameter_mm"])

    def test_partial_geometry_edit_rechecks_legacy_dimensions(self):
        p = self.p
        p.settings["profile"]["vial_wall_mm"] = "1.5"
        self.refused("printer", vial_diameter_mm=3)
        status, reply = self.post("printer", vial_diameter_mm=18)
        self.assertEqual((status, reply["printer"]["vial"]["wall_mm"]), (200, 1.5))
        p.settings["profile"]["vial_diameter_mm"] = "unknown"
        self.refused("printer", vial_wall_mm=2, name="Другое")
        self.assertEqual(p.settings["printer_name"], "Мастерская")
        self.assertEqual(self.post("printer", vial_wall_mm=2, vial_diameter_mm=19)[0], 200)

    def test_bad_control_values_cannot_silently_change_a_different_field(self):
        before = copy.deepcopy(self.p.settings)
        for bad in ({"factor": 3.001}, {"delay_s": -1}, {"delay_s": 601}, {"warmup_min": 61},
                    {"factor": None}, {"factor": True}, {"factor": "NaN"}, {"factor": 10**400},
                    {"resin_factor": {"resin_id": "clear", "value": None}},
                    {"resin_factor": {"resin_id": "clear", "value": 0}},
                    {"resin_factor": {"resin_id": "  ", "value": 1}}, {"warmup": 2}):
            with self.subTest(bad=bad):
                self.refused("settings", **{"warmup_min": 4, **bad})
                self.assertEqual(self.p.settings, before)
        self.assertEqual(self.post("settings", warmup_min=2.5, delay_s=125.5)[0], 200)
        self.assertEqual((self.p.settings["warmup_min"], self.p.settings["delay_s"]), (2.5, 125.5))

    def test_legacy_job_can_use_a_wider_range_than_the_saved_exposure(self):
        p = self.p
        make_spin(os.path.join(self.usb, "part.spin"))
        fid = p.lib.list()[0]["id"]
        p.send_list()  # legacy PRINT indexes the unpaged list
        with mock.patch.object(threading.Thread, "start"):
            for value, expected in ((4, 1.05), (0.05, 1.05), (0.3, 0.3), (3, 3), (20, 3)):
                with self.subTest(value=value):
                    code, response = self.post("print", id=fid, factor=value)
                    self.assertEqual((code, response["ok"]), (200, True))
                    self.assertEqual(p.job["factor"], value)
                    self.assertEqual(p.settings["factor"], expected)
                    self.assertEqual(json.loads(rb(p.settings_path))["factor"], expected)
                    p.state, p.job = "idle", None
            p.on_esp_event("PRINT 0 7 300 0")
            self.assertEqual(p.job["factor"], 4)
            self.assertEqual(p.settings["factor"], 3)
            self.assertNotIn("EXPOSURE 400", p.esp.sent)

    def test_no_calibration_commit_on_bad_input_or_unknown_preview(self):
        before = copy.deepcopy(self.p.settings)
        for bad in ({"vial_px": 0}, {"vial_px": 400.5}, {"offset_px": 2001}, {"offset_px": 10**400},
                    {"show": "unknown"}, {"vial_width_px": 240}):
            with self.subTest(bad=bad):
                self.refused("calibration", **{"offset_px": 5, **bad})
                self.assertEqual(self.p.settings, before)
        self.p.warm.connected = False
        self.refused("calibration", 409, "no_hdmi", offset_px=5, show="vial")
        self.assertEqual(self.p.settings, before)
        self.assertFalse(self.p.esp.sent)
        self.assertFalse(self.p.proj.sent)

    def test_interrupted_calibration_picture_is_not_displayed_on_retry(self):
        p = self.p
        before = copy.deepcopy(p.settings)
        body = {"offset_px": 12, "vial_px": 420, "show": "vial"}
        destination = os.path.join(p.data, "patterns", f"vial_{p.pw}x{p.ph}_12_420.pgm")

        def partial(path, *_):
            with open(path, "wb") as stream:
                stream.write(b"broken")
            raise OSError("disk full")

        with mock.patch.object(server, "write_pgm", side_effect=partial):
            self.refused("calibration", 500, "store", **body)
        self.assertEqual(p.settings, before)
        self.assertFalse(p.proj.sent)
        self.assertFalse(os.path.exists(destination))
        # A previous release may have left an incomplete file at its final path.
        with open(destination, "wb") as stream:
            stream.write(b"broken")
        with mock.patch.object(p.proj, "show_image", return_value=True) as preview:
            self.assertEqual(self.post("calibration", **body)[0], 200)
            preview.assert_called_once_with(destination)
        self.assertEqual(os.path.getsize(destination), p.pw * p.ph + len(f"P5 {p.pw} {p.ph} 255\n"))
        self.assertEqual(json.loads(rb(p.settings_path))["offset_px"], 12)

    def test_waiting_confirmation_and_active_job_are_frozen(self):
        self.question()
        p = self.p
        before, question = copy.deepcopy(p.settings), copy.deepcopy(p.request)
        for state in ("idle", "wait", "print"):
            p.state, p.request = state, copy.deepcopy(question) if state == "idle" else None
            for path, body in (("settings", {"warmup_min": 4}), ("settings", {"delay_s": 5}),
                               ("settings", {"resin_factor": {"resin_id": "clear", "value": 1.1}}),
                               ("printer", {"motor_dir": "cw_from_top"}), ("printer", {"motor_gear": 2}),
                               ("calibration", {"offset_px": 25})):
                self.refused(path, 409, "busy", **body)
                self.assertEqual(p.settings, before)
                self.assertEqual(p.request, question if state == "idle" else None)

    def test_motor_settings_cannot_be_changed_during_manual_motion(self):
        for requested, speed in ((True, 0), (False, 1.5)):
            self.p.motor_requested, self.p.motor_rpm = requested, speed
            self.refused("printer", 409, "busy", motor_dir="cw_from_top", name="Другое")
            self.refused("printer", 409, "busy", motor_gear=3)
            self.refused("calibration", 409, "busy", vial_px=510)
        self.assertEqual(self.p.motor_dir, "ccw_from_top")
        self.assertEqual(self.p.settings["printer_name"], "Мастерская")
        self.assertFalse(self.p.esp.sent)

    def test_confirmed_gear_cannot_be_replaced_by_a_legacy_form(self):
        p = self.p
        self.assertEqual(self.post("printer", motor_gear=3)[0], 200)  # legacy board, no CFG yet
        rev = p.profile_revision()
        p.on_esp_event("CFG DIR 0 GEAR 2.5000")
        self.refused("printer", 409, "stale", revision=rev, motor_gear=3)
        reply = self.refused("printer", 409, "board_setting", name="Другое", motor_gear=3)
        self.assertEqual(reply["printer"]["motor"]["gear"], 2.5)
        self.assertEqual(reply["printer"]["name"], "Мастерская")
        self.assertEqual(self.post("printer", motor_gear=2.5, motor_dir="cw_from_top")[0], 200)
        self.assertEqual(p.esp.sent[-1], "MDIR cw")
        p.on_esp_event("CFG DIR 0 GEAR 2.5000")
        self.assertEqual(p.motor_dir, "cw_from_top")
        p.on_esp_event("CFG DIR 1 GEAR 2.5000")
        self.assertEqual(p.motor_dir, "ccw_from_top")
        self.assertEqual(p.esp.sent[-1], "MDIR ccw")

    def test_incomplete_board_record_never_changes_half_the_profile(self):
        p = self.p
        p.on_esp_event("CFG DIR 0 GEAR 2.5000")
        p.motor_requested = True
        p.on_profile.reset_mock()
        before = copy.deepcopy(p.settings)
        for line in ("CFG DIR 1 GEAR", "CFG DIR 1 GEAR 0", "CFG DIR 2 GEAR 3", "CFG DIR 1 GEAR nan",
                     "CFG DIR 1 GEAR inf", "CFG DIR 1 GEAR 1001", "CFG SPIN 0 DIR 1 GEAR x"):
            with self.subTest(line=line):
                p.on_esp_event(line)
                self.assertEqual(p.settings, before)
                self.assertTrue(p.motor_requested)
        p.on_profile.assert_not_called()

    def test_board_save_error_does_not_publish_a_false_direction_and_can_retry(self):
        p = self.p
        p.board_cfg(0, 1)
        make_spin(os.path.join(self.usb, "part.spin"))
        fid = p.lib.list()[0]["id"]
        p.on_profile.reset_mock()
        p.esp.sent.clear()
        before, rev = copy.deepcopy(p.settings), p.profile_revision()
        with mock.patch.object(server, "save_json", side_effect=OSError("disk full")):
            p.on_esp_event("CFG DIR 1 GEAR 2")
        self.assertEqual((p.settings, p.profile_revision()), (before, rev))
        p.on_profile.assert_not_called()
        self.assertNotIn("MDIR cw", p.esp.sent)
        self.assertIn("MSG " + p.MOTOR_SYNC_ERROR, p.esp.sent)
        self.assertEqual(p.ask(fid), p.MOTOR_SYNC_ERROR)
        p.on_esp_event("CFG DIR 1 GEAR 2")
        p.on_esp_event("CFG DIR 1 GEAR 2")
        self.assertIsNone(p._check(fid)[0])
        self.assertEqual(p.profile()["motor"], {"gear": 2, "direction": "cw_from_top"})
        self.assertEqual(json.loads(rb(p.settings_path)), p.settings)
        p.on_profile.assert_called_once()

    def test_failed_cfg_blocks_web_and_screen_launch_until_the_board_confirms_both_fields(self):
        p = self.p
        p.board_cfg(0, 1)
        make_spin(os.path.join(self.usb, "part.spin"))
        fid = p.lib.list()[0]["id"]
        p.send_list(0)
        with mock.patch.object(server, "save_json", side_effect=OSError("read-only")):
            p.on_esp_event("CFG DIR 1 GEAR 2")
        p.esp.sent.clear()
        with mock.patch.object(threading.Thread, "start") as worker:
            self.refused("printer", 409, "motor_sync", motor_dir="cw_from_top")
            for confirm in (True, False):
                reply = self.refused("print", 200, "motor_sync", id=fid, confirm=confirm)
                self.assertEqual(reply["error"], p.MOTOR_SYNC_ERROR)
            p.on_esp_event(f"RUN {p.list_generation} 0 1 100 0 auto end")
            self.assertIn("GET", p.esp.sent)
            self.assertIn("STATE ERROR " + p.MOTOR_SYNC_ERROR, p.esp.sent)
            self.assertNotIn("MDIR ccw", p.esp.sent)
            p.on_esp_event("CFG DIR 0")
            self.assertEqual(p.start(fid), p.MOTOR_SYNC_ERROR)
            self.assertIsNone(p.job)
            self.assertIsNone(p.request)
            worker.assert_not_called()
        p.on_esp_event("CFG DIR 0 GEAR 1")
        self.assertIsNone(p._check(fid)[0])

    def test_first_and_repeated_cfg_do_not_stop_a_job_actual_changes_do(self):
        p = self.p
        p.state = "wait"
        p.board_cfg(1, 2.5)
        p.board_cfg(1, 2.5)
        self.assertFalse(p.stop_flag.is_set())
        for state, direction, gear in (("wait", 0, 2.5), ("print", 0, 3.0)):
            p.state = state
            p.board_cfg(direction, gear)
            self.assertTrue(p.stop_flag.is_set())
            self.assertIn("мотор", p.stop_reason)
            p.stop_flag.clear()
            p.board_cfg(direction, gear)
            self.assertFalse(p.stop_flag.is_set())

    def test_hardware_change_retires_ask_and_queued_screen_launch(self):
        p = self.p
        p.board_cfg(0, 1)
        self.question()
        p.send_list(0)
        click = time.monotonic()
        event = f"RUN {p.list_generation} 0 1 100 0 auto end"
        p.on_esp_event("CFG DIR 0 GEAR 1.00")
        self.assertEqual(p.request["state"], "waiting_confirm")
        p.on_esp_event("CFG DIR 1 GEAR 1.00")
        self.assertEqual(p.request["state"], "cancelled")
        self.assertIn("ASK END", p.esp.sent)
        with mock.patch.object(threading.Thread, "start") as worker:
            p.esp.on_print_event("GO", click)
            p.esp.on_print_event(event, click)
            worker.assert_not_called()
        self.assertIsNone(p.job)

    def test_projector_refusal_after_commit_is_a_preview_warning(self):
        with mock.patch.object(self.p.proj, "show_image", return_value=False):
            status, reply = self.post("calibration", offset_px=12, vial_px=420, show="vial")
            self.assertEqual((status, reply["ok"]), (200, True))
            self.assertTrue(reply["warning"])
            self.assertEqual(json.loads(rb(self.p.settings_path))["offset_px"], 12)
            self.assertEqual(self.p.pattern, "black")
            self.refused("calibration", 503, "projector", show="vial")
