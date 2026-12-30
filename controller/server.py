#!/usr/bin/env python3
"""SpinPrinter controller for Raspberry Pi.

* web page on http://<pi>/ : drop a SpinSlicer `.spin` file (or a plain video) from a phone or PC, press Print
* SpinSlicer finds the printer by mDNS (_spinprinter._tcp), reads its profile (GET /api/printer),
  uploads `.spin` files (PUT /api/files/<name>.spin) and reads the print log (GET /api/history)
* USB stick: plug it into the Pi, its videos appear on the printer screen and the web page
* the projector shows the frame that belongs to the vial's angle (C player): the ESP
  counts every motor step, the controller forwards the angle 20 times a second, the player puts up the
  right frame on every vsync. Nothing can drift. (--engine mpv: the old way, video by time,
  mpv's speed nudged to follow the motor)
* talks to the ESP32 over USB: video list, print settings, progress, the QR code
* calibrated jobs: verify the source geometry, scale both axes and black out the area outside the vial

Only needs: python3, python3-serial, ffmpeg (ffprobe), the projector player (or mpv). See install.sh.
"""
import argparse
import base64
import glob
import gzip
import hashlib
import ipaddress
import json
import math
import os
import queue
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
import zipfile
import zlib
from xml.sax.saxutils import escape as xml_escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import serial  # python3-serial
except ImportError:  # still serve the web page without the ESP
    serial = None

HERE = os.path.dirname(os.path.abspath(__file__))
VERSION = "0.9.0"
VIDEO_EXT = (".mp4", ".mkv", ".mov", ".avi", ".webm")
SPIN_EXT = ".spin"  # SpinSlicer's one-file print: a stored ZIP with spin.json, video.mp4, preview.png
PRINT_EXT = VIDEO_EXT + (SPIN_EXT,)
SPIN_VERSION = 1  # the newest .spin version this controller reads
API_VERSION = 1
# what this controller can do, in GET /api/printer: a slicer checks before it relies on it
#   confirm  POST /api/print {"confirm": true} waits for a yes on the printer's screen (0.8.0)
#   job_seq  /api/state: job.seq and request.job_seq tell which print is which (0.8.2)
FEATURES = ["confirm", "job_seq", "vial_fit"]
ASK_FIRMWARE = (0, 8, 0)  # the first firmware that shows "Print?" (ASK)
ROTATIONS = ("ccw_from_top", "cw_from_top")


def version_tuple(text):
    """"0.8.1" / "0.8.1-test" -> (0, 8, 1); None when there is no version in it."""
    m = re.match(r"\s*v?(\d+)\.(\d+)(?:\.(\d+))?", text or "")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)) if m else None


def log(*a):
    """A log line. A character the console cannot show (×, a name in another script) must never stop
    the code that logs it: it is replaced, not raised."""
    try:
        print(time.strftime("%H:%M:%S"), *a, flush=True)
    except UnicodeEncodeError:
        line = " ".join([time.strftime("%H:%M:%S")] + [str(x) for x in a])
        enc = getattr(sys.stdout, "encoding", None) or "ascii"
        print(line.encode(enc, "replace").decode(enc, "replace"), flush=True)


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path, obj, **kw):
    """Write to a temp file, fsync, rename: the power can go at any moment and the old file stays whole."""
    tmp = f"{path}.{threading.get_ident()}.tmp"  # one per thread: two writers never share it
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, **kw)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


# =============================================================================== ESP32 link
class Lines:
    """Bytes from the serial port -> whole lines. A read can stop in the middle of a line (USB
    hands over what it has); the rest waits here for its newline instead of being parsed as two
    broken lines. A line that never ends (noise) is dropped rather than growing forever."""

    MAX = 1024

    def __init__(self):
        self.buf = bytearray()
        self.junk = False

    def feed(self, data):
        out = []
        for b in data:
            if b == 0x0A:
                if not self.junk:
                    line = self.buf.decode("utf-8", "replace").strip()
                    if line:
                        out.append(line)
                self.buf.clear()
                self.junk = False
            elif len(self.buf) < self.MAX:
                self.buf.append(b)
            else:
                self.junk = True
        return out


# Identifier shared with already installed firmware and the USB image checker.
USB_PONG = "PONG SpinScreen "
PONG_RE = re.compile(re.escape(USB_PONG) + r"([0-9]+\.[0-9]+(?:\.[0-9]+)?(?:[-+][0-9A-Za-z.]+)?)$")
# board_sig() has 20 fields. The backlight and motor enable can be unwired (-1).
PINS_FORMAT = r"SPINPINS ((?:[0-9]+,){5}(?:-1|[0-9]+)(?:,[0-9]+){13},(?:-1|[0-9]+))"
PINS_RE = re.compile(PINS_FORMAT + r"( nvs)?$")
IMAGE_PINS_RE = re.compile(PINS_FORMAT.encode("ascii") + b"\x00")


class PrinterWeb:
    """Three ESP clients, each attached only to our existing HTTP handler via a socket pair.

    WEB id seq hex carries a chunk. A dash acknowledges that sequence, zero closes.
    No untrusted network bytes reach the serial command parser or the event log.
    """

    def __init__(self, send, handler):
        self.send = send
        self.handler = handler
        self.clients = {}
        self.lock = threading.Lock()

    def reset(self):
        with self.lock:
            for client in self.clients.values():
                client.stop()
            self.clients.clear()

    def receive(self, line):
        if line == "WEB?":
            self.send("WEB READY")
            return
        fields = line.split()
        if len(fields) != 4 or not all(re.fullmatch(r"[0-9]{1,10}", v) for v in fields[1:3]):
            return
        key, seq, payload = int(fields[1]), int(fields[2]), fields[3]
        with self.lock:
            client = self.clients.get(key)
            if seq == 0:
                if client:
                    client.stop()
                    del self.clients[key]
                return
            if payload == "-":
                if client and client.outgoing == seq:
                    client.ack.set()
                return
            if len(payload) > 768 or not re.fullmatch(r"(?:[a-f0-9]{2})+", payload):
                data = None
            else:
                data = bytes.fromhex(payload)
            if not client and data and seq == 1 and len(self.clients) < 3:
                try:
                    client = self.Stream(self, key)
                except OSError:
                    client = None
                if client:
                    self.clients[key] = client
                    client.start()
            if client and data and seq == client.incoming + 1 and client.pending.empty():
                client.incoming = seq
                client.pending.put_nowait((seq, data))
                return
            if client:
                client.stop()
                del self.clients[key]
        self.send(f"WEB {key} 0 -")

    class Stream:
        def __init__(self, web, key):
            self.web, self.key = web, key
            self.sock, self.http = socket.socketpair()
            self.sock.settimeout(90)
            self.incoming = self.outgoing = 0
            self.pending = queue.Queue(maxsize=1)
            self.ack = threading.Event()
            self.closed = threading.Event()

        def start(self):
            for target in (self.serve, self.write, self.read):
                threading.Thread(target=target, daemon=True).start()

        def stop(self):
            self.closed.set()
            self.ack.set()
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        def serve(self):
            try:
                with self.http:
                    self.web.handler(self.http, ("esp32", self.key), None)
            except OSError:
                pass  # browser closed the stream

        def write(self):
            while not self.closed.is_set():
                try:
                    seq, data = self.pending.get(timeout=1)
                except queue.Empty:
                    continue
                try:
                    self.sock.sendall(data)
                    if self.web.send(f"WEB {self.key} {seq} -"):
                        continue
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    # The handler may have closed after rejecting the headers.
                    # A complete response can still be queued in the other
                    # direction. Let read() drain it and own the final close.
                    return
                except OSError:
                    pass
                self.stop()

        def read(self):
            try:
                while not self.closed.is_set():
                    data = self.sock.recv(64)
                    if not data:
                        break
                    self.outgoing += 1
                    self.ack.clear()
                    if not self.web.send(f"WEB {self.key} {self.outgoing} {data.hex()}") or not self.ack.wait(6):
                        break
            except OSError:
                pass
            finally:
                self.stop()
                self.sock.close()
                with self.web.lock:
                    if self.web.clients.get(self.key) is self:
                        del self.web.clients[self.key]
                        self.web.send(f"WEB {self.key} 0 -")


class Esp:
    """Line protocol over the USB cable (see firmware/README.md). Every ESP port is tried in turn
    until one answers PING, and if the ESP goes quiet the search starts again."""

    SILENT_S = 3.0  # no PONG for this long: not (or no longer) the ESP's port

    def __init__(self, port_hint, on_event):
        self.web = None
        self.port_hint = port_hint
        self.on_event = on_event
        self.ser = None
        self.lock = threading.Lock()
        self.pos_cv = threading.Condition()
        self.query_lock = threading.Lock()
        self.pos = None
        self.connected = False
        self.version = ""
        self.greeting = []  # lines re-sent whenever the ESP (re)connects
        self.port = ""
        self._next = 0  # which candidate to try next
        self.last_pong = 0.0
        self.buzzer = None
        self.pins = None  # the board's wiring (PINS -> SPINPINS <pins> [nvs])
        self.nvs = False  # the board keeps its wiring in its flash: a release build fits it
        self.pins_asked = None  # for which firmware version PINS was asked
        self.paused = threading.Event()  # set while a new firmware is written: the port is left alone
        self.events = queue.Queue()
        threading.Thread(target=self._run, daemon=True).start()
        threading.Thread(target=self._events, daemon=True).start()

    def _events(self):
        """EV lines one after another, in the order the board sent them. (A thread each let a burst of
        EV OFFSET from a held stick land out of order, the last one applied being an older value.)"""
        while True:
            ev = self.events.get()
            try:
                if isinstance(ev, tuple):
                    self.on_print_event(*ev)
                else:
                    self.on_event(ev)
            except Exception as e:  # noqa: BLE001 - one bad event must not stop the rest
                # Even a malformed or truncated serial line can contain a Wi-Fi password.
                log("ESP event failed:", type(e).__name__)
            finally:
                del ev

    def _candidates(self):
        if self.port_hint:  # --serial: one port, or several separated by commas
            return [p for p in self.port_hint.split(",") if p]
        # USB only: the Pi's UART (/dev/serial0) never has the ESP on it, and trying it after a
        # quiet moment used to cost a running print 3 s of silence
        usb = sorted(glob.glob("/dev/serial/by-id/*Espressif*"))
        real = {os.path.realpath(p) for p in usb}
        return usb + [p for p in sorted(glob.glob("/dev/ttyACM*")) if os.path.realpath(p) not in real]

    def _find_port(self):
        cands = self._candidates()
        if not cands:
            return None
        port = cands[self._next % len(cands)]
        self._next += 1
        return port

    def _forget_wiring(self):
        # A board can be changed without changing the version string.
        self.pins = self.pins_asked = self.buzzer = None
        self.nvs = False

    def _drop(self, why):
        self.reset_at = time.monotonic()
        log("ESP:", why)
        if self.web:
            self.web.reset()
        try:
            self.ser.close()
        except Exception:  # noqa: BLE001
            pass
        self.ser = None
        self.connected = False
        self._forget_wiring()

    def _run(self):
        last_ping = 0
        waiting = False
        while True:
            if self.paused.is_set():
                if self.ser is not None:
                    self._drop("paused (firmware update)")
                time.sleep(0.2)
                continue
            if self.ser is None:
                port = self._find_port() if serial else None
                if not port:
                    self.connected = False
                    if not waiting:
                        log("ESP: waiting for USB CDC (/dev/ttyACM*)" if serial else "ESP: install python3-serial")
                        waiting = True
                    time.sleep(2)
                    continue
                waiting = False
                try:
                    self.ser = serial.Serial(port, 115200, timeout=0.05, write_timeout=1)
                    self.ser.reset_input_buffer()
                    lines = Lines()
                    self.port, opened = port, time.monotonic()
                    self.last_pong = 0.0
                    self.hello()
                except Exception as e:  # noqa: BLE001
                    log("ESP: cannot open", port, e)
                    self.ser = None
                    time.sleep(1)
                    continue
            try:
                if time.monotonic() - last_ping > 1:  # not time.time(): NTP moves it after boot
                    self.send("PING")
                    last_ping = time.monotonic()
                for line in lines.feed(self.ser.read(max(1, self.ser.in_waiting))):
                    self.on_line(line)
                quiet = time.monotonic() - max(self.last_pong, opened)
                if quiet > self.SILENT_S:  # nobody answers PING here: try the next port
                    if self.connected:
                        self._drop(f"silent on {self.port}, looking again")
                    else:
                        log("ESP: no PONG on", self.port)
                        self._drop_quiet()
            except Exception as e:  # noqa: BLE001
                self._drop(f"lost ({type(e).__name__})")
                time.sleep(1)

    def _drop_quiet(self):
        try:
            self.ser.close()
        except Exception:  # noqa: BLE001
            pass
        self.ser = None
        if len(self._candidates()) <= 1:
            time.sleep(1)  # the only port: keep knocking, but not in a tight loop

    def hello(self):
        for line in list(self.greeting):
            self.send(line)
        cb = getattr(self, "on_hello", None)  # what else a freshly (re)started board must hear
        if cb:
            cb()

    def on_line(self, line):
        """One whole line. A line that does not parse is logged and skipped: the link stays up."""
        try:
            self._handle(line)
        except (ValueError, IndexError) as e:
            log("ESP: bad line", type(e).__name__)

    def _handle(self, line):
        if line == "WEB?" or line.startswith("WEB "):
            if self.connected and self.web:
                self.web.receive(line)
        elif line.startswith("POS "):
            p = line.split()
            if len(p) != 4 or p[3] not in ("0", "1"):
                return
            angle, rpm = float(p[1]), float(p[2])
            if not math.isfinite(angle) or not math.isfinite(rpm) or rpm < 0:
                return
            with self.pos_cv:
                self.pos = (angle, rpm, p[3] == "1", time.monotonic())
                self.pos_cv.notify_all()
        elif line.startswith("PONG"):
            if not self.connected:
                log("ESP: connected on", self.port)
                self.hello()  # the greeting may have gone to a port that was not listening yet
            self.connected = True
            self.last_pong = time.monotonic()
            # Only a whole answer says the version. Boards up to 0.8.5 lose the end of a line now and
            # then (the USB driver), and "PONG SpinScreOK" taken as the version made the update check
            # see no firmware, or ask for the wiring again in the middle of it.
            m = PONG_RE.match(line)
            if m:
                v = m.group(1)
                if v != getattr(self, "version", ""):  # another firmware: its wiring has to be asked again
                    self._forget_wiring()
                self.version = v
        elif line.startswith("SPINPINS "):
            m = PINS_RE.match(line)  # a cut line must not become the board's wiring
            if m:
                self.pins = m.group(1)
                self.nvs = bool(m.group(2))
        elif line.startswith("READY"):  # ESP rebooted
            self.reset_at = time.monotonic()
            self._forget_wiring()
            if self.web:
                self.web.reset()
            self.hello()
        elif line.startswith("CFG "):  # the answer to GET: handled with the events, in order
            match = re.search(r" BUZZ (-1|[0-9]{1,2})$", line)
            if match:
                self.buzzer = int(match.group(1))
            self.events.put(line)
        elif line.startswith("EV "):
            if line == "EV STOP":  # never waits behind a slow event (a list of a big USB stick)
                threading.Thread(target=self.on_event, args=("STOP",), daemon=True).start()
            elif (hasattr(self, "on_print_event") and
                  (line in ("EV GO", "EV NO") or line.startswith(("EV RUN ", "EV PRINT", "EV RESULT ")))):
                self.events.put((line[3:], time.monotonic()))
            else:
                self.events.put(line[3:])

    def pause(self, timeout=3.0):
        """Let go of the serial port (esptool needs it). Returns the port the ESP was on."""
        if not self.connected or self.ser is None:
            return None
        port = self.port
        self.paused.set()
        end = time.monotonic() + timeout
        while self.ser is not None and time.monotonic() < end:
            time.sleep(0.05)
        return port if self.ser is None and self.port == port else None

    def resume(self):
        self.connected = False
        self.paused.clear()

    def send(self, line):
        s = self.ser
        if s is None:
            return False
        with self.lock:
            try:
                s.write((line + "\n").encode("utf-8"))
                return True
            except Exception:  # noqa: BLE001
                return False

    def query_pos(self, timeout=0.15):
        """(angle_deg, rpm, at_speed, t_mid, rtt) where t_mid = middle of the round trip."""
        # Idle polling and the job feeder can overlap. A POS reply belongs to
        # just one round trip, even while the condition releases its lock.
        with self.query_lock, self.pos_cv:
            self.pos = None
            t0 = time.monotonic()
            if not self.send("POS"):
                return None
            self.pos_cv.wait_for(lambda: self.pos is not None, timeout)
            if self.pos is None:
                return None
            a, r, ok, t1 = self.pos
            return a, r, ok, (t0 + t1) / 2, t1 - t0


# =============================================================================== mpv (projector)
class Projector:
    """One mpv instance for the whole life of the service: idle = black full screen."""

    engine = "mpv"
    # tried in order until mpv stays up (Raspberry Pi OS Lite has no desktop: mpv draws via DRM)
    FALLBACKS = [[], ["--vo=gpu", "--gpu-context=drm"], ["--vo=drm"]]

    def __init__(self, sock_path, extra_args, width):
        self.sock_path = sock_path
        self.extra = extra_args
        self.width = width
        self.proc = None
        self.lock = threading.Lock()
        self.req = 0
        self.ok = False
        self.err = ""
        self.start()

    def start(self):
        for extra in ([[]] if self.extra else self.FALLBACKS):
            if self._try(extra):
                return

    def _try(self, fallback):
        try:
            os.unlink(self.sock_path)
        except FileNotFoundError:
            pass
        cmd = ["mpv", "--idle=yes", "--force-window=yes", "--fs", "--no-audio", "--no-osc", "--osd-level=0",
               "--no-input-default-bindings", "--cursor-autohide=always", "--keep-open=no", "--hwdec=auto-safe",
               f"--input-ipc-server={self.sock_path}"] + fallback + self.extra
        try:
            self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except FileNotFoundError:
            self.err = "mpv is not installed"
            log("projector:", self.err)
            return False
        for _ in range(60):
            if os.path.exists(self.sock_path):
                time.sleep(0.6)  # still alive after opening the output?
                if self.proc.poll() is None:
                    self.ok, self.err = True, ""
                    log("projector: mpv running", " ".join(fallback + self.extra))
                    return True
                break
            if self.proc.poll() is not None:
                break
            time.sleep(0.05)
        self.err = ((self.proc.stderr.read() or b"").decode(errors="replace")[-400:]
                    if self.proc.poll() is not None else "mpv did not start")
        log("projector: mpv failed", fallback, self.err.strip()[-200:])
        try:
            self.proc.kill()
        except Exception:  # noqa: BLE001
            pass
        return False

    def cmd(self, *args, timeout=1.0):
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self.ok = False
                self.start()
            self.req += 1
            rid = self.req
            msg = json.dumps({"command": list(args), "request_id": rid}) + "\n"
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(timeout)
                s.connect(self.sock_path)
                s.sendall(msg.encode())
                buf = b""
                while True:
                    chunk = s.recv(65536)
                    if not chunk:
                        return None
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        try:
                            d = json.loads(line)
                        except ValueError:
                            continue
                        if d.get("request_id") == rid:
                            s.close()
                            return d
            except OSError:
                return None

    def get(self, prop):
        d = self.cmd("get_property", prop)
        return d.get("data") if d and d.get("error") == "success" else None

    def set(self, prop, value):
        return self.cmd("set_property", prop, value)

    def play_loop(self, path, speed, offset_px):
        self.cmd("set", "loop-file", "inf")
        self.set("video-pan-x", offset_px / float(self.width))
        self.set("speed", speed)
        self.set("pause", False)
        return self.cmd("loadfile", path, "replace")

    def show_image(self, path):
        self.cmd("set", "loop-file", "no")
        self.cmd("set", "image-display-duration", "inf")  # "set" parses the string like a command-line option
        self.set("video-pan-x", 0.0)
        loaded = self.cmd("loadfile", path, "replace")
        return bool(loaded and loaded.get("error") == "success")

    def black(self):
        reply = self.cmd("stop")
        return bool(reply and reply.get("error") == "success")


# =============================================================================== the player (projector by angle)
class AngleProjector:
    """The player runs for the whole life of the service; we talk to it over its stdin/stdout.

    Black whenever nothing else is asked for. If the controller dies, the player sees its stdin close and
    goes black; if the angle stops coming for 1 s while the light is on, it goes black by itself.
    """

    engine = "angle"

    def __init__(self, exe, args):
        self.cmdline = [exe] + list(args)
        self.auto_size = args[:2] == ["--size", "auto"]
        self.proc = None
        self.lock = threading.Lock()
        self.ok = False
        self.err = ""
        self.hz = None
        self.size = None  # (w, h) of the projector, from READY
        self.can_fit = False
        self.events = queue.Queue()  # (word, [fields]) for the print thread
        self.image_ping = threading.Event()
        self.stat = None
        self.start()

    def start(self):
        try:
            self.proc = subprocess.Popen(self.cmdline, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                         bufsize=1, encoding="utf-8", errors="replace")
        except OSError as e:
            self.ok, self.err = False, f"projector: {e}"
            log("projector:", self.err)
            return
        ready = threading.Event()
        threading.Thread(target=self._read, args=(self.proc, ready), daemon=True).start()
        if not ready.wait(5):
            log("projector: player did not say READY", self.err)

    def _read(self, proc, ready):
        for line in proc.stdout:
            line = line.strip()
            word, _, rest = line.partition(" ")
            if word == "READY":
                p = rest.split()
                try:
                    size, hz = (int(p[1]), int(p[2])), float(p[3])
                    if min(size) <= 0 or not math.isfinite(hz) or hz <= 0:
                        raise ValueError
                except (ValueError, IndexError):
                    self.ok, self.err = False, "Проверь разрешение и частоту проектора"
                    self.events.put(("ERR", self.err))
                    ready.set()
                    continue
                self.can_fit = "fit=1" in p[4:]
                self.ok, self.err, self.hz, self.size = True, "", hz, size
                log("projector:", rest)
                ready.set()
            elif word == "PONG" and self.proc is proc:
                self.image_ping.set()
            elif word == "STAT":
                try:
                    stat = [float(x) for x in rest.split()]
                    if len(stat) < 5 or not all(math.isfinite(x) for x in stat):
                        raise ValueError
                except ValueError:
                    self.events.put(("ERR", "Проектор прислал неверные данные о кадрах"))
                    continue
                self.stat = stat
            elif word in ("ERR", "INFO"):
                log("projector:", line)
                if word == "ERR":
                    self.err = rest
            if word not in ("READY", "PONG"):
                self.events.put((word, rest))
        # A restarted process has neither the loaded frames nor the running job.
        # Queue the fault even if a subsequent READY arrives before the next poll.
        self.events.put(("ERR", "пропала связь с проектором"))
        if self.proc is proc:
            self.ok, self.stat = False, None
            self.err = self.err or "projector stopped"
        log("projector: player exited", proc.wait())
        ready.set()
        time.sleep(3)  # e.g. no projector on HDMI yet: try again
        with self.lock:
            if self.proc is proc:
                self.start()

    def send(self, line):
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self.start()
            try:
                self.proc.stdin.write(line + "\n")
                self.proc.stdin.flush()
                return True
            except (OSError, ValueError, AttributeError):
                return False

    def drain(self):
        while not self.events.empty():
            self.events.get_nowait()

    def black(self):
        return self.send("BLACK")

    def show_image(self, path):
        return self.send("IMAGE " + path)

    def image_ready(self):
        # IMAGE and BLACK have no success reply. The player reads commands in
        # order, so PONG puts the boundary after any prior errors or progress.
        self.image_ping.clear()
        return self.send("PING") and self.image_ping.wait(0.5)

    def load(self, path, frames_per_turn, offset_px, reverse=False, phase_deg=0.0, fit=None):
        """reverse: the video was made for the other turning direction; phase_deg: angle of frame 0."""
        # The previous job may have been cancelled in the middle of LOAD.
        # Do not let an old, still in-flight LOADED satisfy this job.
        if not self.image_ready():
            raise PrintError("Плеер не подтвердил готовность к загрузке")
        self.drain()
        self.stat = None
        command = f"LOAD {int(frames_per_turn)} {path}"
        if fit:
            if not self.can_fit:
                raise PrintError("Обнови проигрыватель на Raspberry Pi")
            # LOADFIT is atomic. An older player must never accept it as an
            # ordinary LOAD after dropping a separate geometry command.
            params = " ".join(str(fit[key]) for key in FIT_FIELDS)
            command = f"LOADFIT {int(frames_per_turn)} {params} {path}"
            offset_px = 0
        for line in (f"OFFSET {int(offset_px)}", f"REVERSE {1 if reverse else 0}",
                     f"PHASE {float(phase_deg):.4f}", command):
            if not self.send(line):
                raise PrintError("Не удалось передать настройки проекции")

    def angle(self, deg, rpm, t_ns, rtt_ns=0):
        return self.send(f"A {deg:.4f} {rpm:.4f} {t_ns} {rtt_ns}")

    def arm(self, turns):
        if not self.send(f"ARM {turns}"):
            raise PrintError("Проектор не принял команду запуска")

    def stop(self):
        self.send("STOP")


# =============================================================================== projector test images
def write_pgm(path, w, h, row_fn):
    """row_fn(y) -> bytes of length w. Rows repeat a lot, so this is fast even in pure Python."""
    with open(path, "wb") as f:
        f.write(f"P5 {w} {h} 255\n".encode())
        for y in range(h):
            f.write(row_fn(y))


def _target_file(root, name, w, h, line):
    # The player reads asynchronously. Every edit replaces a single complete
    # picture, so dragging the handles never fills the card with test files.
    directory = os.path.join(root, "patterns")
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, name + ".pgm")
    write_pgm(path + ".tmp", w, h, line)
    os.replace(path + ".tmp", path)
    return path


