"""Use only synthetic boot and root directories. No mount, network or systemd service."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "controller"))
import offline_update as update


class OfflineUpdate(unittest.TestCase):
    original = b"root=PARTUUID=test-02 rootfstype=ext4 rootwait quiet isolcpus=3\r\n"
    previous = b'VERSION = "0.8.12"\n'
    release = f'VERSION = "{update.RELEASE_VERSION}"\n'.encode()
    page = b'<!doctype html><html><title>SpinPrinter</title></html>'
    old_page = b'<!doctype html><html><title>SpinPrinter previous</title></html>'

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.boot = root / "boot" / "firmware"
        (self.boot / "overlays").mkdir(parents=True)
        self.config = self.boot / "config.txt"
        self.config.write_bytes(b"[all]\n# SpinPrinter: the projector stays black\n")
        self.cmd = self.boot / "cmdline.txt"
        self.cmd.write_bytes(self.original)
        self.package = self.boot / update.PACKAGE
        self.source = root / "controller/server.py"
        self.source.parent.mkdir()
        sources = Path(update.__file__).resolve().parents[1] / "projector"
        self.sources = root / "projector"
        self.sources.mkdir()
        for name in update.PLAYER_SOURCES:
            shutil.copyfile(sources / name, self.sources / name)
        self.compiler = mock.patch.object(update, "build_player", return_value=b"new projector")
        self.build_player = self.compiler.start()
        self.addCleanup(self.compiler.stop)
        self.source.write_bytes(self.release)
        self.html = self.source.parent / update.WEB
        self.html.parent.mkdir()
        self.html.write_bytes(self.page)
        self.service = root / "opt" / "spinprinter" / "server.py"
        self.service.parent.mkdir(parents=True)
        self.service.write_bytes(self.previous)
        self.player = self.service.with_name("player")
        self.player.write_bytes(b"projector")
        self.web = self.service.parent / "web/index.html"
        self.web.parent.mkdir()
        self.web.write_bytes(self.old_page)
        sync = mock.patch.object(os, "sync", create=True)
        sync.start()
        self.addCleanup(sync.stop)

    def backups(self):
        return list(self.service.parent.glob(f"before-{update.RELEASE_VERSION}-*"))

    def test_normal_boot_and_update(self):
        update.prepare(self.boot, self.source)
        kernel = self.cmd.read_bytes()
        self.assertEqual(len(kernel.splitlines()), 1)
        self.assertTrue(kernel.startswith(self.original.rstrip()))
        self.assertLess(kernel.index(b"start boot-firmware.mount"), kernel.index(b"apply.py"))
        self.assertIn(b"systemd.run_success_action=reboot", kernel)
        self.assertIn(b"systemd.run_failure_action=poweroff", kernel)
        self.assertEqual(self.service.read_bytes(), self.previous)
        self.assertEqual((self.package / "apply.py").read_bytes(), Path(update.__file__).read_bytes())
        update.apply_once(self.boot, self.service)
        self.assertEqual(self.cmd.read_bytes(), self.original)
        backup, = self.backups()
        self.assertEqual((backup / "server.py").read_bytes(), self.previous)
        self.assertEqual((backup / "web/index.html").read_bytes(), self.old_page)
        self.assertEqual(self.service.read_bytes(), self.release)
        self.assertEqual(self.web.read_bytes(), self.page)
        self.assertEqual(self.player.read_bytes(), b"new projector")
        self.assertEqual((backup / "player").read_bytes(), b"projector")
        self.assertIn(update.RELEASE_VERSION, (self.package / "result.txt").read_text(encoding="utf-8"))
        with self.assertRaises(ValueError):
            update.apply_once(self.boot, self.service)

    def test_upgrades_original_installation_and_prefers_current_service(self):
        old = self.service.parents[1] / "spinpi" / "spinpi.py"
        old.parent.mkdir()
        (old.parent / "spinproj").write_bytes(b"projector")
        old.write_bytes(self.previous)
        (old.parent / "web").mkdir()
        page = old.parent / update.WEB
        page.write_bytes(self.old_page)
        with mock.patch.object(update, "SERVICE", self.service), mock.patch.object(update, "LEGACY_SERVICE", old):
            self.assertEqual(update.installed_service(), self.service)
            self.service.unlink()
            self.assertEqual(update.installed_service(), old)
            update.prepare(self.boot, self.source)
            update.apply_once(self.boot, update.installed_service())
        self.assertEqual(old.read_bytes(), self.release)
        self.assertEqual((old.parent / "spinproj").read_bytes(), b"new projector")
        self.assertFalse((old.parent / "player").exists())
        self.assertEqual(page.read_bytes(), self.page)
        self.assertEqual(self.cmd.read_bytes(), self.original)
        self.assertFalse((old.parent / "server.py").exists())

    def test_upgrade_latest_stable_using_shipped_files(self):
        controller = Path(update.__file__).resolve().parent
        previous = b'VERSION = "0.8.14"\n'
        self.service.write_bytes(previous)
        update.prepare(self.boot, controller / "server.py")
        update.apply_once(self.boot, self.service)
        self.assertEqual(self.service.read_bytes(), (controller / "server.py").read_bytes())
        self.assertEqual(self.web.read_bytes(), (controller / update.WEB).read_bytes())
        self.assertEqual((self.backups()[0] / "server.py").read_bytes(), previous)
        self.assertEqual(self.cmd.read_bytes(), self.original)

    @unittest.skipUnless(sys.platform == "linux" and shutil.which("gcc") and shutil.which("pkg-config"),
                         "needs the Pi build tools")
    def test_build_real_player_without_network_or_display(self):
        if subprocess.run(["pkg-config", "--exists", "libdrm", "liblz4"], check=False).returncode:
            self.skipTest("requires libdrm-dev and liblz4-dev")
        self.compiler.stop()
        controller = Path(update.__file__).resolve().parent
        update.prepare(self.boot, controller / "server.py")
        update.apply_once(self.boot, self.service)
        self.assertEqual(self.cmd.read_bytes(), self.original)
        self.assertTrue(os.access(self.player, os.X_OK), (self.package / "result.txt").read_text(encoding="utf-8"))
        self.assertEqual(subprocess.check_output([self.player, "--version"]).strip(),
                         b"player " + update.RELEASE_VERSION.encode())
        self.assertEqual(self.service.read_bytes(), (controller / "server.py").read_bytes())

    def test_from_0813(self):
        self.service.write_bytes(b'VERSION = "0.8.13"\n')
        update.prepare(self.boot, self.source)
        update.apply_once(self.boot, self.service)
        self.assertEqual(self.service.read_bytes(), self.release)
        self.assertEqual(self.web.read_bytes(), self.page)

    def test_refresh_preview_build_then_skip_identical_install(self):
        self.service.write_bytes(self.release)
        legacy = self.service.with_name("server.py.before-0.8.14")
        legacy.write_bytes(self.previous)
        self.package.mkdir()
        for name in ("apply.py", "result.txt", "cmdline.txt"):
            (self.package / name).write_bytes(b"preview")
        update.prepare(self.boot, self.source)
        update.apply_once(self.boot, self.service)
        self.assertEqual(self.web.read_bytes(), self.page)
        self.assertEqual(legacy.read_bytes(), self.previous)
        log, = self.boot.glob("spinprinter-update.previous-*/result.txt")
        self.assertEqual(log.read_bytes(), b"preview")
        self.assertEqual(len(self.backups()), 1)
        update.prepare(self.boot, self.source)
        update.apply_once(self.boot, self.service)
        self.assertEqual(self.cmd.read_bytes(), self.original)
        self.assertEqual(len(self.backups()), 1)

    def test_refresh_preview_controller_when_page_matches(self):
        self.service.write_bytes(self.release + b"# early build")
        self.web.write_bytes(self.page)
        update.prepare(self.boot, self.source)
        update.apply_once(self.boot, self.service)
        self.assertEqual(self.service.read_bytes(), self.release)

    def test_wrong_volume_existing_special_boot_and_multiline(self):
        self.config.write_bytes(b"[all]\n")
        with self.assertRaises(ValueError):
            update.prepare(self.boot, self.source)
        self.assertEqual(self.cmd.read_bytes(), self.original)
        self.assertFalse(self.package.exists())
        for extra in (b"\nquiet", b" init=/bin/foo", b" systemd.run=/boot/firstrun.sh", b" systemd.unit=other"):
            with self.assertRaises(ValueError):
                update.armed(self.original.rstrip() + extra)

    def test_undo_preserves_previous_backup_and_external_edits(self):
        update.prepare(self.boot, self.source)
        kernel = self.cmd.read_bytes()
        self.cmd.write_bytes(kernel + b"\n")
        with self.assertRaises(ValueError):
            update.disarm(self.boot)
        self.cmd.write_bytes(kernel)
        update.disarm(self.boot)
        self.assertEqual(self.cmd.read_bytes(), self.original)
        with self.assertRaises(FileExistsError):
            update.prepare(self.boot, self.source)
        self.assertEqual((self.package / "cmdline.txt").read_bytes(), self.original)

    def test_incomplete_preparation_leaves_normal_boot(self):
        with mock.patch.object(update.os, "replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            update.prepare(self.boot, self.source)
        self.assertEqual(self.cmd.read_bytes(), self.original)

    def test_damaged_payload_restores_boot_and_keeps_old_service(self):
        update.prepare(self.boot, self.source)
        (self.package / "server.py").write_bytes(self.release + b"#")
        update.apply_once(self.boot, self.service)
        self.assertEqual(self.cmd.read_bytes(), self.original)
        self.assertEqual(self.service.read_bytes(), self.previous)
        self.assertEqual(self.web.read_bytes(), self.old_page)
        self.assertFalse(self.backups())
        self.assertIn("Ошибка", (self.package / "result.txt").read_text(encoding="utf-8"))

    def test_damaged_page_cannot_install_controller(self):
        update.prepare(self.boot, self.source)
        (self.package / "web/index.html").write_bytes(self.old_page)
        update.apply_once(self.boot, self.service)
        self.assertEqual(self.cmd.read_bytes(), self.original)
        self.assertEqual(self.web.read_bytes(), self.old_page)
        self.assertEqual(self.service.read_bytes(), self.previous)
        self.assertFalse(self.backups())

    def test_invalid_page_stops_before_touching_card(self):
        self.html.write_bytes(self.page[:-9])
        with self.assertRaises(ValueError):
            update.prepare(self.boot, self.source)
        self.assertFalse(self.package.exists())
        self.assertEqual(self.cmd.read_bytes(), self.original)

    def test_missing_or_wrong_player_sources_do_not_arm_card(self):
        source = self.sources / "player.c"
        source.write_bytes(b'#define VERSION "0.8.12"')
        with self.assertRaises(ValueError):
            update.prepare(self.boot, self.source)
        source.unlink()
        with self.assertRaises(FileNotFoundError):
            update.prepare(self.boot, self.source)
        self.assertFalse(self.package.exists())
        self.assertEqual(self.cmd.read_bytes(), self.original)

    def test_damaged_player_is_not_compiled(self):
        update.prepare(self.boot, self.source)
        (self.package / "projector/out_drm.c").write_bytes(b"corrupted")
        update.apply_once(self.boot, self.service)
        self.build_player.assert_not_called()
        self.assertEqual(self.cmd.read_bytes(), self.original)
        self.assertEqual(self.service.read_bytes(), self.previous)
        self.assertEqual(self.player.read_bytes(), b"projector")
        self.assertEqual(self.web.read_bytes(), self.old_page)

    def test_compiler_failure_keeps_installation_and_disarms(self):
        self.build_player.side_effect = ValueError("gcc unavailable")
        update.prepare(self.boot, self.source)
        update.apply_once(self.boot, self.service)
        self.assertEqual(self.cmd.read_bytes(), self.original)
        self.assertEqual(self.player.read_bytes(), b"projector")
        self.assertEqual(self.web.read_bytes(), self.old_page)
        self.assertEqual(self.service.read_bytes(), self.previous)
        self.assertFalse(self.backups())
        self.assertIn("gcc unavailable", (self.package / "result.txt").read_text(encoding="utf-8"))

    def test_page_failure_restores_player(self):
        update.prepare(self.boot, self.source)
        rename = os.replace

        def fail_only_page(src, dst):
            if dst == self.web:
                self.assertEqual(self.player.read_bytes(), b"new projector")
                raise OSError("page write failed")
            return rename(src, dst)

        with mock.patch.object(update.os, "replace", side_effect=fail_only_page):
            update.apply_once(self.boot, self.service)
        self.assertEqual(self.cmd.read_bytes(), self.original)
        self.assertEqual(self.player.read_bytes(), b"projector")
        self.assertEqual(self.web.read_bytes(), self.old_page)
        self.assertEqual(self.service.read_bytes(), self.previous)

    def test_service_failure_restores_player_and_page(self):
        update.prepare(self.boot, self.source)
        rename = os.replace
        attempted = []

        def fail_only_service(src, dst):
            if dst == self.service:
                attempted.append(self.web.read_bytes())
                raise OSError("write failed")
            return rename(src, dst)

        with mock.patch.object(update.os, "replace", side_effect=fail_only_service):
            update.apply_once(self.boot, self.service)
        self.assertEqual(attempted, [self.page])
        self.assertEqual(self.player.read_bytes(), b"projector")
        self.assertEqual(self.cmd.read_bytes(), self.original)
        self.assertEqual(self.web.read_bytes(), self.old_page)
        self.assertEqual(self.service.read_bytes(), self.previous)
        backup, = self.backups()
        self.assertEqual((backup / "web/index.html").read_bytes(), self.old_page)
        self.assertIn("write failed", (self.package / "result.txt").read_text(encoding="utf-8"))

    def test_rollback_attempts_each_file_even_if_one_restore_fails(self):
        update.prepare(self.boot, self.source)
        rename = os.replace

        def fail_service_and_page_restore(src, dst):
            if dst == self.service or (dst == self.web and Path(src).name.startswith("old-")):
                raise OSError("read-only after replacement")
            return rename(src, dst)

        with mock.patch.object(update.os, "replace", side_effect=fail_service_and_page_restore):
            update.apply_once(self.boot, self.service)
        self.assertEqual(self.cmd.read_bytes(), self.original)
        self.assertEqual(self.player.read_bytes(), b"projector")
        self.assertEqual(self.service.read_bytes(), self.previous)
        backup, = self.backups()
        self.assertEqual((backup / update.WEB).read_bytes(), self.old_page)
        message = (self.package / "result.txt").read_text(encoding="utf-8")
        self.assertIn("index.html", message)
        self.assertIn(str(backup), message)

    def test_no_downgrade(self):
        newer = (*update.RELEASE[:2], update.RELEASE[2] + 1)
        self.service.write_bytes(f'VERSION = "{update.label(newer)}"\n'.encode())
        update.prepare(self.boot, self.source)
        update.apply_once(self.boot, self.service)
        self.assertEqual(self.cmd.read_bytes(), self.original)
        self.assertEqual(update.version(self.service.read_bytes()), newer)
        self.build_player.assert_not_called()
        self.assertEqual(self.web.read_bytes(), self.old_page)

    def test_cannot_apply_without_mounted_boot_partition(self):
        with mock.patch.object(update, "MOUNT", self.boot), mock.patch.object(update, "SERVICE", self.service), \
                mock.patch.object(update, "__file__", str(self.package / "apply.py")), self.assertRaises(ValueError):
            update.main()
        self.assertEqual(self.service.read_bytes(), self.previous)
