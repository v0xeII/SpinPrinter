"""Job lifecycle and clock regressions, with no board, projector or serial port."""
import io
import os
import threading
import time
import unittest
from unittest import mock

from test_controller import FakeMpv, Tmp, job_over, make_printer, make_spin, server, spin_meta


class PrintSafety(Tmp):
    def setUp(self):
        super().setUp()
        self.pr, usb = make_printer(self.tmp)
        make_spin(os.path.join(usb, "part.spin"), meta=spin_meta(video_frame0_angle_deg=90))
        self.fid = self.pr.lib.list()[0]["id"]

    def prepare(self):
        # Keep the job queued so that stop and startup can be interleaved deterministically.
        with mock.patch.object(threading.Thread, "start"):
            self.assertIsNone(self.pr.start(self.fid, revs=1))

    def test_expired_confirmation_before_next_idle_poll(self):
        p = self.pr
        self.assertIsNone(p.ask(self.fid))
        p.request["t"] -= p.ASK_TIMEOUT_S
        with mock.patch.object(threading.Thread, "start"):
            p.on_esp_event("GO")
        self.assertEqual(p.request["state"], "expired")
        self.assertIsNone(p.job)
        self.assertIn("ASK END", p.esp.sent)

    def test_failed_worker_does_not_leave_a_permanent_wait(self):
        p = self.pr
        self.assertIsNone(p.ask(self.fid))
        with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("no threads")):
            p.answer(True)
        self.assertFalse(p.busy())
        self.assertEqual(p.request["state"], "error")
        self.assertNotIn("job_seq", p.request)
        self.assertIsNone(p.job)

    def test_stop_before_worker_does_not_start_motor_or_decoder(self):
        p = self.pr
        self.prepare()
        p.stop()
        p._run_angle()
        self.assertNotIn("SPIN 1", p.esp.sent)
        self.assertFalse(any(line.startswith("LOAD ") for line in p.proj.sent))
        self.assertEqual(p.state, "idle")

    def test_missing_loaded_reply_times_out_while_waiting(self):
        p = self.pr
        p.FRAME_TIMEOUT_S = 0.15
        p.proj.load = lambda *a, **k: None
        self.assertIsNone(p.start(self.fid))
        worker = next(t for t in threading.enumerate() if t.name == "printer-job")
        worker.join(1)
        if worker.is_alive():
            p.stop()
            worker.join(2)
        self.assertEqual(p.state, "error")
        self.assertIn("кадр", p.msg.lower())
        self.assertIn("SPIN 0", p.esp.sent)

    def test_previous_decode_is_drained_only_after_black_acknowledged(self):
        proj = self.pr.proj

        def late_reply():
            proj.events.put(("LOADED", "143 1280 800 1 1 1"))
            return True

        proj.image_ready = late_reply
        proj.load("file", 180, 0)
        self.assertEqual(proj.events.get_nowait()[1].split()[0], "180")
        self.assertTrue(proj.events.empty())
        proj.image_ready = lambda: False
        with self.assertRaises(server.PrintError):
            proj.load("next", 120, 0)
        self.assertFalse(any("next" in line for line in proj.sent))

    def test_decoded_frames_are_progress_not_permission_to_start(self):
        p, received = self.pr, threading.Event()
        original_send = p.esp.send

        def partial_load(*args, **kwargs):
            for value in ("240 1200", "120 1200", "invalid", "420 800", "9000 1200"):
                p.proj.events.put(("LOADING", value))

        def send(line):
            if line == "WAIT 0 frames 240":
                received.set()
            return original_send(line)

        p.proj.load, p.esp.send = partial_load, send
        self.assertIsNone(p.start(self.fid))
        try:
            self.assertTrue(received.wait(3))
            panel = p.panel_status()
            self.assertEqual(panel["wait"], (0, "frames"))
            self.assertEqual(panel["job"]["decoded_frames"], 240)
            self.assertEqual(panel["job"]["frames_per_rev"], 1200)
            # Even 100% progress is not a successful LOADED reply.
            p.proj.events.put(("LOADING", "1200 1200"))
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and p.job.get("decoded_frames") != 1200:
                time.sleep(.02)
            self.assertEqual(p.job["decoded_frames"], 1200)
            self.assertEqual(p.state, "wait")
        finally:
            p.stop()
            job_over(p)
        self.assertFalse(any(line.startswith("ARM ") for line in p.proj.sent))
        self.assertEqual(p.state, "idle")

    def test_motor_no_longer_ready_after_dark_wait(self):
        p = self.pr

        def lost_speed(minutes):
            p.esp.query_pos = lambda: (0, 0, False, time.monotonic(), .001)
            p.last_pos = (0, 0, False, 0, time.monotonic())
            return 0

        p.warm.left = lost_speed
        self.assertIsNone(p.start(self.fid))
        self.assertEqual(job_over(p), "error")
        self.assertFalse(any(line.startswith("ARM ") for line in p.proj.sent))
        self.assertIn("SPIN 0", p.esp.sent)

    def test_projector_lost_during_warmup_never_gets_armed(self):
        p = self.pr

        def disconnected(minutes):
            p.warm.connected = False
            return None

        p.warm.left = disconnected
        self.assertIsNone(p.start(self.fid))
        self.assertEqual(job_over(p), "error")
        self.assertFalse(any(line.startswith("ARM ") for line in p.proj.sent))
        self.assertIn("HDMI", p.msg)

    def test_unknown_hdmi_status_still_allows_offline_player(self):
        self.pr.warm.connected = None
        self.assertIsNone(self.pr.start(self.fid))
        self.assertEqual(job_over(self.pr), "done")

    def test_fractional_delay_only_on_paged_lists(self):
        p = self.pr
        p.settings["delay_s"] = 2.7
        for start, expected in ((None, "3"), (0, "2.7")):
            p.esp.sent.clear()
            p.send_list(start)
            self.assertEqual(p.esp.sent[0].split()[4], expected)

    def test_manual_motor_blocks_ask_and_run_until_stopped(self):
        p = self.pr
        self.assertIsNone(p.motor(True, 3))
        self.assertTrue(p.panel_status()["manual_motor"])
        self.assertEqual(p.ask(self.fid), "busy")
        self.assertEqual(p.start(self.fid), "busy")
        p.stop()
        self.assertEqual(p.esp.sent[-1], "SPIN 0")
        p.motor_rpm = 1.0  # one last POS sample can still show the ramp down
        self.assertFalse(p.status()["manual_motor"])
        self.assertIsNone(p.ask(self.fid))
        self.assertEqual(p.motor(True), "busy")
        self.assertTrue(p.cancel_request())
        p.on_esp_event("SPIN 1")
        self.assertEqual(p.start(self.fid), "busy")
        p.on_esp_event("SPIN 0")
        self.assertFalse(p.panel_status()["manual_motor"])

    def test_manual_motor_reports_failed_sends_and_invalid_speeds(self):
        p = self.pr
        for rpm in (float("nan"), 0, .9, 30.1):
            self.assertTrue(p.motor(True, rpm))
        self.assertFalse(p.esp.sent)
        p.esp.send = mock.Mock(return_value=False)
        self.assertTrue(p.motor(True, 3))
        p.esp.send.assert_called_once_with("RPM 3.0000")
        self.assertFalse(p.motor_requested)
        self.assertTrue(p.motor(True))
        p.motor_requested = True
        self.assertTrue(p.stop())
        self.assertTrue(p.motor_requested)

    def test_lost_stop_is_retried_after_angle_timeout_until_zero(self):
        p = self.pr
        p.state, p.motor_rpm = "print", 12
        p._abort_job(server.PrintError("потерян угол"))
        self.assertTrue(p.panel_status()["motor_stopping"])
        self.assertFalse(p.status()["manual_motor"])
        self.assertEqual(p.start(self.fid), "busy")
        self.assertEqual(p.motor(True), "busy")
        p.esp.sent.clear()
        p.esp.query_pos = mock.Mock(side_effect=[None, (123, 12, True), (130, 9, False), (135, 0, False)])
        p._poll_motor()
        self.assertIn("SPIN 0", p.esp.sent)
        p.esp.sent.clear()
        p.on_esp_event("CFG SPIN 1")  # GET after reconnect still reflects the old job
        p._poll_motor()
        self.assertFalse(p.status()["manual_motor"])
        self.assertEqual(p.esp.sent, ["SPIN 0", "STATE ERROR потерян угол"])
        p._poll_motor()
        self.assertTrue(p.status()["motor_stopping"])
        self.assertEqual(p.motor_rpm, 9)
        p._poll_motor()
        self.assertFalse(p.panel_status().get("motor_stopping"))
        self.assertEqual(p.motor_rpm, 0)
        self.assertEqual(p.state, "error")
        self.assertEqual(p.esp.sent.count("STATE ERROR потерян угол"), 1)
        self.assertIsNone(p.ask(self.fid))

    def test_stop_recovers_when_the_port_opens_after_a_failed_write(self):
        p = self.pr
        p.motor_requested = True
        with mock.patch.object(p.esp, "send", return_value=False):
            self.assertTrue(p.stop())
        self.assertTrue(p.controls_busy())
        self.assertTrue(p.motor_requested)
        p.esp.query_pos = mock.Mock(side_effect=[(88, 2, True), (92, 0, False)])
        p._poll_motor()
        self.assertEqual(p.esp.sent, ["SPIN 0"])
        self.assertTrue(p.status()["motor_stopping"])
        p._poll_motor()
        self.assertFalse(p.controls_busy())
        self.assertFalse(p.motor_requested)

    def test_unexpected_continuous_rotation_after_stop_is_not_a_manual_start(self):
        p = self.pr
        p.motor(True)
        p.stop()
        p.esp.sent.clear()
        p.esp.query_pos = mock.Mock(side_effect=[(88, 2, True), (92, 0, False), (96, 3, True)])
        p._poll_motor()
        self.assertEqual(p.esp.sent, ["SPIN 0"])
        self.assertTrue(p.status()["motor_stopping"])
        p._poll_motor()
        p.on_esp_event("SPIN 1")
        p._poll_motor()
        self.assertTrue(p.motor_requested)
        self.assertEqual(p.esp.sent, ["SPIN 0"])

    def test_old_idle_sample_cannot_stop_a_new_command_or_clear_a_later_stop(self):
        p = self.pr
        p.motor(False)

        def start_during_pos():
            self.assertIsNone(p.motor(True))
            return (88, 5, True)

        p.esp.query_pos = start_during_pos
        p._poll_motor()
        self.assertEqual(p.esp.sent[-1], "SPIN 1")
        self.assertTrue(p.motor_requested)

        def stop_during_pos():
            with mock.patch.object(p.esp, "send", return_value=False):
                self.assertTrue(p.motor(False))
            return (92, 0, False)

        p.esp.query_pos = stop_during_pos
        p._poll_motor()
        self.assertTrue(p.status()["motor_stopping"])

    def test_ramp_down_is_not_another_manual_spin(self):
        p = self.pr
        p.motor_rpm = 12
        p.stop()
        p.esp.sent.clear()
        p.esp.query_pos = mock.Mock(side_effect=[(88, 11, False), (92, 0, False)])
        p._poll_motor()
        self.assertFalse(p.status()["manual_motor"])
        self.assertFalse(p.status().get("motor_stopping"))
        p._poll_motor()
        self.assertFalse(p.esp.sent)

    def test_delayed_click_cannot_start_a_replacement_or_survive_reset(self):
        p = self.pr
        self.assertIsNone(p.ask(self.fid, revs=1))
        request = p.request
        self.assertIsNone(p.ask(self.fid, revs=1))
        self.assertIs(request, p.request)
        stamp = request["t"]
        self.assertIsNone(p.ask(self.fid, revs=2))
        with mock.patch.object(threading.Thread, "start"):
            p.esp.on_print_event("GO", stamp)
            self.assertEqual(p.request["state"], "waiting_confirm")
            p.esp.reset_at = p.request["t"] + .01
            p.esp.on_print_event("GO", p.request["t"])
            self.assertIsNone(p.job)
            p.send_list(0)
            p.stop()
            p.esp.on_print_event(f"RUN {p.list_generation} 0 1 100 0 auto end", p.last_stop - .01)
            self.assertIsNone(p.job)

    def test_interrupted_angle_feedback_is_readable_on_the_dial(self):
        p = self.pr
        p.proj.events.put(("ERR", "угол от ESP не приходит 1007 мс: свет выключен"))
        with self.assertRaises(server.PrintError) as fault:
            p._watch_light(dict(revs=1, rpm=3), threading.Event())
        p._abort_job(fault.exception)
        self.assertEqual(p.msg, "ESP32 не передаёт угол колбы")
        self.assertEqual(p.esp.sent[-1], "STATE ERROR " + p.msg)
        reason = "Ошибка\n" + "длинный текст " * 22
        line = server.screen_error(reason)
        self.assertNotIn("\n", line)
        self.assertTrue(line.endswith("…"))
        self.assertLess(len(line.encode()), 159)

    def test_lost_stop_before_the_first_job_position_still_waits_for_the_board(self):
        p = self.pr
        self.prepare()
        p._announce_job(p.job)
        self.assertEqual(p.motor_rpm, 0)
        p._abort_job()
        self.assertEqual(p.start(self.fid), "busy")
        p.esp.query_pos = mock.Mock(side_effect=[(88, 2, False), (92, 0, False)])
        p._poll_motor()
        self.assertEqual(p.esp.sent[-2:], ["SPIN 0", "STATE IDLE"])
        p._poll_motor()
        self.assertFalse(p.controls_busy())

    def test_reset_during_projection_cannot_report_success(self):
        p = self.pr
        p.proj.events.put(("DONE", "600 0 5 5 5.0 1.0"))
        p.esp.reset_at = 10.1
        with self.assertRaisesRegex(server.PrintError, "Плата"):
            p._watch_light(dict(revs=1, rpm=3, started_at=10), threading.Event())
        self.assertNotIn("PROG 100 0", p.esp.sent)

    def test_api_does_not_round_invalid_turns_into_a_different_print(self):
        p = self.pr
        handler = server.Handler.__new__(server.Handler)
        handler.app = mock.Mock(printer=p, lib=p.lib)
        handler._json = mock.Mock()
        for path in ("/api/plan", "/api/print"):
            handler.path = path
            for turns in (0, -4, 1.9, server.MAX_TURNS + 1):
                handler._body = lambda: dict(id=self.fid, revs=turns)
                with self.subTest(path=path, turns=turns), mock.patch.object(threading.Thread, "start"):
                    with self.assertRaises(server.BadRequest):
                        handler._post()
        self.assertIsNone(p.job)

    def test_first_position_alone_does_not_establish_direction(self):
        p = self.pr
        samples = iter((0, -1, -2, -3))
        p.esp.query_pos = lambda: (next(samples, -4), p.esp.rpm, True, time.monotonic(), 0)
        # A long first USB reply can leave just one sample when spin_left runs.
        original = p.proj.angle

        def delayed(*args):
            original(*args)
            if args[0] == 0:
                time.sleep(.15)

        p.proj.angle = delayed
        self.assertIsNone(p.start(self.fid))
        self.assertEqual(job_over(p), "done")
        before_arm = p.proj.sent[:p.proj.sent.index("ARM 5")]
        self.assertTrue(any(line.startswith("A -") for line in before_arm))

    def test_lost_angle_write_does_not_authorize_light(self):
        p = self.pr
        real = p.proj.send
        p.proj.send = lambda line: not line.startswith("A ") and real(line)
        self.assertIsNone(p.start(self.fid))
        self.assertEqual(job_over(p), "error")
        self.assertFalse(any(line.startswith("ARM ") for line in p.proj.sent))

    def test_rejected_reverse_or_speed_never_starts_motor(self):
        p = self.pr
        for device, prefix in ((p.proj, "REVERSE"), (p.esp, "RPM")):
            p.esp.sent.clear()
            real = device.send
            with mock.patch.object(device, "send", lambda line: not line.startswith(prefix) and real(line)):
                self.assertIsNone(p.start(self.fid))
                self.assertEqual(job_over(p), "error")
            self.assertNotIn("SPIN 1", p.esp.sent)

    def test_failed_motor_stop_does_not_claim_success(self):
        p = self.pr
        real = p.esp.send
        p.esp.send = lambda line: real(line) and line != "SPIN 0"
        self.assertIsNone(p.start(self.fid))
        self.assertEqual(job_over(p), "error")
        self.assertNotIn("STATE DONE 1", p.esp.sent)
        self.assertFalse(p.history)
        self.assertIn("мотор", p.msg.lower())

    def test_black_failure_does_not_skip_motor_stop(self):
        p = self.pr
        self.prepare()
        p.proj.black = mock.Mock(side_effect=OSError("lost projector"))
        p._run_angle()
        self.assertIn("SPIN 0", p.esp.sent)
        self.assertEqual(p.state, "error")

    def test_hdmi_rate_drops_during_warmup(self):
        p = self.pr

        def low_refresh(minutes):
            p.proj.hz = 24
            return 0

        p.warm.left = low_refresh
        self.assertIsNone(p.start(self.fid))
        self.assertEqual(job_over(p), "error")
        self.assertNotIn("ARM 5", p.proj.sent)
        self.assertIn("HDMI", p.msg)

    def test_malformed_player_stats_do_not_kill_the_reader(self):
        player = self.pr.proj
        stream = io.StringIO("STAT bad data\nSTAT 0 0 0 1 nan\nSTAT 90 600 0 1 0\n")
        old = mock.Mock(stdout=stream, wait=lambda: 1)
        player.proc, player.lock = object(), threading.Lock()
        with mock.patch.object(server.time, "sleep"):
            server.AngleProjector._read(player, old, threading.Event())
        self.assertEqual(player.stat, [90, 600, 0, 1, 0])
        self.assertEqual(player.events.get_nowait()[0], "ERR")

    def test_history_failure_does_not_publish_a_success(self):
        p = self.pr
        with mock.patch.object(p, "save_history", side_effect=OSError("disk full")):
            self.assertIsNone(p.start(self.fid))
            self.assertEqual(job_over(p), "error")
        self.assertFalse(p.history)
        self.assertFalse(any(line.startswith("STATE DONE") for line in p.esp.sent))

    def test_done_with_incomplete_metrics_never_claims_full_progress(self):
        p = self.pr
        for reply in ("0 0 0", "1200 0 0 1 nan 0", "-1 0 0 1 1 0"):
            with self.subTest(reply=reply):
                p.proj.events.put(("DONE", reply))
                with self.assertRaises(server.PrintError):
                    p._watch_light(dict(revs=1, rpm=3), threading.Event())
                self.assertNotIn("PROG 100 0", p.esp.sent)

    def test_stream_of_identical_positions_does_not_keep_light_on_forever(self):
        p = self.pr
        p.last_pos = (0, 3, True, 0, 12.1)
        p.proj.stat = [5., 100, 0, .01, 0]
        with mock.patch.object(p, "_proj_event", return_value=("STAT", "5 100 0 0.01 0")), \
                mock.patch.object(server.time, "monotonic", side_effect=[10.0, 10.01, 12.1]):
            with self.assertRaisesRegex(server.PrintError, "угол"):
                p._watch_light(dict(revs=1, rpm=3), threading.Event())

    def test_phase_is_used_on_every_mpv_speed_correction(self):
        p = self.pr
        p.proj = FakeMpv()
        p.proj.get = lambda key: 0
        p.esp.query_pos = lambda: (90, 3, True, time.monotonic(), .001)
        job = dict(revs=1, rev_s=20, rpm=3, phase=90, angle0=90)
        with mock.patch.object(server.time, "monotonic", return_value=10), \
                mock.patch.object(server.time, "sleep", side_effect=lambda _: p.stop_flag.set()):
            with self.assertRaises(InterruptedError):
                p._expose(job, 0)
        self.assertLess(p.sync_ms, 1)
        self.assertFalse(any(line.startswith("RPM ") for line in p.esp.sent))

    def test_mpv_inverted_step_counter_completes_at_negative_angle(self):
        p = self.pr
        p.proj, p.angle_mode = FakeMpv(), False
        p.proj.get = lambda key: 0
        p.proj.play_loop = lambda *args: {"error": "success"}
        p.board_cfg(1)
        self.prepare()

        # Bound the simulated motor readings, not time.sleep: ffmpeg can sleep
        # while preparing the thumbnail before the motor has even started.
        end_of_turn = iter([-450])

        def pos():
            synced = any(line.startswith("SETANGLE ") for line in p.esp.sent)
            angle = next(end_of_turn) if synced else 0
            return angle, p.job["rpm"], True, time.monotonic(), .001

        p.esp.query_pos = pos
        p._run()
        self.assertIn("SETANGLE -90.0000", p.esp.sent)
        self.assertEqual(p.state, "done", p.msg)
        self.assertEqual(p.motor_angle, -450)
        self.assertIn("PROG 100 0", p.esp.sent)


class Telemetry(unittest.TestCase):
    def test_pos_requires_a_complete_finite_sample(self):
        esp = server.Esp.__new__(server.Esp)
        esp.pos_cv, esp.pos = threading.Condition(), None
        for sample in ("nan 3 1", "5 inf 1", "-inf 3 1", "5 3 1 garbage", "5 3 2", "5 -3 1"):
            with self.subTest(sample=sample):
                esp.on_line("POS " + sample)
                self.assertIsNone(esp.pos)
                esp.pos = None
        esp.on_line("POS -1000.0000 3.0000 1")
        self.assertEqual(esp.pos[:3], (-1000, 3, True))