def fit_pattern(root, w, h, left, right):
    """Two rails inside the projected strip [left, right), with a dim axis."""
    row = bytearray(w)
    row[left:left + 2] = row[right - 2:right] = b"\xff\xff"
    edges = bytes(row)
    cx, cy = (left + right) // 2, h // 2
    row[cx] = 64
    axis = bytes(row)
    arm = min(12, (right - left) // 2 - 3)
    row[cx - arm:cx + arm + 1] = bytes([64]) * (2 * arm + 1)
    cross = bytes(row)

    def line(y):
        if y == cy:
            return cross
        return axis if abs(y - cy) < 10 or (y - cy) % 20 < 8 else edges

    return _target_file(root, "fit", w, h, line)


OPTICS_MODES = ("focus", "center", "collimation", "runout")


def optics_pattern(root, mode, w, h, left, right):
    """Static targets in the same half-open pixel interval as the slicer's frames."""
    if mode not in OPTICS_MODES or not (0 <= left <= right - 20 and right <= w and h >= 20):
        raise ValueError("invalid optical target")
    if mode == "runout":
        return fit_pattern(root, w, h, left, right)

    width = right - left
    cx, cy = (left + right) // 2, h // 2
    dark = bytes(w)
    if mode == "center":
        axis = bytearray(w)
        axis[cx] = 255
        tick = axis.copy()
        arm = min(24, width // 4)
        tick[cx - arm:cx + arm + 1] = b"\xff" * (2 * arm + 1)

        def line(y):
            return tick if y == cy else axis
    elif mode == "collimation":
        # Compare the same two spans at successive distances. Ticks point inwards
        # so the outer width and height are unambiguous even at the canvas edge.
        top, bottom = h // 8, h - h // 8 - 1
        frame = bytearray(w)
        frame[left:right] = b"\xff" * width
        sides = bytearray(w)
        sides[left] = sides[right - 1] = 255
        length = min(12, width // 5, (bottom - top) // 5)
        horizontal = {top + (bottom - top + 1) * k // 4 for k in (1, 2, 3)}
        vertical = [left + width * k // 4 for k in (1, 2, 3)]

        def line(y):
            if y < top or y > bottom:
                return dark
            if y == top or y == bottom:
                return frame
            row = sides.copy()
            if y in horizontal:
                row[left:left + length] = row[right - length:right] = b"\xff" * length
            if min(y - top, bottom - y) < length:
                for x in vertical:
                    row[x] = 255
            return row
    else:
        # Compare resolution at both edges and on axis. In each column the same
        # alternating 1, 2 and 3 pixel bars appear in both orientations.
        size = min(48, width // 8, h // 5)
        gap = max(1, size // 6)
        top = cy - (3 * size + 2 * gap) // 2
        starts = (left + gap, cx - size - gap // 2, right - 2 * size - 2 * gap)

        def line(y):
            group, dy = divmod(y - top, size + gap)
            if not 0 <= group < 3 or dy >= size:
                return dark
            step = min(group + 1, max(1, size // 2))
            stripes = bytes(255 if (x // step) % 2 == 0 else 0 for x in range(size))
            row = bytearray(w)
            for x in starts:
                row[x:x + size] = stripes
                if (dy // step) % 2 == 0:
                    row[x + size + gap:x + 2 * size + gap] = b"\xff" * size
            return row

    return _target_file(root, "optics", w, h, line)


def pattern(root, name, w, h, offset=0, vial=400):
    key = f"{name}_{w}x{h}_{offset}_{vial}"
    p = os.path.join(root, "patterns", key + ".pgm")
    # Older versions wrote directly to the cache. A full card could leave only the header.
    if os.path.isfile(p) and os.path.getsize(p) == len(f"P5 {w} {h} 255\n") + w * h:
        return p
    cx, cy = w // 2 + offset, h // 2

    def band(x0, x1, val=255, base=0):
        r = bytearray([base]) * w
        x0, x1 = max(0, x0), min(w, x1)
        if x1 > x0:
            r[x0:x1] = bytes([val]) * (x1 - x0)
        return r

    if name == "white":
        row = bytes([255]) * w
        fn = lambda y: row
    elif name == "grid":
        lines = bytearray(w)
        for x in range(w):
            if (x - cx) % 64 in (0, 1) or abs(x - cx) < 2:
                lines[x] = 255
        full = bytes([255]) * w
        fn = lambda y: full if (y - cy) % 64 in (0, 1) else bytes(lines)
    elif name == "focus":
        half = h // 3
        a = bytearray(w)
        b = bytearray(w)
        for x in range(max(0, cx - half), min(w, cx + half)):
            a[x] = 255 if (x // 2) % 2 == 0 else 0
            b[x] = 0 if (x // 2) % 2 == 0 else 255
        z = bytes(w)
        fn = lambda y: z if abs(y - cy) >= half else (bytes(a) if (y // 2) % 2 == 0 else bytes(b))
    elif name == "circle":
        R = h * 0.4

        def fn(y):
            r = bytearray(w)
            dy = y - cy
            if abs(dy) <= R + 2:
                for rr in (R - 1, R, R + 1):
                    if abs(dy) <= rr:
                        dx = int((rr * rr - dy * dy) ** 0.5)
                        for x in (cx - dx, cx + dx):
                            if 0 <= x < w:
                                r[x] = 255
            return bytes(r)
    elif name == "center":  # rotation axis: a vertical line + short horizontal ticks
        line = band(cx - 1, cx + 2)
        tick = band(cx - 40, cx + 41)
        fn = lambda y: bytes(tick) if abs(y - cy) < 2 or abs(y - cy - h // 4) < 2 or abs(y - cy + h // 4) < 2 else bytes(line)
    elif name == "vial":  # a white bar as wide as the vial should be on the projector
        left = (w - vial) // 2 + offset
        bar = band(left, left + vial)
        fn = lambda y: bytes(bar)
    else:
        return None
    return _target_file(root, key, w, h, fn)


# =============================================================================== .spin files
MAX_TURNS = 100000  # shared with the web form, EV RUN and the display
MIN_PLAN_TURNS = 0.00001  # serialised to five decimal places in FL


def _printable_timing(frames, fps):
    # Frame counts use a signed int. The speed must survive the FL round trip.
    if not (_num(frames, True) and _num(fps, True) and frames <= 2147483647):
        return False
    return 0.00001 <= 60.0 * (fps / frames) < 100000


class SpinError(ValueError):
    """A .spin file that cannot be printed: the message is for the user (Russian, like the screen)."""


class SpinStorageError(SpinError):
    """A temporary I/O failure. Retry on the next scan instead of caching a bad archive."""


def _num(v, positive=False):
    ok = isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) <= sys.float_info.max
    return ok and (not positive or v > 0)


def check_spin_meta(meta, names=None):
    """Raise SpinError unless spin.json describes a print this controller can do. Unknown fields are fine."""
    if not isinstance(meta, dict) or meta.get("format") != "spin":
        raise SpinError("это не файл .spin (нет format: spin)")
    v = meta.get("version")
    if not isinstance(v, int) or isinstance(v, bool) or v < 1:
        raise SpinError("в spin.json нет версии формата")
    if v > SPIN_VERSION:
        raise SpinError(f"Файл .spin версии {v}. Принтер поддерживает до {SPIN_VERSION}. Обнови ПО на Raspberry Pi.")
    video = meta.get("video")
    if not isinstance(video, dict):
        raise SpinError("в spin.json нет раздела video")
    vf = video.get("file") or "video.mp4"
    if not isinstance(vf, str) or (names is not None and vf not in names):
        raise SpinError(f"в файле нет видео {vf}")
    sha = video.get("sha256")
    if sha is not None and not (isinstance(sha, str) and re.fullmatch(r"[0-9a-fA-F]{64}", sha)):
        raise SpinError("video.sha256 не похож на SHA-256")
    rot = video.get("rotation")
    if rot is not None and rot not in ROTATIONS:
        raise SpinError(f"непонятное направление вращения: {rot}")
    for k in ("frames", "frames_per_rev", "width", "height"):
        if video.get(k) is not None and not (isinstance(video[k], int) and not isinstance(video[k], bool) and 0 < video[k] <= 2147483647):
            raise SpinError(f"video.{k} должно быть положительным целым числом до 2147483647")
    if video.get("fps") is not None and not _num(video["fps"], positive=True):
        raise SpinError("video.fps должно быть > 0")
    turn = video.get("frames_per_rev") or video.get("frames")
    if video.get("frames") and turn > video["frames"]:
        raise SpinError("video.frames_per_rev больше числа кадров в видео")
    if turn and video.get("fps") and not _printable_timing(turn, video["fps"]):
        raise SpinError("video.fps и число кадров за оборот дают недопустимую скорость")
    if video.get("frame0_angle_deg") is not None and not _num(video["frame0_angle_deg"]):
        raise SpinError("video.frame0_angle_deg должно быть числом")
    plan = meta.get("plan")
    if plan is not None:
        if not isinstance(plan, dict):
            raise SpinError("plan должен быть объектом")
        for k in ("revolutions", "tolerance_pct", "revolution_s", "print_time_s", "rpm"):
            if plan.get(k) is not None and not _num(plan[k], positive=k != "tolerance_pct"):
                raise SpinError(f"plan.{k} должно быть числом > 0")
        n = plan.get("revolutions")
        if n is not None and not MIN_PLAN_TURNS <= n <= MAX_TURNS:
            raise SpinError("plan.revolutions выходит за диапазон оборотов принтера")
    return meta


def _spin_manifest(z):
    names = z.namelist()
    if "spin.json" not in names:
        raise SpinError("в файле нет spin.json")
    if names.count("spin.json") != 1 or z.getinfo("spin.json").file_size > (4 << 20):
        raise SpinError("нужен один spin.json размером до 4 МБ")
    try:
        meta = json.loads(z.read("spin.json").decode("utf-8"))
    except (ValueError, RecursionError):
        raise SpinError("spin.json не читается (это не JSON)") from None
    check_spin_meta(meta, names)
    video = meta["video"].get("file") or "video.mp4"
    if names.count(video) != 1:
        raise SpinError("в .spin несколько видео с одним именем")
    if video == "spin.json" or z.getinfo(video).is_dir() or z.getinfo(video).file_size == 0:
        raise SpinError("В .spin нет данных видео")
    return meta


def read_spin(path):
    """spin.json of a .spin file, checked. Raises SpinError."""
    try:
        with zipfile.ZipFile(path) as z:
            return _spin_manifest(z)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, RuntimeError, NotImplementedError, zlib.error, UnicodeError) as e:
        raise SpinError(f"файл .spin повреждён ({e})") from None


def extract_spin(path, dst):
    """Unpack video.mp4 (and preview.png, slicer.json) of a .spin into the folder dst, checking the
    video's SHA-256 on the way. Returns spin.json. Raises SpinError; a half-written folder is removed."""
    os.makedirs(dst, exist_ok=True)
    out = os.path.join(dst, "video.mp4")
    try:
        with zipfile.ZipFile(path) as z:
            meta = _spin_manifest(z)
            vf = meta["video"].get("file") or "video.mp4"
            want = (meta["video"].get("sha256") or "").lower()
            h = hashlib.sha256()
            with z.open(vf) as src, open(out + ".part", "wb") as f:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    h.update(chunk)
                    f.write(chunk)
            if want and h.hexdigest() != want:
                os.unlink(out + ".part")
                raise SpinError("видео в .spin повреждено: SHA-256 не совпадает (перепиши файл)")
            os.replace(out + ".part", out)
            names = z.namelist()
            for extra in ("preview.png", "slicer.json"):
                try:
                    os.unlink(os.path.join(dst, extra))
                except FileNotFoundError:
                    pass
                if extra in names and z.getinfo(extra).file_size < 8 << 20:
                    data = z.read(extra)
                    if extra == "preview.png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
                        continue
                    with open(os.path.join(dst, extra), "wb") as f:
                        f.write(data)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, RuntimeError, NotImplementedError,
            zlib.error, UnicodeError) as e:
        try:
            os.unlink(out + ".part")
        except OSError:
            pass
        if isinstance(e, OSError):
            raise SpinStorageError("Не удалось распаковать .spin. Проверь носитель и свободное место.") from e
        raise SpinError(f"файл .spin повреждён ({e})") from None
    return meta


def spin_plan(meta):
    """spin.json -> the flat plan the controller already knows from the MP4 tag and <name>.spin.json."""
    v = meta.get("video") or {}
    plan = dict(meta.get("plan") or {})
    plan["format"] = "spin"
    plan["version"] = meta.get("version")
    for k in ("frames", "fps", "width", "height", "frames_per_rev", "rotation", "frame0_angle_deg", "sha256"):
        if v.get(k) is not None:
            plan[k] = v[k]
    for k in ("name", "generator", "created", "resin"):
        if meta.get(k) is not None:
            plan[k] = meta[k]
    pr = meta.get("printer")
    if isinstance(pr, dict) and pr.get("profile_id"):
        plan["printer_profile_id"] = pr["profile_id"]
    if isinstance(pr, dict) and isinstance(pr.get("projector"), dict):
        width = pr["projector"].get("vial_width_px")
        if _num(width, positive=True):
            plan["vial_width_px"] = width
    # the centering shift the slicer already put into the frames. video.offset_px since SpinSlicer
    # 0.9; before, the same number sat in printer.projector.offset_px (and the controller shifted it again)
    baked = v.get("offset_px")
    if baked is None and isinstance(pr, dict) and isinstance(pr.get("projector"), dict):
        baked = pr["projector"].get("offset_px")
    if baked is not None:
        plan["offset_px"] = baked
    return plan


def resin_id(resin):
    """The resin a print is for: resin.id from SpinSlicer (0.9+), else made from its optics (absorption,
    refractive index), so older files of the same resin share it. None without resin data."""
    if not isinstance(resin, dict):
        return None
    if isinstance(resin.get("id"), str) and resin["id"].strip():
        return resin["id"].strip()[:40]
    a, n = resin.get("alpha_per_mm"), resin.get("n_resin")
    if not (_num(a) and _num(n)):
        return None
    return "r-" + hashlib.sha1(f"{float(a):.4f}/{float(n):.4f}".encode()).hexdigest()[:10]


def baked_offset_x(plan):
    """The horizontal centering shift already in the frames (spin.json / the MP4 tag), 0 if none."""
    v = plan.get("offset_px") if isinstance(plan, dict) else None
    if isinstance(v, (list, tuple)) and v:
        v = v[0]
    return int(v) if _num(v) and abs(v) <= 4000 else 0


FIT_FIELDS = ("width", "height", "video_width", "video_height", "source_left", "source_width", "left", "vial_width")
RESLICE = "Проверь профиль и пересчитай свет в SpinSlicer"


def sliced_width(folder, frames):
    """Width of the actual PNG strip. Some older exporters put the current
    panel value in spin.json even when the PNGs came from an earlier slice.
    None = no evidence, 0 = conflicting evidence. Never use a preview bbox."""
    try:
        with open(os.path.join(folder, "slicer.json"), encoding="utf-8") as src:
            manifest = json.load(src)
    except (OSError, ValueError, RecursionError):
        return None  # an optional, non-standard slicer attachment
    if not isinstance(manifest, dict):
        return None
    params, size = manifest.get("slice_parameters"), manifest.get("frame_size")
    if not isinstance(params, dict) or "output_res" not in params:
        return None
    width = params["output_res"]
    # A panel value alone is not proof of the width that was actually sliced.
    # Only a completed run with matching frame dimensions can override spin.json.
    if (type(width) is not int or not 20 <= width <= 8192
            or manifest.get("complete") is not True
            or type(manifest.get("frame_count")) is not int or manifest["frame_count"] != frames
            or params.get("num_frames", frames) != frames
            or not isinstance(size, list) or len(size) != 2
            or not all(type(v) is int and v > 0 for v in size) or size[0] != width):
        return 0
    return width


# =============================================================================== library
SAFE =re.compile(r"[^A-Za-z0-9._()\- Ѐ-ӿ]+")
RPM_IN_NAME = re.compile(r"_(\d+(?:\.\d+)?)rpm", re.IGNORECASE)  # OpenCAL convention: part_9rpm.mp4


def safe_name(name):
    name = os.path.basename(urllib.parse.unquote(name)).strip()
    name = SAFE.sub("_", name).strip(" .") or "print"
    if not name.lower().endswith(PRINT_EXT):
        name += ".mp4"
    if len(name) > 120:
        # Keep the extension and the job suffix used by the slicer.
        tag = hashlib.sha256(name.encode()).hexdigest()[:8]
        name = name[:86] + "-" + tag + "-" + name[-24:]
    return name


def screen_text(value, limit=60):
    """Keep each field on one serial line and cut only at a UTF-8 character boundary."""
    clean = re.sub(r"[\x00-\x1f\x7f]", " ", value)
    return clean.encode("utf-8", "replace")[:limit].decode("utf-8", "ignore")


def screen_error(reason):
    """Keep the reason on one line within the board's 160-byte receive buffer."""
    message = screen_text(str(reason), 144)
    if len(str(reason).encode("utf-8", "replace")) > 144:
        message = screen_text(message, 141).rstrip() + "…"
    return "STATE ERROR " + message


def screen_name(value):
    """Retain the suffix and version number when a name exceeds the screen's byte budget."""
    clean = screen_text(value)
    if len(value.encode("utf-8", "replace")) <= 60:
        return clean
    tail = screen_text(value[-12:], 36)
    return screen_text(value, 57 - len(tail.encode())) + "…" + tail


def probe(path):
    """frames, fps, width, height of a video (ffprobe)."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
             "stream=width,height,r_frame_rate,nb_read_packets:format_tags=comment", "-of", "json", path],
            capture_output=True, text=True, timeout=120).stdout
        d = json.loads(out)
        st = d["streams"][0]
        num, den = st["r_frame_rate"].split("/")
        fps = float(num) / float(den)
        info = {"frames": int(st["nb_read_packets"]), "fps": fps, "width": st["width"], "height": st["height"]}
        comment = (d.get("format", {}).get("tags") or {}).get("comment", "")
        try:
            plan = json.loads(comment) if comment.startswith("{") else None
        except ValueError:
            plan = None
        if isinstance(plan, dict) and str(plan.get("format", "")).startswith("spinslicer-print"):
            info["plan"] = plan
        return info
    except Exception as e:  # noqa: BLE001
        log("probe failed", path, e)
        return None


class FramePreview:
    """Up to 36 thumbnails from the first turn in file order. One decode per clip.

    A read can return the first frame while the rest are still decoding. The
    worker never calls the player, touches HDMI, or takes a printer lock.
    """
    W, H = 192, 120
    LIMIT = 36
    TIMEOUT = 25

    def __init__(self, key, path, total, fit=None):
        self.key, self.path = key, path
        self.fit = fit
        n = min(total, self.LIMIT)
        self.indices = [i * total // n for i in range(n)]
        self.cv = threading.Condition()
        self.frames = []
        self.peak = None
        self.closed = self.finished = False
        self.proc = None
        threading.Thread(target=self._decode, name="frame-preview", daemon=True).start()

    def cancel(self):
        with self.cv:
            self.closed = True
            if self.proc is not None:
                try:
                    self.proc.kill()
                except OSError:
                    pass
            self.cv.notify_all()

    def _geometry(self):
        fit = self.fit
        if not fit:
            return (f"scale={self.W}:{self.H}:force_original_aspect_ratio=decrease:"
                    f"out_range=full:flags=area,pad={self.W}:{self.H}:(ow-iw)/2:(oh-ih)/2:black,format=gray")
        # Match the player's horizontal centre and physical pixel pitch. Keep
        # any spill visible for the outside warning. Crop before enlarging:
        # a narrow source in a 4K movie must not create a giant intermediate.
        scale = min(self.W / fit["width"], self.H / fit["height"])
        zoom = scale * fit["vial_width"] / fit["source_width"]

        def axis(size, origin, limit):
            start = max(0, math.floor(-origin / zoom))
            stop = min(size, math.ceil((limit - origin) / zoom))
            length = max(1, stop - start)
            return (start, length, max(1, round(length * zoom)), round(origin + start * zoom))

        origin = (self.W - fit["width"] * scale) / 2 + fit["left"] * scale - fit["source_left"] * zoom
        x, w, tw, dx = axis(fit["video_width"], origin, self.W)
        y, h, th, dy = axis(fit["video_height"], (self.H - fit["video_height"] * zoom) / 2, self.H)
        return (f"scale=iw:ih:out_range=full,format=gray,crop={w}:{h}:{x}:{y},"
                f"scale={tw}:{th}:flags=area,pad={max(self.W, tw) + abs(dx)}:{max(self.H, th) + abs(dy)}:"
                f"{max(dx, 0)}:{max(dy, 0)}:black,crop={self.W}:{self.H}:{max(-dx, 0)}:{max(-dy, 0)}")

    def _decode(self):
        # Decode by frame ordinal, even if timestamps are irregular. Restrict
        # input to the local MP4, with fixed-size output and one decoding thread.
        select = "+".join(f"eq(n,{n})" for n in self.indices)
        vf = f"select='{select}'," + self._geometry()
        command = ["ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "1",
                   "-protocol_whitelist", "file,pipe", "-threads", "1", "-f", "mov", "-i", self.path,
                   "-map", "0:v:0", "-an", "-sn", "-frames:v", str(len(self.indices)), "-vf", vf,
                   "-vsync", "0", "-threads", "1", "-flush_packets", "1", "-f", "rawvideo", "pipe:1"]
        timer = threading.Timer(self.TIMEOUT, self.cancel)
        try:
            with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
                with self.cv:
                    self.proc = proc
                    if self.closed:
                        proc.kill()
                        return
                timer.start()
                for _ in self.indices:
                    gray = proc.stdout.read(self.W * self.H)
                    if len(gray) != self.W * self.H:
                        break
                    with self.cv:
                        if self.closed:
                            break
                        self.frames.append(gray)
                        self.cv.notify_all()
        except OSError:
            pass  # no decoder / corrupt clip: report unavailable without affecting print controls
        finally:
            timer.cancel()
            with self.cv:
                self.proc = None
                self.finished = True
                self.cv.notify_all()

    def read(self, index, obsolete=None):
        end = time.monotonic() + self.TIMEOUT
        with self.cv:
            while not self.closed:
                if obsolete and obsolete():
                    break
                if index == "peak":
                    if len(self.frames) == len(self.indices):
                        if self.peak is None:
                            # A maximum projection, not cumulative dose. Never show a partial turn.
                            self.peak = bytes(map(max, zip(*self.frames)))
                        return self.peak
                elif index < len(self.frames):
                    return self.frames[index]
                if self.finished or time.monotonic() >= end:
                    break
                self.cv.wait(0.1)
        return None

    def scanlines(self, row, obsolete=None):
        """One horizontal line per angle. Reuse the complete, immutable preview
        set and send just the requested height over the ESP bridge."""
        if type(row) is not int or not 0 <= row < self.H or not self.read("peak", obsolete):
            return None
        start = row * self.W
        with self.cv:
            if self.closed or len(self.frames) != len(self.indices):
                return None
            return b"".join(frame[start:start+self.W] for frame in self.frames)

    @classmethod
    def shifted(cls, gray, shift):
        if not shift:
            return gray
        w = cls.W
        d = min(w, abs(shift))
        pad = bytes(d)
        if shift > 0:
            return b"".join(pad + gray[i:i + w - d] for i in range(0, len(gray), w))
        return b"".join(gray[i + d:i + w] + pad for i in range(0, len(gray), w))

    @classmethod
    def outside(cls, gray, left, right):
        """Which side has bright samples past the guides? Ignore the resampling boundary
        and isolated compression noise. This only describes the small preview."""
        if not 0 <= left < right <= cls.W:
            return 0
        def bright(a, b):
            if a >= b:
                return False
            n = 0
            for y in range(0, len(gray), cls.W):
                n += sum(p >= 32 for p in gray[y+a:y+b])
                if n >= 3:
                    return True
            return False
        return int(bright(0, left-1)) + 2 * int(bright(right+1, cls.W))

    @classmethod
    def lines(cls, ticket, view):
        # 2x2 area average -> 96x60 at four bits. Exactly 45 chunks of 128
        # hex digits fit the board's 160-byte lines and 48-entry UI queue.
        g, w = view["gray"], cls.W
        side = f" {view['outside']}" if view.get("outside") else ""
        yield f"VIEW {ticket} BEGIN {view['left']} {view['right']}{side}"
        palette = "0123456789abcdef"
        pixels = "".join(palette[(g[i] + g[i + 1] + g[i + w] + g[i + w + 1] + 34) // 68]
                         for y in range(0, cls.H, 2) for i in range(y * w, y * w + w, 2))
        for i in range(0, len(pixels), 128):
            yield f"VIEW {ticket} {i // 128} {pixels[i:i + 128]}"
        yield f"VIEW {ticket} END"


class Library:
    """Prints uploaded over Wi-Fi ("lib/<name>") + prints on USB sticks ("usb/<stick>/<path>").

    A print is a plain video or a .spin file. The video inside a .spin is unpacked once into
    spin/<hash>/ (the player and ffprobe need a plain file), also for .spin files on a USB stick."""

    def __init__(self, root, usb_dirs_fn):
        self.root = os.path.join(root, "prints")
        self.thumbs = os.path.join(root, "thumbs")
        self.spin_root = os.path.join(root, "spin")
        os.makedirs(self.root, exist_ok=True)
        os.makedirs(self.thumbs, exist_ok=True)
        os.makedirs(self.spin_root, exist_ok=True)
        self.meta_path = os.path.join(root, "library.json")
        self.meta = load_json(self.meta_path, {})
        self.dirty = False
        self.generation = 0  # panel events only read this counter, never the filesystem
        self._usb_snapshot = self._usb_scan = None
        self.resume_thumbs = set(self.meta)
        self.thumb_jobs = {}
        self.thumb_worker = None
        self.frame_inputs = {}  # only already-listed .spin sources, keyed by their opaque file ID
        self.sources = {}  # IDs observed during a scan or an upload, never paths supplied by the client
        self.usb_dirs_fn = usb_dirs_fn
        self.lock = threading.Lock()
        # A screen list and two phones can all discover the same new USB file together.
        # Don't hold the global metadata lock across an extraction, probe or checksum.
        self.file_locks = [threading.RLock() for _ in range(32)]

    def _guard(self, fid):
        return self.file_locks[hash(fid) % len(self.file_locks)]

    def _save(self):
        save_json(self.meta_path, self.meta, indent=1)
        self.dirty = False

    def _flush(self):
        # A scan can discover hundreds of files. Persist the index once, including
        # changes made by any concurrent readers, instead of fsync for every row.
        with self.lock:
            if self.dirty:
                try:
                    self._save()
                except OSError as error:
                    log("could not save library cache:", error)

    def lib_path(self, name):
        return os.path.join(self.root, safe_name(name))

    def thumb_path(self, fid):
        return os.path.join(self.thumbs, hashlib.sha1(fid.encode()).hexdigest()[:16] + ".jpg")

    def thumb_file(self, fid):
        """(path, content type): the .spin preview (PNG) or a frame grabbed by ffmpeg (JPEG)."""
        jpg = self.thumb_path(fid)
        png = jpg[:-4] + ".png"
        return (png, "image/png") if os.path.exists(png) else (jpg, "image/jpeg")

    def spin_dir(self, fid):
        return os.path.join(self.spin_root, hashlib.sha1(fid.encode()).hexdigest()[:16])

    def _thumb_from_video(self, video, out):
        # A cold library scan must not start a separate decoder for every
        # pending thumbnail at once. Each output keeps just its newest request.
        try:
            stamp = self._stamp(os.stat(video))
        except OSError:
            return
        with self.lock:
            self.thumb_jobs[out] = (video, stamp)
            if self.thumb_worker is None:
                self.thumb_worker = threading.Thread(target=self._render_thumbs, name="thumbnails", daemon=True)
                try:
                    self.thumb_worker.start()
                except RuntimeError:
                    self.thumb_worker = None
                    self.thumb_jobs.clear()

    def _render_thumbs(self):
        while True:
            with self.lock:
                if not self.thumb_jobs:
                    self.thumb_worker = None
                    return
                out, job = next(iter(self.thumb_jobs.items()))
            video, stamp = job
            try:
                if self._stamp(os.stat(video)) != stamp:
                    continue
                with tempfile.TemporaryDirectory(dir=self.thumbs) as stage:
                    tmp = os.path.join(stage, "frame.jpg")
                    result = subprocess.run(
                        ["ffmpeg", "-nostdin", "-v", "error", "-threads", "1", "-filter_threads", "1",
                         "-i", video, "-vf", "scale=320:-2", "-frames:v", "1", tmp],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=25)
                    if result.returncode == 0 and self._stamp(os.stat(video)) == stamp:
                        with self.lock:
                            if self.thumb_jobs.get(out) is job:
                                os.replace(tmp, out)
            except (OSError, subprocess.SubprocessError):
                pass  # a missing decoder or USB stick must not prevent printing
            finally:
                with self.lock:
                    if self.thumb_jobs.get(out) is job:
                        del self.thumb_jobs[out]

    def _spin_info(self, fid, path):
        """Unpack and check a .spin; metadata from spin.json (ffprobe only for what it leaves out)."""
        d = self.spin_dir(fid)
        try:
            meta = extract_spin(path, d)
            info = self._spin_details(d, meta)
        except SpinStorageError:
            raise
        except SpinError as e:
            log("bad .spin", path, e)
            self._clear_thumb(fid)
            return {"error": str(e), "format": "spin"}
        self._spin_images(fid, d, info)
        return info

    @staticmethod
    def _spin_details(d, meta):
        video = os.path.join(d, "video.mp4")
        plan = spin_plan(meta)
        v = meta["video"]
        info = {k: v[k] for k in ("frames", "fps", "width", "height") if v.get(k) is not None}
        if len(info) < 4:
            info = dict(probe(video) or {}, **info)
            info.pop("plan", None)
        if not (_num(info.get("frames"), True)
                and _printable_timing(v.get("frames_per_rev") or info["frames"], info.get("fps"))):
            raise SpinError("Не удалось определить число кадров и частоту видео")
        if (v.get("frames_per_rev") or 0) > info["frames"]:
            raise SpinError("В видео не хватает кадров на полный оборот")
        info.update(plan=plan, format="spin", title=meta.get("name"),
                    sliced_width_px=sliced_width(d, info["frames"]))
        return info

    def _clear_thumb(self, fid):
        thumb = self.thumb_path(fid)
        with self.lock:
            self.thumb_jobs.pop(thumb, None)
        for p in (thumb[:-4] + ".png", thumb):
            try:
                os.unlink(p)
            except OSError:
                pass

    def _spin_images(self, fid, d, info):
        info["video"] = os.path.join(d, "video.mp4")
        info["video_stamp"] = self._stamp(os.stat(info["video"]))
        thumb = self.thumb_path(fid)
        png = thumb[:-4] + ".png"
        preview = os.path.join(d, "preview.png")
        self._clear_thumb(fid)
        if os.path.exists(preview):
            with open(preview, "rb") as src, open(png, "wb") as dst:
                dst.write(src.read())
            info["preview"] = True
        else:
            self._thumb_from_video(info["video"], thumb)

    @staticmethod
    def _stamp(st):
        return f"{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}:{st.st_ctime_ns}"

    @classmethod
    def _stat(cls, path, cached_key=None):
        st = os.stat(path)
        if not stat.S_ISREG(st.st_mode):
            raise OSError("not a regular file")
        key = f"{st.st_size}:{st.st_mtime_ns}"
        if path.lower().endswith(SPIN_EXT):
            # FAT timestamps are coarse, and a replacement stick can reuse the
            # same label, file name and length. Read only the ZIP directory.
            try:
                with zipfile.ZipFile(path) as archive:
                    members = [(i.filename, i.CRC, i.file_size) for i in archive.infolist()]
                signature = hashlib.sha256(json.dumps(members).encode()).hexdigest()[:24]
            except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, NotImplementedError, UnicodeError):
                signature = "invalid:" + cls._stamp(st)
            key += ":vial:" + signature
        else:
            key += f":{st.st_dev}:{st.st_ino}:{st.st_ctime_ns}:"
            if cached_key and cached_key.startswith(key):
                return st, cached_key  # paging through a previously listed plain video
            # FAT and Windows can report identical attributes for two different
            # clips. On selection and before exposure, also check up to 12 KiB
            # spread over the video. A normal page turn only needs stat().
            sample = hashlib.sha256()
            block = 4096
            with open(path, "rb", buffering=0) as src:
                if st.st_size <= 3 * block:
                    sample.update(src.read(3 * block))
                else:
                    for offset in (0, (st.st_size - block) // 2, st.st_size - block):
                        src.seek(offset)
                        sample.update(src.read(block))
            key += sample.hexdigest()[:24]
        return st, key

    def _cache(self, fid, info, st, key, old):
        # A manual video override belongs to the bytes the user inspected. The
        # shorter key is from controllers predating file identity tracking.
        same = old.get("key") in (key, f"{st.st_size}:{st.st_mtime_ns}")
        revs = old.get("revs") if same and info.get("format") != "spin" else None
        m = dict(info, key=key, size=st.st_size, added=old.get("added", time.time()), revs=revs)
        with self.lock:
            self.meta[fid] = m
            self.resume_thumbs.discard(fid)
            self.dirty = True
        return m

    def accept_upload(self, name, src, info, unpacked):
        """Publish only a complete, verified upload. Stage and destination share a filesystem."""
        fid = "lib/" + name
        dst = self.lib_path(name)
        with self._guard(fid):
            # Validate the resulting plan, including MP4 tags and filename RPM,
            # while the old file and all its previews are still intact.
            self._describe(fid, dst, "lib", info)
            if unpacked:
                # The original archive is the source of truth. Publish it last,
                # after staging the cache and thumbnail. Directory renames avoid
                # copying a second full video on a small SD card.
                d, thumb = self.spin_dir(fid), self.thumb_path(fid)
                backups = []
                moved = False
                try:
                    for target in (d, thumb, thumb[:-4] + ".png"):
                        if os.path.exists(target):
                            backup = os.path.join(os.path.dirname(src), ".old-" + os.path.basename(target))
                            os.replace(target, backup)
                            backups.append((target, backup))
                    os.replace(unpacked, d)
                    moved = True
                    self._spin_images(fid, d, info)
                    os.replace(src, dst)
                except OSError:
                    if moved:
                        self._clear_thumb(fid)
                        os.replace(d, unpacked)
                    for target, backup in reversed(backups):
                        os.replace(backup, target)
                    raise
            else:
                os.replace(src, dst)
                self._clear_thumb(fid)
                self._thumb_from_video(dst, self.thumb_path(fid))
            with self.lock:
                self.frame_inputs.pop(fid, None)
            st, key = self._stat(dst)
            self._cache(fid, info, st, key, {})
            return self.added(name)

    def _info(self, fid, path, listing=False):
        """Cached metadata; re-probed (a .spin: unpacked again) when the file changes."""
        with self.lock:
            old = m = self.meta.get(fid)
        st, key = self._stat(path, m.get("key") if listing and m else None)
        if m is not None and m.get("video"):
            try:
                if m.get("video_stamp") != self._stamp(os.stat(m["video"])):
                    m = None  # a truncated or replaced cache must be rebuilt from the archive
            except FileNotFoundError:
                m = None
        if m is None or m.get("key") != key:
            if path.lower().endswith(SPIN_EXT):
                info = self._spin_info(fid, path)
            else:
                info = probe(path) or {}
                self._clear_thumb(fid)
                if _printable_timing(info.get("frames"), info.get("fps")):
                    self._thumb_from_video(path, self.thumb_path(fid))
                else:
                    info = {"error": "Не удалось прочитать видео"}
            if self._stat(path)[1] != key:
                raise OSError("file changed while reading")
            m = self._cache(fid, info, st, key, old or {})
        elif m.get("format") == "spin" and m.get("video") and "sliced_width_px" not in m:
            # Upgrade a 0.8 library in place. Its extracted slicer.json sits
            # beside the video, so a large USB library need not be unpacked twice.
            m = dict(m, sliced_width_px=sliced_width(self.spin_dir(fid), m.get("frames")))
            with self.lock:
                self.meta[fid] = m
                self.dirty = True
        if fid in self.resume_thumbs:
            # A reboot may have interrupted queued JPEG generation after the
            # index was saved. Check each restored row just once.
            self.resume_thumbs.discard(fid)
            if m.get("frames") and not m.get("preview") and not os.path.isfile(self.thumb_path(fid)):
                self._thumb_from_video(m.get("video") or path, self.thumb_path(fid))
        return m

    @staticmethod
    def _sidecar(path):
        """SpinSlicer writes <name>.spin.json beside the video (the same plan as the MP4 tag)."""
        p = os.path.splitext(path)[0] + ".spin.json"
        try:
            with open(p, encoding="utf-8") as f:
                plan = json.load(f)
            return plan if isinstance(plan, dict) else None
        except (OSError, ValueError):
            return None

    @staticmethod
    def with_video_revs(f, revs):
        """A plain video's turn count, shared by the preview and the saved override."""
        rev_s = f["frames"] / f["fps"] / revs
        changed = dict(f, revs=revs, rev_s=rev_s, rpm=60.0 / rev_s,
                       frames_per_rev=max(1, round(f["frames"] / revs)))
        if f.get("revision"):
            changed["revision"] = f["revision"].partition(":")[0] + ":" + str(float(revs))
        return changed

    def _entry(self, fid, path, source, *, listing=False):
        with self._guard(fid):
            try:
                row = self._describe(fid, path, source, self._info(fid, path, listing))
            except SpinError as error:
                # One bad filename, MP4 tag or older sidecar on a USB stick
                # must not prevent another file from being opened.
                info = self.meta.get(fid) or {}
                row = {"id": fid, "name": os.path.basename(path), "source": source, "error": str(error),
                       "size": info.get("size", 0), "format": "spin" if path.lower().endswith(SPIN_EXT) else "video"}
            with self.lock:
                self.sources[fid] = (path, source)
            return row

    @staticmethod
    def _revision(m, plan):
        key = m.get("key")
        if key and m.get("format") == "spin" and isinstance(plan, dict) and plan.get("sha256"):
            # Old job history already includes the video digest in the plan.
            key = key.partition(":vial")[0] + ":vial"
        version = json.dumps([key, plan], sort_keys=True)
        revision = hashlib.sha256(version.encode()).hexdigest()[:20]
        if m.get("format") != "spin" and m.get("revs"):
            revision += ":" + str(float(m["revs"]))
        return revision

    def _file_plan(self, path, m):
        # Listing, preflight and the last check before ARM must all hash the
        # same plan, including any recovered width from the slicing run.
        if m.get("format") != "spin":
            return self._sidecar(path) or m.get("plan")
        plan = m.get("plan")
        if m.get("sliced_width_px") and isinstance(plan, dict):
            return dict(plan, vial_width_px=m["sliced_width_px"])
        return plan

    def _describe(self, fid, path, source, m):
        name = os.path.basename(path)
        # A stick mounted by another service may already have lost the Cyrillic
        # letters. Use the job title for display only. The file ID stays intact.
        if source == "usb" and m.get("format") == "spin" and ("?" in name or "\ufffd" in name):
            title = m.get("title")
            if isinstance(title, str) and title.strip():
                title = " ".join(title.split())
                name = title if title.lower().endswith(SPIN_EXT) else title + SPIN_EXT
        d = {k: v for k, v in m.items() if k not in ("key", "video", "video_stamp")}
        d.update(id=fid, name=name, source=source)
        d.setdefault("format", "video")
        plan = self._file_plan(path, m)
        d["plan"] = plan
        # A filename can be reused by an upload or a replacement USB stick.
        # Sidecar plans and the manual turns/video setting matter as well.
        d["revision"] = self._revision(m, plan)
        plan = plan if isinstance(plan, dict) else {}
        if plan.get("revolutions") not in (None, 0) and not (
                _num(plan["revolutions"]) and MIN_PLAN_TURNS <= plan["revolutions"] <= MAX_TURNS):
            raise SpinError("Проверь число оборотов в плане печати")
        if _num(plan.get("revolutions"), positive=True):
            d["plan_revs"] = float(plan["revolutions"])
        if d["format"] == "spin" or d.get("plan_revs"):
            d["tolerance_pct"] = float(plan["tolerance_pct"]) if _num(plan.get("tolerance_pct"), True) else None
        # how the frames sit on the vial's angle (SpinSlicer writes these; old videos: one turn, unknown way)
        rot = plan.get("rotation")
        d["rotation"] = rot if rot in ROTATIONS else None
        d["frame0_angle_deg"] = float(plan["frame0_angle_deg"]) if _num(plan.get("frame0_angle_deg")) else 0.0
        fpr = plan.get("frames_per_rev")
        if fpr is not None and not (_num(fpr) and 1 <= fpr <= 2147483647 and int(fpr) == fpr):
            raise SpinError("Проверь число кадров за оборот")
        fpr = int(fpr) if fpr else None
        d["frames_per_rev"] = fpr
        w = plan.get("warnings")
        d["warnings"] = [str(x) for x in w if x] if isinstance(w, list) else []
        d["resin"] = plan.get("resin") if isinstance(plan.get("resin"), dict) else None
        d["resin_id"] = resin_id(d["resin"])
        d["printer_profile_id"] = plan.get("printer_profile_id")
        d["baked_offset_px"] = baked_offset_x(plan)
        if m.get("frames") and m.get("fps"):
            if not _printable_timing(fpr or m["frames"], m["fps"]):
                raise SpinError("Проверь число кадров и частоту видео")
            if m.get("revs") and d["format"] == "video":
                return self.with_video_revs(d, m["revs"])
            dur = m["frames"] / m["fps"]
            hint = RPM_IN_NAME.search(name)
            if fpr:  # the slicer says how many frames make one turn
                rev_s = fpr / m["fps"]
            elif hint and d["format"] != "spin":  # OpenCAL-style file name
                speed = float(hint.group(1))
                if not 0.00001 <= speed < 100000:
                    raise SpinError("Проверь скорость в названии файла")
                rev_s = 60.0 / speed
            else:  # SpinSlicer: one video = one turn
                rev_s = dur
            d["rev_s"] = rev_s
            d["rpm"] = 60.0 / rev_s
            d["revs"] = dur / rev_s
        if d["format"] == "spin" and m.get("video") and not d.get("error"):
            with self.lock:
                self.frame_inputs[fid] = (path, d, m)
        return d

    def frame_source(self, fid, revision):
        """No library scan, path from a request, or unpack on a dial detent."""
        with self.lock:
            src = self.frame_inputs.get(fid)
            if not src or self.meta.get(fid) is not src[2] or revision != src[1]["revision"]:
                return None
        path, entry, m = src
        try:
            if not self._mounted(fid, path) or self._stat(path)[1] != m["key"]:
                return None
            file = os.stat(m["video"])
            if self._stamp(file) != m.get("video_stamp"):
                return None
            return entry, m["video"], (file.st_ino, file.st_size, file.st_mtime_ns)
        except OSError:
            return None

    def _usb_files(self):
        for mount in self.usb_dirs_fn():
            label = os.path.basename(mount.rstrip("/"))
            for dirpath, dirs, names in os.walk(mount):
                dirs[:] = [x for x in dirs if not x.startswith(".") and x != "System Volume Information"]
                if dirpath.count(os.sep) - mount.count(os.sep) > 2:
                    dirs[:] = []
                for n in sorted(names):
                    if n.lower().endswith(PRINT_EXT) and not n.startswith(".") and "recording" not in n.lower():
                        p = os.path.join(dirpath, n)
                        rel = os.path.relpath(p, mount)
                        yield f"usb/{label}/{rel}", p, "usb"

    def _uploaded_files(self):
        for n in os.listdir(self.root):
            p = os.path.join(self.root, n)
            if os.path.isfile(p) and not n.startswith(".") and not n.endswith(".part"):
                yield "lib/" + n, p, "lib"

    def list(self):
        out, lib = [], []
        with self.lock:
            self._usb_scan = scan = object()
        for item in self._usb_files():
            try:
                out.append(self._entry(*item, listing=True))
            except OSError:
                pass
        for item in self._uploaded_files():
            try:
                lib.append(self._entry(*item, listing=True))
            except FileNotFoundError:  # removed by another client after listdir
                pass
        lib.sort(key=lambda f: -f.get("added", 0))
        self._flush()
        # Observe USB changes during normal scans only. Ignore row order and
        # the manual turns suffix, which set_revs already announced.
        snapshot = frozenset((f["id"], f.get("revision", "").partition(":")[0]) for f in out)
        with self.lock:
            if self._usb_scan is scan and snapshot != self._usb_snapshot:
                if self._usb_snapshot is not None:
                    self.generation += 1
                self._usb_snapshot = snapshot
        return out + lib

    def _mounted(self, fid, path):
        if not fid.startswith("usb/"):
            return True
        _, label, rel = fid.split("/", 2)
        return any(os.path.basename(m.rstrip("/")) == label and os.path.join(m, rel) == path
                   for m in self.usb_dirs_fn())

    def current_video(self, job, video):
        """Validate a queued or warming job without rescanning or unpacking anything."""
        fid = job["id"]
        with self.lock:
            src, m = self.sources.get(fid), self.meta.get(fid)
        if not src or not m or m.get("error"):
            return False
        path, _ = src
        try:
            if not self._mounted(fid, path) or self._stat(path)[1] != m["key"]:
                return False
            actual = os.stat(m.get("video") or path)
            if not os.path.samestat(actual, os.fstat(video.fileno())):
                return False
            if m.get("video") and self._stamp(actual) != m.get("video_stamp"):
                return False
            plan = self._file_plan(path, m)
            return self._revision(m, plan) == job["revision"]
        except OSError:
            return False

    def resolve(self, fid):
        """id -> (entry, path of the video to play) or (None, None). A .spin plays its unpacked video."""
        with self.lock:
            source = self.sources.get(fid)
        if source is None:
            # A direct slicer request after a restart only needs the selected
            # file. Search observed names without probing the whole library.
            files = self._uploaded_files() if fid.startswith("lib/") else self._usb_files()
            source = next(((p, origin) for name, p, origin in files if name == fid), None)
        if source is None:
            return None, None
        path, origin = source
        if not self._mounted(fid, path):
            return None, None
        with self._guard(fid):
            try:
                f = self._entry(fid, path, origin)
            except OSError:
                return None, None
            self._flush()
            if f.get("error"):
                return f, None
            if f.get("format") == "spin":
                with self.lock:
                    return f, self.meta[fid].get("video")
            return f, path

    def added(self, name):
        entry = self._entry("lib/" + name, self.lib_path(name), "lib")
        self._flush()
        if not entry.get("error"):
            with self.lock:
                self.generation += 1
        return entry

    def remove(self, fid):
        if not fid.startswith("lib/") or safe_name(fid[4:]) != fid[4:]:
            return False
        with self._guard(fid):
            return self._remove_locked(fid)

    def _remove_locked(self, fid):
        with self.lock:
            self.thumb_jobs.pop(self.thumb_path(fid), None)
        source, removed = self.lib_path(fid[4:]), False
        for p in (source, self.thumb_path(fid), self.thumb_path(fid)[:-4] + ".png"):
            try:
                os.unlink(p)
                if p == source:
                    removed = True
            except FileNotFoundError:
                pass
        d = self.spin_dir(fid)
        for n in ("video.mp4", "video.mp4.part", "preview.png", "slicer.json"):
            try:
                os.unlink(os.path.join(d, n))
            except FileNotFoundError:
                pass
        try:
            os.rmdir(d)
        except OSError:
            pass
        with self.lock:
            self.meta.pop(fid, None)
            self.sources.pop(fid, None)
            self.frame_inputs.pop(fid, None)
            self._save()
            if removed:
                self.generation += 1
        return True

    def forget(self, fid):
        with self._guard(fid), self.lock:
            self.thumb_jobs.pop(self.thumb_path(fid), None)
            self.sources.pop(fid, None)
            self.frame_inputs.pop(fid, None)
            if self.meta.pop(fid, None) is not None:
                self._save()

    def set_revs(self, fid, revs, revision=None):
        """Only change the plain video that was used to preview this adjustment."""
        with self._guard(fid):
            with self.lock:
                src, m = self.sources.get(fid), self.meta.get(fid)
            if not src or not m or m.get("error") or m.get("format") == "spin":
                return False
            path, _ = src
            try:
                if not self._mounted(fid, path) or self._stat(path)[1] != m["key"]:
                    return False
                if revision is not None and revision != self._revision(m, self._sidecar(path) or m.get("plan")):
                    return False
            except OSError:
                return False
            revs = max(0.01, float(revs))
            if revs == m.get("revs"):
                return True
            with self.lock:
                self.meta[fid] = dict(m, revs=revs)
                try:
                    self._save()
                except OSError:
                    self.meta[fid] = m
                    raise
                self.generation += 1
            return True


# =============================================================================== USB sticks
class UsbWatcher:
    """Mounts USB sticks read-only under /mnt/spinprinter-usb/<dev> (Pi OS Lite does not automount)."""

    def __init__(self, base="/mnt/spinprinter-usb", extra_dirs=()):
        self.base = base
        self.extra = list(extra_dirs)
        self.mounted = {}  # dev -> mountpoint
        self.can_mount = os.geteuid() == 0 if hasattr(os, "geteuid") else False
        if self.can_mount:
            threading.Thread(target=self._run, daemon=True).start()

    def dirs(self):
        ds = list(self.mounted.values()) + [d for d in self.extra if os.path.isdir(d)]
        for d in glob.glob("/media/*/*"):  # desktop automount, if any
            if os.path.ismount(d):
                ds.append(d)
        return ds

    def _parts(self):
        out = []
        for disk in glob.glob("/sys/block/sd*"):
            name = os.path.basename(disk)
            parts = sorted(os.path.basename(p) for p in glob.glob(f"{disk}/{name}[0-9]*"))
            out += parts or [name]
        return out

    @staticmethod
    def _mount_options(device):
        # Some Pi kernels default to a single-byte charset on FAT. Conversion
        # has to happen at mount time, before listdir() gets "????.spin".
        options = "ro,noatime"
        try:
            probe = subprocess.run(["blkid", "-p", "-s", "TYPE", "-o", "value", device],
                                   capture_output=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return options
        if probe.returncode == 0:
            options += {b"vfat": ",utf8=1", b"exfat": ",iocharset=utf8"}.get(probe.stdout.strip(), "")
        return options

    def _run(self):
        os.makedirs(self.base, exist_ok=True)
        while True:
            present = set(self._parts())
            for dev in present - set(self.mounted):
                mp = os.path.join(self.base, dev)
                os.makedirs(mp, exist_ok=True)
                device = f"/dev/{dev}"
                r = subprocess.run(["mount", "-o", self._mount_options(device), device, mp], capture_output=True)
                if r.returncode == 0:
                    self.mounted[dev] = mp
                    log("USB: mounted", dev)
                else:
                    try:
                        os.rmdir(mp)
                    except OSError:
                        pass
            for dev in set(self.mounted) - present:
                mp = self.mounted.pop(dev)
                subprocess.run(["umount", "-l", mp], capture_output=True)
                try:
                    os.rmdir(mp)
                except OSError:
                    pass
                log("USB: removed", dev)
            time.sleep(2)


# =============================================================================== projector warm-up
class Warmup:
    """Lamp/LED output drifts for the first minutes. Count from the moment HDMI saw the projector."""

    def __init__(self, watch=True):
        self.since = time.monotonic()  # unknown at start: assume it was switched on with the Raspberry
        self.connected = None
        self.on_s = 0.0  # seconds the projector was on (HDMI connected) not yet added to the counter
        if watch:  # --hdmi ignore (PC tests): never say "not connected"
            threading.Thread(target=self._run, daemon=True).start()

    @staticmethod
    def _status():
        st = None
        for p in glob.glob("/sys/class/drm/card*-HDMI-A-*/status"):
            try:
                v = open(p).read().strip()
            except OSError:
                continue
            st = st or v == "connected"
        return st  # None = cannot tell (not a Pi / no DRM)

    def _run(self):
        while True:
            c = self._status()
            if c and self.connected is False:
                self.since = time.monotonic()  # projector just plugged in / switched on
                log("projector: HDMI connected")
            self.connected = c
            time.sleep(1)
            if c:
                self.on_s += 1.0

    def take_on_s(self):
        s, self.on_s = self.on_s, 0.0
        return s

    def left(self, minutes):
        if self.connected is False:
            return None  # not connected at all
        return max(0.0, minutes * 60 - (time.monotonic() - self.since))


# =============================================================================== the print job
class PrintError(Exception):
    pass


# The printer profile (GET /api/printer): what SpinSlicer needs for its maths, edited on the web
# page. key in settings["profile"] -> (kind, min, max); None = not known yet (the slicer keeps its own)
PROFILE_FIELDS = {
    "irradiance_mw_cm2": (float, 0.0, 1000.0),  # projector, on the axis, at full white
    "contrast": (float, 1.0, 1e7),
    "vial_diameter_mm": (float, 1.0, 500.0),
    "vial_wall_mm": (float, 0.0, 50.0),
    "vial_n": (float, 1.0, 3.0),  # refractive index of the vial glass
    "motor_gear": (float, 0.01, 1000.0),
    "motor_dir": (str, None, None),  # ccw_from_top | cw_from_top: how the vial really turns
}
PROFILE_DEFAULTS = {"irradiance_mw_cm2": None, "contrast": None, "vial_diameter_mm": None, "vial_wall_mm": None,
                    "vial_n": None, "motor_gear": 1.0, "motor_dir": "ccw_from_top"}


def _setting_number(value):
    """Keep numeric strings from older clients, never treat a switch as a measurement."""
    if isinstance(value, bool) or (isinstance(value, str) and "_" in value):
        return None
    try:
        x = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return x if math.isfinite(x) else None


class _MotorStop:
    """Track one stop across USB timeouts. Its identity also fences late POS replies."""
    def __init__(self, previous, pending):
        self.pending = pending or bool(previous and previous.pending)
        self.lost = bool(previous and previous.lost)
        self.terminal = previous.terminal if previous else None


class Printer:
    """Exposure = a whole number of turns, ended exactly on the turn boundary.

    The video plays at its own frame rate (every frame the same time on screen) and the
    motor is the slave: the controller trims the motor speed so the vial angle follows the video.
    Faults (ESP silent, motor off speed, video stalled) switch the light off at once.
    """

    def __init__(self, esp, proj, lib, data, proj_w, proj_h, warm):
        self.esp, self.proj, self.lib, self.warm = esp, proj, lib, warm
        self.data, self.pw, self.ph = data, proj_w, proj_h
        self.settings_path = os.path.join(data, "settings.json")
        self.save_lock = threading.RLock()
        self.history_path = os.path.join(data, "history.json")
        self.settings = load_json(self.settings_path, {})
        defaults = {"factor": 1.0, "delay_s": 3, "default_revs": 5, "warmup_min": 5, "last_id": "",
                    "offset_px": 0, "vial_px": 400, "display_fps": 60.0}
        for k, v in defaults.items():
            self.settings.setdefault(k, v)
        prof = self.settings.get("profile")
        prof = prof if isinstance(prof, dict) else {}
        for k, v in PROFILE_DEFAULTS.items():
            prof.setdefault(k, v)
        self.settings["profile"] = prof
        if not self.settings.get("printer_id"):  # made once, stays for the life of the SD card
            self.settings["printer_id"] = "printer-" + uuid.uuid4().hex[:8]
            self.save_settings()
        self.settings.setdefault("printer_name", "")
        # the vial calibration was really made (on the screen, the page or from the slicer): until
        # then offset 0 / width 400 are only defaults and the profile does not offer them as values
        self.settings.setdefault("calibrated", self.settings["vial_px"] != 400 or self.settings["offset_px"] != 0)
        # 0.8.15 recorded the HDMI mode in the newest saved pair of edges.
        # Older manual measurements may have no corresponding history at all.
        history = self.settings.get("fit_history")
        if (self.settings["calibrated"] and "fit_mode" not in self.settings
                and isinstance(history, list) and history and isinstance(history[0], dict)):
            last = history[0]
            mode = last.get("mode")
            span, offset = self.settings["vial_px"], self.settings["offset_px"]
            if (isinstance(mode, list) and len(mode) == 2 and all(type(v) is int and v > 0 for v in mode)
                    and type(span) is int and type(offset) is int):
                x = (mode[0] - span) // 2 + offset
                if 0 <= x < x + span <= mode[0] and (last.get("left"), last.get("right")) == (x, x + span):
                    self.settings["fit_mode"] = mode
        self.settings.setdefault("prints", 0)
        self.settings.setdefault("projector_s", 0.0)  # how long the projector has been on, all in all
        self.counters_saved = time.monotonic()
        self.fw_offer = None  # a firmware for the board (firmware_info), offered on its screen
        self.fw_board = None  # wiring and connection that received the offer
        self.fw_state = {"state": "idle", "msg": ""}  # idle | flashing | ok | error
        self.update = None  # what the last "Check for updates" found: {tag, version, pi, fw}
        self.preview = self.view_ticket = None
        self.view_lock = threading.Lock()
        self.view_running = False
        self.shapes = {}  # file id -> (preview stamp, SHAPE lines or None)
        self.upd_state = {"state": "idle", "msg": ""}  # idle | checking | none | available | updating | error
        # an update of the Raspberry ran before this start: say how it went once the board is there
        self.update_done = self.settings.pop("update_pending", None)
        if self.update_done:
            try:
                self.save_settings()
            except OSError as e:
                log("cannot clear update marker:", e)
        self.history = load_json(self.history_path, [])
        self.on_profile = None  # called after the profile changes (mDNS name)
        self.state = "idle"  # idle | wait | print | done | error
        self.wait = None  # (seconds, kind) while waiting before the light
        self.job = None
        self.request = None  # the last print sent from SpinSlicer that waits for a yes on the screen
        self.board_dir_inv = None  # the board's DIR setting, as it last said (CFG)
        self.board_gear = None  # once reported, only the board can change this ratio
        self.unconfirmed_motor = set()  # CFG fields that differ from the last successful save
        self.msg = ""
        self.sync_ms = None
        self.drops = 0
        self.stop_flag = threading.Event()
        self.stop_reason = ""  # who stopped the last print: shown on the page and in the log
        self.motor_rpm = 0.0
        self.motor_requested = False  # manual spin requested before the next POS sample
        self._motor_stop = None
        self.motor_angle = 0.0
        self.pattern = "black"
        self.optics = None  # static target owned by the screen, independent of FIT
        self.optics_end_pending = False
        self.fit_owner = None  # web / screen while the projector shows the vial edges
        self.fit_tmp = None
        self.fit_bounds = None  # unsaved [left, right) in projector pixels
        self.wifi_busy = False
        self.wifi = Wifi()
        self.http_port = 80
        self.esp_list = []
        self.list_generation = time.monotonic_ns() % 2_000_000_000
        self.list_selection = []  # (file id, revision, setup) for this displayed page only
        self.lock = threading.RLock()  # start / ask / answer: one at a time
        self.job_seq = 0  # +1 for every print started: /api/state says which print is which
        self.angle_mode = getattr(proj, "engine", "mpv") == "angle"
        self.last_pos = None  # (angle, rpm, at_speed, t_mid, received) from the job's angle feeder
        self.last_stop = 0.0
        esp.on_print_event = self._queued_print
        esp.on_hello = self.board_hello

    # ---- persistence
    def save_settings(self, changes=None):
        with self.save_lock:  # the print thread and a web request may save at the same moment
            # A pending edit stays invisible to GET /api/state and the screen until the rename succeeds.
            save_json(self.settings_path, {**self.settings, **changes} if changes else self.settings, indent=1)
            if changes:
                self.settings.update(changes)

    def save_history(self, entry=None, *, latest=None):
        with self.save_lock:
            history = (self.history + [entry] if entry else self.history)[-200:]
            if latest is not None:
                history[-1] = latest
            save_json(self.history_path, history, indent=1, ensure_ascii=False)
            self.history = history

    def busy(self):
        return self.state in ("wait", "print")

    @property
    def motor_stopping(self):
        stop = self._motor_stop
        return bool(stop and stop.pending)

    def file_in_use(self, fid):
        return bool((self.busy() and self.job and self.job.get("id") == fid) or
                    (self.request and self.request["state"] == "waiting_confirm" and self.request["id"] == fid))

    def controls_busy(self):
        return (self.busy() or self.motor_stopping or self.fit_owner is not None or self.optics is not None or self.wifi_busy
                or (self.request is not None and self.request["state"] == "waiting_confirm")
                or self.fw_state["state"] == "flashing" or self.upd_state["state"] == "updating")

    def exposure_pct(self):
        """Absolute percent for the screen. FL BEGIN still carries the old rounded delta."""
        return f"{100 * self.settings['factor']:.2f}".rstrip("0").rstrip(".")

    SETTINGS_ERROR = "Не удалось записать настройки"
    MOTOR_SYNC_ERROR = "Настройки мотора не сохранились. Попробуй ещё раз"
    STALE_PROFILE = "Профиль изменился"
    GEAR_ON_BOARD = "Передаточное число меняется на экране принтера"
    PREVIEW_ERROR = "Проектор не принял изображение"
    CONTROL_LIMITS = {"factor": (0.3, 3.0), "warmup_min": (0, 60), "delay_s": (0, 600)}

    def set_controls(self, changes, *, resin=None, screen=False):
        """A waiting job keeps its timing and both exposure corrections."""
        with self.lock:
            if self.controls_busy():
                return "busy"
            edits = {}
            for key, raw in changes.items():
                if key not in self.CONTROL_LIMITS:
                    return "Неизвестный параметр настроек"
                lo, hi = self.CONTROL_LIMITS[key]
                value = _setting_number(raw)
                if value is None or not lo <= value <= hi:
                    return f"Для {key} нужно число от {lo:g} до {hi:g}"
                edits[key] = round(value, 4) if key == "factor" else value
            if resin is not None:
                rid, value = resin
                if not isinstance(rid, str) or not 1 <= len(rid.strip()) <= 40 or not rid.strip().isprintable():
                    return "Нужен идентификатор смолы длиной до 40 символов"
                value = _setting_number(value)
                if value is None or not 0.3 <= value <= 3.0:
                    return "Коэффициент смолы должен быть от 0,3 до 3"
                factors = dict(self.settings.get("resin_factors") or {})
                factors[rid.strip()] = round(value, 4)
                edits["resin_factors"] = factors
            if not edits:
                return "Не указаны настройки"
            try:
                self.save_settings(edits)
            except OSError:
                return self.SETTINGS_ERROR
            if "factor" in edits:
                self.esp.send(("EXPOSURE SAVED " if screen else "EXPOSURE ") + self.exposure_pct())
            return None

    # ---- exposure maths
    def display_hz(self):
        # READY reports the current output. Before it arrives, use the last measurement or
        # the same 60 Hz default as a fresh installation.
        for hz in (getattr(self.proj, "hz", None), self.settings.get("display_fps")):
            if _num(hz, positive=True):
                return hz
        return 60.0

    @staticmethod
    def frames_per_turn(f):
        # LOAD and the speed limit must use the same count, including for plain videos.
        if f.get("frames_per_rev"):
            return f["frames_per_rev"]
        if f.get("fps") and f.get("rev_s"):
            return max(1, round(f["rev_s"] * f["fps"]))
        return f.get("frames") or 0

    def max_rpm(self, f):
        frames = self.frames_per_turn(f)
        if not frames:
            return 0.0
        # Never round up past the last refresh when sending the four-decimal limit to the board.
        limit = min(self.RPM_RANGE[1], 60.0 * self.display_hz() / frames)
        return math.floor(limit * 10000 + 1e-9) / 10000

    def cadence_ok(self, f, rpm):
        # At 24 fps on 60 Hz a frame lasts two or three refreshes. In angle mode it is
        # the actual speed after dose correction, not the video's fps, that sets the cadence.
        fps = self.frames_per_turn(f) * rpm / 60.0 if self.angle_mode else f.get("fps")
        r = self.display_hz() / fps if fps else 0
        return r >= 1.0 - 1e-9 and abs(r - round(r)) < 0.02

    # The light can only go off on a whole turn. With frames by angle the speed is free, and
    # the dose of a turn grows with its time: the fraction the slicer asked for (5.35 turns) is made
    # up by turning a little slower (5 turns at 4.00 * 5 / 5.35 = 3.74 rpm), so the dose is the plan's.
    SPEED_TRIM = 0.20          # at most this far from the video's own speed
    RPM_RANGE = (1.0, 30.0)    # what the board's motor does (config.h RPM_MIN / RPM_MAX)

    def speed_for(self, rpm, revs, need):
        """The speed that gives `need` turns' dose in `revs` turns, or None (out of range)."""
        if not self.angle_mode or not need or need <= 0 or revs < 1:
            return None
        r = rpm * revs / need
        if abs(r / rpm - 1.0) > self.SPEED_TRIM + 1e-9 or not (self.RPM_RANGE[0] <= r <= self.RPM_RANGE[1]):
            return None
        return r

    def best_turns(self, f, need):
        """Pick the closest whole turn that keeps the light time and fits HDMI and motor limits.

        Speed is monotonic in turns, so an interval works even when a faster source needs
        many fewer turns. Keep in step with bestTurns() on the display. Ties go slower.
        """
        near = max(1, math.ceil(need - 0.5))
        if self.angle_mode:
            rpm = f["rpm"]
            low = max(1, math.ceil(need * self.RPM_RANGE[0] / rpm - 1e-9))
            high = math.floor(need * self.max_rpm(f) / rpm + 1e-9)
            if low <= high:
                n = min(max(near, low), high)
                if self.speed_for(rpm, n, need) is not None:
                    return n
        # No exact solution within the trim range. Show the deviation or the speed
        # error in the normal way. _check still enforces the measured refresh rate.
        return near

    # A rating adjusts the named resin independently of the global setting.
    # The target light time includes both factors exactly once.
    def resin_factor(self, f):
        rid = f.get("resin_id") if isinstance(f, dict) else None
        return float((self.settings.get("resin_factors") or {}).get(rid, 1.0)) if rid else 1.0

    @staticmethod
    def exposure_target(factor, resin_factor):
        return round(100 * factor * resin_factor, 2)

    def exposure_reference(self, f):
        """Turns at the file's nominal speed corresponding to 100%.

        A .spin with no dose calculation used to start with default_revs.
        Use that same reference for each new plan, never the rounded number
        of turns produced by a previous correction. Untagged videos stay manual.
        """
        if f.get("plan_revs"):
            return f["plan_revs"]
        if f.get("format") == "spin":
            return int(self.settings["default_revs"])
        return None

    def plan_for(self, f, revs=None, factor=None, rpm=None, *, suggest_turns=False):
        """revolutions to expose, the speed and time, and how far the dose is from the slicer's plan."""
        factor = float(self.settings["factor"] if factor is None else factor)
        rf = self.resin_factor(f)
        plan = self.exposure_reference(f)
        need = plan * factor * rf if plan else None
        manual = rpm is not None
        if manual:
            if not self.angle_mode:
                raise PrintError("ручная скорость доступна только в режиме angle")
            if not _num(rpm) or not self.RPM_RANGE[0] <= rpm <= self.RPM_RANGE[1]:
                raise PrintError("скорость должна быть от 1 до 30 об/мин")
            if suggest_turns and revs is None and need:
                # Match the dial's planTurns at a fixed speed. Only a preview
                # can infer turns; starting always requires the reviewed count.
                revs = max(1, math.floor(need * rpm / f["rpm"] + .5))
            if not _num(revs, positive=True) or int(revs) != revs:
                raise PrintError("задайте целое число оборотов больше нуля")
        elif revs is None and need:
            revs = self.best_turns(f, need)
        elif revs is None:
            revs = int(self.settings["default_revs"])
        if revs > MAX_TURNS:
            raise PrintError("Больше 100 000 оборотов. Уменьши экспозицию или задай обороты вручную.")
        revs = max(1, int(revs))
        if rpm is None and need:
            rpm = self.speed_for(f["rpm"], revs, need)
        exact = rpm is not None and not manual
        rpm = rpm or f["rpm"]
        rev_s = 60.0 / rpm
        fit = self.projection_fit(f)
        d = {"revs": revs, "time_s": revs * rev_s, "rpm": rpm, "rev_s": rev_s, "dose_exact": exact,
             "speed_trim_pct": 100.0 * (rpm / f["rpm"] - 1.0), "factor": factor, "plan_revs": f.get("plan_revs"),
             "reference_revs": plan,
             "resin_id": f.get("resin_id"), "resin_factor": rf,
             "effective_pct": self.exposure_target(factor, rf) if plan else None,
             "tolerance_pct": f.get("tolerance_pct"), "cadence_ok": self.cadence_ok(f, rpm),
             "reversed": self.reversed(f), "other_printer": self.other_printer(f),
             # Existing slicers interpret vial_mismatch as a hard request to
             # re-slice. A resolved difference is described by vial_fit instead.
             "vial_mismatch": False, "vial_fit": fit, "max_rpm": self.max_rpm(f) if self.angle_mode else None,
             "warnings": (f.get("warnings") or []) + ([self.size_warning(f)] if not fit and self.size_mismatch(f) else [])}
        if plan:
            # dose ~ turns x time of a turn: 0 when the speed made up the fraction
            d["dose_dev_pct"] = 100.0 * (revs * (f["rpm"] / rpm) / need - 1.0)
            if manual:
                d["dose_exact"] = abs(d["dose_dev_pct"]) < 1e-9
        return d

    # ---- how the video's frames sit on the vial
    @property
    def motor_dir(self):
        d = self.settings["profile"].get("motor_dir")
        return d if d in ROTATIONS else "ccw_from_top"

    def reversed(self, f):
        """The slicer made the frames for the other turning direction: play them backwards."""
        return bool(f.get("rotation")) and f["rotation"] != self.motor_dir

    def other_printer(self, f):
        pid = f.get("printer_profile_id")
        return bool(pid) and pid != self.settings["printer_id"]

    def size_mismatch(self, f):
        """The video is not the projector's size: it would be scaled, and the part with it."""
        w, h = f.get("width"), f.get("height")
        return bool(w and h and self.pw and self.ph and (int(w), int(h)) != (int(self.pw), int(self.ph)))

    def projection_fit(self, f):
        """One immutable mapping for the plan, display preview and player.
        No saved edges means the legacy canvas behaviour, never a made-up 400 px vial."""
        s = self.settings
        if not s.get("calibrated"):
            return None
        if not self.angle_mode:
            raise PrintError("Для печати по краям колбы нужен режим angle")
        if getattr(self.proj, "can_fit", True) is False:
            raise PrintError("Обнови проигрыватель на Raspberry Pi")
        if not self._fit_mode_matches(s):
            raise PrintError("Сменился режим HDMI. Выставь края колбы заново")
        if type(s["vial_px"]) is not int or type(s["offset_px"]) is not int:
            raise PrintError("Выставь края колбы заново")
        left, right = self._vial_bounds()
        width = right - left
        if not (20 <= width and 0 <= left < right <= self.pw <= 8192 and 0 < self.ph <= 8192):
            raise PrintError("Выставь края колбы заново")
        sw, sh = f.get("width"), f.get("height")
        if not all(type(v) is int and 0 < v <= 8192 for v in (sw, sh)) or f.get("sliced_width_px") == 0:
            raise PrintError(RESLICE)
        plan = f.get("plan") if isinstance(f.get("plan"), dict) else {}
        source = plan.get("vial_width_px")
        known = source is not None
        if not known:
            # Unlabelled movies are accepted pixel-for-pixel only. The decoder
            # still verifies every frame against the actual saved boundaries.
            if (sw, sh) != (self.pw, self.ph):
                raise PrintError("Нет ширины колбы для этого разрешения. " + RESLICE)
            source = width
        if not _num(source, positive=True) or not 20 <= source <= sw or int(source) != source:
            raise PrintError(RESLICE)
        source = int(source)
        baked = plan.get("offset_px", 0)
        if isinstance(baked, (list, tuple)) and baked:
            baked = baked[0]
        if not _num(baked) or abs(baked) > 4000 or int(baked) != baked:
            raise PrintError(RESLICE)
        source_left = (sw - source) // 2 + int(baked)
        if not 0 <= source_left <= sw - source:
            raise PrintError("Края колбы за пределами видео. " + RESLICE)
        return {"width": self.pw, "height": self.ph, "video_width": sw, "video_height": sh,
                "source_left": source_left, "source_width": source, "left": left, "vial_width": width,
                "known": known, "scaled": source != width}

    def size_warning(self, f):
        return (f"кадры {f['width']}×{f['height']}, проектор {self.pw}×{self.ph}: картинка растянется, "
                "размер детали и ширина колбы не совпадут. Нарежь под разрешение проектора")

    def _fit_mode_matches(self, s):
        size = getattr(self.proj, "size", None)
        return (s.get("fit_mode", [self.pw, self.ph]) == [self.pw, self.ph]
                and (not size or size == (self.pw, self.ph)))

    def offset_for(self, f):
        """The centering shift to apply: the printer's calibration minus what the frames already have."""
        return int(self.settings["offset_px"]) - int(f.get("baked_offset_px") or 0)

    def annotate(self, files):
        for f in files:
            f["reversed"] = self.reversed(f)
            f["other_printer"] = self.other_printer(f)
            f["size_mismatch"] = self.size_mismatch(f)
        return files

    # ---- the printer profile for SpinSlicer
    def profile_revision(self, snapshot=None):
        """Only operator edits count. A change in free disk space is not a new profile."""
        with self.lock:
            s = self.settings if snapshot is None else snapshot
            values = [s["printer_id"], s.get("printer_name"), s["profile"], self.pw, self.ph,
                      s.get("calibrated"), s["vial_px"], s["offset_px"], self._fit_mode_matches(s)]
            return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()[:16]

    def profile(self):
        with self.lock:
            s = self.settings.copy()
            p = s["profile"] = s["profile"].copy()
            direction, hz, revision = self.motor_dir, self.display_hz(), self.profile_revision(s)
        return {
            "api": API_VERSION, "spin_version": SPIN_VERSION, "features": FEATURES,
            "revision": revision,
            "id": s["printer_id"], "name": s.get("printer_name") or socket.gethostname(),
            "projector": {"width": self.pw, "height": self.ph, "hz": hz,
                          "irradiance_mw_cm2": p.get("irradiance_mw_cm2"), "contrast": p.get("contrast")},
            "vial": {"diameter_mm": p.get("vial_diameter_mm"), "wall_mm": p.get("vial_wall_mm"),
                     "n_glass": p.get("vial_n")},
            # null until calibrated: a default is not a measurement, the slicer keeps its own
            "calibration": ({"offset_px": s["offset_px"], "offset_x_px": s["offset_px"],
                             "center_offset_px": [s["offset_px"], 0], "vial_width_px": s["vial_px"]}
                            if s.get("calibrated") and self._fit_mode_matches(s) else
                            {"offset_px": None, "offset_x_px": None, "center_offset_px": None, "vial_width_px": None}),
            "motor": {"gear": p.get("motor_gear"), "direction": direction},
            "exposure": {"factor": s["factor"]},
            "software": {"controller": VERSION, "firmware": self.esp.version or None,
                         # Older slicers use these keys to check on-device confirmation support.
                         "spinpi": VERSION, "spinscreen": self.esp.version or None,
                         "engine": "angle" if self.angle_mode else "mpv"},
            "storage": {"free_gb": free_gb(self.data)},  # SpinSlicer checks there is room before sending
        }

    def set_profile(self, b):
        """Edit from the web page: {"name": …, "irradiance_mw_cm2": …, …}; empty / null = not known."""
        with self.lock:
            if not isinstance(b, dict):
                return "Нужен JSON-объект"
            if "revision" in b and b["revision"] != self.profile_revision():
                return self.STALE_PROFILE
            if self.controls_busy():
                return "busy"
            if self.unconfirmed_motor and ("motor_dir" in b or "motor_gear" in b):
                self.esp.send("GET")
                return self.MOTOR_SYNC_ERROR
            return self._set_profile(b)

    def _set_profile(self, b):
        if not b.keys() - {"revision"} or b.keys() - {"revision", "name", *PROFILE_FIELDS}:
            return "Проверь поля профиля принтера"
        edits = {}
        if "name" in b:
            name = b["name"] if b["name"] is not None else ""
            if not isinstance(name, str) or not name.strip().isprintable() or len(name.strip()) > 40:
                return "Имя принтера должно быть строкой длиной до 40 символов"
            edits["printer_name"] = name.strip()
        prof = dict(self.settings["profile"])
        if "vial_diameter_mm" in b or "vial_wall_mm" in b:
            # Validate the pair together, including numeric strings in an older profile.
            b = {"vial_diameter_mm": prof["vial_diameter_mm"], "vial_wall_mm": prof["vial_wall_mm"], **b}
        for k, (kind, lo, hi) in PROFILE_FIELDS.items():
            if k not in b:
                continue
            v = b[k]
            if kind is str:
                if v not in ROTATIONS:
                    return f"{k}: {' / '.join(ROTATIONS)}"
                prof[k] = v
                if k == "motor_dir" and self.board_dir_inv is not None:
                    prof["motor_dir_inv"] = self.board_dir_inv
            elif v is None or v == "":
                prof[k] = PROFILE_DEFAULTS[k]
            else:
                v = _setting_number(v)
                if v is None:
                    return f"Для {k} нужно число"
                if not (lo <= v <= hi or (k == "contrast" and v == 0)):  # SpinSlicer's ideal black
                    return f"{k}: от {lo:g} до {hi:g}"
                prof[k] = v
        if "vial_diameter_mm" in b:
            diameter, wall = prof["vial_diameter_mm"], prof["vial_wall_mm"]
            if diameter is not None and wall is not None and diameter <= 2 * wall:
                return "Диаметр колбы должен быть больше двойной толщины стенки"
        direction_changed = prof["motor_dir"] != self.motor_dir
        if (direction_changed or prof["motor_gear"] != self.settings["profile"]["motor_gear"]) and (
                self.motor_requested or self.motor_rpm != 0):
            return "busy"
        if "motor_gear" in b and self.board_gear is not None and prof["motor_gear"] != self.board_gear:
            return self.GEAR_ON_BOARD
        edits["profile"] = prof
        if all(self.settings.get(k) == v for k, v in edits.items()):
            return None
        err = self._save_profile(edits)
        if not err and direction_changed:
            self.esp.send(f"MDIR {'ccw' if self.motor_dir == 'ccw_from_top' else 'cw'}")
        return err

    def _save_profile(self, edits):
        try:
            self.save_settings(edits)
        except OSError:
            return self.SETTINGS_ERROR
        if self.on_profile:
            try:
                self.on_profile()
            except OSError as e:  # the periodic mDNS refresh can publish the saved name later
                log("profile announcement:", e)
        return None

    def status(self):
        with self.lock:
            j, state, request, manual = self.job, self.state, self.request_view(), self.motor_requested
            stopping, rpm = self.motor_stopping, self.motor_rpm
        left = self.warm.left(self.settings["warmup_min"])
        d = {"state": state, "msg": self.msg, "esp": self.esp.connected, "esp_version": self.esp.version,
             "projector": self.proj.ok, "projector_err": self.proj.err[-200:] if not self.proj.ok else "",
             "hdmi": self.warm.connected, "warmup_left_s": left, "wait": self.wait,
             "sync_ms": self.sync_ms, "drops": self.drops, "motor_rpm": rpm, "manual_motor": manual,
             "motor_angle": self.motor_angle % 360, "settings": self.settings, "pattern": self.pattern, "fit": self.fit_owner,
             "optics": self.optics,
             "history": self.history[-8:], "version": VERSION, "request": request,
             "engine": "angle" if self.angle_mode else "mpv", "firmware": self.firmware_view(),
             "update": self.update_view()}
        if stopping:
            d["motor_stopping"] = True
        if j:
            d["job"] = {k: j.get(k) for k in ("seq", "id", "file", "rpm", "revs", "time_s", "factor", "plan_revs",
                                              "reversed", "effective_pct", "resin_factor")}
            d["job"].update(turn=j.get("turn", 0), left_s=j.get("left_s", j["time_s"]),
                            progress=j.get("progress", 0.0))
            if state == "wait" and d["wait"] and d["wait"][1] == "frames":
                d["job"].update(decoded_frames=j.get("decoded_frames", 0), frames_per_rev=j.get("frames_per_rev"))
        return d

    @staticmethod
    def _fields(obj, keys):
        return {key: obj[key] for key in keys if key in obj}

    def panel_status(self):
        """Small event for the browser. The ESP link acknowledges every 64 bytes.
        Keep full history, slicer metadata and calibration off the live stream.
        """
        state = self.status()
        d = self._fields(state, ("state", "msg", "esp", "esp_version", "projector", "hdmi", "warmup_left_s",
                                 "wait", "motor_rpm", "manual_motor", "motor_stopping", "drops", "fit", "optics",
                                 "version", "engine"))
        d["library_rev"] = self.lib.generation
        d["settings"] = self._fields(state["settings"], ("last_id", "delay_s", "factor", "warmup_min", "default_revs"))
        d["profile_rev"] = self.profile_revision()
        if state.get("job") and d["state"] in ("wait", "print"):
            d["job"] = self._fields(state["job"], ("file", "rpm", "revs", "turn", "left_s", "progress",
                                                    "decoded_frames", "frames_per_rev"))
        req = state.get("request")
        if req and req.get("state") == "waiting_confirm":
            d["request"] = self._fields(req, ("state", "name"))
        for key in ("firmware", "update"):
            d[key] = {"state": state[key]["state"]}
        d["history"] = [self._fields(h, ("n", "file", "result")) for h in state["history"][-1:]]
        if d["state"] == "done" and d["history"] and self._coverage(state["history"][-1]):
            d["history"][0].update(self._fields(state["history"][-1], ("presented_frames", "frames_per_rev")))
        return d

    def panel_files(self):
        files = []
        for f in self.annotate(self.lib.list()):
            item = self._fields(f, ("id", "name", "title", "format", "source", "rpm", "frames", "rev_s", "revs",
                                    "fps", "width", "height", "plan_revs", "tolerance_pct", "warnings", "error",
                                    "size", "preview", "revision", "other_printer", "reversed"))
            if f.get("resin"):
                item["resin"] = self._fields(f["resin"], ("name",))
            if f.get("rpm") and not f.get("error"):
                item["reference_revs"] = self.exposure_reference(f)
                try:
                    plan = self.plan_for(f)
                except PrintError:
                    pass  # the file still opens for a manual adjustment
                else:
                    item["suggested"] = self._fields(plan, ("rpm", "time_s"))
                    if plan["resin_factor"] != 1:
                        item["suggested"]["resin_factor"] = plan["resin_factor"]
                if self.frame_count(f):
                    item["views"] = min(self.frame_count(f), FramePreview.LIMIT)
            files.append(item)
        return files

    def panel_history(self):
        records = []
        for entry in self.history:
            record = self._fields(entry, ("n", "t", "id", "file", "revision", "setup", "rpm", "revs", "time_s",
                                          "delay_s", "factor", "resin_factor", "effective_pct", "reference_revs",
                                          "manual_rpm", "result",
                                          "frames_per_rev", "presented_frames", "missed_vsync"))
            if isinstance(entry.get("resin"), dict):
                record["resin"] = self._fields(entry["resin"], ("name",))
            records.append(record)
        return records

    # ---- control
    STALE_FILE = "Файл изменился. Открой его заново."
    STALE_LIST = "Список изменился. Открой «Печать» заново."

    STALE_PLAN = "Условия печати изменились. Проверь расчёт ещё раз."

    def plan_id(self, f, plan):
        """Detect changed inputs between a preview and the final start under the printer lock."""
        values = [f["id"], f.get("revision"), self.job_setup(), self.angle_mode, self.display_hz(),
                  plan["revs"], float(plan["rpm"]), float(plan["factor"]), plan["resin_factor"],
                  plan.get("reference_revs"), self.settings["factor"]]
        return hashlib.sha256(json.dumps(values).encode()).hexdigest()[:24]

    def _check(self, fid, revs=None, factor=None, rpm=None, revision=None, plan_id=None):
        """(error, file, path, plan): what start() needs, and why it cannot start (None = it can)."""
        if (self.busy() or self.motor_stopping or self.motor_requested or self.fit_owner or self.optics or self.wifi_busy
                or self.fw_state["state"] == "flashing" or self.upd_state["state"] == "updating"):
            return "busy", None, None, None
        if self.unconfirmed_motor:
            self.esp.send("GET")
            return self.MOTOR_SYNC_ERROR, None, None, None
        f, path = self.lib.resolve(fid)
        if f and f.get("error"):
            return f["error"], None, None, None
        if not f or not f.get("rpm") or not path:
            return "no such video", None, None, None
        if revision is not None and revision != f.get("revision"):
            return self.STALE_FILE, None, None, None
        if self.warm.connected is False:
            return "projector not connected (HDMI)", None, None, None
        if not self.esp.connected:
            return self.NO_SCREEN, None, None, None
        try:
            p = self.plan_for(f, revs, factor, rpm)
        except PrintError as error:
            return str(error), None, None, None
        if plan_id is not None and plan_id != self.plan_id(f, p):
            return self.STALE_PLAN, None, None, None
        if p["reversed"] and not self.angle_mode:
            return "Видео рассчитано на другое направление вращения. Нужен режим angle", None, None, None
        if not self.RPM_RANGE[0] <= p["rpm"] <= self.RPM_RANGE[1]:
            return "скорость должна быть от 1 до 30 об/мин", None, None, None
        if self.angle_mode:
            limit = self.max_rpm(f)
            if p["rpm"] > limit + 1e-9:
                return (f"проектор {self.display_hz():g} Гц не успеет показать все кадры, "
                        f"предел {limit:.4f} об/мин"), None, None, None
        return None, f, path, p

    # A print sent from SpinSlicer does not start by itself: the vial has to be in place, so the
    # printer's screen asks (ASK) and a yes there (EV GO) starts it. Unanswered, it goes after 10 min.
    ASK_TIMEOUT_S = 600.0
    SCREEN_START_S = 10.0  # ui.cpp leaves the pending GO / RUN screen after ten seconds
    STALE_CLICK = "Время ожидания запуска истекло"
    NO_SCREEN = "экран принтера не подключён"

    def ask(self, fid, revs=None, factor=None, delay_s=None, *, per_job=False, rpm=None, revision=None, plan_id=None):
        with self.lock:
            return self._ask(fid, revs, factor, delay_s, per_job, rpm, revision, plan_id)

    def _ask(self, fid, revs, factor, delay_s, per_job, rpm=None, revision=None, plan_id=None):
        err, f, _path, p = self._check(fid, revs, factor, rpm, revision, plan_id)
        if err:
            return err
        fw = version_tuple(self.esp.version)
        if fw is not None and fw < ASK_FIRMWARE:  # an older board ignores ASK: nobody would ever be asked
            need = ".".join(map(str, ASK_FIRMWARE))
            return f"прошивка платы {self.esp.version} не спрашивает «Печатать?»: прошей плату {need} или новее"
        args = dict(fid=fid, revs=revs, factor=p["factor"], delay_s=delay_s, per_job=per_job,
                    rpm=rpm, revision=f.get("revision"), plan_id=self.plan_id(f, p))
        self.expire_request()
        if self.request and self.request["state"] == "waiting_confirm" and self.request["args"] == args:
            return None  # retransmission: keep the original deadline and the question already on screen
        self.expire_request(replaced=True)
        name = screen_name(f["name"])
        lines = [f"ASK {int(p['revs'])} {int(round(p['time_s']))} {name}"]
        lines += [f"ASKW {w}"[:150] for w in self.ask_warnings(f, p)[:2]]
        # A click received while making the thumbnail still answers the old question.
        self.send_shape(fid)
        sent = self.esp.send(lines[0])
        self.request = {"state": "waiting_confirm", "id": fid, "name": f["name"], "revs": p["revs"],
                        "time_s": p["time_s"], "error": None, "t": time.monotonic(),
                        "args": args, "lines": lines}
        if not sent or not all(self.esp.send(line) for line in lines[1:]):
            return self._failed_question(self.request)
        log("print request:", f["name"], "waits for a yes on the screen")
        return None

    def _failed_question(self, request):
        # A partial prompt may be visible without its warnings. Invalidate
        # approval on the controller even if the screen cannot receive END.
        request.update(state="error", error=self.NO_SCREEN)
        self.esp.send("ASK END")
        return self.NO_SCREEN

    def answer(self, yes, *, received=None):
        with self.lock:
            self.expire_request()
            r = self.request
            if not r or r["state"] != "waiting_confirm":
                return
            if not yes:
                r["state"] = "cancelled"
                log("print request: cancelled on the screen")
                return
            r["state"] = "starting"
            err = self.start(**r["args"], received=received)
            if err == self.STALE_CLICK:
                r["state"] = "cancelled" if received is not None and received < self.last_stop else "expired"
                self.esp.send("ASK END")
                return
            if err is None:
                r["job_seq"] = self.job["seq"]
            r["state"], r["error"] = ("started", None) if err is None else ("error", err)
            if err:
                self.esp.send(screen_error(err))

    def cancel_request(self):
        """The web page's "Cancel" on a print that waits for its yes on the printer's screen."""
        with self.lock:
            r = self.request
            if not r or r["state"] != "waiting_confirm":
                return False
            r["state"] = "cancelled"
            self.esp.send("ASK END")
            log("print request: cancelled on the web page")
            return True

    def expire_request(self, replaced=False):
        """Drop a request nobody answered (or one a newer print replaces): the screen leaves it."""
        with self.lock:
            r = self.request
            if r and r["state"] == "waiting_confirm" and (replaced or time.monotonic() - r["t"] >= self.ASK_TIMEOUT_S):
                r["state"] = "replaced" if replaced else "expired"
                self.esp.send("ASK END")

    def request_view(self):
        with self.lock:
            r = self.request
            return {k: v for k, v in r.items() if k not in ("t", "args", "lines")} if r else None

    def ask_warnings(self, f, p):
        """What the screen should say next to "Print?": only the controller knows these."""
        out = []
        fit = p.get("vial_fit")
        if fit and fit["scaled"]:
            out.append("Проекция подогнана под колбу")
        elif fit and not fit["known"]:
            out.append("Масштаб файла неизвестен. Проверю края")
        if p.get("reference_revs") and not p.get("plan_revs"):
            out.append(f"Без расчёта смолы. 100% = {p['reference_revs'] * 60 / f['rpm']:.1f} с")
        if not fit and (f.get("size_mismatch") or self.size_mismatch(f)):
            out.append(f"кадры {f['width']}×{f['height']}, проектор {self.pw}×{self.ph}")
        if p.get("reversed"):
            out.append("кадры пойдут в обратном порядке")
        if p.get("other_printer"):
            out.append("файл нарезан для другого принтера")
        tol = p.get("tolerance_pct") or 5.0
        if p.get("dose_dev_pct") is not None and not p.get("dose_exact") and abs(p["dose_dev_pct"]) > tol / 2:
            out.append(f"доза {p['dose_dev_pct']:+.0f}% от расчёта")
        return out

    def ask_again(self):
        """The board (re)started while a print waits for its yes: ask on the screen again. Without this
        the question was gone and the request waited 10 minutes for an answer nobody could give."""
        with self.lock:
            self.expire_request()
            r = self.request
            if r and r["state"] == "waiting_confirm" and r.get("lines"):
                self.send_shape(r["id"])
                if not all(self.esp.send(line) for line in r["lines"]):
                    self._failed_question(r)

    # ---- which way the vial turns, and the gear: one place
    # The board's screen sets them (Service → Motor, the wizard). Which way "DIR 0" turns the vial
    # depends on how the motor is wired, so the controller keeps the real direction (motor_dir, also set on the
    # web page) and follows every flip made on the screen: EV CFG DIR <0|1> GEAR <g>, and the GET answer.
    def board_hello(self):
        """What a freshly (re)started board has to hear besides the greeting."""
        if self.optics_end_pending and not self.optics and self.esp.send("OPTICS END"):
            self.optics_end_pending = False
        # A network or calibration change also replays the greeting. It must
        # not cancel an active check or dismiss a running installation.
        with self.lock:
            if self.fw_offer and not self._same_board(self.fw_board):
                self.fw_offer = self.fw_board = None
                self.esp.send("FW -")
            if self.update and not self._same_board(self.update.get("board")):
                self.update = None
                self.upd_state = {"state": "idle", "msg": ""}
            if self.fw_state["state"] != "flashing":
                if self.upd_state["state"] == "updating":
                    self.esp.send("UPD RUN pi")
                elif self.upd_state["state"] not in ("checking", "available"):
                    self.esp.send("UPD IDLE")
            self.esp.send("GET")  # its direction and gear come back as a CFG line
            if "motor_dir_inv" not in self.unconfirmed_motor:
                self.esp.send(f"MDIR {'ccw' if self.motor_dir == 'ccw_from_top' else 'cw'}")
        self.esp.send("EXPOSURE " + self.exposure_pct())
        self.ask_again()

    def board_cfg(self, dir_inv=None, gear=None):
        with self.lock:
            if dir_inv not in (None, 0, 1) or (gear is not None and not (_num(gear) and 0.1 <= gear <= 50)):
                return
            # A first CFG establishes the reference. A later change was already
            # applied on the board, so an outstanding print cannot use the old setup.
            flipped = dir_inv is not None and self.board_dir_inv not in (None, dir_inv)
            geared = gear is not None and self.board_gear not in (None, gear)
            if (flipped or geared) and (self.busy() or (self.request and self.request["state"] == "waiting_confirm")):
                self.stop("Изменились настройки мотора")
            prof = dict(self.settings["profile"])
            reported = {}
            if dir_inv is not None:
                if prof.get("motor_dir_inv") not in (None, dir_inv):
                    prof["motor_dir"] = "cw_from_top" if self.motor_dir == "ccw_from_top" else "ccw_from_top"
                reported["motor_dir_inv"] = dir_inv
            if gear is not None:
                reported["motor_gear"] = gear
            prof.update(reported)
            if prof != self.settings["profile"]:
                err = self._save_profile({"profile": prof})
                if err:
                    self.unconfirmed_motor.update(k for k, v in reported.items() if self.settings["profile"].get(k) != v)
                    self.esp.send("MSG " + self.MOTOR_SYNC_ERROR)
                    return err
            # A partial CFG cannot vouch for a setting that it did not include.
            self.unconfirmed_motor.difference_update(reported)
            if dir_inv is not None:
                self.board_dir_inv = dir_inv
            if gear is not None:
                self.board_gear = gear
            if "motor_dir_inv" not in self.unconfirmed_motor:
                self.esp.send(f"MDIR {'ccw' if self.motor_dir == 'ccw_from_top' else 'cw'}")

    def start(self, fid, revs=None, factor=None, delay_s=None, *, rpm=None, per_job=False, revision=None, plan_id=None,
              received=None):
        # Two starts at once (a yes on the screen and Print on the page) both found the printer idle,
        # because the job thread set "wait" only once it ran: two threads drove one motor. Now the
        # check and "wait" happen together, under the lock.
        with self.lock:
            return self._start(fid, revs, factor, delay_s, rpm, per_job, revision, plan_id=plan_id, received=received)

    def _stale_click(self, received):
        return received is not None and (time.monotonic() - received >= self.SCREEN_START_S or
                                         received < max(self.last_stop, getattr(self.esp, "reset_at", 0)))

    def _start(self, fid, revs, factor, delay_s, rpm, per_job, revision=None, resin_factor=None, plan_id=None,
               received=None):
        if self._stale_click(received):
            return self.STALE_CLICK
        err, f, path, p = self._check(fid, revs, factor, rpm, revision, plan_id)
        if self._stale_click(received):  # resolving a file on a slow USB drive can outlive the click
            return self.STALE_CLICK
        if err:
            return err
        if resin_factor is not None and p["resin_factor"] != resin_factor:
            return self.STALE_LIST
        delay_s = float(self.settings["delay_s"] if delay_s is None else delay_s)
        old_factor = self.settings["factor"]
        changes = {"last_id": fid}
        if rpm is None:  # an explicit speed and its exposure settings are for this job only
            changes["delay_s"] = delay_s
            # A legacy client can request 5–2000% for one job. The dial only stores 30–300%.
            lo, hi = self.CONTROL_LIMITS["factor"]
            if not per_job and lo <= p["factor"] <= hi:
                changes["factor"] = p["factor"]
            if not p.get("reference_revs"):
                changes["default_revs"] = p["revs"]
        previous_settings = {key: self.settings[key] for key in changes}
        try:
            self.save_settings(changes)
            if self._stale_click(received):
                if changes != previous_settings:
                    self.save_settings(previous_settings)
                return self.STALE_CLICK
        except OSError:
            return "Не удалось записать настройки"
        self.expire_request(replaced=True)  # started some other way: the question on the screen goes
        if self.settings["factor"] != old_factor:
            self.esp.send("EXPOSURE " + self.exposure_pct())
        previous = self.job
        self.job = dict(p, id=fid, file=f["name"], path=path, video_rev_s=f["rev_s"], fps=f.get("fps"),
                        started_at=time.monotonic(), counter_sign=-1 if self.settings["profile"].get("motor_dir_inv") else 1,
                        delay_s=delay_s, frames_per_rev=self.frames_per_turn(f), phase=f.get("frame0_angle_deg") or 0.0,
                        format=f.get("format", "video"), plan=f.get("plan") if isinstance(f.get("plan"), dict) else None,
                        resin=f.get("resin"), printer_profile_id=f.get("printer_profile_id"),
                        revision=f.get("revision"), setup=self.job_setup(), manual_rpm=rpm is not None,
                        offset_px=0 if p.get("vial_fit") else self.offset_for(f),
                        size_mismatch=not p.get("vial_fit") and self.size_mismatch(f))
        self.job_seq += 1
        self.job["seq"] = self.job_seq
        if received is not None:
            self.job["screen_click"] = received
        if self.job["size_mismatch"]:  # it still prints, but the screen says why the part may come out wrong
            log("print:", self.size_warning(f))
            self.esp.send(f"MSG Кадры {f['width']}×{f['height']}, проектор {self.pw}×{self.ph}: размер не тот")
        self.state, self.msg = "wait", ""  # busy from this moment, not from when the thread runs
        with self.view_lock:
            self.view_ticket = None
        if self.preview:
            self.preview.cancel()
            self.preview = None
        self.stop_flag.clear()
        self.stop_reason = ""
        try:
            threading.Thread(target=self._run_angle if self.angle_mode else self._run, name="printer-job",
                             daemon=True).start()
        except RuntimeError:
            self.job = previous
            self.state, self.msg = "error", "Не удалось запустить печать. Повтори попытку."
            return self.msg
        self._motor_stop = None
        return None

    def stop(self, reason="со страницы принтера"):
        # A USB file check may hold the lock. Publish the cutoff before waiting
        # so a pending screen click can still be cancelled before it starts a worker.
        self.last_stop = time.monotonic()
        with self.lock:
            self.cancel_request()
            if self.busy() and not self.stop_flag.is_set():
                log("print stop:", reason)
            self.stop_reason = reason
            self.stop_flag.set()
            if self.optics:
                self._black()
            if not self.busy() and (self.motor_requested or self.motor_rpm > 0 or self.motor_stopping):
                return self.motor(False)

    def _stop_motor(self, pending=False):
        # A successful serial write is not an acknowledgement from the motor board.
        with self.lock:
            stop = self._motor_stop = _MotorStop(self._motor_stop, pending)
            if not self.esp.send("SPIN 0"):
                stop.lost = stop.pending = True
                return False
            self.motor_requested = False
            return True

    def motor(self, on, rpm=None):
        with self.lock:
            if self.busy() or (on and self.controls_busy()):
                return "busy"
            if self.optics:
                self._black()
            if on and not self.esp.connected:
                return self.NO_SCREEN
            if on and rpm is not None:
                if not _num(rpm) or not self.RPM_RANGE[0] <= rpm <= self.RPM_RANGE[1]:
                    return "Скорость должна быть от 1 до 30 об/мин"
                if not self.esp.send(f"RPM {rpm:.4f}"):
                    return "Не удалось задать скорость мотора"
            if not (self.esp.send("SPIN 1") if on else self._stop_motor()):
                return "Не удалось передать команду мотору"
            if on:
                self._motor_stop = None
            self.motor_requested = on
            return None

    def job_setup(self):
        """Geometry used for a job, captured on start rather than on completion."""
        setup = [self.pw, self.ph, self.settings["vial_px"], self.settings["offset_px"], self.motor_dir,
                 self.settings["profile"].get("motor_gear")]
        # Keep legacy uncalibrated history replayable. Reconfirm older prints
        # whose effective geometry changes with the new calibrated playback.
        if self.settings.get("calibrated"):
            setup.append(True)
        return setup

    def history_entry(self, j, engine):
        """One line of the print log: also what SpinSlicer reads back (GET /api/history) to tune the resin."""
        # A power cut can leave history.json one write ahead of the settings
        # counter. Reusing the last number would accept a late verdict for a different job.
        previous = self.history[-1].get("n") if self.history and isinstance(self.history[-1], dict) else None
        count = int(self.settings.get("prints") or 0)
        self.settings["prints"] = max(count, previous if type(previous) is int else 0) + 1
        plan = j.get("plan") or {}
        keep = ("revolutions", "tolerance_pct", "revolution_s", "print_time_s", "rpm", "exposure_factor", "brightness",
                "generator", "created", "sha256")
        return {"n": self.settings["prints"], "t": time.strftime("%Y-%m-%d %H:%M"),
                "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "id": j["id"], "file": j["file"], "format": j.get("format", "video"),
                "revs": j["revs"], "time_s": j["time_s"], "rpm": j["rpm"],
                "delay_s": j.get("delay_s"), "revision": j.get("revision"), "setup": j.get("setup"),
                "manual_rpm": j.get("manual_rpm", False), "frames_per_rev": j.get("frames_per_rev"),
                "factor": j["factor"], "exposure_pct": round(100 * (j["factor"] - 1), 2),
                "effective_pct": j.get("effective_pct"), "reference_revs": j.get("reference_revs"),
                "resin_id": j.get("resin_id"), "resin_factor": j.get("resin_factor", 1.0),
                "plan_revs": j["plan_revs"], "tolerance_pct": j["tolerance_pct"],
                "vial_fit": j.get("vial_fit"),
                "plan": {k: plan[k] for k in keep if plan.get(k) is not None} or None,
                "resin": j.get("resin"), "printer_profile_id": j.get("printer_profile_id"),
                "printer_id": self.settings["printer_id"], "reversed": j.get("reversed", False),
                "frame0_angle_deg": j.get("phase", 0.0), "engine": engine, "result": None}

    def result(self, verdict, number=None):
        """Feedback after a print: under / ok / over. Moves the correction for next time: the resin's
        when the print named one, else the general one. Returns the correction now, in %."""
        return self.submit_result(verdict, number)["factor_pct"]

    def submit_result(self, verdict, number=None):
        with self.lock:
            pct, code = self._result(verdict, number)
            if code:
                return {"ok": False, "factor_pct": None, "code": code}
            if pct is None:
                return {"ok": True, "factor_pct": None, "effective_pct": None, "base_pct": None}
            # factor_pct is a signed delta consumed by older slicers. The
            # screen and web panel need the absolute target for the next job.
            base = self.settings["factor"]
            return {"ok": True, "factor_pct": pct, "base_pct": round(100 * base, 2),
                    "effective_pct": self.exposure_target(base, self.resin_factor(self.history[-1]))}

    def _result(self, verdict, number=None):
        if verdict not in ("under", "ok", "over"):
            return None, "invalid"
        if not self.history or (number is not None and number != self.history[-1].get("n")):
            return None, "stale"
        h = self.history[-1]
        if h.get("result") is not None:
            # The web page and the dial may both submit feedback for this print.
            return None, "already"
        if self.controls_busy():
            return None, "busy"
        if h.get("format") == "video" and not h.get("plan_revs"):
            # Unplanned standalone movies are controlled by turns and speed.
            # Record the observation without changing unrelated .spin jobs.
            try:
                self.save_history(latest=dict(h, result=verdict))
            except OSError:
                return None, "store"
            return None, None
        tol = h.get("tolerance_pct") or 5.0
        step = min(0.15, max(0.02, tol / 100.0))
        k = 1 + step if verdict == "under" else (1 - step if verdict == "over" else 1.0)
        rid = h.get("resin_id")
        before = self.resin_factor(h) if rid else self.settings["factor"]
        after = round(max(0.3, min(3.0, before * k)), 4)
        # Record the verdict before applying a correction. Otherwise a full SD card
        # leaves an unanswered print on disk and a retry applies the factor twice.
        try:
            self.save_history(latest=dict(h, result=verdict, factor_after=after))
        except OSError:
            return None, "store"
        if after != before:
            err = self.set_controls({}, resin=(rid, after)) if rid else self.set_controls({"factor": after})
            if err:
                try:
                    self.save_history(latest=h)
                except OSError:
                    log("feedback: could not undo the verdict after a settings write error")
                return None, "store"
        return 100 * (after - 1), None

    def reset_resin_factor(self, rid, value=1.0):
        """SpinSlicer took the correction into the resin's dose ("Apply"): it starts again from 1."""
        return self.set_controls({}, resin=(rid, value))

    # A test picture (white, grid…) left on would cure the resin of the next print, or a vial left in:
    # it goes dark by itself after this long without being touched.
    PATTERN_OFF_S = 300.0

    def show_pattern(self, name):
        with self.lock:
            if self.busy() or ((self.fit_owner or self.optics or self._updating()) and name != "black"):
                return "busy"
            if name == "black":
                self._black()
                return None
            p = pattern(self.data, name, self.pw, self.ph, int(self.settings["offset_px"]), int(self.settings["vial_px"]))
            if not p:
                return "unknown pattern"
            self.proj.show_image(p)
            self.pattern, self.pattern_t = name, time.monotonic()
            return None

    def _black(self, reply="END"):
        screen = self.fit_owner == "screen"
        if self.optics:
            self.optics = None
            # Stop the board's local runout move even if the projector is restarting.
            sent = self.esp.send("OPTICS END")
            self.optics_end_pending = not self.esp.connected or not sent
        try:
            self.proj.black()
        except OSError:
            log("projector: failed to switch to black")
        self.pattern, self.fit_owner, self.fit_bounds = "black", None, None
        if self.fit_tmp is not None:
            try:
                self.fit_tmp.cleanup()
            except OSError:
                log("projector: could not remove temporary target")
            self.fit_tmp = None
        if screen:
            self.esp.send("FIT " + reply)

    def _fit_memory(self, skip):
        """Up to three earlier fits in this projector mode, newest first."""
        history = self.settings.get("fit_history")
        seen, result = {skip}, []
        for record in history if isinstance(history, list) else ():
            if (not isinstance(record, dict) or record.get("mode") != [self.pw, self.ph]
                    or not isinstance(record.get("date"), str)
                    or not re.fullmatch(r"[0-9]{2}\.[0-9]{2} [0-9]{2}:[0-9]{2}", record["date"])):
                continue
            left, right = record.get("left"), record.get("right")
            if (type(left) is not int or type(right) is not int or not 0 <= left < right <= self.pw
                    or not 128 <= right-left <= 3840 or abs(left-(self.pw-(right-left))//2) > 2000
                    or (left, right) in seen):
                continue
            seen.add((left, right))
            result.append({"left": left, "right": right, "date": record["date"]})
            if len(result) == 3:
                break
        return result

    def _save_calibration(self, offset, vial):
        with self.save_lock:
            left = (self.pw - vial) // 2 + offset
            bounds = (left, left + vial)
            updates = {"offset_px": offset, "vial_px": vial, "calibrated": True, "fit_mode": [self.pw, self.ph]}
            if 128 <= vial <= 3840 and 0 <= left and left + vial <= self.pw and abs(offset) <= 2000:
                mode = [self.pw, self.ph]
                newest = {"mode": mode, "left": left, "right": left + vial, "date": time.strftime("%d.%m %H:%M")}
                # Do not infer the HDMI mode of calibrations saved by an earlier release.
                previous = [dict(item, mode=mode) for item in self._fit_memory(bounds)]
                history = self.settings.get("fit_history")
                other_modes = [r for r in history if isinstance(r, dict) and r.get("mode") != mode] \
                    if isinstance(history, list) else []
                updates["fit_history"] = ([newest] + previous + other_modes)[:8]
            # Persist the new edges and their undo history in a single rename.
            self.save_settings(updates)
        self.esp.send(f"CAL {offset} {vial}")

    def calibrate(self, offset=None, vial=None, show=None):
        with self.lock:
            if self.controls_busy() or self.motor_requested or self.motor_rpm != 0:
                return "busy"
            edit = offset is not None or vial is not None
            offset = _setting_number(self.settings["offset_px"] if offset is None else offset)
            vial = _setting_number(self.settings["vial_px"] if vial is None else vial)
            if offset is None or not offset.is_integer() or not -2000 <= offset <= 2000:
                return "Сдвиг должен быть целым числом от −2000 до 2000 пикселей"
            if vial is None or not vial.is_integer() or not 20 <= vial <= 4000:
                return "Ширина колбы должна быть целым числом от 20 до 4000 пикселей"
            offset, vial = int(offset), int(vial)
            name = show or self.pattern
            try:
                if name != "black":
                    if name not in ("white", "grid", "focus", "circle", "center", "vial"):
                        return "unknown pattern"
                    if self.warm.connected is False or not self.proj.ok:
                        return "projector not connected (HDMI)"
                    path = pattern(self.data, name, self.pw, self.ph, offset, vial)
                    if not path:
                        return "unknown pattern"
                if edit:
                    self._save_calibration(offset, vial)
            except OSError:
                return self.SETTINGS_ERROR
            if name != "black":
                try:
                    if self.proj.show_image(path) is not False:
                        self.pattern, self.pattern_t = name, time.monotonic()
                        return None
                except OSError:
                    pass
                self._black()
                return self.PREVIEW_ERROR
            if show:
                self._black()

    def _target_size_error(self):
        if self.warm.connected is False or not self.proj.ok:
            return "Нет связи с проектором"
        native = getattr(self.proj, "size", None)
        if native and native != (self.pw, self.ph):
            if self.fit_owner or self.optics or not getattr(self.proj, "auto_size", True):
                return "Разрешение проектора изменилось. Проверьте режим HDMI"
            if native[0] < 20 or native[1] < 1:
                return "Проверьте разрешение проектора"
            # HDMI may have appeared after the service started in auto mode.
            self.pw, self.ph = native
        if self.pw < 20 or self.ph < 1:
            return "Проверьте разрешение проектора"
        return None

    def _target_dir(self):
        # Dragging a FIT edge at 20 Hz would write tens of MB/s to the SD card.
        if self.fit_tmp is None and os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK):
            self.fit_tmp = tempfile.TemporaryDirectory(prefix="spin-fit-", dir="/dev/shm")
        return self.fit_tmp.name if self.fit_tmp else self.data

    def _vial_bounds(self, draft=False):
        vial = int(self.settings["vial_px"])
        offset = int(self.settings["offset_px"])
        if draft or not self.settings.get("calibrated"):
            # FIT may start from an old HDMI mode and needs editable handles. A
            # measurement, however, must never silently move a calibrated axis.
            vial = max(20, min(self.pw, vial))
            left = max(0, min(self.pw - vial, (self.pw - vial) // 2 + offset))
        else:
            left = (self.pw - vial) // 2 + offset
        return left, left + vial

    def _optics_connected(self):
        native = getattr(self.proj, "size", None)
        if (not self.esp.connected or self.warm.connected is False or not self.proj.ok
                or (native and native != (self.pw, self.ph))):
            return False
        proc = getattr(self.proj, "proc", None)
        if proc is not None and proc.poll() is not None:
            return False
        if self.angle_mode:
            # The print thread cannot own the queue while a screen target is active.
            while True:
                word, _ = self._proj_event(0)
                if word is None:
                    break
                if word == "ERR":
                    return False
        return True

    def optics_event(self, args):
        with self.lock:
            if args == ["STOP"]:
                if self.optics:
                    self._black()
                else:
                    self.esp.send("OPTICS END")  # late STOP never blanks FIT or a print
                return
            if (len(args) != 2 or args[0] != "START" or args[1] not in OPTICS_MODES
                    or self.controls_busy() or self.pattern != "black" or self.upd_state["state"] == "checking"
                    or self.motor_requested or self.motor_rpm != 0 or not self.esp.connected or self._target_size_error()):
                self.esp.send("OPTICS ERROR")
                return
            mode = args[1]
            try:
                # POS also catches a single local move not yet seen by poll_idle.
                pos = self.esp.query_pos()
                if not pos or pos[1] != 0:
                    self.esp.send("OPTICS ERROR")
                    return
                left, right = self._vial_bounds()
                path = optics_pattern(self._target_dir(), mode, self.pw, self.ph, left, right)
                if self.angle_mode:
                    self.proj.drain()
                accepted = self.proj.show_image(path)
                ready = getattr(self.proj, "image_ready", None)
                if not accepted or (ready and not ready()) or not self._optics_connected():
                    raise OSError("target rejected")
            except (OSError, ValueError, TypeError, OverflowError):
                self._black()
                self.esp.send("OPTICS ERROR")
                return
            self.optics, self.pattern, self.pattern_t = mode, mode, time.monotonic()
            self.optics_end_pending = False
            if not self.esp.send("OPTICS START " + mode):
                self._black()

    def fit(self, owner, action, left=None, right=None):
        """Preview until explicitly saved. The web page and the dial share the projector."""
        with self.lock:
            if self.optics:
                return {"ok": False, "error": "busy"}
            if action not in ("start", "preview", "save", "cancel"):
                return {"ok": False, "error": "Неизвестная команда подгонки"}
            if self.fit_owner != owner and (self.fit_owner or action != "start"):
                return {"ok": False, "error": "Подгонка занята" if self.fit_owner else "Сначала начните подгонку"}
            if action == "cancel":
                self._black()
                return {"ok": True, "fit": None}
            if self.busy() or self.wifi_busy or self._updating() or (self.request and self.request["state"] == "waiting_confirm"):
                return {"ok": False, "error": "busy"}
            error = self._target_size_error()
            if error:
                return {"ok": False, "error": error}
            w, h = self.pw, self.ph
            if action == "start":
                if self.fit_bounds is not None:
                    left, right = self.fit_bounds
                else:
                    left, right = self._vial_bounds(draft=True)
            if type(left) is not int or type(right) is not int or not (0 <= left <= right - 20 and right <= w):
                return {"ok": False, "error": f"Границы от 0 до {w} пикселей, ширина от 20 пикселей"}
            try:
                if action == "save":
                    vial = right - left
                    # Inverse of SpinSlicer's CanvasGeometry.placement, including odd widths.
                    offset = left - (w - vial) // 2
                    if not (128 <= vial <= 3840 and -2000 <= offset <= 2000):
                        return {"ok": False, "code": "fit_range",
                                "error": "SpinSlicer принимает ширину от 128 до 3840 пикселей и сдвиг до ±2000"}
                    try:
                        self._save_calibration(offset, vial)
                    except OSError:
                        return {"ok": False, "code": "fit_store", "error": "Не удалось записать калибровку"}
                    self._black("SAVED")
                    return {"ok": True, "fit": None}
                path = fit_pattern(self._target_dir(), w, h, left, right)
                if self.proj.show_image(path) is False:
                    return {"ok": False, "error": "Проектор не принял изображение"}
            except OSError as e:
                return {"ok": False, "error": str(e)}
            self.fit_owner, self.fit_bounds = owner, (left, right)
            self.pattern, self.pattern_t = "fit", time.monotonic()
            view = {"width": w, "left": left, "right": right}
            if action == "start":
                memory = self._fit_memory((left, right))
                if owner == "screen":
                    self.esp.send(f"FIT {w} {left} {right}")
                    for item in memory:
                        self.esp.send(f"VIAL {w} {item['left']} {item['right']} {item['date']}")
                elif memory:
                    view["previous"] = memory
            return {"ok": True, "fit": view}

    PAGE_SIZE = 12  # fits a complete page, with metadata, in the board's 48-line queue
    RECENT_SIZE = 8

    def _replay_reason(self, h, f):
        """0 = restorable, 1 = missing, 2 = changed file, 3 = legacy, 4 = changed setup, 5 = speed."""
        if not f or f.get("error") or not f.get("rpm"):
            return 1
        if not h.get("revision") or not h.get("setup") or not _num(h.get("delay_s")):
            return 3
        if h["revision"] != f.get("revision"):
            return 2
        if (h["setup"] != self.job_setup() or h.get("resin_factor", 1) != self.resin_factor(f)
                or h.get("reference_revs", h.get("plan_revs")) != self.exposure_reference(f)):
            return 4
        if not self.angle_mode or not self.RPM_RANGE[0] <= h["rpm"] <= self.max_rpm(f):
            return 5
        return 0

    @staticmethod
    def _coverage(h):
        shown, total = h.get("presented_frames"), h.get("frames_per_rev")
        if type(shown) is int and type(total) is int and 0 <= shown <= total and 0 < total <= 100000:
            return f" {shown} {total}"
        return ""  # older players and mpv do not report coverage

    @staticmethod
    def _history_line(index, h, reason):
        verdict = {"under": 1, "ok": 2, "over": 3}.get(h.get("result"), 0)
        date = h.get("t") or ""
        date = date[8:10] + "." + date[5:7] if re.match(r"\d{4}-\d\d-\d\d", date) else "-"
        return (f"FL REC {index} {int(h.get('n') or 0)} {date} {verdict} {int(h['revs'])} {h['rpm']:.4f} "
                f"{100 * h['factor']:.2f} {h.get('delay_s') or 0:.1f} {h['time_s']:.1f} {reason}" + Printer._coverage(h))

    def frame_count(self, f):
        if not f or f.get("format") != "spin" or f.get("error") or not f.get("rpm"):
            return 0
        count = self.frames_per_turn(f)
        return count if 0 < count <= min(f.get("frames") or 0, 100000) else 0

    def frame(self, fid, revision, sample, obsolete=None, *, row=None):
        """Read-only display preview. The actual projector never receives a frame."""
        if self.controls_busy() or self.motor_requested:
            return None
        source = self.lib.frame_source(fid, revision)
        if not source:
            return None
        f, path, stamp = source
        count = self.frame_count(f)
        section = sample == "section"
        if section:
            if count < 6 or type(row) is not int or not 0 <= row < FramePreview.H or not self.settings["calibrated"]:
                return None
        elif not count or (sample != "peak" and not (type(sample) is int and 0 <= sample < min(count, FramePreview.LIMIT))):
            return None
        with self.lock:
            if self.controls_busy() or self.motor_requested or (obsolete and obsolete()):
                return None
            try:
                fit = self.projection_fit(f)
            except PrintError:
                return None
            mapped = fit if fit and fit["known"] else None
            key = (fid, revision, stamp, mapped)
            if not self.preview or self.preview.key != key or self.preview.closed:
                if self.preview:
                    self.preview.cancel()
                self.preview = FramePreview(key, path, count, mapped)
            preview = self.preview
        gray = preview.scanlines(row, obsolete) if section else preview.read(sample, obsolete)
        current = self.lib.frame_source(fid, revision) if gray else None
        if not current or current[2] != stamp:
            return None
        with self.lock:
            if self.preview is not preview or self.controls_busy() or self.motor_requested:
                return None
            try:
                if self.projection_fit(f) != fit:
                    return None  # calibration changed during decoding
            except PrintError:
                return None
            shift, left, right = 0, -1, -1
            if mapped or (self.pw and self.ph and self.angle_mode and
                          (f.get("width"), f.get("height")) == (self.pw, self.ph)):
                scale = min(preview.W / self.pw, preview.H / self.ph)
                shift = 0 if mapped else round(self.offset_for(f) * scale)
                l, r = self._vial_bounds()
                if self.settings["calibrated"] and 0 <= l < r <= self.pw:
                    margin = (preview.W - self.pw * scale) / 2
                    left, right = round(margin + l * scale), round(margin + r * scale)
            # Work in the coordinate system of frame 0, in file order. Reversing
            # playback to match a motor must not mirror the part in this view.
            rotation = f.get("rotation") or self.motor_dir
        gray = preview.shifted(gray, shift)
        if section:
            if left < 0 or right - left < 8:
                return None
            return dict(total=count, views=len(preview.indices), left=left, right=right, row=row, gray=gray,
                        direction=1 if rotation == "ccw_from_top" else -1)
        return dict(total=count, number=0 if sample == "peak" else preview.indices[sample] + 1,
                    views=len(preview.indices), left=left, right=right, gray=gray,
                    outside=preview.outside(gray, left, right))

    def _view_request(self, args):
        # Only the newest detent matters. Never run the decoder, wait for a
        # frame or send a whole image on the controller's serial event loop.
        if args == ["CLOSE"]:
            with self.view_lock:
                self.view_ticket = None
            return
        if len(args) != 4 or not all(re.fullmatch(r"[0-9]{1,10}", x) for x in args[:3]):
            return
        if not re.fullmatch(r"[0-9]{1,2}|peak", args[3]):
            return
        gen, i, ticket = map(int, args[:3])
        sample = "peak" if args[3] == "peak" else int(args[3])
        if (gen != self.list_generation or i >= len(self.list_selection) or not self.list_selection[i]
                or self.controls_busy() or self.motor_requested):
            self.esp.send(f"VIEW {ticket} ERROR")
            return
        fid, revision = self.list_selection[i][:2]
        with self.view_lock:
            self.view_ticket = (fid, revision, ticket, sample, gen)
            if not self.view_running:
                self.view_running = True
                threading.Thread(target=self._send_views, name="send-preview", daemon=True).start()

    def _send_views(self):
        while True:
            with self.view_lock:
                request = self.view_ticket
                if request is None:
                    self.view_running = False
                    return
            fid, revision, ticket, sample, gen = request

            def stale():
                return (self.view_ticket is not request or self.list_generation != gen or self.controls_busy()
                        or self.motor_requested or not self.esp.connected)

            try:
                view = self.frame(fid, revision, sample, stale)
                out = FramePreview.lines(ticket, view) if view else [f"VIEW {ticket} ERROR"]
                for line in out:
                    if stale() or not self.esp.send(line):
                        break
            except Exception as e:  # noqa: BLE001 - never stall the next selection
                log("frame preview:", type(e).__name__)
            finally:
                with self.view_lock:
                    if self.view_ticket is request:
                        self.view_ticket = None

    def send_list(self, start=None, *, recent=False):
        every = self.lib.list()
        extended = recent or start is not None
        entries = []
        if recent:
            by_id = {f["id"]: f for f in every}
            for h in reversed(self.history):
                # ui.cpp discards a whole page if any REC field is missing or out
                # of bounds. Skip damaged records and accept old integral floats.
                if not isinstance(h, dict) or not all(_num(h.get(k), positive=True)
                                                      for k in ("rpm", "revs", "factor", "time_s")):
                    continue
                delay, number = h.get("delay_s"), h.get("n") or 0
                if (not _num(number) or not 0 <= number <= 2147483647 or number % 1 or
                        not 1 <= h["revs"] <= MAX_TURNS or h["revs"] % 1 or
                        not 0.0001 <= h["rpm"] <= 100000 or not 0.05 <= h["factor"] <= 20 or
                        h["time_s"] > 6000000 or (delay is not None and (not _num(delay) or not 0 <= delay <= 600)) or
                        any(v is not None and not isinstance(v, str) for v in
                            (h.get("id"), h.get("file"), h.get("result"), h.get("t")))):
                    continue
                f = by_id.get(h.get("id"))
                entries.append((h, self._replay_reason(h, f), f))
                if len(entries) == self.RECENT_SIZE:
                    break
            files = [f or {"id": h.get("id"), "name": h.get("file", "—"), "source": "lib"}
                     for h, _, f in entries]
            total, start = len(files), 0
        else:
            good = [f for f in every if f.get("rpm") and not f.get("error")]
            bad = [f for f in every if f.get("error")]
            total = len(good) + len(bad)
            start = start if start and 0 < start < total else 0
            files = (good + bad)[start:start + (self.PAGE_SIZE if extended else 32)]

        s, e = self.settings, self.esp
        self.esp_list = [] if extended else [f["id"] for f in files]
        self.list_generation = (self.list_generation % 2_000_000_000) + 1
        self.list_selection = []
        extra = f" {start} {self.list_generation} {int(recent)}" if extended else ""
        delay = f"{s['delay_s']:.1f}" if extended else f"{s['delay_s']:.0f}"
        e.send(f"FL BEGIN {len(files)} {100 * (s['factor'] - 1):.0f} {delay} {int(s['default_revs'])} "
               f"{1 if self.angle_mode else 0} {total}{extra}")
        for i, f in enumerate(files):
            if extended:
                available = not (entries[i][1] if recent else f.get("error"))
                self.list_selection.append((f["id"], f.get("revision"), self.job_setup(), self.resin_factor(f),
                                            s["factor"], s["default_revs"])
                                           if available else None)
            if recent:
                h, reason, _ = entries[i]
                e.send(self._history_line(i, h, reason))
                if reason:
                    # An unavailable job still has a useful record. Never point it at a different file.
                    e.send(f"FL {i} 0 0 -1 -1 0 0 " + screen_name(h.get("file") or f["name"]))
                    old_rf = h.get("resin_factor")
                    if _num(old_rf) and 0.3 <= old_rf <= 3 and old_rf != 1:
                        e.send(f"FL RESIN {i} {old_rf:.4f}")
                    continue
            error = f.get("error")
            if not error and not 0.00001 <= f["rpm"] < 100000:
                error = "Скорость вне диапазона экрана"
            if not error and self.angle_mode and self.max_rpm(f) <= 0:
                error = "Слишком много кадров за оборот"
            if error:
                if extended:
                    self.list_selection[-1] = None
                why = screen_text(f"{f['name']}: {error}", 63)
                e.send(f"FL {i} 0.00 {1 if f['source'] == 'usb' else 0} -1.00 -1.0 0.000 0 {why}")
                continue
            name = screen_name(f["name"])
            rf = self.resin_factor(f)
            reference = self.exposure_reference(f)
            plan = reference * rf if reference else -1
            # A compressed, single-line representation even for a large tolerance.
            tol = f.get("tolerance_pct") or -1
            tolerance = f"{tol:.1f}" if tol < 10000 else f"{min(tol, 1e30):.5g}"
            try:
                fit = self.projection_fit(f)
            except PrintError as error:
                if extended:
                    self.list_selection[-1] = None
                why = screen_text(str(error), 63)
                e.send(f"FL {i} 0.00 {1 if f['source'] == 'usb' else 0} -1.00 -1.0 0.000 0 {why}")
                continue
            try:
                cadence = self.plan_for(f)["cadence_ok"]
            except PrintError:
                cadence = False
            e.send(f"FL {i} {f['rpm']:.5f} {1 if f['source'] == 'usb' else 0} {plan:.5f} {tolerance} "
                   f"{f['rev_s']:.3f} {int(cadence)} {name}")
            if self.angle_mode:
                e.send(f"FL SPEED {i} {self.max_rpm(f):.4f}")
            if plan > 0 and rf != 1:
                # The FL plan already contains this factor. For display only.
                e.send(f"FL RESIN {i} {rf:.4f}")
            if reference and not f.get("plan_revs"):
                e.send(f"FL BASE {i} {reference}")
            if fit and (fit["scaled"] or not fit["known"]):
                e.send(f"FL FIT {i} {1 if fit['scaled'] else 2}")
            if extended and self.frame_count(f):
                e.send(f"FL VIEWS {i} {self.frame_count(f)}")
        e.send("FL EXPOSURE " + self.exposure_pct())
        e.send(f"FL END {self.list_generation}" if extended else "FL END")

    def _screen_start(self, p, received):
        if p[0] == "RUN":
            return self._run_selection(p[1:], received)
        # Older screens send an unpaged index and a relative exposure.
        manual = p[0] == "PRINT_RPM"
        if len(p) < 2 or not p[1].isdecimal() or int(p[1]) >= len(self.esp_list):
            return "список файлов устарел: открой «Печать» заново"
        try:
            revs, pct, delay = map(float, p[2:5])
            rpm = float(p[5]) if manual else None
            if (len(p) != (6 if manual else 5) or not revs.is_integer() or not 1 <= revs <= MAX_TURNS
                    or not -95 <= pct <= 1900 or not 0 <= delay <= 600):
                raise ValueError
        except (ValueError, IndexError):
            return "проверьте обороты, экспозицию, задержку и скорость печати"
        return self.start(self.esp_list[int(p[1])], revs=int(revs), factor=1 + pct / 100, delay_s=delay,
                          rpm=rpm, per_job=p[0] != "PRINT", received=received)

    def _run_selection(self, args, received=None):
        # A fresh page invalidates every numeric index on the previous one.
        # A truncated manual speed can still be a valid number. Require the complete line.
        if len(args) != 7 or args[-1] != "end" or not all(v.isdecimal() for v in args[:3]):
            return self.STALE_LIST
        generation, index, revs = map(int, args[:3])
        if (generation != self.list_generation or index >= len(self.list_selection)
                or not self.list_selection[index]):
            return self.STALE_LIST
        try:
            numbers = args[3:5] if args[5] == "auto" else args[3:6]
            if not all(re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", v) for v in numbers):
                raise ValueError
            pct, delay = map(float, args[3:5])
            rpm = None if args[5] == "auto" else float(args[5])
            if not (1 <= revs <= MAX_TURNS and 5 <= pct <= 2000 and 0 <= delay <= 600):
                raise ValueError
        except ValueError:
            return "Проверь обороты, экспозицию и задержку"
        fid, revision, setup, resin_factor, base, turns = self.list_selection[index]
        with self.lock:
            if (setup != self.job_setup() or base != self.settings["factor"]
                    or turns != self.settings["default_revs"]):
                return self.STALE_LIST
            err = self._start(fid, revs, pct / 100, delay, rpm, True, revision, resin_factor, received=received)
            if err is None:
                self.list_selection = []  # consume the page, including any late duplicate clicks
            return err

    def wifi_event(self, args):
        # Reserve the printer atomically with start/ask/fit. Never wait for nmcli under the lock
        # or on the serial event queue, even when the AP disappears mid-connection.
        with self.lock:
            blocked = self.controls_busy()
            if not blocked:
                self.wifi_busy = True
        if blocked:
            self.esp.send("WIFI ERROR BUSY")
            return
        try:
            threading.Thread(target=self._wifi_worker, args=(args,), daemon=True).start()
        except RuntimeError:
            with self.lock:
                self.wifi_busy = False
            self.esp.send("WIFI ERROR FAILED")

    def _wifi_worker(self, args):
        try:
            if len(args) in (1, 2) and args[0] == "SCAN":
                aps = self.wifi.scan(*args[1:])
                self.esp.send("WIFI BEGIN")
                for i, (ssid, signal, mode, active) in enumerate(aps):
                    self.esp.send(f"WIFI AP {i} {signal} {mode} {int(active)} {ssid}")
                reply = "WIFI END"
            elif len(args) == 3 and args[0] == "JOIN":
                ssid, ip = self.wifi.join(args[1], args[2])
                url = f"http://{ip}" + (f":{self.http_port}" if self.http_port != 80 else "")
                lines = [f"URL {url}", f"NET {ssid}"]
                self.esp.greeting = lines + [s for s in self.esp.greeting if not s.startswith(("URL ", "NET "))]
                for line in lines:
                    self.esp.send(line)
                reply = f"WIFI OK {ip}"
            else:
                reply = "WIFI ERROR FAILED"
        except WifiError as error:
            reply = f"WIFI ERROR {error.code}"
        except Exception:  # noqa: BLE001 - never echo a credential, command output or exception
            reply = "WIFI ERROR FAILED"
        with self.lock:
            self.wifi_busy = False
        self.esp.send(reply)

    def _queued_print(self, ev, received):
        # A slow USB listing can hold up the event queue. A click received before
        # STOP, a board reset or a replacement ASK belongs to the previous job.
        with self.lock:
            if received < max(self.last_stop, getattr(self.esp, "reset_at", 0)):
                return
            if self.request and received < self.request["t"]:
                return
            self.on_esp_event(ev, received=received)

    def on_esp_event(self, ev, *, received=None):
        p = ev.split()
        if not p:
            return
        if p[0] == "WIFI":
            self.wifi_event(p[1:])
        elif p[0] == "OPTICS":
            self.optics_event(p[1:])
        elif p in (["SPIN", "0"], ["SPIN", "1"]):
            with self.lock:
                if p[1] == "1":
                    if self.motor_stopping:
                        self._stop_motor()
                        return
                    self._motor_stop = None  # deliberate manual start on the dial
                self.motor_requested = p[1] == "1"
                if self.optics and self.motor_requested:
                    self._black()
        elif p == ["LIST"]:
            self.send_list()
        elif p[0] == "LIST" and len(p) == 2 and p[1].isdecimal():
            self.send_list(int(p[1]))
        elif p == ["RECENT"]:
            self.send_list(recent=True)
        elif p[0] == "VIEW":
            self._view_request(p[1:])
        elif p[0] in ("RUN", "PRINT", "PRINT_JOB", "PRINT_RPM"):
            with self.lock:
                if self.busy() or (self.request and self.request["state"] == "waiting_confirm"):
                    return  # the web has already opened a new job or a confirmation on the screen
                err = self._screen_start(p, received)
                if err and not self._stale_click(received):
                    self.esp.send(screen_error(err))
        elif p[0] == "EXPOSURE":
            if p == ["EXPOSURE", "GET"]:
                with self.lock:
                    self.esp.send("EXPOSURE " + self.exposure_pct())
            elif (len(p) != 3 or p[1] != "SET" or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", p[2])
                  or self.set_controls({"factor": float(p[2]) / 100}, screen=True)):
                self.esp.send("EXPOSURE ERROR")
        elif p in (["GO"], ["NO"]):
            self.answer(p[0] == "GO", received=received)
        elif p[0] == "CFG":  # EV CFG DIR 0 GEAR 1.0000 (a change on the screen) / CFG RPM … DIR … GEAR … (GET)
            kv = dict(zip(p[1::2], p[2::2]))
            # One truncated field must not apply a fresh DIR with stale gearing or SPIN.
            if (2 * len(kv) + 1 != len(p) or kv.get("DIR", "0") not in ("0", "1")
                    or kv.get("SPIN", "0") not in ("0", "1")):
                return
            gear = None
            if "GEAR" in kv:
                gear = _setting_number(kv["GEAR"])
                if gear is None or not 0.1 <= gear <= 50 or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", kv["GEAR"]):
                    return
            with self.lock:
                if "SPIN" in kv and not self.busy() and self._motor_stop is None:
                    self.motor_requested = kv["SPIN"] == "1"
                if "DIR" in kv or gear is not None:
                    self.board_cfg(int(kv["DIR"]) if "DIR" in kv else None, gear)
        elif p[0] == "STOP":
            self.stop("с экрана принтера")
        elif p[0] == "RESULT" and (len(p) == 2 or (len(p) == 3 and p[2].isdecimal())):
            answer = self.submit_result(p[1], int(p[2]) if len(p) == 3 else None)
            if answer["ok"] and answer["effective_pct"] is None:
                self.esp.send("MSG Оценка сохранена")
            elif answer["ok"]:
                def percent(value):
                    return f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",") + "%"
                base, target = percent(answer["base_pct"]), percent(answer["effective_pct"])
                self.esp.send(f"MSG Цель {target} (общая {base})" if base != target else f"MSG Экспозиция {base}")
            elif answer["code"] == "store":
                self.esp.send("RESULT ERROR" if len(p) == 3 else "MSG Оценка не сохранена")
        elif p[0] == "FIT":
            action = p[1].lower() if len(p) > 1 else ""
            valid = len(p) == (4 if action in ("preview", "save") else 2) and all(v.isdecimal() for v in p[2:])
            with self.lock:
                result = self.fit("screen", action, *map(int, p[2:])) if valid else {"ok": False}
                if result.get("code") in ("fit_range", "fit_store"):
                    self.esp.send("FIT STORE" if result["code"] == "fit_store" else "FIT RANGE")
                elif not result["ok"]:
                    if self.fit_owner == "screen":
                        self._black("ERROR")
                    else:
                        self.esp.send("FIT ERROR")
        elif p[0] == "PATTERN" and len(p) > 1:
            self.show_pattern(p[1])
        elif p[0] in ("OFFSET", "VIALW") and len(p) == 2:
            err = self.calibrate(offset=p[1]) if p[0] == "OFFSET" else self.calibrate(vial=p[1])
            if err == self.SETTINGS_ERROR:
                self.esp.send("MSG " + err)
        elif ev in ("FWUPDATE", "UPDCHECK", "UPDATE"):
            target = {"FWUPDATE": self.firmware_update, "UPDCHECK": self.check_updates, "UPDATE": self.run_update}[ev]
            try:
                threading.Thread(target=target, daemon=True).start()
            except RuntimeError:
                with self.lock:
                    if not self._updating() and self.upd_state["state"] != "checking":
                        if ev == "UPDCHECK":
                            self._update_error("Принтер занят")
                        else:
                            self.esp.send("MSG Принтер занят")
        elif p[0] in ("REBOOT", "POWEROFF"):
            self.stop("перезагрузка" if p[0] == "REBOOT" else "выключение")
            self.proj.black()
            self.esp.send("MSG " + ("Перезагружаюсь…" if p[0] == "REBOOT" else "Выключаюсь… подожди 20 с"))
            if os.geteuid() == 0:
                time.sleep(1)
                subprocess.Popen(["systemctl", "reboot" if p[0] == "REBOOT" else "poweroff"])
            else:
                log("(not root: would", p[0].lower(), ")")

    def send_shape(self, fid, make=None):
        """The part's silhouette to the screen before a print (SHAPE -: none, a plain video)."""
        png, kind = self.lib.thumb_file(fid)
        try:
            stamp = (kind, os.stat(png).st_mtime_ns) if kind == "image/png" else (kind, None)
        except (OSError, TypeError):
            stamp = (kind, None)
        if fid not in self.shapes or self.shapes[fid][0] != stamp:
            lines = (make or part_shape)(png) if kind == "image/png" else None
            self.shapes[fid] = (stamp, lines)
        lines = self.shapes[fid][1]
        for line in lines or ["SHAPE -"]:
            self.esp.send(line)

    # ---- the Raspberry Pi service: what the System page shows, counters, the board's firmware
    def tick_counters(self):
        """Adds the projector's on-time; saved every 5 minutes (not every 10 s: the SD card)."""
        self.settings["projector_s"] = float(self.settings.get("projector_s") or 0) + self.warm.take_on_s()
        if time.monotonic() - self.counters_saved > 300:
            self.counters_saved = time.monotonic()
            self.save_settings()

    def system_info(self):
        usb = [g for g in (free_gb(d) for d in self.lib.usb_dirs_fn()) if g is not None]
        return {"ip": my_ip(), "wifi": wifi_signal(), "temp": cpu_temp(), "sd_free_gb": free_gb(self.data),
                "usb_free_gb": sum(usb) if usb else None, "prints": int(self.settings.get("prints") or 0),
                "projector_h": float(self.settings.get("projector_s") or 0) / 3600.0,
                "hdmi": getattr(self.warm, "connected", None)}

    def firmware_view(self):
        with self.lock:
            f = self.fw_offer if self._same_board(self.fw_board) else None
            offer = {k: f[k] for k in ("version", "source")} if f else None
            return dict(self.fw_state, offer=offer)

    def _updating(self):
        return self.fw_state["state"] == "flashing" or self.upd_state["state"] == "updating"

    def _update_blocked(self):
        return (self.controls_busy() or self.upd_state["state"] == "checking" or self.motor_requested
                or self.motor_rpm != 0 or self.pattern != "black")

    def _board_identity(self):
        e = self.esp
        return e.version, getattr(e, "pins", None), getattr(e, "nvs", False), getattr(e, "reset_at", None)

    def _same_board(self, board):
        if not board or not self.esp.connected:
            return False
        now = self._board_identity()
        # A first answer to PINS during a check can fill in previously unknown wiring.
        return board[0] == now[0] and board[3] == now[3] and (board[1] is None or board[1:3] == now[1:3])

    def refresh_firmware(self):
        """Looks for a firmware to offer and tells the screen (FW <version> <source> / FW -)."""
        if self._updating() or not self.esp.connected:
            return
        board = self._board_identity()
        f = pick_firmware(firmware_files(self.lib.usb_dirs_fn()), *board[:3])
        with self.lock:
            if self._updating() or not self.esp.connected or board != self._board_identity():
                return
            if f and self.fw_offer and (f != self.fw_offer or self.fw_board != board):
                self.esp.send("FW -")  # revoke a confirmation even if the new version label is identical
            self.fw_offer = f
            self.fw_board = board if f else None
            self.esp.send(f"FW {f['version']} {f['source']}" if f else "FW -")

    def firmware_update(self, flash=None, f=None):
        """Reserve the printer before taking the serial port away from the controller."""
        with self.lock:
            if self._update_blocked():
                self.esp.send("MSG Принтер занят")
                return False
            board = self._board_identity()
            if not f and self.fw_board == board:
                f = self.fw_offer
            self.fw_offer = self.fw_board = None
            if not f:
                self.esp.send("FW -")
                return False
            if self.update:
                self.update = None
                self.upd_state = {"state": "idle", "msg": ""}
                self.esp.send("UPD IDLE")
            self.fw_state = {"state": "flashing", "msg": f["version"]}
        return self._write_firmware(f, flash, board)

    BOARD_BOOT_S = 25
    BOARD_UNCONFIRMED = "Плата не подтвердила версию и распиновку"

    def _write_firmware(self, f, flash, board):
        """The caller reserved the printer. Leave the lock free for USB discovery and status."""
        ok = announced = False
        msg = "Не удалось обновить плату"
        try:
            version, pins, nvs, _ = board
            if not self._same_board(board) or not version or not firmware_fits(f, pins, nvs, version):
                raise ValueError("Проверь подключение и распиновку платы")
            if version == f["version"] or (f["source"] == "release" and
                                           version_tuple(version) >= version_tuple(f["version"])):
                raise ValueError("Версия платы изменилась")
            if firmware_info(f["path"], f["source"]) != f:
                raise ValueError("Файл прошивки изменился или недоступен")
            announced = self.esp.send("FWUP")
            if not announced:
                raise OSError("Плата не отвечает")
            time.sleep(0.5)  # let the board draw the progress screen
            pos = self.esp.query_pos()
            if not pos or not self.esp.connected or self._board_identity() != board:
                raise OSError("Связь с платой прервалась")
            if pos[1] or self.motor_requested:
                raise ValueError("Мотор ещё вращается")
            try:
                port = self.esp.pause()
                if not port:
                    raise OSError("Не удалось освободить порт USB")
                written, msg = (flash or flash_firmware)(f, port)
            finally:
                self.esp.resume()

            # The USB device may reappear on a different port. A writer exit
            # code alone does not confirm the version or the active pin map.
            end, ask = time.monotonic() + self.BOARD_BOOT_S, 0
            while True:
                now = time.monotonic()
                if self.esp.connected:
                    if not written:
                        break
                    if self.esp.version == f["version"]:
                        if self.esp.pins == pins:
                            ok, msg = True, f["version"]
                            break
                        if now >= ask:
                            self.esp.send("PINS")
                            ask = now + 1
                if now >= end:
                    if written:
                        msg = self.BOARD_UNCONFIRMED
                    break
                time.sleep(0.2)
        except Exception as e:  # noqa: BLE001 - a removed USB stick must not leave the screen locked
            msg = str(e) or msg
        finally:
            with self.lock:
                self.fw_state = {"state": "ok" if ok else "error", "msg": msg}
                if announced:
                    self.esp.send("FWUP END")
                self.esp.send("FW -")
                self.esp.send("MSG " + screen_text(f"Прошивка {msg} установлена" if ok else msg, 95))
        log("firmware update:", self.fw_state)
        return ok

    # ---- updates over the air (Settings → System → "Check for updates")
    def _update_error(self, message, detail=""):
        with self.lock:
            self.update = None
            self.upd_state = {"state": "error", "msg": str(detail or message)[:120]}
            self.esp.send("UPD ERR " + screen_text(message, 95))

    def check_updates(self, latest=None, fetch=None):
        """EV UPDCHECK: asks GitHub for the latest release. The Raspberry needs it when it is newer than
        this controller; the board when it is newer than its firmware and the release's firmware fits it
        (downloaded here to check). Tells the screen: UPD AVAIL <version> / UPD NONE / UPD ERR <why>."""
        with self.lock:
            if self._updating() or self.upd_state["state"] == "checking":
                return
            if self._update_blocked():
                msg = "Сначала дождись конца печати" if self.busy() else "Принтер занят"
                if self.upd_state["state"] == "available":
                    return self._update_error(msg)
                self.esp.send("UPD ERR " + msg)
                return
            self.update = None
            board = self._board_identity()
            self.upd_state = {"state": "checking", "msg": ""}
        self.esp.send("UPD CHECKING")
        try:
            self.esp.send("UPD STEP Спрашиваю GitHub…")  # the screen shows each step, so it is not silent
            tag = (latest or latest_release)()
            ver = tag.lstrip("v")
            new = version_tuple(ver)
            if not new:
                raise ValueError("Не удалось определить версию обновления")
            pi = new > (version_tuple(VERSION) or (0,))
            fw, fw_blocked = None, False
            have = version_tuple(self.esp.version)
            if new and have and new > have:
                os.makedirs(os.path.join(self.data, "fw"), exist_ok=True)
                path = os.path.join(self.data, "fw", f"firmware-{tag}-merged.bin")
                info = firmware_info(path, "release")
                for _ in range(2):
                    if info and info["version"] == ver:
                        break
                    self.esp.send(f"UPD STEP Скачиваю прошивку {ver}…")
                    (fetch or download)(release_firmware_url(tag), path)
                    info = firmware_info(path, "release")
                if not info or info["version"] != ver:
                    raise ValueError("Проверь файл прошивки и версию обновления")
                if self.esp.pins is None:  # not known yet: ask now rather than say "does not fit"
                    self.esp.send("PINS")
                    end = time.monotonic() + 3
                    while self.esp.pins is None and time.monotonic() < end:
                        time.sleep(0.1)
                if firmware_fits(info, self.esp.pins, self.esp.nvs, self.esp.version):
                    fw = info
                else:
                    fw_blocked = True
        except ValueError as e:
            return self._update_error(str(e))
        except Exception as e:  # noqa: BLE001 - no internet, GitHub down, a bad file
            log("update check:", e)
            return self._update_error("Не удалось сохранить прошивку" if getattr(e, "filename", None)
                                      else "Нет связи с GitHub", e)
        with self.lock:
            if not self._same_board(board):
                return self._update_error("Связь с платой прервалась")
            if pi or fw:
                self.update = {"tag": tag, "version": ver, "pi": pi, "fw": fw, "board": self._board_identity()}
                self.upd_state = {"state": "available", "msg": ver}
                self.esp.send(f"UPD AVAIL {ver}")
            elif fw_blocked:
                self._update_error("Прошивку платы обнови с компьютера")
            else:
                self.upd_state = {"state": "none", "msg": ver}
                self.esp.send("UPD NONE")

    def run_update(self, flash=None, run=None, watch=True):
        """EV UPDATE: first the board's firmware (the controller writes it), then the Raspberry Pi service (get.sh of
        the release, outside this service: its install restarts the controller)."""
        with self.lock:
            if self._updating() or self.upd_state["state"] == "checking":
                return
            if self._update_blocked():
                self.esp.send("MSG Принтер занят")
                return
            u = self.update
            if not u or self.upd_state["state"] != "available" or not self._same_board(u.get("board")):
                return self._update_error("Проверь обновления ещё раз")
            if self.fw_offer:
                self.esp.send("FW -")
            self.update = self.fw_offer = self.fw_board = None
            self.upd_state = {"state": "updating", "msg": u["version"]}
            if u["fw"]:
                self.fw_state = {"state": "flashing", "msg": u["fw"]["version"]}
        if u["fw"] and not self._write_firmware(u["fw"], flash, u["board"]):
            if not u["pi"]:
                why = self.fw_state["msg"]
                return self._update_error(why if why == self.BOARD_UNCONFIRMED else "Прошивка платы не записана", why)
            # the Raspberry still goes on: a newer controller may write the board where this one could not
            # ("Check for updates" again after it restarts)
            log("board firmware failed, updating the Raspberry anyway")
        if not u["pi"]:
            with self.lock:
                self.upd_state = {"state": "none", "msg": u["version"]}
                self.esp.send("UPD IDLE")
            return
        self.update_raspberry(u["tag"], run=run, watch=watch)

    def update_raspberry(self, tag, run=None, watch=True):
        root = hasattr(os, "geteuid") and os.geteuid() == 0
        if not root and not run:
            return self._update_error("Службе нужны права root", "not root")
        try:
            self.save_settings({"update_pending": tag})
            self.esp.send("UPD RUN pi")
            (run or subprocess.run)(raspberry_update_cmd(tag), check=True, timeout=30)
        except subprocess.TimeoutExpired:
            # systemd may already be installing the update. Check that unit,
            # never start a second one or let a print start in the meantime.
            log("Raspberry update launch timed out, checking its service")
        except Exception as e:  # noqa: BLE001
            self._clear_update_pending()
            return self._update_error("Не удалось запустить обновление", e)
        if watch:
            try:
                threading.Thread(target=self._watch_update, daemon=True).start()
            except RuntimeError:
                self._watch_update()  # already in a worker, keep watching the running installer

    def _clear_update_pending(self):
        with self.save_lock:
            if self.settings.pop("update_pending", None) is not None:
                try:
                    self.save_settings()
                except OSError as e:
                    log("cannot clear update marker:", e)

    def _watch_update(self):
        """get.sh restarts the controller when it succeeds. Still here after it ended = it failed."""
        time.sleep(5)
        failures = 0
        while True:
            try:
                r = subprocess.run(["systemctl", "is-active", "spinprinter-update"], capture_output=True,
                                   text=True, timeout=10)
                if r.stdout.strip() not in ("active", "activating", "deactivating", "reloading"):
                    break
                failures = 0
            except (OSError, subprocess.TimeoutExpired) as e:
                failures += 1
                if failures >= 3:
                    self._clear_update_pending()
                    return self._update_error("Не удалось проверить обновление Raspberry", e)
            time.sleep(3)
        time.sleep(20)  # a successful install restarts us within these seconds
        self._clear_update_pending()
        try:
            with open("/var/log/spinprinter-update.log", encoding="utf-8", errors="replace") as fh:
                tail = fh.read().strip()
            tail = tail.splitlines()[-1][:80] if tail else ""
        except OSError:
            tail = ""
        log("Raspberry update failed:", tail)
        self._update_error("Raspberry не обновилась" + (f": {tail}" if tail else ""), tail)

    def update_view(self):
        with self.lock:
            u = self.update if self.upd_state["state"] == "available" else None
            if u and not self._same_board(u.get("board")):
                return {"state": "idle", "msg": "", "available": None}
            return dict(self.upd_state, available={"version": u["version"], "raspberry": u["pi"],
                                                   "board": bool(u["fw"])} if u else None)

    # ---- the job thread
    FRAME_TIMEOUT_S = 600.0

    def _check_running(self, j):
        if self.stop_flag.is_set():
            raise InterruptedError
        if self.warm.connected is False:
            raise PrintError("Пропало подключение HDMI")
        if not self.esp.connected:
            raise PrintError("Пропала связь с платой")
        if getattr(self.esp, "reset_at", 0) > j.get("started_at", 0):
            raise PrintError("Плата перезапустилась во время печати")

    def _ready_for_light(self, j, pos):
        self._check_running(j)
        if not pos or (self.angle_mode and time.monotonic() - pos[4] > 0.5):
            raise PrintError("ESP не отвечает")
        # A board can report "at speed" at its own step-rate cap. Verify
        # the requested speed as well, allowing for four-decimal serial I/O.
        if not pos[2] or abs(pos[1] - j["rpm"]) > 0.0002:
            raise PrintError(f"Мотор не набрал заданную скорость {j['rpm']:.4f} об/мин")
        if self.angle_mode and j["rpm"] > self.max_rpm(j) + 1e-9:
            raise PrintError("Частота HDMI изменилась. Проектор не успеет показать все кадры.")
        if j["setup"] != self.job_setup():
            raise PrintError(self.STALE_PLAN)

    def _open_job_video(self, j):
        """Hold the selected file across decoder startup. A concurrent USB scan
        can replace the cached pathname before ffmpeg actually opens it."""
        try:
            video = open(j["path"], "rb")
        except OSError:
            raise PrintError(self.STALE_FILE) from None
        if not self.lib.current_video(j, video):
            video.close()
            raise PrintError(self.STALE_FILE)
        # The player and mpv are separate processes. On Linux they can open the
        # controller's descriptor, even after an atomic replacement of the name.
        fd_path = f"/proc/{os.getpid()}/fd/{video.fileno()}"
        return video, fd_path if os.path.exists(fd_path) else j["path"]

    def _wait(self, seconds_fn, kind):
        """Dark waiting with a countdown on the screens. seconds_fn() -> seconds left (or 0)."""
        last = 0
        while not self.stop_flag.is_set():
            self._check_running(self.job)
            left = seconds_fn()
            if left <= 0:
                self.wait = None
                return
            # There is no meaningful time estimate for decoding. Preserve the
            # two-element wait tuple and send counts separately from seconds.
            self.wait = (0 if kind == "frames" else left, kind)
            if time.monotonic() - last > 0.5:
                last = time.monotonic()
                if kind == "frames":
                    self.esp.send(f"WAIT 0 frames {self.job.get('decoded_frames', 0)}")
                else:
                    self.esp.send(f"WAIT {int(left + 0.99)} {kind}")
            self.stop_flag.wait(0.1)
        raise InterruptedError

    def _announce_job(self, j):
        # The first argument of TURNS stays compatible with older screens.
        e = self.esp
        self.send_shape(j["id"])
        turns = (f"TURNS {j['revs']} {j['time_s']:.2f} {j.get('effective_pct') or 0:.2f} "
                 f"{j['delay_s']:.1f} {j.get('frames_per_rev') or 0} {j['rpm']:.4f}")
        for line in ("FILE " + screen_name(j["file"]), turns, f"RPM {j['rpm']:.4f}", "SPIN 1", "STATE PRINT"):
            self._check_running(j)
            if self._stale_click(j.get("screen_click")):
                raise InterruptedError  # the screen timed out while preparing the thumbnail or the player
            if not e.send(line):
                raise PrintError("Не удалось передать задание на плату")
            if line == "SPIN 1":
                j["spin_started"] = True  # a stop may be needed even before the first POS

    def _end_projection(self, abort=False):
        # A lost projector must never skip the independent motor stop.
        if abort and self.angle_mode:
            try:
                self.proj.stop()
            except OSError:
                log("projector: STOP failed")
        try:
            dark = self.proj.black() is not False
        except OSError:
            dark = False
        started = self.motor_rpm > 0 or bool(self.job and self.job.get("spin_started"))
        if not self._stop_motor(pending=abort and started):
            return "Не удалось передать команду остановки мотора"
        if not dark:
            return "Не удалось передать команду отключения проекции"
        return None

    def _abort_job(self, error=None):
        failure = self._end_projection(abort=True)
        with self.lock:
            self.last_stop = time.monotonic()
            self.wait = None
            if failure or error:
                self.state, self.msg = "error", failure or str(error)
                terminal = screen_error(self.msg)
            else:
                self.state, self.msg = "idle", "остановлено " + (self.stop_reason or "")
                terminal = "STATE IDLE"
            self._send_terminal(terminal)

    def _send_terminal(self, line):
        stop = self._motor_stop
        if stop:
            stop.terminal = line
        if not self.esp.send(line) and stop:
            stop.lost = True

    def _run(self):
        j = self.job
        e = self.esp
        video = None
        entry = self.history_entry(j, "mpv")
        try:
            self.state, self.msg, self.sync_ms, self.drops, self.pattern = "wait", "", None, 0, "black"
            if self.proj.black() is False:
                raise PrintError("Нет связи с проектором")
            self._check_running(j)
            self._announce_job(j)
            # 1) motor up to speed
            t0 = time.monotonic()

            def spin_left():
                p = e.query_pos()
                if p:
                    self.motor_angle, self.motor_rpm = p[0], p[1]
                    if p[2]:
                        return 0
                if time.monotonic() - t0 > 90:
                    raise PrintError("мотор не набрал скорость")
                return max(0.5, (j["rpm"] - (p[1] if p else 0)) / 6.0 + 0.5)

            self._wait(spin_left, "spin")
            # 2) projector warm-up, 3) dark spin-up for the resin
            self._wait(lambda: self.warm.left(self.settings["warmup_min"]) or 0, "warm")
            t_dark = time.monotonic() + j["delay_s"]
            self._wait(lambda: t_dark - time.monotonic(), "dark")
            # 4) light: video at its own clock, the motor follows
            video, path = self._open_job_video(j)
            self._ready_for_light(j, e.query_pos())
            reply = self.proj.play_loop(path, 1.0, j["offset_px"])
            if not reply or reply.get("error") != "success":
                raise PrintError("Не удалось запустить видео")
            for _ in range(100):
                self._check_running(j)
                tpos = self.proj.get("time-pos")
                if _num(tpos):
                    break
                self.stop_flag.wait(0.05)
            else:
                raise PrintError("видео не запустилось")
            # the vial angle := where the video is right now (frame 0 sits at frame0_angle_deg), so they
            # start in phase
            j["angle0"] = ((tpos % j["rev_s"]) / j["rev_s"] * 360.0 + j.get("phase", 0.0)) % 360.0
            self._check_running(j)
            if not e.send(f"SETANGLE {j['counter_sign'] * j['angle0']:.4f}"):
                raise PrintError("Не удалось синхронизировать угол с платой")
            entry["angle0"] = round(j["angle0"], 4)
            dfps = self.proj.get("display-fps")
            if _num(dfps, positive=True):
                self.settings["display_fps"] = round(float(dfps), 3)
            drops0 = (self.proj.get("frame-drop-count") or 0) + (self.proj.get("decoder-frame-drop-count") or 0)
            self.state = "print"
            self._expose(j, drops0)
            failure = self._end_projection()
            if failure:
                raise PrintError(failure)
            self._finish(entry)
        except InterruptedError:
            self._abort_job()
        except Exception as ex:  # noqa: BLE001
            log("print error:", ex, "| turn", j.get("turn"), "of", j.get("revs"))
            self._abort_job(ex)
        finally:
            if video:
                video.close()
            with self.lock:
                if self.job is j:
                    self.wait = None
            self.save_settings()

    def _finish(self, entry):
        # The dial and HTTP can both answer the instant they see "done".
        # Publish only after the new record is available to either client.
        with self.lock:
            if self.stop_flag.is_set():
                raise InterruptedError
            entry.update(drops=self.drops, sync_ms=self.sync_ms)
            try:
                self.save_history(entry)
            except OSError:
                raise PrintError("Печать завершена, но записать её в журнал не удалось") from None
            self.wait = None
            self.last_stop = time.monotonic()  # a queued start or legacy verdict belongs to the previous job
            self.state = "done"
            self._send_terminal(f"STATE DONE {entry['n']}" + self._coverage(entry))

    # ---- the job thread, projector by angle
    ANGLE_LOST = "ESP32 не передаёт угол колбы"

    def _feed_angles(self, done, feed_lock):
        """Ask the ESP for the angle 20 times a second and hand it to the player, for the whole job.
        A lost answer is asked again at once (the player keeps the light on from its own prediction
        for up to ANGLE_LOST_NS, but no longer)."""
        previous = None
        moving = False
        while not done.is_set():
            p = self.esp.query_pos()
            if p:
                a, rpm, at_speed, t_mid, rtt = p
                # A position query can finish after the job has already gone dark.
                with feed_lock:
                    if done.is_set():
                        return
                    if self.proj.angle(a, rpm, int(t_mid * 1e9), int(rtt * 1e9)) is False:
                        self.last_pos = None
                        self.proj.events.put(("ERR", "Не удалось передать угол колбы"))
                        return
                    # The player learns the sign of the step counter from two
                    # different positions. One sample can still be DIR 0 or DIR 1.
                    moving = moving or (previous is not None and a != previous)
                    previous = a
                    self.last_pos = (a, rpm, at_speed and moving, t_mid, time.monotonic())
                    self.motor_angle, self.motor_rpm = a, rpm
                done.wait(0.05)
            else:
                time.sleep(0.005)  # no answer within 0.15 s: again now, not 50 ms later

    def _proj_event(self, timeout):
        try:
            return self.proj.events.get(timeout=timeout)
        except queue.Empty:
            return None, ""

    def _run_angle(self):
        j = self.job
        e, pr = self.esp, self.proj
        video = None
        entry = self.history_entry(j, "angle")
        done = threading.Event()
        feed_lock = threading.Lock()

        def stop_feed():
            # Finish an in-flight write before BLACK, without waiting for a USB reply.
            with feed_lock:
                done.set()

        try:
            self.state, self.msg, self.sync_ms, self.drops, self.pattern = "wait", "", None, 0, "black"
            self.last_pos = None
            if pr.black() is False:
                raise PrintError("Нет связи с проектором")
            self._check_running(j)
            frames = j["frames_per_rev"]
            if j.get("reversed"):
                log("the video turns the other way than the motor: frames go backwards")
            # unpacks while the motor spins up
            video, path = self._open_job_video(j)
            fit = j.get("vial_fit")
            pr.load(path, frames, j["offset_px"], reverse=j.get("reversed"), phase_deg=j.get("phase", 0.0),
                    **({"fit": fit} if fit else {}))
            self._announce_job(j)
            threading.Thread(target=self._feed_angles, args=(done, feed_lock), daemon=True).start()
            t0 = time.monotonic()
            loaded = {}

            def events_until_loaded():
                while True:
                    w, rest = self._proj_event(0)
                    if w is None:
                        if "info" not in loaded and time.monotonic() - t0 > self.FRAME_TIMEOUT_S:
                            raise PrintError("кадры не готовы за 10 минут")
                        return
                    if w == "LOADING":
                        fields = rest.split()
                        if len(fields) == 2 and all(v.isdecimal() and len(v) <= 9 for v in fields):
                            current, total = map(int, fields)
                            if total == frames and j.get("decoded_frames", 0) <= current <= frames:
                                j["decoded_frames"] = current
                    elif w == "LOADED":
                        count = rest.partition(" ")[0]
                        if not count.isdecimal() or int(count) != frames:
                            raise PrintError(f"неполный оборот, кадров {count} из {frames}")
                        if fit:
                            fields = rest.split()
                            if fields[1:3] != [str(fit["width"]), str(fit["height"])] or fields[-1] != "FIT":
                                raise PrintError("Проигрыватель не подтвердил подгонку под колбу")
                        loaded["info"] = rest
                        log("frames ready:", rest)
                    elif w == "ERR":
                        raise PrintError("проектор: " + rest[:60])

            # 1) motor up to speed (frames are being unpacked meanwhile)
            def spin_left():
                events_until_loaded()
                p = self.last_pos
                if p and p[2] and time.monotonic() - p[4] < 0.5:
                    return 0
                if time.monotonic() - t0 > 90:
                    raise PrintError("мотор не набрал скорость")
                return max(0.5, (j["rpm"] - (p[1] if p else 0)) / 6.0 + 0.5)

            self._wait(spin_left, "spin")
            # 2) projector warm-up, 3) the last frames, 4) dark spin for the resin
            self._wait(lambda: (events_until_loaded(), self.warm.left(self.settings["warmup_min"]) or 0)[1], "warm")
            if "info" not in loaded:
                self._wait(lambda: (events_until_loaded(), 0 if "info" in loaded else 1)[1], "frames")
            t_dark = time.monotonic() + j["delay_s"]
            self._wait(lambda: t_dark - time.monotonic(), "dark")
            events_until_loaded()  # catch a projector failure during the dark pause
            # 5) light: the player shows frames by angle for exactly N turns, then goes black itself
            if not self.lib.current_video(j, video):
                raise PrintError(self.STALE_FILE)
            with self.lock:
                self._ready_for_light(j, self.last_pos)
                pr.arm(j["revs"])
            t_arm = time.monotonic()
            w, rest = None, ""
            while w not in ("LIGHT", "ERR") and time.monotonic() - t_arm < 2.0:
                self._check_running(j)
                w, rest = self._proj_event(0.1)
            self._check_running(j)
            if w != "LIGHT":
                raise PrintError("проектор не включил свет: " + (rest or "нет ответа")[:50])
            try:
                angle0 = float(rest.split()[0])  # the angle the light came on at
                if not math.isfinite(angle0):
                    raise ValueError
            except (ValueError, IndexError):
                raise PrintError("Проектор не сообщил начальный угол") from None
            j["angle0"], entry["angle0"] = angle0, round(angle0, 4)
            self.state = "print"
            if pr.hz:
                self.settings["display_fps"] = round(pr.hz, 3)
            result = self._watch_light(j, done)
            entry.update(result)
            stop_feed()
            failure = self._end_projection()
            if failure:
                raise PrintError(failure)
            self._finish(entry)
        except InterruptedError:
            stop_feed()
            self._abort_job()
        except Exception as ex:  # noqa: BLE001
            log("print error:", ex, "| turn", j.get("turn"), "of", j.get("revs"))
            stop_feed()
            self._abort_job(ex)
        finally:
            done.set()
            if video:
                video.close()
            with self.lock:
                if self.job is j:
                    self.wait = None
            self.save_settings()

    def _watch_light(self, j, done):
        """While the light is on: faults, progress for the screens. Returns dose numbers for the log."""
        e, pr = self.esp, self.proj
        total = j["revs"] * 360.0
        last_msg = 0
        last_stat = last_motion = time.monotonic()
        max_deg = 0.0
        while True:
            self._check_running(j)
            w, rest = self._proj_event(0.1)
            self._check_running(j)
            if w == "DONE":
                f = rest.split()
                try:
                    flips, missed, lo, hi = map(int, f[:4])
                    mean, fill = map(float, f[4:6])
                    if not (flips > 0 and missed >= 0 and 0 <= lo <= mean <= hi and
                            math.isfinite(mean) and math.isfinite(fill) and fill >= 0):
                        raise ValueError
                except ValueError:
                    raise PrintError("Проектор прислал неверный отчёт о печати") from None
                result = {"flips": flips, "missed_vsync": missed, "dose_min": lo, "dose_max": hi,
                          "dose_mean": mean, "fill_ms_max": fill}
                if len(f) >= 7 and f[6].isdecimal() and 0 <= int(f[6]) <= j["frames_per_rev"]:
                    result["presented_frames"] = int(f[6])
                self.drops = missed
                j.update(turn=j["revs"], left_s=0, progress=1.0)
                e.send("PROG 100 0")
                return result
            if w == "ERR":
                if rest.startswith("угол от ESP не приходит "):
                    raise PrintError(self.ANGLE_LOST)  # detailed timeout stays in the projector log
                raise PrintError("проектор: " + rest[:60])
            if w == "STOPPED":
                raise InterruptedError
            now = time.monotonic()
            if w == "STAT":
                last_stat = now
            elif now - last_stat > 2.0:  # normally every 0.5 s, independent of the ESP's POS updates
                raise PrintError("проектор не отвечает")
            p = self.last_pos
            if p is None or now - p[4] > 1.0:
                raise PrintError(self.ANGLE_LOST)
            if abs(p[1] - j["rpm"]) > 0.05 * j["rpm"]:
                raise PrintError(f"мотор: {p[1]:.2f} вместо {j['rpm']:.2f} об/мин")
            st = pr.stat
            if st:
                deg, _flips, missed, _fill, resid = st[:5]
                if deg > max_deg:
                    max_deg, last_motion = deg, now
                elif now - last_motion > 2.0:
                    raise PrintError("Не меняется угол проекции")
                prog = max(0.0, min(1.0, deg / total))
                left = max(0.0, total - deg) / (j["rpm"] * 6.0)
                self.drops, self.sync_ms = int(missed), resid
                j.update(turn=min(j["revs"], int(max(0.0, deg) / 360.0) + 1), left_s=left, progress=prog)
                if now - last_msg > 0.5:
                    last_msg = now
                    e.send(f"PROG {100 * prog:.1f} {max(0, int(left + 0.99))} {j['turn']}")
                    e.send(f"SYNC {resid:.0f}")
                    if self.drops:
                        e.send(f"DROPS {self.drops} HDMI")

    def _expose(self, j, drops0):
        e = self.esp
        total_deg = j.get("angle0", 0.0) + j["revs"] * 360.0  # light ends exactly N turns after it started
        T = j["rev_s"]
        err_f = None
        last_ok = time.monotonic()
        last_tpos, tpos_t = None, time.monotonic()
        last_msg = 0
        rpm_cmd = j["rpm"]
        while True:
            self._check_running(j)
            p = e.query_pos()
            tpos = self.proj.get("time-pos")
            self._check_running(j)
            now = time.monotonic()
            # -- faults
            if p is None:
                if now - last_ok > 1.0:
                    raise PrintError("ESP не отвечает")
                continue
            last_ok = now
            angle, rpm, _, t_m = p[:4]
            self.motor_angle, self.motor_rpm = angle, rpm
            if abs(rpm - j["rpm"]) > 0.05 * j["rpm"]:
                raise PrintError(f"мотор: {rpm:.2f} вместо {j['rpm']:.2f} об/мин")
            if tpos is not None and tpos != last_tpos:
                last_tpos, tpos_t = tpos, now
            elif now - tpos_t > 1.0:
                raise PrintError("видео зависло")
            # -- end exactly on the turn boundary
            angle_now = j.get("counter_sign", 1) * angle + rpm * 6.0 * (now - t_m)
            remaining = total_deg - angle_now
            if remaining <= rpm * 6.0 * 0.4:
                if self.stop_flag.wait(max(0.0, remaining / (rpm * 6.0))):
                    raise InterruptedError
                self.proj.black()
                j.update(turn=j["revs"], left_s=0, progress=1.0)
                e.send(f"PROG 100 0")
                return
            # -- phase lock: motor follows the video
            if tpos is not None:
                motor_phase = ((angle_now - j.get("phase", 0.0)) / 360.0) % 1.0
                video_phase = (tpos % T) / T
                err = (video_phase - motor_phase + 0.5) % 1.0 - 0.5  # turns, + = motor behind
                err_s = err * T
                err_f = err_s if err_f is None else err_f * 0.6 + err_s * 0.4
                trim = max(-0.02, min(0.02, err_f / 2.0))  # close the gap in ~2 s, never more than 2 %
                new_cmd = max(self.RPM_RANGE[0], min(self.RPM_RANGE[1], j["rpm"] * (1 + trim)))
                if abs(new_cmd - rpm_cmd) > 1e-4:
                    rpm_cmd = new_cmd
                    e.send(f"RPM {rpm_cmd:.4f}")
                self.sync_ms = abs(err_f) * 1000
            drops = (self.proj.get("frame-drop-count") or 0) + (self.proj.get("decoder-frame-drop-count") or 0)
            self.drops = max(0, drops - drops0)
            prog = max(0.0, min(1.0, (angle_now - j.get("angle0", 0.0)) / (j["revs"] * 360.0)))
            left = remaining / (j["rpm"] * 6.0)
            turn = 1 + int(max(0, angle_now - j.get("angle0", 0.0)) / 360.0)
            j.update(turn=min(j["revs"], turn), left_s=left, progress=prog)
            if now - last_msg > 0.5:
                last_msg = now
                e.send(f"PROG {100 * prog:.1f} {max(0, int(left + 0.99))} {j['turn']}")
                if self.sync_ms is not None:
                    e.send(f"SYNC {self.sync_ms:.0f}")
                if self.drops:
                    e.send(f"DROPS {self.drops}")
            time.sleep(0.1 if remaining > rpm * 6.0 * 1.0 else 0.02)

    def pattern_timeout(self):
        with self.lock:
            if self.optics and (not self._optics_connected() or (self.optics != "runout" and self.motor_rpm != 0)):
                self._black()
                return
            if self.pattern != "black" and not self.busy() and time.monotonic() - self.pattern_t >= self.PATTERN_OFF_S:
                optics = self.optics
                log("test picture left on: dark again")
                self._black()
                if not optics:
                    self.esp.send("MSG Тестовая картинка погашена")

    def _poll_motor(self):
        with self.lock:
            if self.busy():
                return
            stop = self._motor_stop
        pos = self.esp.query_pos()  # never block a Stop command while waiting for USB
        with self.lock:
            if self.busy() or stop is not self._motor_stop:
                return
            previous = self.motor_rpm
            if pos:
                self.motor_angle, self.motor_rpm = pos[:2]
            if not stop:
                return
            # At-speed means continuous rotation, never the normal deceleration ramp.
            stalled = stop.pending and self.motor_rpm > 0 and self.motor_rpm == previous
            if not pos or pos[2] or self.motor_rpm > previous or stalled:
                stop.lost = stop.pending = True
                if self.esp.send("SPIN 0"):
                    self.motor_requested = False
            if pos:
                # The dial may still show the interrupted job if both lines were dropped.
                if stop.lost and stop.terminal and self.esp.send(stop.terminal):
                    stop.terminal = None
                if self.motor_rpm == 0 and not pos[2]:
                    self._motor_stop = None
                    self.motor_requested = False

    def poll_idle(self):
        """Keep motor rpm/angle fresh for the web page when no print is running."""
        while True:
            self.expire_request()
            self.pattern_timeout()
            self._poll_motor()
            time.sleep(0.25)


# =============================================================================== network info
class WifiError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _nmcli(*args, wait=3, password=None):
    # passwd-file reads a single line from a pipe. Never put a secret in argv, the
    # environment, a file in the application directory, or the exception sent to USB.
    data = b"" if password is None else b"802-11-wireless-security.psk:" + password + b"\n"
    failure = None
    try:
        result = subprocess.run(["nmcli", "--wait", str(wait), "-t", *args], input=data, capture_output=True,
                                timeout=wait + 1, env=dict(os.environ, LC_ALL="C.UTF-8"))
    except subprocess.TimeoutExpired:
        failure = "TIMEOUT"
    except OSError:
        failure = "UNAVAILABLE"
    if failure:
        # Raise outside the handler. TimeoutExpired can carry raw stderr in __context__.
        raise WifiError(failure)
    if result.returncode == 0:
        return result.stdout.decode("utf-8", "replace")
    if result.returncode == 3:
        raise WifiError("TIMEOUT")
    if result.returncode == 8:
        raise WifiError("UNAVAILABLE")
    if result.returncode == 10 or b"ssid could not be found" in result.stderr.lower():
        raise WifiError("STALE")
    if password is not None and any(s in result.stderr.lower() for s in (b"secret", b"password", b"auth", b"psk")):
        raise WifiError("AUTH")
    raise WifiError("FAILED")


class Wifi:
    """The screen refers to rows in its last explicit scan. Never reindex them on a timer."""

    def __init__(self):
        self.device = None
        self.aps = []
        self.connected_device = None

    @staticmethod
    def networks(rows, target=None):
        by_name = {}
        for row in rows.splitlines():
            try:
                active, signal, security, raw = row.split(":", 3)
                if not re.fullmatch(r"(?:[a-fA-F0-9]{2}){1,32}", raw):
                    continue
                ssid = bytes.fromhex(raw).decode("utf-8")
                signal = int(signal)
            except ValueError:
                continue
            if target is not None and ssid != target:
                continue
            if not ssid.isprintable() or not ssid.strip() or active not in ("yes", "no") or not 0 <= signal <= 100:
                continue
            active = active == "yes"
            kinds = set(security.split())
            if not kinds or kinds == {"--"}:
                mode = 0
            elif kinds == {"WPA3"}:
                mode = 3  # SAE only
            elif kinds <= {"WPA1", "WPA2", "WPA3"}:
                mode = 1
            else:
                mode = 2  # 802.1X, WEP, OWE and unknown security types
            if ssid in by_name:
                _, prev_signal, prev_mode, prev_active = by_name[ssid]
                signal = max(signal, prev_signal)
                active = active or prev_active
                if mode != prev_mode:
                    mode = 1 if {mode, prev_mode} == {1, 3} else 2  # never downgrade a duplicate to open
            by_name[ssid] = ssid, signal, mode, active
        return sorted(by_name.values(), key=lambda ap: (-ap[1], ap[0]))[:16]

    def scan(self, target_hex=None):
        self.aps = []
        self.device = None
        # Match the dial selection before cutting the list to the 16 rows
        # available on the ESP. Never interpolate the target into an nmcli call.
        target = None
        if target_hex is not None:
            if not re.fullmatch(r"(?:[a-fA-F0-9]{2}){1,32}", target_hex):
                raise WifiError("STALE")
            try:
                target = bytes.fromhex(target_hex).decode("utf-8")
            except ValueError:
                raise WifiError("STALE") from None
            if not target.isprintable() or not target.strip():
                raise WifiError("STALE")
        for line in _nmcli("-f", "DEVICE,TYPE,STATE", "device", "status").splitlines():
            fields = line.split(":")
            if len(fields) != 3 or fields[1] != "wifi":
                continue
            if fields[2] == "connected":
                self.device = fields[0]
                break
            if fields[2] == "disconnected":
                self.device = fields[0]
        if not self.device:
            raise WifiError("UNAVAILABLE")
        # SSID-HEX avoids escaping ambiguities with colons, backslashes and embedded newlines.
        rows = _nmcli("-f", "ACTIVE,SIGNAL,SECURITY,SSID-HEX", "device", "wifi", "list",
                      "ifname", self.device, "--rescan", "yes", wait=10)
        self.aps = self.networks(rows, target)
        return self.aps

    @staticmethod
    def _password(mode, value):
        if mode == 2:
            raise WifiError("UNSUPPORTED")
        if mode == 0 and value == "-":
            return None
        if mode == 0 or not re.fullmatch(r"(?:[0-9a-fA-F]{2}){1,64}", value):
            raise WifiError("AUTH")
        password = bytes.fromhex(value)
        if mode == 1 and re.fullmatch(rb"[0-9a-fA-F]{64}", password):
            return password
        if not (1 if mode == 3 else 8) <= len(password) <= 63 or not re.fullmatch(rb"[ -~]+", password):
            raise WifiError("AUTH")
        return password

    @staticmethod
    def ipv4(device):
        for row in _nmcli("-g", "IP4.ADDRESS", "device", "show", device).splitlines():
            try:
                address = ipaddress.IPv4Interface(row).ip
            except ValueError:
                continue
            if not (address.is_loopback or address.is_link_local or address.is_unspecified):
                return str(address)
        raise WifiError("FAILED")

    def join(self, index, value):
        if not re.fullmatch(r"[0-9]{1,2}", index) or int(index) >= len(self.aps):
            raise WifiError("STALE")
        ssid, _, mode, _ = self.aps[int(index)]
        password = self._password(mode, value)
        # Stage a fresh profile in RAM. A bad key must never replace a working profile.
        uid = str(uuid.uuid4())
        security = [] if mode == 0 else ["wifi-sec.key-mgmt", "sae" if mode == 3 else "wpa-psk",
                                         "wifi-sec.psk-flags", "0"]  # NetworkManager owns and saves the key
        _nmcli("connection", "add", "save", "no", "type", "wifi", "ifname", self.device,
               "con-name", f"SpinPrinter-{uid[:8]}", "connection.uuid", uid, "ssid", ssid,
               "connection.autoconnect", "no", "ipv4.method", "auto", "ipv4.may-fail", "no", *security)
        try:
            source = ["passwd-file", "/dev/stdin"] if password is not None else []
            _nmcli("connection", "up", "uuid", uid, "ifname", self.device, *source, wait=28, password=password)
            ip = self.ipv4(self.device)
            # Without --temporary, modify commits the successful profile to disk.
            _nmcli("connection", "modify", "uuid", uid, "connection.autoconnect", "yes")
        except WifiError:
            try:
                _nmcli("connection", "delete", "uuid", uid)
            except WifiError:
                pass
            raise
        self.connected_device = self.device
        return ssid, ip


def my_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def wifi_name():
    for cmd in (["iwgetid", "-r"], ["nmcli", "-t", "--escape", "no", "-f", "active,ssid",
                                    "dev", "wifi", "list", "--rescan", "no"]):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=3,
                                 env=dict(os.environ, LC_ALL="C.UTF-8")).stdout
        except (OSError, UnicodeError, subprocess.TimeoutExpired):
            continue
        for line in out.splitlines():
            if cmd[0] == "nmcli":
                if line.startswith("yes:"):
                    return line[4:]
            elif line.strip():
                return line.strip()
    return ""


def wifi_signal():
    """Wi-Fi link quality in % (0..100), None without Wi-Fi. /proc/net/wireless: 'wlan0: 0000   52.  -58. ...'"""
    try:
        with open("/proc/net/wireless") as wireless:
            lines = wireless.read().splitlines()[2:]
    except OSError:
        return None
    for line in lines:
        p = line.split()
        if len(p) >= 3:
            try:
                return max(0, min(100, round(float(p[2].rstrip(".")) * 100 / 70)))
            except ValueError:
                continue
    return None


def cpu_temp():
    """CPU temperature, °C, or None (not a Raspberry)."""
    try:
        return int(open("/sys/class/thermal/thermal_zone0/temp").read().strip()) / 1000.0
    except (OSError, ValueError):
        return None


def free_gb(path):
    try:
        return shutil.disk_usage(path).free / 1e9
    except OSError:
        return None


def sys_line(info):
    """The SYS line for the printer's screen (System page). '-' = not known."""
    def f(v, fmt):
        return "-" if v is None else fmt.format(v)
    return (f"SYS ip={info.get('ip') or '-'} wifi={f(info.get('wifi'), '{:d}')} temp={f(info.get('temp'), '{:.0f}')} "
            f"sd={f(info.get('sd_free_gb'), '{:.1f}')} usb={f(info.get('usb_free_gb'), '{:.1f}')} "
            f"prints={f(info.get('prints'), '{:d}')} proj={f(info.get('projector_h'), '{:.1f}')} "
            f"hdmi={f(None if info.get('hdmi') is None else int(bool(info['hdmi'])), '{:d}')}")


# =============================================================================== the part's silhouette
# The printer's screen draws the part inside the progress ring (SHAPE lines). It comes from the .spin
# preview (preview.png): its background goes (transparent pixels, or the colour of its corners), the
# empty edges are cut and what is left is fitted into SHAPE_SIZE x SHAPE_SIZE pixels, 1 bit each.
SHAPE_SIZE = 56
SHAPE_SRC = 128  # ffmpeg scales the preview to this first (kept in proportion, padded)


def shape_mask(rgba, w, h):
    """Which pixels belong to the part: list of rows of bools."""
    px = [rgba[i:i + 4] for i in range(0, w * h * 4, 4)]
    if any(p[3] < 250 for p in px):  # a transparent background
        return [[px[y * w + x][3] > 128 for x in range(w)] for y in range(h)]
    corners = [px[0], px[w - 1], px[(h - 1) * w], px[h * w - 1]]
    bg = [sum(c[i] for c in corners) / 4 for i in range(3)]
    return [[sum(abs(px[y * w + x][i] - bg[i]) for i in range(3)) > 60 for x in range(w)] for y in range(h)]


def shape_lines(mask, size=SHAPE_SIZE):
    """The SHAPE lines for the screen, or None (nothing, or everything, is the part)."""
    h, w = len(mask), len(mask[0]) if mask else 0
    ys = [y for y in range(h) if any(mask[y])]
    xs = [x for x in range(w) if any(mask[y][x] for y in range(h))]
    if not ys or not xs:
        return None
    y0, y1, x0, x1 = ys[0], ys[-1] + 1, xs[0], xs[-1] + 1
    bw, bh = x1 - x0, y1 - y0
    if bw * bh >= w * h * 0.98 and bw == w:  # no background found: not a silhouette
        return None
    k = max(bw, bh) / size  # source pixels per screen pixel, the same both ways
    ow, oh = max(1, round(bw / k)), max(1, round(bh / k))
    ox, oy = (size - ow) // 2, (size - oh) // 2
    bpr = (size + 7) // 8
    rows = [bytearray(bpr) for _ in range(size)]
    for ty in range(oh):
        for tx in range(ow):
            sx0, sy0 = x0 + int(tx * k), y0 + int(ty * k)
            sx1, sy1 = max(sx0 + 1, x0 + int((tx + 1) * k)), max(sy0 + 1, y0 + int((ty + 1) * k))
            cells = [mask[y][x] for y in range(sy0, min(sy1, y1)) for x in range(sx0, min(sx1, x1))]
            if cells and sum(cells) >= 0.35 * len(cells):
                X, Y = ox + tx, oy + ty
                rows[Y][X >> 3] |= 0x80 >> (X & 7)
    out = [f"SHAPE BEGIN {size} {size}"]
    for y in range(0, size, 8):
        out.append(f"SHAPE {y} " + "".join(rows[r].hex().upper() for r in range(y, min(y + 8, size))))
    out.append("SHAPE END")
    return out


def part_shape(png, size=SHAPE_SIZE):
    """SHAPE lines from a preview image (ffmpeg decodes it), or None."""
    if not png or not os.path.exists(png):
        return None
    vf = (f"scale={SHAPE_SRC}:{SHAPE_SRC}:force_original_aspect_ratio=decrease,"
          f"pad={SHAPE_SRC}:{SHAPE_SRC}:(ow-iw)/2:(oh-ih)/2:color=black@0,format=rgba")
    try:
        r = subprocess.run(["ffmpeg", "-v", "error", "-i", png, "-vf", vf, "-frames:v", "1", "-f", "rawvideo",
                            "-pix_fmt", "rgba", "-"], capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0 or len(r.stdout) < SHAPE_SRC * SHAPE_SRC * 4:
        return None
    return shape_lines(shape_mask(r.stdout[:SHAPE_SRC * SHAPE_SRC * 4], SHAPE_SRC, SHAPE_SRC), size)


# =============================================================================== the board's firmware
# A firmware for the board comes from a USB stick (firmware*.bin: your own build) or from a
# GitHub release (Settings → System → "Check for updates" downloads it). It goes on only if it fits
# the board's wiring:
#  * a release build (SPINBUILD release, 0.8.5 on) takes the wiring the board keeps in its flash, so
#    it fits every board that keeps one (its PINS answer ends with "nvs");
#  * any other build has its pins compiled in: it must have exactly the board's pins.
# Only the app part is written (at 0x10000): the board's flash keeps its settings and its wiring.
REPO = os.environ.get("SPINPRINTER_REPO", "v0xeII/SpinPrinter")
APP_OFFSET = 0x10000


def esp_image_len(data):
    """Length of an ESP32 app image at the start of data (header, segments, checksum, SHA-256), or None."""
    if len(data) < 24 or data[0] != 0xE9:
        return None
    off = 24
    for _ in range(data[1]):
        if off + 8 > len(data):
            return None
        seg_len = int.from_bytes(data[off + 4:off + 8], "little")
        off += 8 + seg_len
    off += 16 - off % 16  # padding, the checksum in the last byte of the 16-byte block
    if data[23] == 1:  # hash appended
        off += 32
    return off if off <= len(data) else None


def firmware_info(path, source):
    """What a firmware file says about itself: version, wiring, build kind, and its app part."""
    try:
        with open(path, "rb") as fh:
            data = fh.read(16 << 20)
    except OSError:
        return None
    merged = len(data) > APP_OFFSET + 24 and data[0x8000:0x8002] == b"\xaa\x50"  # a partition table at 0x8000
    app = data[APP_OFFSET:] if merged else data
    n = esp_image_len(app)
    if not n:
        return None  # a cut app can still contain its version and pin strings
    app = app[:n]
    if app[23] == 1 and hashlib.sha256(memoryview(app)[:-32]).digest() != app[-32:]:
        return None  # the ESP bootloader would reject a corrupted app after the old one was erased
    m = re.search(re.escape(USB_PONG.encode()) + rb"([0-9][0-9A-Za-z.+\-]*)\x00", app)
    if not m or not PONG_RE.fullmatch(USB_PONG + m.group(1).decode()):
        return None
    pins = IMAGE_PINS_RE.search(app)
    build = re.search(rb"SPINBUILD (\w+)\x00", app)
    return {"path": path, "source": source, "version": m.group(1).decode(), "merged": merged,
            "pins": pins.group(1).decode().strip() if pins else None,
            "build": build.group(1).decode() if build else "local",
            "app_offset": APP_OFFSET if merged else 0, "app_len": n, "size": len(data),
            "app_sha256": hashlib.sha256(app).hexdigest()}


def firmware_fits(f, esp_pins, esp_nvs, esp_version=None):
    """True when f can go onto a board with this wiring (see above)."""
    if not f or not esp_pins or f.get("build") == "profile":  # explicit wiring changes are USB flasher only
        return False
    if f.get("build") == "release":
        if esp_nvs:
            return True
        # A failed NVS write can leave a different, older map which the release
        # would load even if its own compiled defaults match the current pins.
        if (version_tuple(esp_version) or (1,)) >= (0, 8, 5):
            return False
    return f.get("pins") == esp_pins


def firmware_files(usb_dirs):
    """Release images and local Arduino builds in the root of a USB stick."""
    out = []
    for d in usb_dirs:
        for p in sorted(glob.glob(os.path.join(d, "*.bin"))):
            name = os.path.basename(p).lower()
            if (name.startswith("firmware") or "spinscreen" in name or
                    name in ("board.ino.bin", "board.ino.merged.bin")):
                out.append(firmware_info(p, "usb"))
    return [i for i in out if i]


def pick_firmware(files, esp_version, esp_pins, esp_nvs=False):
    """The stick firmware to offer on the screen, or None: one that fits the board and is another
    version than the board's (you put it there on purpose)."""
    if not esp_version:
        return None
    for f in files:
        if firmware_fits(f, esp_pins, esp_nvs, esp_version) and f["version"] != esp_version:
            return f
    return None


def esptool_cmd():
    for exe in ("esptool", "esptool.py"):
        p = shutil.which(exe)
        if p:
            return [p]
    try:
        import importlib.util
        if importlib.util.find_spec("esptool"):
            return [sys.executable, "-m", "esptool"]
    except (ImportError, ValueError):
        pass
    return None


def flash_firmware(fw, port, timeout=240, run=None):
    """Write the app part of fw (firmware_info) at 0x10000 of the ESP32-C3 on port. Returns (ok, message).
    Debian's esptool (apt install esptool) comes without its flasher stubs ("No such file ...
    stub_flasher/stub_flasher_32c3.json"): then it is done again with --no-stub, through the chip's
    own ROM loader (slower, the same result)."""
    run = run or subprocess.run
    cmd = esptool_cmd()
    if not cmd:
        return False, "нет esptool: sudo apt install esptool"
    if not fw.get("app_len"):
        return False, "файл не похож на прошивку ESP32"
    tmp = None
    try:
        with open(fw["path"], "rb") as fh:
            fh.seek(fw["app_offset"])
            app = fh.read(fw["app_len"])
        if len(app) != fw["app_len"] or hashlib.sha256(app).hexdigest() != fw.get("app_sha256"):
            return False, "файл прошивки изменился"
        with tempfile.NamedTemporaryFile(prefix="firmware-app-", suffix=".bin", delete=False) as fh:
            tmp = fh.name
            fh.write(app)
        for extra in ([], ["--no-stub"]):
            args = cmd + ["--chip", "auto", "--port", port, "--baud", "460800", "--before", "default_reset",
                          "--after", "hard_reset"] + extra + ["write_flash", hex(APP_OFFSET), tmp]
            log("firmware:", " ".join(args))
            try:
                r = run(args, capture_output=True, text=True, timeout=timeout)
            except (OSError, subprocess.TimeoutExpired) as e:
                return False, f"esptool: {e}"
            out = (r.stdout + r.stderr).strip()
            log("esptool:", out[-600:])
            if r.returncode == 0:
                return True, "ok"
            if "stub_flasher" not in out or not ("FileNotFoundError" in out or "No such file" in out):
                break
        return False, (out.splitlines() or ["esptool failed"])[-1][:120]
    except OSError as e:
        return False, f"файл прошивки недоступен: {e}"
    finally:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass


# ---- updates over the air: what GitHub has
def latest_release(timeout=15):
    """The tag of the latest release (github.com/<repo>/releases/latest redirects to .../tag/<tag>)."""
    import urllib.request
    req = urllib.request.Request(f"https://github.com/{REPO}/releases/latest", method="HEAD",
                                 headers={"User-Agent": "SpinPrinter"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        url = r.geturl()
    if "/releases/tag/" not in url:
        raise OSError("на GitHub нет релиза")
    return urllib.parse.unquote(url.rsplit("/releases/tag/", 1)[1])


def download(url, dst, timeout=60):
    import urllib.request
    tmp = dst + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": "SpinPrinter"})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as fh:
        shutil.copyfileobj(r, fh)
    os.replace(tmp, dst)
    return dst


def release_firmware_url(tag):
    # Older tags only published the original update filename.
    prefix = "firmware" if (version_tuple(tag.lstrip("v")) or ()) >= (0, 8, 14) else "spinscreen"
    return f"https://github.com/{REPO}/releases/download/{tag}/{prefix}-{tag}-merged.bin"


def raspberry_update_cmd(tag):
    """Runs the release's get.sh outside the service so the installer can restart it."""
    script = (f"curl -fsSL https://raw.githubusercontent.com/{REPO}/{tag}/controller/get.sh | "
              f"SPINPRINTER_REF={tag} SPINPRINTER_NO_REBOOT=1 bash >/var/log/spinprinter-update.log 2>&1")
    return ["systemd-run", "--unit=spinprinter-update", "--collect", "--quiet", "/bin/bash", "-c", script]


# =============================================================================== mDNS (avahi)
AVAHI_DIR = "/etc/avahi/services"


def avahi_service(name, printer_id, port):
    """avahi static service: SpinSlicer browses _spinprinter._tcp and shows TXT name / id."""
    txt = "".join(f"\n    <txt-record>{xml_escape(t)}</txt-record>" for t in
                  (f"name={name}", f"id={printer_id}", f"api={API_VERSION}", "path=/api/printer"))
    return ("<?xml version=\"1.0\" standalone='no'?>\n"
            "<!DOCTYPE service-group SYSTEM \"avahi-service.dtd\">\n"
            "<!-- generated by SpinPrinter on startup -->\n"
            "<service-group>\n"
            f"  <name replace-wildcards=\"yes\">{xml_escape(name)}</name>\n"
            "  <service>\n"
            "    <type>_spinprinter._tcp</type>\n"
            f"    <port>{int(port)}</port>{txt}\n"
            "  </service>\n"
            "</service-group>\n")


class Mdns:
    """Keeps /etc/avahi/services/spinprinter.service in step with the printer's name and id.
    avahi-daemon notices the change by itself; nothing happens where there is no avahi (a PC)."""

    def __init__(self, port, folder=AVAHI_DIR):
        self.port, self.folder = port, folder
        self.text = None
        self.warned = False

    def publish(self, name, printer_id):
        text = avahi_service(name, printer_id, self.port)
        if text == self.text or not self.folder or not os.path.isdir(os.path.dirname(self.folder.rstrip("/")) or "/"):
            return False
        path = os.path.join(self.folder, "spinprinter.service")
        try:
            os.makedirs(os.path.realpath(self.folder), exist_ok=True)
            try:
                with open(path, encoding="utf-8") as f:
                    same = f.read() == text
            except OSError:
                same = False
            if not same:
                with open(path + ".tmp", "w", encoding="utf-8") as f:
                    f.write(text)
                os.replace(path + ".tmp", path)
                log("mDNS: _spinprinter._tcp", repr(name), printer_id, "port", self.port)
                try:
                    subprocess.run(["avahi-daemon", "--reload"], capture_output=True, timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        except OSError as e:
            if not self.warned:
                log("mDNS: cannot write", path, e)
                self.warned = True
            return False
        self.text = text
        return True

    PRINTER_HOST = "spinprinter.local"

    def alias(self, ip, hostname):
        """The printer's own name, spinprinter.local, also on a Raspberry set up under another host name
        (before 0.8.9 the SD card named it spinslicer): a line in avahi's hosts file, kept on its address."""
        if not self.folder or not ip or ip.startswith("127.") or hostname.lower() in ("spinprinter", ""):
            return False
        path = os.path.join(os.path.dirname(self.folder.rstrip("/")), "hosts")  # /etc/avahi/hosts
        if not os.path.isdir(os.path.dirname(path)):
            return False
        want = f"{ip} {self.PRINTER_HOST}"
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except OSError:
            lines = []
        keep = [ln for ln in lines if not (ln.split() and ln.split()[-1] == self.PRINTER_HOST)]
        if want in lines and len(keep) == len(lines) - 1:
            return False  # already there, once
        try:
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                f.write("\n".join(keep + [want]) + "\n")
            os.replace(path + ".tmp", path)
            log("mDNS: also", self.PRINTER_HOST, "->", ip)
            subprocess.run(["avahi-daemon", "--reload"], capture_output=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired) as e:
            if not self.warned:
                log("mDNS: cannot write", path, e)
                self.warned = True
            return False
        return True


# =============================================================================== web server
def error_code(err):
    """A short code for a refusal, next to its text: SpinSlicer shows its own words for it, in its language."""
    if not err:
        return None
    e = str(err)
    for start, code in (("busy", "busy"), ("no such video", "no_file"), ("projector not connected", "no_hdmi"),
                        ("видео для другого направления", "reversed_mpv"), ("прошивка платы", "old_board"),
                        ("видео в .spin повреждено", "bad_file"), ("unknown host name", "foreign"),
                        ("request from another site", "foreign"), ("Content-Type", "foreign")):
        if e.startswith(start):
            return code
    if e in (Printer.STALE_PLAN, Printer.STALE_FILE):
        return "stale"
    if e == Printer.NO_SCREEN:
        return "no_screen"
    if e == Printer.MOTOR_SYNC_ERROR:
        return "motor_sync"
    return "other"


class BadRequest(ValueError):
    """A request that does not make sense: 400 with this text, never a dropped connection."""


def host_ok(host, own_names=()):
    """The Host header names this printer the way a person or SpinSlicer does: an IP address, a .local
    name, localhost or the machine's own name. Anything else is a page from the internet that made
    its domain point at this printer (DNS rebinding) and must not drive it."""
    h = (host or "").strip().lower()
    if h.startswith("["):  # [IPv6]:port
        h = h[1:h.find("]")] if "]" in h else h
    elif h.count(":") == 1:
        h = h.rsplit(":", 1)[0]
    if not h:
        return True  # HTTP/1.0 without Host: a local tool
    try:
        import ipaddress
        ipaddress.ip_address(h)
        return True
    except ValueError:
        pass
    return h == "localhost" or h.endswith(".local") or h in {n.lower() for n in own_names if n}


def foreign_request(method, headers, own_names=()):
    """Why a request that changes something must be refused (None = it may go on).

    A page open in a browser on the same network could otherwise start a print or turn the light on:
    a cross-site fetch() with a "simple" body needs no permission. The printer's own page and
    SpinSlicer send JSON from the same origin (or no Origin at all), so they pass."""
    if not host_ok(headers.get("Host"), own_names):
        return "unknown host name"
    site = (headers.get("Sec-Fetch-Site") or "").lower()
    if site in ("cross-site", "same-site"):
        return "request from another site"
    origin = headers.get("Origin")
    if origin == "null":
        return "request from another site"
    if origin:
        o = urllib.parse.urlparse(origin)
        if o.netloc.lower() != (headers.get("Host") or "").lower():
            return "request from another site"
    if method == "POST":
        ctype = (headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            return "Content-Type must be application/json"
    return None


def num(b, key, default=None, lo=None, hi=None, kind=float):
    """b[key] as a number (or default when absent / null); BadRequest on text, lists and the like."""
    v = b.get(key, default)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise BadRequest(f"{key}: нужно число")
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise BadRequest(f"{key}: нужно число")
    if x != x or x in (float("inf"), float("-inf")):
        raise BadRequest(f"{key}: нужно число")
    if lo is not None:
        x = max(lo, x)
    if hi is not None:
        x = min(hi, x)
    return int(round(x)) if kind is int else x


def print_turns(b):
    revs = num(b, "revs")
    if revs is None:
        return None
    if not revs.is_integer() or not 1 <= revs <= MAX_TURNS:
        raise BadRequest("Задай целое число оборотов от 1 до 100 000")
    return int(revs)


def text(b, key, default=""):
    v = b.get(key, default)
    if v is None:
        return default
    if not isinstance(v, str):
        raise BadRequest(f"{key}: нужна строка")
    return v


class Handler(BaseHTTPRequestHandler):
    app = None  # set in main()
    protocol_version = "HTTP/1.1"

    def handle(self):
        try:
            super().handle()
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            # A browser can cancel a pending frame or abandon an HTTP/1.1 keep-alive
            # socket when switching views. Don't log it as a printer fault.
            self.close_connection = True

    def log_message(self, fmt, *args):
        pass

    @property
    def via_board(self):
        return self.client_address[0] == "esp32"

    def end_headers(self):
        # A browser's idle keep-alives can occupy all three board sockets.
        # SSE remains open as long as it streams, then releases its slot too.
        if self.via_board:
            self.close_connection = True
            self.send_header("Connection", "close")
        super().end_headers()

    def _content(self, data, ctype, code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if ctype.startswith(("text/html", "text/css", "application/json")):
            self.send_header("Cache-Control", "no-store")
            self.send_header("Vary", "Accept-Encoding")
            # Only compress on explicit opt-in, never streamed events or thumbnails.
            accepted = self.headers.get("Accept-Encoding", "").lower().split(",")
            if len(data) >= 1024 and any(enc.strip() == "gzip" for enc in accepted):
                data = gzip.compress(data, compresslevel=4, mtime=0)
                self.send_header("Content-Encoding", "gzip")
        elif self.via_board and ctype in ("image/png", "image/jpeg") and "&v=" in self.path:
            # Revisioned previews are shared between the list and the print dialog.
            self.send_header("Cache-Control", "private, max-age=120")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200):
        self._content(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode(),
                      "application/json; charset=utf-8", code)

    def _file(self, path, ctype):
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            return self._json({"error": "not found"}, 404)
        self._content(data, ctype)

    def _length(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise BadRequest("bad Content-Length")
        if n < 0:
            raise BadRequest("bad Content-Length")
        return n

    def _body(self):
        """The JSON object of a POST. Not JSON, or not an object ([1, 2], "x") = BadRequest."""
        n = self._length()
        if n > 1 << 20:
            raise BadRequest("body too large")
        raw = self.rfile.read(n) if n else b""
        try:
            b = json.loads(raw or b"{}")
        except ValueError:
            raise BadRequest("body is not JSON")
        if not isinstance(b, dict):
            raise BadRequest("body must be a JSON object")
        return b

    def _guarded(self, method, fn):
        """Refuse requests from other sites; answer a bad request with 400 instead of a dropped line."""
        why = foreign_request(method, self.headers, (socket.gethostname(), socket.gethostname() + ".local"))
        if why:
            log("refused", method, self.path, "-", why, self.headers.get("Origin") or "")
            self.close_connection = True  # the body (if any) is not read
            return self._json({"ok": False, "error": why, "code": "foreign"},
                              415 if why.startswith("Content-Type") else 403)
        try:
            return fn()
        except BadRequest as e:
            self.close_connection = True
            return self._json({"ok": False, "error": str(e), "code": "bad_request"}, 400)

    def do_GET(self):
        a = self.app
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        panel = q.get("view") == ["panel"]
        if u.path in ("/", "/index.html", "/api/type.css"):
            # Keep the one-file SD update. On the board, the UI and live
            # status should arrive before the optional body font in either mode.
            font = u.path == "/api/type.css"
            try:
                with open(os.path.join(HERE, "web", "index.html"), "rb") as src:
                    page = src.read()
            except OSError:
                return self._json({"error": "not found"}, 404)
            if font or self.via_board:
                before, _, style = page.partition(b'<style id="onest">')
                css, end, rest = style.partition(b"</style>")
                if font:
                    return self._content(css if end else b"", "text/css; charset=utf-8", 200 if end else 404)
                if end:
                    page = before + rest.lstrip(b"\r\n")
            return self._content(page, "text/html; charset=utf-8")
        if u.path == "/api/wifi":
            # Credentials are accepted only by the board on its own access point.
            return self._json({"ap": False, "bridge": True} if self.via_board else {"ap": False})
        if u.path == "/api/pins":
            board = a.printer.esp
            pins = getattr(board, "pins", None)
            if not board.connected or not pins or not PINS_RE.fullmatch("SPINPINS " + pins):
                return self._json({"pins": []})
            return self._json({"pins": [int(v) for v in pins.split(",")], "buzzer": getattr(board, "buzzer", None)})
        if u.path == "/api/state":
            return self._json(a.printer.status())
        if u.path == "/api/files":
            return self._json(a.printer.panel_files() if panel else a.printer.annotate(a.lib.list()))
        if u.path == "/api/frame":
            sample = q.get("sample", [""])[0]
            fid, rev = q.get("id", [""])[0], q.get("rev", [""])[0]
            if sample == "section":
                row = q.get("row", [""])[0]
                if not re.fullmatch(r"[0-9]{1,3}", row) or int(row) >= FramePreview.H:
                    return self._json({"error": "row"}, 400)
                view = a.printer.frame(fid, rev, sample, row=int(row))
            elif re.fullmatch(r"[0-9]{1,2}|peak", sample):
                view = a.printer.frame(fid, rev, sample if sample == "peak" else int(sample))
            else:
                return self._json({"error": "sample"}, 400)
            if not view:
                return self._json({"error": "unavailable"}, 409)
            view["gray"] = base64.b64encode(view["gray"]).decode("ascii")
            return self._json(view)
        if u.path == "/api/thumb":
            return self._file(*a.lib.thumb_file(q.get("id", [""])[0]))
        if u.path == "/api/printer":  # the printer profile for SpinSlicer
            return self._json(a.printer.profile())
        if u.path == "/api/history":  # every print with its plan, correction and "how did it come out"
            p = a.printer
            if panel:
                return self._json({"prints": p.panel_history()})
            return self._json({"api": API_VERSION, "printer_id": p.settings["printer_id"],
                               "factor": p.settings["factor"], "resin_factors": p.settings.get("resin_factors") or {},
                               "prints": p.history})
        if u.path == "/api/events":  # Server-Sent Events: live state twice a second
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            if not self.close_connection and not self.via_board:
                self.send_header("Connection", "keep-alive")
            self.end_headers()
            previous, sent = None, 0
            status = a.printer.panel_status if panel else a.printer.status
            try:
                while True:
                    line = json.dumps(status(), ensure_ascii=False, separators=(",", ":"))
                    now = time.monotonic()
                    if not panel or line != previous or now - sent >= 5:
                        self.wfile.write(("data: " + line + "\n\n").encode())
                        self.wfile.flush()
                        previous, sent = line, now
                    time.sleep(0.5)
            except OSError:
                return
        self._json({"error": "not found"}, 404)

    def do_PUT(self):
        return self._guarded("PUT", self._put)

    def do_DELETE(self):
        return self._guarded("DELETE", self._delete)

    def do_POST(self):
        return self._guarded("POST", self._post)

    def _put(self):  # upload: PUT /api/files/<name>, body = the video or the .spin file
        a = self.app
        u = urllib.parse.urlparse(self.path)
        if not u.path.startswith("/api/files/"):
            return self._json({"error": "not found"}, 404)
        n = self._length()
        if n <= 0 or n > 4 << 30:
            return self._json({"error": "bad size"}, 400)
        name = safe_name(u.path[len("/api/files/"):])
        try:
            # Separate work directories for concurrent uploads, including identical names.
            # Don't hold the printer lock while receiving or decoding a large file.
            with tempfile.TemporaryDirectory(prefix=".upload-", dir=a.lib.root) as stage:
                tmp = os.path.join(stage, name)
                with open(tmp, "wb") as f:
                    while n:
                        chunk = self.rfile.read(min(1 << 20, n))
                        if not chunk:
                            return self._json({"ok": False, "error": "upload interrupted"}, 400)
                        f.write(chunk)
                        n -= len(chunk)
                    f.flush()
                    os.fsync(f.fileno())
                unpacked = None
                if name.lower().endswith(SPIN_EXT):
                    unpacked = os.path.join(stage, "video")
                    meta = extract_spin(tmp, unpacked)
                    prepared = a.lib._spin_details(unpacked, meta)
                else:
                    prepared = probe(tmp) or {}
                    if not _printable_timing(prepared.get("frames"), prepared.get("fps")):
                        raise SpinError("Не удалось прочитать видео. Проверь файл.")
                with a.printer.lock:
                    blocked = a.printer.file_in_use("lib/" + name)
                    if not blocked:
                        info = a.lib.accept_upload(name, tmp, prepared, unpacked)
                if blocked:
                    return self._json({"ok": False, "error": "Файл занят печатью", "code": "busy"}, 409)
        except SpinStorageError as e:
            log("upload failed", name, e.__cause__)
            return self._json({"ok": False, "error": str(e)}, 500)
        except SpinError as e:
            log("rejected", name, e)
            return self._json({"ok": False, "error": str(e)}, 400)
        except OSError as e:
            self.close_connection = True
            log("upload failed", name, e)
            return self._json({"ok": False, "error": "Не удалось записать файл"}, 500)
        log("uploaded", name)
        self._json({"ok": True, "name": name, "info": a.printer.annotate([info])[0]})

    def _delete(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path == "/api/files":
            fid = q.get("id", [""])[0]
            revision = q.get("rev", [None])[0]
            with self.app.printer.lock:
                blocked = self.app.printer.file_in_use(fid)
                stale = False
                if not blocked and revision is not None:
                    entry, _ = self.app.lib.resolve(fid)
                    stale = not entry or entry.get("revision") != revision
                ok = not (blocked or stale) and self.app.lib.remove(fid)
            if blocked:
                return self._json({"ok": False, "error": "Файл занят печатью", "code": "busy"}, 409)
            if stale:
                return self._json({"ok": False, "error": Printer.STALE_FILE, "code": "stale"}, 409)
            return self._json({"ok": ok})
        self._json({"error": "not found"}, 404)

    def _edit_error(self, err, **extra):
        status, code = {
            "busy": (409, "busy"), Printer.STALE_PROFILE: (409, "stale"),
            Printer.GEAR_ON_BOARD: (409, "board_setting"), Printer.SETTINGS_ERROR: (500, "store"),
            Printer.MOTOR_SYNC_ERROR: (409, "motor_sync"),
            "projector not connected (HDMI)": (409, "no_hdmi"), Printer.PREVIEW_ERROR: (503, "projector"),
        }.get(err, (400, "bad_request"))
        return self._json(dict(ok=False, error=err, code=code, **extra), status)

    def _post(self):
        a = self.app
        p = a.printer
        u = urllib.parse.urlparse(self.path)
        b = self._body()
        if u.path == "/api/print":  # "confirm": true = SpinSlicer: wait for a yes on the printer's screen
            args = (text(b, "id"), print_turns(b), num(b, "factor", lo=0.05, hi=20),
                    num(b, "delay_s", lo=0, hi=600))
            per_job = b.get("per_job", False)
            if not isinstance(per_job, bool):
                raise BadRequest("per_job: true/false")
            if not isinstance(b.get("confirm", False), bool):
                raise BadRequest("confirm: true/false")
            submit = p.ask if b.get("confirm") else p.start
            with p.lock:
                err = submit(*args, per_job=per_job, rpm=num(b, "rpm"), revision=text(b, "revision", None),
                             plan_id=text(b, "plan_id", None))
                request = p.request_view()
            return self._json({"ok": err is None, "error": err, "code": error_code(err), "request": request},
                              409 if err == p.NO_SCREEN else 200)
        if u.path == "/api/plan":  # what a print would be with these settings (for the web form)
            f, _ = a.lib.resolve(text(b, "id"))
            if not f or not f.get("rpm"):
                return self._json({"error": "no such video"}, 404)
            if f["format"] == "video" and b.get("video_revs") is not None:
                f = a.lib.with_video_revs(f, num(b, "video_revs", lo=0.01, hi=100000))
            try:
                with p.lock:
                    plan = p.plan_for(f, print_turns(b), num(b, "factor", lo=0.05, hi=20),
                                      num(b, "rpm"), suggest_turns=True)
                    preview = dict(plan, revision=f.get("revision"), setup=p.job_setup(), plan_id=p.plan_id(f, plan),
                                   frames_per_rev=p.frames_per_turn(f), display_hz=p.display_hz())
            except PrintError as error:
                return self._json({"error": str(error)}, 400)
            return self._json(preview)
        if u.path == "/api/result":
            return self._json(p.submit_result(text(b, "result"), num(b, "n", kind=int)))
        if u.path == "/api/settings":
            rf = None
            if "resin_factor" in b:  # SpinSlicer applied the correction to the dose
                rf = b.pop("resin_factor")
                if not isinstance(rf, dict) or rf.keys() - {"resin_id", "value"}:
                    raise BadRequest("resin_factor: {resin_id, value}")
                rf = rf.get("resin_id"), rf.get("value", 1.0)
            with p.lock:
                err = p.set_controls(b, resin=rf)
                settings = p.settings.copy()
            if err:
                return self._edit_error(err)
            return self._json({"ok": True, "settings": settings})
        if u.path == "/api/printer":
            with p.lock:
                err = p.set_profile(b)
                profile = p.profile()
            if err:
                return self._edit_error(err, printer=profile)
            return self._json({"ok": True, "error": None, "printer": profile})
        if u.path == "/api/stop":
            err = p.stop()
            return self._json({"ok": False, "error": err} if err else {"ok": True})
        if u.path == "/api/request/cancel":
            return self._json({"ok": p.cancel_request()})
        if u.path == "/api/motor":
            if not isinstance(b.get("on"), bool):
                raise BadRequest("on: true/false")
            err = p.motor(b["on"], num(b, "rpm") if b["on"] else None)
            return self._json({"ok": err is None, "error": err})
        if u.path == "/api/revs":
            fid, revision = text(b, "id"), text(b, "revision", None)
            revs = num(b, "revs", 1, lo=0.01, hi=100000)
            if fid.lower().endswith(SPIN_EXT):
                return self._json({"ok": False, "error": "Для .spin число оборотов видео задаёт слайсер"}, 400)
            if revision is None:
                # Legacy clients may submit an ID directly after a restart.
                a.lib.resolve(fid)
            try:
                with p.lock:
                    blocked = p.file_in_use(fid)
                    ok = not blocked and a.lib.set_revs(fid, revs, revision)
            except OSError as e:
                log("cannot save video turns", fid, e)
                return self._json({"ok": False, "error": "Не удалось сохранить число оборотов"}, 500)
            if blocked:
                return self._json({"ok": False, "error": "Файл занят печатью", "code": "busy"}, 409)
            if not ok:
                return self._json({"ok": False, "error": p.STALE_FILE, "code": "stale"}, 409)
            return self._json({"ok": True})
        if u.path == "/api/projector":
            err = p.show_pattern(text(b, "pattern", "black"))
            return self._json({"ok": err is None, "error": err})
        if u.path == "/api/fit":
            return self._json(p.fit("web", text(b, "action"), b.get("left"), b.get("right")))
        if u.path == "/api/calibration":
            if not b or b.keys() - {"offset_px", "vial_px", "show"} or any(v is None for v in b.values()):
                raise BadRequest("Проверь поля калибровки")
            with p.lock:
                err = p.calibrate(b.get("offset_px"), b.get("vial_px"), text(b, "show"))
                settings = p.settings.copy()
            if err == p.PREVIEW_ERROR and ("offset_px" in b or "vial_px" in b):
                # The settings and CAL notification already committed. Only the optional preview failed.
                return self._json({"ok": True, "error": None, "settings": settings, "warning": err})
            if err:
                return self._edit_error(err, settings=settings)
            return self._json({"ok": True, "error": None, "settings": settings})
        self._json({"error": "not found"}, 404)


class App:
    """What the request handler needs: library, printer, ESP, projector (set in main())."""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=80)
    ap.add_argument("--data", default="/var/lib/spinprinter")
    ap.add_argument("--serial", default="", help="ESP serial port (default: auto)")
    ap.add_argument("--projector", default="1280x800", help="projector resolution, or auto to detect the HDMI mode")
    ap.add_argument("--usb-dir", action="append", default=[], help="extra folder treated like a USB stick (tests)")
    ap.add_argument("--mpv-arg", action="append", default=[], help="extra mpv option, e.g. --mpv-arg=--vo=drm")
    ap.add_argument("--engine", default="angle", choices=["angle", "mpv"],
                    help="angle: select frames by vial angle (default); mpv: play by time")
    ap.add_argument("--player", default="", help="path to the projector player")
    ap.add_argument("--player-arg", action="append", default=[], help="player option, e.g. --player-arg=--rt")
    # A microSD update leaves the original systemd unit and executable in place.
    ap.add_argument("--spinproj", dest="player", help=argparse.SUPPRESS)
    ap.add_argument("--spinproj-arg", dest="player_arg", action="append", help=argparse.SUPPRESS)
    ap.add_argument("--hdmi", default="watch", choices=["watch", "ignore"],
                    help="ignore: do not look at the HDMI connector (tests on a PC)")
    ap.add_argument("--avahi-dir", default=AVAHI_DIR, help="where to put the mDNS service file ('' = do not)")
    args = ap.parse_args()
    os.makedirs(args.data, exist_ok=True)
    pw, ph = (1280, 800) if args.projector == "auto" else (int(v) for v in args.projector.lower().split("x"))

    app = App()
    app.usb = UsbWatcher(extra_dirs=args.usb_dir)
    app.lib = Library(args.data, app.usb.dirs)
    if args.engine == "angle":
        candidates = (os.path.join(HERE, "player"), os.path.join(HERE, "spinproj"),
                      "/usr/lib/spinprinter/player", "/usr/bin/spinproj")
        exe = args.player or next((p for p in candidates if os.path.isfile(p)), candidates[0])
        app.proj = AngleProjector(exe, ["--size", args.projector] + args.player_arg)
        if args.projector == "auto" and app.proj.size:
            pw, ph = app.proj.size
    else:
        app.proj = Projector(os.path.join("/tmp", f"printer-mpv-{os.getpid()}.sock"), args.mpv_arg, pw)
    ref = {}
    app.esp = Esp(args.serial, lambda ev: ref["p"].on_esp_event(ev))
    app.warm = Warmup(watch=args.hdmi == "watch")
    app.printer = Printer(app.esp, app.proj, app.lib, args.data, pw, ph, app.warm)
    app.printer.http_port = args.port
    ref["p"] = app.printer
    threading.Thread(target=app.printer.poll_idle, daemon=True).start()
    app.mdns = Mdns(args.port, args.avahi_dir)

    def publish_mdns():
        p = app.printer.profile()
        app.mdns.publish(p["name"], p["id"])

    app.printer.on_profile = publish_mdns

    def refresh_greeting():
        while True:
            previous = app.esp.greeting
            device = app.printer.wifi.connected_device
            try:
                ip = Wifi.ipv4(device) if device else my_ip()
            except WifiError:
                ip = my_ip()
            host = socket.gethostname()
            url = f"http://{ip}" if args.port == 80 else f"http://{ip}:{args.port}"
            s = app.printer.settings
            g = [f"URL {url}", f"NET {wifi_name()}", f"HOST {host}.local", f"CAL {s['offset_px']} {s['vial_px']}"]
            # A slow probe started before JOIN must not overwrite the freshly announced QR address.
            with app.printer.lock:
                changed = not app.printer.wifi_busy and app.esp.greeting is previous and g != previous
                if changed:
                    app.esp.greeting = g
            if changed:
                app.esp.hello()
                log("address:", url, f"({host}.local)")
            app.mdns.alias(ip, host)  # spinprinter.local too, whatever the host is called
            publish_mdns()  # the name follows the host name until it is set on the web page
            time.sleep(15)

    threading.Thread(target=refresh_greeting, daemon=True).start()

    def system_loop():
        """Every 10 s: counters, the System page's facts (SYS) and the firmware on offer (FW)."""
        while True:
            pr = app.printer
            try:
                pr.tick_counters()
                if app.esp.connected and pr.update_done:  # how the update before this start went
                    ok = version_tuple(pr.update_done) == version_tuple(VERSION)
                    if app.esp.send(f"MSG Raspberry обновлена: {VERSION}" if ok else "MSG Raspberry не обновилась"):
                        pr.update_done = None
                if app.esp.connected and not pr.busy():  # nothing extra on the wire during a print
                    if app.esp.pins is None and app.esp.version:
                        app.esp.pins_asked = app.esp.version
                        app.esp.send("PINS")  # until it answers; firmware before 0.8.5: "ERR unknown command"
                    app.esp.send(sys_line(pr.system_info()) + " ver=" + VERSION + " ui=2 wscan=1")
                    pr.refresh_firmware()
            except Exception as e:  # noqa: BLE001 - a broken sensor must not stop the rest
                log("system info:", e)
            time.sleep(10)

    threading.Thread(target=system_loop, daemon=True).start()
    Handler.app = app
    app.esp.web = PrinterWeb(app.esp.send, Handler)
    srv = ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
    srv.daemon_threads = True
    log(f"SpinPrinter {VERSION} on port {args.port}, data in {args.data}, projector: {args.engine}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
