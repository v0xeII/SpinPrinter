"""Screen commands crossing a web request, a slow USB read or a failed SD write."""
import json
import os
import queue
import threading
import time
import unittest
from unittest import mock

from test_controller import Tmp, make_printer, make_spin, server, spin_meta


class ScreenEvents(Tmp):
    def setUp(self):
        super().setUp()
        self.p, usb = make_printer(self.tmp)
        make_spin(os.path.join(usb, "part.spin"), meta=spin_meta(video_frame0_angle_deg=90))
        self.fid = self.p.lib.list()[0]["id"]
        self.p.send_shape = mock.Mock()
        # Keep a successful start in 'wait' without launching the job worker.
        self.start_thread = threading.Thread.start
        patch = mock.patch.object(threading.Thread, "start")
        self.worker = patch.start()
        self.addCleanup(patch.stop)

    def page(self):
        self.p.send_list(0)
        return f"RUN {self.p.list_generation} 0 1 100 0 auto end"

    def test_incomplete_screen_question_never_authorizes_a_print(self):
        p = self.p
        p.ask_warnings = mock.Mock(return_value=["Проверьте колбу"])
        for resend in (False, True):
            for fail_prefix in ("ASK ", "ASKW "):
                with self.subTest(resend=resend, fail_prefix=fail_prefix):
                    if resend:
                        self.assertIsNone(p.ask(self.fid))
                    send = p.esp.send

                    def interrupt(line):
                        if line.startswith(fail_prefix) and line != "ASK END":
                            return False
                        return send(line)

                    p.esp.sent.clear()
                    with mock.patch.object(p.esp, "send", side_effect=interrupt):
                        if resend:
                            p.ask_again()
                        else:
                            self.assertEqual(p.ask(self.fid), p.NO_SCREEN)
                    self.assertEqual(p.request_view()["state"], "error")
                    self.assertEqual(p.esp.sent[-1], "ASK END")
                    p.on_esp_event("GO")
                    self.assertIsNone(p.job)
                    self.worker.assert_not_called()

    @mock.patch.object(server.time, "monotonic", new=lambda: 60.)
    def test_expired_screen_commands_cannot_start(self):
        p = self.p
        # A freshly started VM can have less than 15 s uptime. The click is
        # old, but must still be newer than the zero stop/reset timestamps.
        stamp = time.monotonic() - 15
        p.esp.on_print_event(self.page(), stamp)
        p.send_list()
        for event in ("PRINT 0 1 0 0", "PRINT_JOB 0 1 0 0", "PRINT_RPM 0 1 0 0 1.5"):
            p.esp.on_print_event(event, stamp)
        self.assertIsNone(p.ask(self.fid))
        p.request["t"] = stamp - 1
        p.esp.on_print_event("GO", stamp)
        self.assertEqual(p.request["state"], "expired")
        self.assertEqual(p.esp.sent[-1], "ASK END")
        self.assertIsNone(p.job)
        self.worker.assert_not_called()

    def test_click_can_expire_during_file_check_or_settings_write(self):
        p = self.p
        defaults = dict(p.settings)
        for method in ("_check", "save_settings"):
            run = self.page()
            check = getattr(p, method)
            now = time.monotonic()

            def slow(*args, **kwargs):
                result = check(*args, **kwargs)
                clock.return_value = now + 11
                return result

            with self.subTest(method=method), mock.patch.object(server.time, "monotonic", return_value=now) as clock, \
                    mock.patch.object(p, method, side_effect=slow):
                p.esp.sent.clear()
                p.esp.on_print_event(run, now)
                self.assertIsNone(p.job)
                self.assertEqual(p.settings, defaults)
                self.assertFalse(p.esp.sent)
                self.worker.assert_not_called()
        # A fresh click on the same setup works and consumes the page.
        p.esp.on_print_event(run, time.monotonic())
        self.worker.assert_called_once()
        self.assertEqual(p.state, "wait")
        self.assertFalse(p.list_selection)

    def test_stop_during_usb_check_cancels_before_spawning_a_worker(self):
        p = self.p
        run = self.page()
        lock, check = p.lock, p._check
        blocked = threading.Event()
        stopper = threading.Thread(target=p.stop)

        class Gate:
            def __enter__(self):
                if threading.current_thread() is stopper:
                    blocked.set()
                return lock.__enter__()

            def __exit__(self, *args):
                return lock.__exit__(*args)

        def slow_check(*args):
            result = check(*args)
            self.start_thread(stopper)
            self.assertTrue(blocked.wait(2))
            return result

        with mock.patch.object(p, "lock", Gate()), mock.patch.object(p, "_check", side_effect=slow_check):
            p.esp.on_print_event(run, time.monotonic())
            stopper.join(2)
        self.assertTrue(p.stop_flag.is_set())
        self.assertIsNone(p.job)
        self.worker.assert_not_called()

    def test_interrupted_confirmation_is_cancelled_instead_of_expired(self):
        p = self.p
        self.assertIsNone(p.ask(self.fid))
        check = p._check

        def cancel(*args):
            result = check(*args)
            p.stop()
            return result

        with mock.patch.object(p, "_check", side_effect=cancel):
            p.esp.on_print_event("GO", time.monotonic())
        self.assertEqual(p.request_view()["state"], "cancelled")
        self.assertEqual(p.esp.sent[-1], "ASK END")
        self.worker.assert_not_called()

    def test_late_start_never_covers_the_live_stop_screen(self):
        p = self.p
        run = self.page()
        self.assertIsNone(p.start(self.fid, revs=1))
        p.esp.sent.clear()
        for state in ("wait", "print"):
            p.state = state
            for event in (run, "PRINT_JOB 0 1 0 0", "PRINT_RPM 0 1 0 0 1.5"):
                p.on_esp_event(event)
                p.esp.on_print_event(event, time.monotonic())
        self.assertFalse(p.esp.sent)
        self.worker.assert_called_once()

    def test_queued_launch_cannot_run_after_a_short_web_job(self):
        p = self.p
        for terminal in ("done", "stopped", "error"):
            with self.subTest(terminal=terminal):
                run = self.page()
                before = time.monotonic()
                self.assertIsNone(p.start(self.fid, revs=1))
                during = time.monotonic()
                count = p.job_seq
                if terminal == "done":
                    p._finish(dict(n=count, id=self.fid))
                else:
                    p._abort_job("error" if terminal == "error" else None)
                p.esp.sent.clear()
                p.esp.on_print_event(run, before)
                p.esp.on_print_event(run, during)
                self.assertEqual(p.job_seq, count)
                self.assertFalse(p.esp.sent)
                # The cutoff belongs to the old job. Do not delay a fresh start.
                p.esp.on_print_event(self.page(), time.monotonic())
                self.assertEqual(p.job_seq, count + 1)
                p._abort_job()

    def test_legacy_feedback_waiting_in_queue_cannot_rate_a_newer_job(self):
        p = self.p
        p.esp.events = queue.Queue()
        server.Esp._handle(p.esp, "EV RESULT under")
        self.assertIsNone(p.start(self.fid, revs=1))
        p._finish(dict(n=1, id=self.fid, result=None))
        event = p.esp.events.get_nowait()
        self.assertIsInstance(event, tuple)
        p.esp.on_print_event(*event)
        self.assertIsNone(p.history[-1]["result"])
        self.assertEqual(p.settings["factor"], 1)
        server.Esp._handle(p.esp, "EV RESULT ok")
        p.esp.on_print_event(*p.esp.events.get_nowait())
        self.assertEqual(p.history[-1]["result"], "ok")

    def test_old_local_start_cannot_replace_new_web_confirmation(self):
        p = self.p
        run = self.page()
        stamp = time.monotonic()
        self.assertIsNone(p.ask(self.fid, revs=2))
        p.esp.sent.clear()
        p.esp.on_print_event(run, stamp)
        self.assertEqual(p.request["state"], "waiting_confirm")
        self.assertFalse(p.esp.sent)
        self.worker.assert_not_called()
        p.esp.on_print_event("GO", time.monotonic())
        self.assertEqual(p.request["state"], "started")
        self.assertEqual(p.job["revs"], 2)

    def test_confirmation_during_thumbnail_preparation_belongs_to_previous_prompt(self):
        p = self.p
        self.assertIsNone(p.ask(self.fid, revs=1))
        old_clicks = []
        p.send_shape.side_effect = lambda fid: old_clicks.append(time.monotonic())
        self.assertIsNone(p.ask(self.fid, revs=2))
        for event in ("GO", "NO"):
            p.esp.on_print_event(event, old_clicks[0])
            self.assertEqual(p.request["state"], "waiting_confirm")
        self.worker.assert_not_called()
        p.esp.on_print_event("GO", time.monotonic())
        self.assertEqual(p.job["revs"], 2)

    def test_slow_shape_cannot_start_motor_after_screen_timeout(self):
        p = self.p
        now = time.monotonic()
        p.esp.on_print_event(self.page(), now)
        p.esp.sent.clear()
        with mock.patch.object(server.time, "monotonic", return_value=now + 11):
            with self.assertRaises(InterruptedError):
                p._announce_job(p.job)
        self.assertNotIn("SPIN 1", p.esp.sent)

    def test_restart_between_history_and_counter_writes_keeps_numbers_unique(self):
        p = self.p
        self.assertIsNone(p.start(self.fid, revs=1))
        p._finish(p.history_entry(p.job, "angle"))
        # Lose power before the job worker saves the updated counter in its finally block.
        q = server.Printer(p.esp, p.proj, p.lib, p.data, p.pw, p.ph, p.warm)
        self.assertIsNone(q.start(self.fid, revs=1))
        q._finish(q.history_entry(q.job, "angle"))
        self.assertEqual([entry["n"] for entry in q.history], [1, 2])
        q.on_esp_event("RESULT under 1")
        self.assertIsNone(q.history[-1]["result"])
        self.assertEqual(q.settings["factor"], 1)

    def test_result_write_failure_keeps_one_retry_for_either_correction(self):
        p = self.p
        for rid in (None, "clear"):
            for method in ("save_history", "save_settings"):
                with self.subTest(resin=rid, method=method):
                    entry = dict(n=len(p.history) + 1, id=self.fid, result=None, resin_id=rid)
                    p.save_history(entry)
                    before = p.resin_factor(entry) if rid else p.settings["factor"]
                    p.esp.sent.clear()
                    with mock.patch.object(p, method, side_effect=OSError("disk full")):
                        self.assertIsNone(p.result("under", entry["n"]))
                    self.assertFalse(p.esp.sent)
                    self.assertIsNone(p.history[-1]["result"])
                    with open(p.history_path, encoding="utf-8") as f:
                        self.assertIsNone(json.load(f)[-1]["result"])
                    with open(p.settings_path, encoding="utf-8") as f:
                        settings = json.load(f)
                    self.assertEqual(settings.get("resin_factors", {}).get(rid, 1) if rid else settings["factor"], before)
                    self.assertIsNotNone(p.result("under", entry["n"]))
                    self.assertIsNone(p.result("under", entry["n"]))
                    self.assertEqual(p.resin_factor(entry) if rid else p.settings["factor"], round(before * 1.05, 4))

    def test_feedback_distinguishes_storage_errors_from_a_second_vote(self):
        p = self.p
        p.save_history(dict(n=1, id=self.fid, result=None))

        def submit(verdict, number=1):
            handler = object.__new__(server.Handler)
            handler.app = mock.Mock(printer=p)
            handler.path = "/api/result"
            handler._body = lambda: {"result": verdict, "n": number}
            handler._json = lambda data: data
            return handler._post()

        self.assertEqual(submit("under", 2)["code"], "stale")
        self.assertEqual(submit("wrong")["code"], "invalid")
        with mock.patch.object(p, "state", "print"):
            self.assertEqual(submit("over")["code"], "busy")
        with mock.patch.object(p, "save_history", side_effect=OSError("disk full")):
            self.assertEqual(submit("under"), dict(ok=False, factor_pct=None, code="store"))
            for event, reply in (("RESULT under", "MSG Оценка не сохранена"), ("RESULT under 1", "RESULT ERROR")):
                p.esp.sent.clear()
                p.on_esp_event(event)
                self.assertEqual(p.esp.sent, [reply])
        self.assertEqual(submit("ok"), dict(ok=True, factor_pct=0.0, base_pct=100, effective_pct=100))
        self.assertEqual(submit("over")["code"], "already")
        self.assertEqual(p.settings["factor"], 1)

    def test_one_bad_record_cannot_break_the_entire_recent_page(self):
        p = self.p
        entry = dict(n=1, id=self.fid, rpm=1.5, revs=6.0, factor=1.0, delay_s=3.5, time_s=240)
        p.history = [entry, dict(entry, revs=2.5), dict(entry, delay_s=601), dict(entry, factor=30),
                     dict(entry, rpm="slow"), dict(entry, n=2, revs=3)]
        p.send_list(recent=True)
        rows = [line.split() for line in p.esp.sent if line.startswith("FL REC ")]
        self.assertEqual([(r[2], r[3], r[6]) for r in rows], [("0", "2", "3"), ("1", "1", "6")])
        self.assertTrue(p.esp.sent[0].startswith("FL BEGIN 2 "))


if __name__ == "__main__":
    unittest.main()
