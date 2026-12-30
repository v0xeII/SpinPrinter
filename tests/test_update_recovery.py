"""Firmware and controller update failures. No serial port, esptool, network or systemd."""
import hashlib
import os
import threading
from unittest import mock

from test_controller import Tmp, fake_firmware, make_printer, rb, server, wb


STANDARD = "5,6,7,8,9,-1,1,40,0,0,1,0,1,3,0,0,0,4,10,21"
RIBBON = "9,8,6,7,5,-1,1,40,0,0,1,2,3,4,0,0,0,0,10,21"


class UpdateRecovery(Tmp):
    def setUp(self):
        super().setUp()
        # These fixtures exercise upgrades from the last 0.8 controller.
        installed = mock.patch.object(server, "VERSION", "0.8.15")
        installed.start()
        self.addCleanup(installed.stop)
        self.p, self.stick = make_printer(self.tmp)
        self.esp = self.p.esp
        self.esp.version, self.esp.pins, self.esp.nvs = server.VERSION, STANDARD, True
        self.esp.pause = mock.Mock(return_value="old-port")
        self.esp.resume = mock.Mock()
        self.p.BOARD_BOOT_S = 0
        self.flash = mock.Mock(return_value=(True, "ok"))
        self.run = mock.Mock()
        self.path_fw = os.path.join(self.stick, "firmware.bin")
        for patch in (mock.patch.object(server.time, "sleep"),
                      mock.patch.object(server.subprocess, "run", side_effect=AssertionError("unexpected command")),
                      mock.patch.object(server, "download", side_effect=AssertionError("unexpected download")),
                      mock.patch.object(server, "latest_release", side_effect=AssertionError("unexpected request"))):
            patch.start()
            self.addCleanup(patch.stop)

    def offer(self, pins=STANDARD, build="local"):
        fake_firmware(self.path_fw, "0.9.0", pins=pins, build=build)
        self.p.refresh_firmware()

    def pi_only(self):
        self.esp.version = "0.9.1"
        self.p.check_updates(latest=lambda: "v0.9.0")
        self.assertEqual(self.p.upd_state["state"], "available")

    def test_removed_or_replaced_stick_never_reaches_writer(self):
        for change in ("unplug", "profile", "truncate", "same version"):
            with self.subTest(change=change):
                self.offer()
                if change == "unplug":
                    os.unlink(self.path_fw)
                elif change == "profile":
                    fake_firmware(self.path_fw, "0.9.0", pins=RIBBON, build="profile")
                elif change == "truncate":
                    wb(self.path_fw, rb(self.path_fw)[:server.APP_OFFSET + 140])
                else:
                    # Preserve every parsed field, including the version, size and pin map.
                    changed = bytearray(rb(self.path_fw).replace(b"SPINPINS %s nvs", b"SPINPINS %s mem"))
                    end = server.APP_OFFSET + self.p.fw_offer["app_len"]
                    changed[end - 32:end] = hashlib.sha256(changed[server.APP_OFFSET:end - 32]).digest()
                    wb(self.path_fw, changed)
                    self.assertIsNotNone(server.firmware_info(self.path_fw, "usb"))
                self.assertFalse(self.p.firmware_update(flash=self.flash))
                self.flash.assert_not_called()
                self.assertFalse(self.p.controls_busy())
                self.assertIsNone(self.p.fw_offer)

    def test_new_board_requires_matching_wiring_even_with_same_version(self):
        self.offer()
        self.esp.pins = RIBBON
        self.assertFalse(self.p.firmware_update(flash=self.flash))
        self.flash.assert_not_called()
        self.offer(build="release")
        self.esp.nvs = False
        self.assertFalse(self.p.firmware_update(flash=self.flash))
        self.flash.assert_not_called()

    def test_explicit_profiles_and_incomplete_apps_are_not_offered(self):
        self.offer(build="profile")
        self.assertIsNone(self.p.fw_offer)
        self.offer()
        data = rb(self.path_fw)
        wb(self.path_fw, data[:-4097])  # metadata is present, final byte of app is not
        self.p.refresh_firmware()
        self.assertIsNone(self.p.fw_offer)

    def test_only_versions_the_usb_reader_can_confirm_are_offered(self):
        for version in ("0.9.0-dev", "0.9 beta", "0.9.", "8"):
            with self.subTest(version=version):
                fake_firmware(self.path_fw, version, pins=STANDARD)
                self.p.refresh_firmware()
                self.assertEqual(bool(self.p.fw_offer), bool(server.PONG_RE.fullmatch(server.USB_PONG + version)))

    def test_release_cannot_rely_on_an_unsaved_map_even_if_defaults_match(self):
        self.esp.nvs = False
        self.offer(build="release")
        self.assertIsNone(self.p.fw_offer)
        self.offer(build="local")
        self.assertIsNotNone(self.p.fw_offer)
        self.esp.version = "0.8.4"  # legacy pins without NVS
        self.offer(build="release")
        self.assertIsNotNone(self.p.fw_offer)
        self.offer(pins=RIBBON, build="release")
        self.assertIsNone(self.p.fw_offer)

    def test_checked_image_changes_after_the_serial_pause(self):
        self.offer()
        fw = self.p.fw_offer
        for data in (rb(self.path_fw).replace(b"0.9.0", b"0.9.1"), b""):
            wb(self.path_fw, data)
            with mock.patch.object(server, "esptool_cmd", return_value=["dummy"]):
                self.assertFalse(server.flash_firmware(fw, "mock", run=self.run)[0])
            self.run.assert_not_called()

    def test_bad_app_digest_is_never_offered_even_with_valid_metadata(self):
        for merged in (False, True):
            with self.subTest(merged=merged):
                app = fake_firmware(self.path_fw, "0.9.0", pins=STANDARD, merged=merged)
                self.assertIsNotNone(server.firmware_info(self.path_fw, "usb"))
                data = bytearray(rb(self.path_fw))
                offset = server.APP_OFFSET if merged else 0
                data[offset + len(app) - 1] ^= 1
                wb(self.path_fw, data)
                self.p.refresh_firmware()
                self.assertIsNone(self.p.fw_offer)
                self.assertFalse(self.p.firmware_update(flash=self.flash))
                self.flash.assert_not_called()
                # Older apps with no appended digest still have their original length.
                data[offset + 23] = 0
                del data[offset + len(app) - 32:offset + len(app)]
                wb(self.path_fw, data)
                self.assertEqual(server.firmware_info(self.path_fw, "usb")["app_len"], len(app) - 32)

    def test_writer_timeout_never_repeats_a_possibly_completed_write(self):
        self.offer()
        self.run.side_effect = server.subprocess.TimeoutExpired("writer", 240)
        with mock.patch.object(server, "esptool_cmd", return_value=["dummy"]):
            self.assertFalse(server.flash_firmware(self.p.fw_offer, "mock", run=self.run)[0])
        self.run.assert_called_once()
        self.assertFalse(os.path.exists(self.run.call_args.args[0][-1]))

    def test_flash_exception_or_pause_timeout_always_unblocks_both_sides(self):
        for fail in ("pause", "timeout", "write"):
            with self.subTest(fail=fail):
                self.offer()
                self.esp.sent.clear()
                self.esp.pause.side_effect = OSError("port gone") if fail == "pause" else None
                self.esp.pause.return_value = None if fail == "timeout" else "mock"
                self.flash.side_effect = FileNotFoundError("unplugged")
                self.esp.resume.reset_mock()
                self.assertFalse(self.p.firmware_update(flash=self.flash))
                self.esp.resume.assert_called_once_with()
                self.assertEqual(self.p.fw_state["state"], "error")
                self.assertIn("FWUP END", self.esp.sent)
                self.assertFalse(self.p.controls_busy())
        self.assertEqual(self.flash.call_count, 1)

    def test_writer_success_alone_does_not_confirm_a_reboot(self):
        for state in ("old version", "wrong pins", "offline"):
            with self.subTest(state=state):
                self.esp.connected, self.esp.pins, self.esp.version = True, STANDARD, server.VERSION
                self.offer()
                def resume():
                    if state == "wrong pins":
                        self.esp.version, self.esp.pins = "0.9.0", RIBBON
                    if state == "offline":
                        self.esp.connected = False
                self.esp.resume.side_effect = resume
                self.assertFalse(self.p.firmware_update(flash=self.flash))
                self.assertEqual(self.p.fw_state["state"], "error")
                self.assertFalse(self.p.firmware_update(flash=self.flash))
        self.assertEqual(self.flash.call_count, 3)
        self.assertFalse(any("установлена" in s for s in self.esp.sent))

    def test_delayed_new_port_and_pins_confirm_release_on_ribbon(self):
        self.esp.pins = RIBBON
        self.offer(build="release")
        self.p.BOARD_BOOT_S = 25
        elapsed = 0
        def resume():
            self.esp.connected, self.esp.pins = False, None
        def advance(delta):
            nonlocal elapsed
            elapsed += delta
            if elapsed >= 12:
                self.esp.connected, self.esp.port, self.esp.version = True, "new-port", "0.9.0"
            if elapsed >= 14 and "PINS" in self.esp.sent:
                self.esp.pins = RIBBON
        self.esp.resume.side_effect = resume
        with mock.patch.object(server.time, "monotonic", side_effect=lambda: elapsed):
            server.time.sleep.side_effect = advance
            self.assertTrue(self.p.firmware_update(flash=self.flash))
        self.assertGreaterEqual(elapsed, 14)
        self.assertEqual(self.p.fw_state, {"state": "ok", "msg": "0.9.0"})
        self.flash.assert_called_once()

    def test_busy_or_unconfirmed_printer_declines_both_installers(self):
        for field, value in (("request", {"state": "waiting_confirm"}), ("fit_owner", "web"),
                             ("motor_requested", True), ("motor_rpm", 1.0), ("pattern", "white"),
                             ("state", "wait"), ("state", "print"), ("wifi_busy", True), ("optics", "focus")):
            with self.subTest(field=field):
                self.pi_only()
                self.offer()
                with mock.patch.object(self.p, field, value):
                    self.p.firmware_update(flash=self.flash)
                    self.p.run_update(flash=self.flash, run=self.run, watch=False)
                self.flash.assert_not_called()
                self.run.assert_not_called()

    def test_serial_port_must_be_released(self):
        esp = server.Esp.__new__(server.Esp)
        esp.port, esp.ser, esp.connected = "busy", object(), True
        esp.paused = threading.Event()
        self.assertFalse(esp.pause(timeout=0))

    def test_last_motor_sample_before_pausing_must_be_stopped(self):
        self.offer()
        self.esp.rpm = 3.5  # idle poll still reports zero
        self.assertFalse(self.p.firmware_update(flash=self.flash))
        self.esp.pause.assert_not_called()
        self.flash.assert_not_called()
        self.assertIn("FWUP END", self.esp.sent)

    def test_board_change_discards_confirmation_for_both_installers(self):
        self.pi_only()
        self.offer()
        self.esp.reset_at = 1
        self.assertIsNone(self.p.firmware_view()["offer"])
        self.assertIsNone(self.p.update_view()["available"])
        self.p.board_hello()
        self.assertIn("UPD IDLE", self.esp.sent)
        self.assertIn("FW -", self.esp.sent)
        self.p.run_update(flash=self.flash, run=self.run, watch=False)
        self.p.firmware_update(flash=self.flash)
        self.run.assert_not_called()
        self.flash.assert_not_called()

    def test_board_change_during_download_invalidates_the_result(self):
        def fetch(url, dst):
            fake_firmware(dst, "0.9.0", pins=STANDARD, build="release")
            self.esp.reset_at = 1
        self.p.check_updates(latest=lambda: "v0.9.0", fetch=fetch)
        self.assertIsNone(self.p.update_view()["available"])
        self.assertEqual(self.p.upd_state["state"], "error")

    def test_greeting_does_not_cancel_live_activities(self):
        self.pi_only()
        for state in ("checking", "available", "updating"):
            self.esp.sent.clear()
            with mock.patch.object(self.p, "upd_state", {"state": state, "msg": ""}):
                self.p.board_hello()
                self.assertNotIn("UPD IDLE", self.esp.sent)
                self.assertEqual("UPD RUN pi" in self.esp.sent, state == "updating")
        with mock.patch.object(self.p, "fw_state", {"state": "flashing", "msg": ""}):
            self.esp.sent.clear()
            self.p.board_hello()
            self.assertFalse(any(s.startswith("UPD ") for s in self.esp.sent))

    def test_stale_offer_after_failed_check_and_after_no_update(self):
        self.pi_only()
        self.p.check_updates(latest=mock.Mock(side_effect=OSError("offline")))
        self.assertIsNone(self.p.update_view()["available"])
        self.p.run_update(flash=self.flash, run=self.run, watch=False)
        self.run.assert_not_called()
        self.p.check_updates(latest=lambda: "v" + server.VERSION)
        self.assertIsNone(self.p.update_view()["available"])

    def test_rejected_check_cannot_leave_an_old_update_armed(self):
        self.pi_only()
        with mock.patch.object(self.p, "motor_requested", True):
            self.p.check_updates(latest=lambda: self.fail("check ran while busy"))
        self.assertIsNone(self.p.update_view()["available"])
        self.p.run_update(run=self.run, watch=False)
        self.run.assert_not_called()

    def test_no_worker_for_a_check_clears_the_offer_but_not_an_installation(self):
        self.pi_only()
        with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("no worker")):
            self.p.on_esp_event("UPDCHECK")
            self.assertIsNone(self.p.update_view()["available"])
            self.assertTrue(self.esp.sent[-1].startswith("UPD ERR "))
            self.esp.sent.clear()
            with mock.patch.object(self.p, "upd_state", {"state": "updating", "msg": "0.9.0"}):
                self.p.on_esp_event("UPDCHECK")
                self.assertEqual(self.p.upd_state["state"], "updating")
                self.assertEqual(self.esp.sent, [])

    def test_invalid_firmware_does_not_silently_change_the_release(self):
        for version in ("0.8.12", "0.9.0"):
            def fetch(url, dst):
                fake_firmware(dst, version, pins=STANDARD, build="release")
                if version == "0.9.0":
                    wb(dst, rb(dst)[:-4097])
            self.p.check_updates(latest=lambda: "v0.9.0", fetch=fetch)
            self.assertIsNone(self.p.update_view()["available"])
            self.assertEqual(self.p.upd_state["state"], "error")

    def test_cache_with_another_version_must_be_replaced_before_offering(self):
        path = os.path.join(self.p.data, "fw", "firmware-v0.9.0-merged.bin")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fake_firmware(path, "0.8.12", pins=STANDARD, build="release")
        def fetch(url, dst):
            fake_firmware(dst, "0.9.0", pins=STANDARD, build="release")
        request = mock.Mock(side_effect=fetch)
        self.p.check_updates(latest=lambda: "v0.9.0", fetch=request)
        request.assert_called_once_with(server.release_firmware_url("v0.9.0"), path)
        self.assertEqual(self.p.update["fw"]["version"], "0.9.0")

    def test_update_guard_is_symmetric_and_preserves_cancel(self):
        for prop, status in (("fw_state", "flashing"), ("upd_state", "updating")):
            self.offer()
            with mock.patch.object(self.p, prop, {"state": status, "msg": ""}):
                latest = mock.Mock(return_value="v" + server.VERSION)
                self.p.check_updates(latest=latest)
                self.p.firmware_update(flash=self.flash)
                latest.assert_not_called()
                self.flash.assert_not_called()
                self.assertTrue(self.p.controls_busy())
                self.assertEqual(self.p.start("missing"), "busy")
                self.assertEqual(self.p.ask("missing"), "busy")
                self.assertEqual(self.p.motor(True), "busy")
                self.assertEqual(self.p.calibrate(offset=5), "busy")
                self.assertEqual(self.p.show_pattern("white"), "busy")
                self.assertFalse(self.p.fit("web", "start")["ok"])
                self.p.fit_owner = "web"
                self.assertTrue(self.p.fit("web", "cancel")["ok"])
                self.assertIsNone(self.p.show_pattern("black"))

    def test_write_failures_and_rejected_launch_release_controller(self):
        save = self.p.save_settings
        for fail in ("save", "launch", "cleanup"):
            self.pi_only()
            self.run.reset_mock()
            self.run.side_effect = OSError("cannot launch")
            def failing_save(changes=None):
                if fail == "save" or (fail == "cleanup" and changes is None):
                    raise OSError("disk full")
                save(changes)
            with mock.patch.object(self.p, "save_settings", side_effect=failing_save):
                self.p.run_update(run=self.run, watch=False)
            self.assertEqual(self.run.call_count, 0 if fail == "save" else 1)
            self.assertNotIn("update_pending", self.p.settings)
            self.assertFalse(self.p.controls_busy())
            self.assertEqual(self.p.upd_state["state"], "error")
            self.assertTrue(self.esp.sent[-1].startswith("UPD ERR "))

    def test_monitor_loses_systemctl_and_settings_storage(self):
        self.pi_only()
        self.p.run_update(run=self.run, watch=False)
        self.assertTrue(self.p.controls_busy())
        with mock.patch.object(self.p, "save_settings", side_effect=OSError("disk full")):
            server.subprocess.run.side_effect = server.subprocess.TimeoutExpired("mock", 10)
            self.p._watch_update()
        self.assertEqual(server.subprocess.run.call_count, 3)
        self.assertNotIn("update_pending", self.p.settings)
        self.assertEqual(self.p.upd_state["state"], "error")
        self.assertFalse(self.p.controls_busy())

    def test_launch_timeout_does_not_repeat_the_update_or_abandon_the_unit(self):
        self.pi_only()
        self.run.side_effect = server.subprocess.TimeoutExpired("launch", 30)
        self.p.run_update(run=self.run, watch=False)
        self.assertTrue(self.p.controls_busy())
        self.p.run_update(run=self.run, watch=False)
        self.run.assert_called_once()
        server.subprocess.run.side_effect = [
            OSError("try later"), mock.Mock(stdout="active"), mock.Mock(stdout="inactive")]
        # Suppress the real log file, also pretend the card is read-only.
        with mock.patch.object(self.p, "save_settings", side_effect=OSError("read-only")), \
                mock.patch("builtins.open", side_effect=OSError("unavailable")):
            self.p._watch_update()
        self.assertEqual(server.subprocess.run.call_count, 3)
        self.assertFalse(self.p.controls_busy())
        self.assertNotIn("update_pending", self.p.settings)
        self.assertTrue(self.esp.sent[-1].startswith("UPD ERR "))
