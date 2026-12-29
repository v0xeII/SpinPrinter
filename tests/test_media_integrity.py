"""Replacements, stale USB jobs and large libraries using local fake media."""
import io
import json
import os
import shutil
import subprocess
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from test_controller import Tmp, job_over, make_printer, make_spin, server, spin_bytes, spin_meta

PLAYER = Path(__file__).resolve().parents[1] / "projector" / "player"


class MediaIntegrity(Tmp):
    def setUp(self):
        super().setUp()
        self.p, usb = make_printer(self.tmp)
        self.lib = self.p.lib
        self.usb = Path(usb)
        self.archive = self.usb / "sample.spin"
        self.fid = "usb/STICK/sample.spin"
        fake_thumbnail = mock.patch.object(self.lib, "_thumb_from_video")
        self.addCleanup(fake_thumbnail.stop)
        self.thumbnail = fake_thumbnail.start()

    def upload(self, name, data):
        # Exercise the actual staged PUT without a web server or a network.
        h = server.Handler.__new__(server.Handler)
        h.app = mock.Mock(printer=self.p, lib=self.lib)
        h.path = "/api/files/" + name
        h.headers = {"Content-Length": str(len(data))}
        h.rfile = io.BytesIO(data)
        h._json = mock.Mock()
        h._put()
        args = h._json.call_args.args
        return (args[1] if len(args) > 1 else 200), args[0]

    def set_turns(self, fid, revs, **kw):
        h = server.Handler.__new__(server.Handler)
        h.app = mock.Mock(printer=self.p, lib=self.lib)
        h.path = "/api/revs"
        h._body = lambda: dict(id=fid, revs=revs, **kw)
        h._json = lambda data, status=200: (status, data)
        return h._post()

    def test_idle_panel_stream_announces_slicer_upload_only_once(self):
        h = server.Handler.__new__(server.Handler)
        h.app = mock.Mock(printer=self.p, lib=self.lib)
        h.path = "/api/events?view=panel"
        h.send_response, h.send_header, h.end_headers = mock.Mock(), mock.Mock(), mock.Mock()
        h.close_connection = True
        h.wfile = io.BytesIO()
        self.assertEqual(self.p.panel_files(), [])
        ticks = iter(("upload", "refresh", "refresh", "close"))

        def between_events(_seconds):
            step = next(ticks)
            if step == "upload":
                self.assertEqual(self.upload("cube.spin", spin_bytes())[0], 200)
            elif step == "refresh":
                self.assertEqual(self.p.panel_files()[0]["id"], "lib/cube.spin")
            else:
                raise BrokenPipeError

        with mock.patch.object(server.time, "sleep", side_effect=between_events), \
                mock.patch.object(server.time, "monotonic", return_value=100):
            h.do_GET()
        events = [json.loads(line[6:]) for line in h.wfile.getvalue().splitlines() if line.startswith(b"data: ")]
        self.assertEqual([event.get("library_rev") for event in events], [0, 1])
        self.assertNotIn(b"cube.spin", h.wfile.getvalue())

    def test_only_successful_file_changes_advance_panel_revision(self):
        self.assertEqual(self.upload("cube.spin", b"broken")[0], 400)
        self.assertEqual(self.lib.generation, 0)
        self.assertEqual(self.upload("cube.spin", spin_bytes())[0], 200)
        self.assertEqual(self.lib.generation, 1)
        with mock.patch.object(self.lib, "_spin_images", side_effect=OSError("disk full")):
            self.assertEqual(self.upload("cube.spin", spin_bytes(video=b"failed"))[0], 500)
        self.assertEqual(self.lib.generation, 1)
        self.assertEqual(self.upload("cube.spin", spin_bytes(video=b"new"))[0], 200)
        self.assertEqual(self.lib.generation, 2)
        self.assertIsNone(self.p.ask("lib/cube.spin"))
        self.assertEqual(self.upload("cube.spin", spin_bytes())[0], 409)
        self.p.cancel_request()
        self.assertEqual(self.lib.generation, 2)
        self.assertTrue(self.lib.remove("lib/cube.spin"))
        self.assertEqual(self.lib.generation, 3)
        self.lib.remove("lib/cube.spin")
        self.assertEqual(self.p.panel_files(), [])
        self.assertEqual(self.p.panel_status()["library_rev"], 3)

    def test_only_saved_video_changes_advance_revision_even_on_usb(self):
        (self.usb / "clip.mp4").write_bytes(b"selected")
        row = self.lib.list()[0]
        fid = row["id"]
        before = self.lib.generation
        with mock.patch.object(self.lib, "_save", side_effect=OSError("no space")):
            self.assertEqual(self.set_turns(fid, 1.5)[0], 500)
        self.assertEqual(self.lib.generation, before)
        self.assertEqual(self.set_turns(fid, 1.5, revision=row["revision"])[0], 200)
        self.assertEqual(self.lib.generation, before + 1)
        self.assertEqual(self.set_turns(fid, 2, revision=row["revision"])[0], 409)
        self.assertEqual(self.set_turns(fid, 1.5)[0], 200)
        self.assertEqual(self.p.panel_files()[0]["revs"], 1.5)
        self.assertEqual(self.lib.generation, before + 1)

    def test_panel_revision_reads_no_media_and_observes_normal_usb_scans(self):
        self.assertEqual(self.lib.list(), [])
        make_spin(self.archive)
        failed = AssertionError("an idle event touched storage")
        with mock.patch.object(self.lib, "usb_dirs_fn", side_effect=failed), \
                mock.patch("builtins.open", side_effect=failed), mock.patch.object(os, "stat", side_effect=failed):
            self.assertEqual(self.p.panel_status()["library_rev"], 0)
        self.p.send_list(0)
        self.assertEqual(self.p.panel_status()["library_rev"], 1)
        self.p.panel_files()
        self.lib.resolve(self.fid)
        self.assertEqual(self.lib.generation, 1)
        make_spin(self.archive, video=b"replacement")
        self.lib.list()
        self.assertEqual(self.lib.generation, 2)
        self.lib.usb_dirs_fn = lambda: []
        self.lib.list()
        self.p.panel_files()
        self.assertEqual(self.lib.generation, 3)

    def test_slow_usb_scan_cannot_reannounce_an_unplugged_drive(self):
        make_spin(self.archive)
        self.lib.list()
        scanned, release = threading.Event(), threading.Event()
        files = self.lib._usb_files

        def delayed():
            yield from files()
            if threading.current_thread() is reader:
                scanned.set()
                release.wait(3)

        previous = []
        reader = threading.Thread(target=lambda: previous.extend(self.lib.list()))
        with mock.patch.object(self.lib, "_usb_files", side_effect=delayed):
            reader.start()
            try:
                self.assertTrue(scanned.wait(2))
                self.lib.usb_dirs_fn = lambda: []
                self.assertEqual(self.p.panel_files(), [])
                self.assertEqual(self.lib.generation, 1)
            finally:
                release.set()
                reader.join(3)
        self.assertEqual([f["id"] for f in previous], [self.fid])
        self.assertEqual(self.p.panel_files(), [])
        self.assertEqual(self.lib.generation, 1)

    def test_equal_size_and_timestamp_replacement_invalidates_confirmation(self):
        make_spin(self.archive, video=b"A" * 2048)
        before = self.lib.list()[0]
        self.assertIsNone(self.p.ask(self.fid))
        st = self.archive.stat()
        make_spin(self.archive, video=b"B" * 2048)
        os.utime(self.archive, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertEqual(self.archive.stat().st_size, st.st_size)
        with mock.patch.object(threading.Thread, "start"):
            self.p.answer(True)
        self.assertIsNone(self.p.job)
        self.assertEqual(self.p.request["error"], self.p.STALE_FILE)
        after, play = self.lib.resolve(self.fid)
        self.assertNotEqual(before["revision"], after["revision"])
        self.assertEqual(Path(play).read_bytes(), b"B" * 2048)

    def test_replaced_after_start_cannot_reach_the_decoder(self):
        make_spin(self.archive, video=b"selected")
        before = self.lib.list()[0]
        with mock.patch.object(threading.Thread, "start"):
            self.assertIsNone(self.p.start(self.fid, revision=before["revision"]))
        make_spin(self.archive, video=b"new contents")
        self.lib.list()
        self.p._run_angle()
        self.assertEqual(self.p.state, "error")
        self.assertFalse(any(line.startswith("LOAD ") for line in self.p.proj.sent))
        self.assertNotIn("SPIN 1", self.p.esp.sent)

    def test_replaced_while_loading_never_arms(self):
        make_spin(self.archive, video=b"selected")
        self.lib.list()
        original = self.p.proj.load
        seen = []

        def delayed_decoder(path, *args, **kw):
            make_spin(self.archive, video=b"new contents")
            self.lib.list()
            seen.append(Path(path).read_bytes())
            original(path, *args, **kw)

        self.p.proj.load = delayed_decoder
        self.assertIsNone(self.p.start(self.fid))
        self.assertEqual(job_over(self.p), "error")
        self.assertEqual(seen, [b"selected"])
        self.assertFalse(any(line.startswith("ARM ") for line in self.p.proj.sent))
        self.assertIn("SPIN 0", self.p.esp.sent)
        self.assertEqual(Path(self.lib.resolve(self.fid)[1]).read_bytes(), b"new contents")

    def test_temporary_storage_error_is_not_cached_as_broken_archive(self):
        make_spin(self.archive, video=b"selected")
        replace = os.replace

        def disk_full(src, dst):
            if str(dst).endswith("video.mp4"):
                raise OSError("no space")
            return replace(src, dst)

        with mock.patch.object(os, "replace", side_effect=disk_full):
            self.assertIn("error", self.lib.list()[0])
            self.assertEqual(self.upload("clip.spin", spin_bytes())[0], 500)
        restored, video = self.lib.resolve(self.fid)
        self.assertNotIn("error", restored)
        self.assertEqual(Path(video).read_bytes(), b"selected")

    @staticmethod
    def make_clip(clip):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=32x32:rate=2",
                        "-frames:v", "4", "-c:v", "mpeg4", str(clip)], check=True, timeout=10)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires ffmpeg and ffprobe")
    def test_real_plain_video_probe_and_thumbnail(self):
        lib = server.Library(self.tmp, lambda: [])
        self.make_clip(lib.lib_path("clip.mp4"))
        with mock.patch.object(server, "probe", self._probe):
            row = lib.list()[0]
        self.assertEqual((row["frames"], row["fps"]), (4, 2))
        worker = lib.thumb_worker
        if worker:
            worker.join(8)
            self.assertFalse(worker.is_alive())
        image = Path(lib.thumb_path(row["id"])).read_bytes()
        self.assertTrue(image.startswith(b"\xff\xd8") and image.endswith(b"\xff\xd9"))

    @unittest.skipUnless(Path("/proc/self/fd").is_dir() and PLAYER.is_file() and shutil.which("ffmpeg"),
                         "requires Linux, ffmpeg and the built player")
    def test_player_decodes_selected_inode_after_cache_replacement(self):
        clip = Path(self.tmp) / "synthetic.mp4"
        self.make_clip(clip)
        video = clip.read_bytes()
        meta = spin_meta(video, video_frames=4, video_frames_per_rev=4, video_fps=2, video_width=32, video_height=32)
        make_spin(self.archive, meta=meta, video=video)
        row, path = self.lib.resolve(self.fid)
        handle, pinned = self.p._open_job_video(dict(row, path=path))
        with handle:
            make_spin(self.archive, video=b"replaced by non-video")
            self.lib.list()
            self.assertEqual(Path(path).read_bytes(), b"replaced by non-video")
            # The real player starts a separate ffmpeg process. Neither inherits
            # the Python file handle. No screen, projector or serial port needed.
            result = subprocess.run([PLAYER, "bench", "--out", "null", "--size", "32x32",
                                     "--frames", "4", "--seconds", "0.1", "--video", pinned],
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertIn("frames=4 ", result.stdout)

    def test_old_spin_without_digest_or_timing_is_probed_once(self):
        meta = spin_meta()
        meta["video"] = {"file": "video.mp4"}
        make_spin(self.archive, meta=meta, video=b"A" * 2048)
        first, _ = self.lib.resolve(self.fid)
        self.assertEqual((first["frames"], first["fps"]), (120, 24))
        with mock.patch.object(zipfile.ZipFile, "open", side_effect=AssertionError("reread a ZIP member")):
            self.lib.list()
            self.assertIsNotNone(self.lib.frame_source(self.fid, first["revision"]))
            self.assertEqual(self.lib.resolve(self.fid)[0]["revision"], first["revision"])
        self.assertEqual(len(self.probed), 1)
        st = self.archive.stat()
        make_spin(self.archive, meta=meta, video=b"B" * 2048)
        os.utime(self.archive, ns=(st.st_atime_ns, st.st_mtime_ns))
        second, _ = self.lib.resolve(self.fid)
        self.assertNotEqual(first["revision"], second["revision"])

    def test_unmounted_usb_cannot_serve_cached_frames(self):
        make_spin(self.archive)
        row = self.lib.list()[0]
        self.lib.usb_dirs_fn = lambda: []
        self.assertIsNone(self.lib.frame_source(self.fid, row["revision"]))
        self.assertEqual(self.lib.resolve(self.fid), (None, None))

    def test_truncated_cache_is_recovered_from_the_archive(self):
        make_spin(self.archive, video=b"verified video")
        row, play = self.lib.resolve(self.fid)
        Path(play).write_bytes(b"")
        self.assertIsNone(self.lib.frame_source(self.fid, row["revision"]))
        after, restored = self.lib.resolve(self.fid)
        self.assertEqual(after["revision"], row["revision"])
        self.assertEqual(Path(restored).read_bytes(), b"verified video")

    def test_new_video_does_not_inherit_the_replaced_files_manual_turns(self):
        path = self.usb / "clip.mp4"
        path.write_bytes(b"original")
        row = self.lib.list()[0]
        self.lib.set_revs(row["id"], 2)
        self.assertEqual(self.lib.resolve(row["id"])[0]["revs"], 2)
        path.write_bytes(b"new video")
        current = self.lib.resolve(row["id"])[0]
        self.assertEqual(current["revs"], 1)

    def test_same_plain_video_attributes_do_not_bypass_confirmation(self):
        path = self.usb / "clip.mp4"
        path.write_bytes(b"A" * 32768 + b"selected" + b"B" * 32768)
        row = self.lib.list()[0]
        self.assertIsNone(self.p.ask(row["id"]))
        original = path.stat()
        path.write_bytes(b"A" * 32768 + b"replaced" + b"B" * 32768)
        os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
        # A FAT stick can present the same timestamps, device and inode.
        stat = os.stat

        def coarse_stat(name, *args, **kw):
            return original if name == str(path) else stat(name, *args, **kw)

        with mock.patch.object(os, "stat", side_effect=coarse_stat), mock.patch.object(threading.Thread, "start"):
            self.p.answer(True)
        self.assertIsNone(self.p.job)
        self.assertEqual(self.p.request["error"], self.p.STALE_FILE)

    def test_spin_ignores_plain_video_overrides_including_old_cache_entries(self):
        make_spin(self.archive)
        before = self.lib.list()[0]
        self.assertEqual(self.set_turns(self.fid, 2)[0], 400)
        self.lib.set_revs(self.fid, 2)
        self.assertIsNone(self.lib.meta[self.fid].get("revs"))
        self.lib.meta[self.fid]["revs"] = 2
        current, _ = self.lib.resolve(self.fid)
        for key in ("revision", "rpm", "frames_per_rev", "revs"):
            self.assertEqual(current[key], before[key])

    def test_turns_are_bound_to_the_file_and_last_seen_override(self):
        path = self.usb / "clip.mp4"
        path.write_bytes(b"selected")
        row = self.lib.list()[0]
        fid = row["id"]
        path.write_bytes(b"replaced")
        self.assertEqual(self.set_turns(fid, 2, revision=row["revision"])[0], 409)
        current = self.lib.resolve(fid)[0]
        self.assertEqual(current["revs"], 1)
        self.assertEqual(self.set_turns(fid, 1.5, revision=current["revision"]), (200, {"ok": True}))
        self.assertEqual(self.set_turns(fid, 2, revision=current["revision"])[0], 409)
        self.assertEqual(self.lib.resolve(fid)[0]["revs"], 1.5)
        self.assertEqual(self.set_turns(fid, 1.25), (200, {"ok": True}))  # legacy client
        self.assertIsNone(self.p.ask(fid))
        self.assertEqual(self.set_turns(fid, 2)[0], 409)
        self.assertEqual(self.lib.resolve(fid)[0]["revs"], 1.25)
        self.assertFalse(self.set_turns("usb/STICK/missing.mp4", 2)[1]["ok"])

    def test_turns_storage_failure_does_not_change_live_plan(self):
        (self.usb / "clip.mp4").write_bytes(b"selected")
        row = self.lib.list()[0]
        with mock.patch.object(self.lib, "_save", side_effect=OSError("no space")):
            self.assertEqual(self.set_turns(row["id"], 2)[0], 500)
        self.assertEqual(self.lib.resolve(row["id"])[0], row)

    def test_empty_or_known_incomplete_turn_rejected_before_publication(self):
        for case in (spin_bytes(video=b""), spin_bytes(meta=spin_meta(video_frames=100, video_frames_per_rev=1200))):
            with self.subTest(size=len(case)):
                code, result = self.upload("sample.spin", case)
                self.assertEqual(code, 400)
                self.assertFalse(result["ok"])
                self.assertFalse(os.listdir(self.lib.root))

    def test_failed_probe_does_not_replace_a_valid_mp4(self):
        self.assertEqual(self.upload("clip.mp4", b"original")[0], 200)
        with mock.patch.object(server, "probe", return_value=None):
            self.assertEqual(self.upload("clip.mp4", b"broken")[0], 400)
        self.assertEqual(Path(self.lib.lib_path("clip.mp4")).read_bytes(), b"original")

    def test_bad_embedded_mp4_plan_does_not_replace_previous_upload(self):
        self.assertEqual(self.upload("clip.mp4", b"original")[0], 200)
        bad = dict(frames=120, fps=24, plan={"revolutions": "?"})
        with mock.patch.object(server, "probe", return_value=bad):
            self.assertEqual(self.upload("clip.mp4", b"bad plan")[0], 400)
        self.assertEqual(Path(self.lib.lib_path("clip.mp4")).read_bytes(), b"original")

    def test_write_failure_preserves_previous_upload_and_its_preview(self):
        original = spin_bytes(video=b"old")
        code, result = self.upload("clip.spin", original)
        self.assertEqual(code, 200)
        first = result["info"]
        preview = Path(self.lib.thumb_file(first["id"])[0]).read_bytes()
        with mock.patch.object(self.lib, "_spin_images", side_effect=OSError("disk full")):
            self.assertEqual(self.upload("clip.spin", spin_bytes(video=b"updated"))[0], 500)
        self.assertEqual(Path(self.lib.lib_path("clip.spin")).read_bytes(), original)
        row, video = self.lib.resolve(first["id"])
        self.assertEqual(row["revision"], first["revision"])
        self.assertEqual(Path(video).read_bytes(), b"old")
        self.assertEqual(Path(self.lib.thumb_file(first["id"])[0]).read_bytes(), preview)

    def test_one_metadata_flush_per_scan_and_no_reprobe_on_second_page(self):
        for i in range(120):
            (self.usb / f"clip{i:03}.mp4").write_bytes(b"clip")
        with mock.patch.object(self.lib, "_save", wraps=self.lib._save) as save:
            self.p.send_list(0)
            self.assertEqual(save.call_count, 1)
            real_open = open

            def no_video_read(name, *args, **kw):
                if str(name).endswith(".mp4"):
                    self.fail("read plain video while paging")
                return real_open(name, *args, **kw)

            with mock.patch("builtins.open", side_effect=no_video_read):
                self.p.send_list(24)
            self.assertEqual(save.call_count, 1)
        self.assertEqual(len(self.probed), 120)
        self.assertEqual(self.thumbnail.call_count, 120)
        self.assertEqual(len(server.load_json(self.lib.meta_path, {})), 120)

    def test_cold_direct_lookup_does_not_decode_unrelated_media(self):
        for i in range(24):
            (self.usb / f"clip{i:03}.mp4").write_bytes(b"clip")
        make_spin(self.archive)
        local = self.lib.lib_path("selected.mp4")
        Path(local).write_bytes(b"selected")
        self.assertEqual(self.lib.resolve("lib/selected.mp4")[1], local)
        self.assertIsNotNone(self.lib.resolve(self.fid)[1])
        self.assertEqual(self.lib.resolve("usb/STICK/missing.mp4"), (None, None))
        self.assertEqual(self.probed, [local])
        self.assertEqual(len(self.lib.meta), 2)

    def test_slow_thumbnail_cannot_overwrite_replacement_or_deleted_file(self):
        lib = server.Library(self.tmp, lambda: [])
        path = Path(lib.lib_path("clip.mp4"))
        start, release = threading.Event(), threading.Event()
        rendered = []

        def delayed(cmd, **kw):
            source = Path(cmd[cmd.index("-i") + 1])
            data = source.read_bytes()
            rendered.append(data)
            if data == b"old":
                start.set()
                release.wait(3)
            Path(cmd[-1]).write_bytes(data)
            return subprocess.CompletedProcess(cmd, 0)

        with mock.patch.object(subprocess, "Popen"), mock.patch.object(subprocess, "run", side_effect=delayed):
            path.write_bytes(b"old")
            fid = lib.list()[0]["id"]
            thumb = Path(lib.thumb_path(fid))
            try:
                self.assertTrue(start.wait(1))
                worker = lib.thumb_worker
                path.write_bytes(b"replacement")
                lib.resolve(fid)
                self.assertEqual(rendered, [b"old"])
                self.assertFalse(thumb.exists())
            finally:
                release.set()
            worker.join(3)
            self.assertFalse(worker.is_alive())
            self.assertEqual(thumb.read_bytes(), b"replacement")
            start.clear()
            release.clear()
            path.write_bytes(b"old")
            lib.resolve(fid)
            try:
                self.assertTrue(start.wait(1))
                worker = lib.thumb_worker
                lib.remove(fid)
            finally:
                release.set()
            worker.join(3)
            self.assertFalse(worker.is_alive())
            self.assertFalse(thumb.exists())

    def test_interrupted_thumbnail_queue_resumes_once_after_restart(self):
        clip = self.usb / "clip.mp4"
        clip.write_bytes(b"selected")
        make_spin(self.archive, preview=None)
        self.lib.list()
        self.assertEqual(self.thumbnail.call_count, 2)
        restarted = server.Library(os.path.dirname(self.lib.root), lambda: [str(self.usb)])
        with mock.patch.object(restarted, "_thumb_from_video") as render:
            restarted.list()
            restarted.list()
            self.assertEqual(render.call_count, 2)
        self.assertEqual(self.probed, [str(clip)])

    def test_unreadable_usb_video_is_listed_with_an_error(self):
        (self.usb / "broken.mp4").write_bytes(b"broken")
        with mock.patch.object(server, "probe", return_value=None):
            row = self.lib.list()[0]
        self.assertIn("error", row)
        self.p.send_list(0)
        self.assertTrue(any(line.startswith("FL 0 0.00 ") for line in self.p.esp.sent))
