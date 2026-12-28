import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


PI = Path(__file__).resolve().parents[1] / "controller"


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux boot scripts and PTYs")
class BootTests(unittest.TestCase):
    def test_shell_scripts(self):
        for script in PI.glob("*.sh"):
            with self.subTest(script=script):
                self.assertNotIn(b"\r", script.read_bytes())
                subprocess.run(["bash", "-n", script], check=True)

    def test_setup_twice(self):
        with tempfile.TemporaryDirectory() as folder:
            cmd = Path(folder, "cmdline.txt")
            cfg = Path(folder, "config.txt")
            cmd.write_bytes(b"console=serial0,115200 console=tty1 root=PARTUUID=abc splash loglevel=7\r\n")
            cfg.write_text("dtoverlay=vc4-kms-v3d\n")
            setup = ["bash", PI / "pi_setup.sh", folder]
            subprocess.run(setup, check=True)
            first = cmd.read_text(), cfg.read_text()
            subprocess.run(setup, check=True)
            self.assertEqual(first, (cmd.read_text(), cfg.read_text()))
            self.assertEqual(first[0], "console=serial0,115200 root=PARTUUID=abc quiet loglevel=0 "
                             "logo.nologo vt.global_cursor_default=0 consoleblank=0 isolcpus=3\n")
            self.assertEqual(first[1].count("disable_splash=1"), 1)

    @unittest.skipUnless(importlib.util.find_spec("serial"), "requires pyserial")
    def test_esp_without_hdmi(self):
        # Isolate the persistent serial reader in its own process.
        with tempfile.TemporaryDirectory() as folder, subprocess.Popen(
            [sys.executable, PI / "fake_esp.py"], cwd=folder, stdout=subprocess.PIPE, text=True
        ) as board:
            try:
                port = board.stdout.readline().strip()
                self.assertTrue(port.startswith("/dev/pts/"))
                subprocess.run([sys.executable, "-c", """
import spinpi, sys, time
esp = spinpi.Esp(sys.argv[1], lambda event: None)
for _ in range(50):
    if esp.connected:
        sys.exit(0)
    time.sleep(0.1)
sys.exit("no PONG")
""", port], cwd=PI, check=True, timeout=8)
            finally:
                board.terminate()
