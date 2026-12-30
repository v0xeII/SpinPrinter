"""Exercise the real player and pipe with a slow local decoder and no physical output."""
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time
import unittest


PLAYER = Path(__file__).resolve().parents[1] / "projector" / "player"
DECODER = """#!/usr/bin/env python3
import os, sys, time
name = sys.argv[sys.argv.index("-i") + 1]
count = int(sys.argv[sys.argv.index("-frames:v") + 1])
if name == "short":
    count -= 1
with open(name + ".pid", "w") as f:
    f.write(str(os.getpid()))
for i in range(count):
    if name == "slow" and i == 30:
        time.sleep(3)  # no bytes forthcoming, even for an incomplete frame
    if "pgm" in sys.argv:
        width = 63 if name == "wrong size" and i == count - 1 else 64
        sys.stdout.buffer.write(f"P5\\n{width} 64\\n255\\n".encode())
        frame = bytearray((bytes(16) + bytes([200]) * 32 + bytes(16)) * 64)
        if name == "spill" and i == count - 1:
            frame[-1] = 9
        sys.stdout.buffer.write(frame)
    else:
        sys.stdout.buffer.write(bytes([i % 253]) * (64 * 64))
    sys.stdout.buffer.flush()
if name == "error":
    sys.exit(1)
"""


@unittest.skipUnless(os.name == "posix" and PLAYER.is_file(), "build projector/player first")
class CancelDecode(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        decoder = self.root / "ffmpeg"
        decoder.write_text(DECODER, encoding="utf-8")
        decoder.chmod(0o700)
        env = dict(os.environ, PATH=temp.name + os.pathsep + os.environ["PATH"])
        self.proc = subprocess.Popen([PLAYER, "--out", "null", "--size", "64x64"], cwd=temp.name,
                                     env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     text=True, encoding="utf-8")
        self.addCleanup(self.close)
        self.events = queue.Queue()
        self.reader = threading.Thread(target=self.lines, daemon=True)
        self.reader.start()
        self.assertIn("fit=1", self.expect("READY"))

    def lines(self):
        for line in self.proc.stdout:
            self.events.put(line.rstrip())

    def close(self):
        if not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(3)
            self.fail("player did not stop after EOF")
        finally:
            self.reader.join(1)
            self.proc.stdout.close()

    def send(self, *commands):
        self.proc.stdin.write("".join(c + "\n" for c in commands))
        self.proc.stdin.flush()

    def expect(self, prefix, timeout=2):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                line = self.events.get(timeout=max(.01, end-time.monotonic()))
            except queue.Empty:
                break
            if line.startswith(prefix):
                return line
            if not line.startswith(("INFO", "LOADING")):
                self.fail(f"expected {prefix}, got {line}")
        self.fail(f"timed out waiting for {prefix}")

    def slow(self):
        self.send("LOAD 60 slow")
        self.expect("LOADING 30 60")
        return int((self.root / "slow.pid").read_text())

    def assert_reaped(self, pid):
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)  # existence check only

    def test_stop_and_retry_without_waiting_for_the_old_video(self):
        pid = self.slow()
        self.send("STOP", "BLACK", "LOAD 37 new")
        self.expect("LOADED 37 ")
        self.assert_reaped(pid)
        self.send("PING")
        self.expect("PONG")

    def test_abort_does_not_publish_stale_load_or_accept_double_load(self):
        pid = self.slow()
        self.send("LOAD 50 unexpected")
        self.expect("ERR")
        self.send("BLACK", "LOAD 41 replacement", "STOP", "LOAD 11 latest")
        self.expect("LOADED 11 ")
        self.assert_reaped(pid)
        self.assertFalse((self.root / "unexpected.pid").exists())

    def test_parent_disconnect_reaps_decoder(self):
        pid = self.slow()
        self.proc.stdin.close()
        self.assertEqual(self.proc.wait(2), 0)
        self.assert_reaped(pid)

    def test_incomplete_video_and_failed_decoder_cannot_be_armed(self):
        for name in ("short", "error"):
            self.send(f"LOAD 6 {name}")
            self.expect("ERR")
            self.send("ARM 1")
            self.expect("ERR")
        self.send("LOAD 6 good")
        self.expect("LOADED 6 ")

    def test_fit_checks_even_the_last_frame_before_allowing_arm(self):
        load = "LOADFIT 6 64 64 64 64 16 32 41 23 "
        for name in ("wrong size", "spill", "short", "error"):
            with self.subTest(name=name):
                self.send(load + name)
                self.expect("ERR")
                self.send("ARM 1")
                self.expect("ERR нет кадров")
        self.send(load + "new file")
        self.assertTrue(self.expect("LOADED 6 64 64 ").endswith(" FIT"))
        # A bad placement cannot leave the previous frames armed.
        self.send(load.replace("41 23", "42 23") + "invalid", "ARM 1")
        self.expect("ERR Проверь края")
        self.expect("ERR нет кадров")
        self.assertFalse((self.root / "invalid.pid").exists())
        self.send(load.replace("41 23", "0 64") + "tall")
        self.expect("ERR Не хватает высоты")

    def test_cancelled_fit_does_not_leak_into_ordinary_loading(self):
        self.send("LOADFIT 60 64 64 64 64 16 32 0 32 slow")
        self.expect("LOADING 30 60")
        pid = int((self.root / "slow.pid").read_text())
        self.send("STOP", "LOAD 6 ordinary")
        self.assertFalse(self.expect("LOADED 6 ").endswith(" FIT"))
        self.assert_reaped(pid)
