#!/usr/bin/env python3
"""The README animation: the printer UI (sim/sim, the same ui.cpp as the firmware) next to
what the projector shows, frame by the vial angle.

    python3 dev/make_demo.py            -> docs/demo.gif (English UI)
    python3 dev/make_demo.py ru         -> docs/demo.ru.gif

Needs: make, a C++ compiler, ffmpeg, Pillow. Set DEMO_CAPTURE to a folder containing
en.rgb / en.txt and ru.rgb / ru.txt from sim --track=LANG.txt to reuse recorded frames.
"""
import math
import os
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIM = os.path.join(ROOT, "firmware", "sim")
W, H = 320, 240          # RGB24 output of firmware/sim/sim.cpp
FPS_IN, STEP = 60, 4     # sim frames per second, keep every 4th: 15 fps
UNTIL_MS = 22600         # menu -> print -> done -> "how did it come out?"
BG, PANEL, LINE = (10, 8, 11), (21, 16, 22), (42, 32, 41)
PINK, TEXT, DIM = (255, 141, 181), (247, 227, 236), (168, 143, 155)


def font(size, bold=False):
    for name in (("NotoSans-Bold.ttf" if bold else "NotoSans-Regular.ttf"),
                 ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"),
                 ("segoeuib.ttf" if bold else "segoeui.ttf")):
        for d in ("/usr/share/fonts/noto", "/usr/share/fonts/TTF", "/usr/share/fonts/truetype/dejavu",
                  os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts")):
            p = os.path.join(d, name)
            if os.path.exists(p):
                return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def projector(draw, x0, y0, pw, ph, angle, lit):
    """Illustrative projection of an off-axis rod at the simulator's current angle."""
    draw.rounded_rectangle((x0 - 3, y0 - 3, x0 + pw + 3, y0 + ph + 3), 10, fill=(0, 0, 0), outline=LINE, width=2)
    if not lit:
        return
    th = math.radians(angle)
    cx = x0 + pw / 2 + 0.3 * ph * math.cos(th)
    for k in range(18, 0, -1):  # soft glow around the rod
        g = int(255 * 0.35 * math.exp(-(k / 9) ** 2))
        draw.rounded_rectangle((cx - 0.04 * ph - k, y0 + 0.2 * ph - k, cx + 0.04 * ph + k, y0 + 0.8 * ph + k), 6,
                               fill=(g, g, g))
    draw.rectangle((cx - 0.04 * ph, y0 + 0.2 * ph, cx + 0.04 * ph, y0 + 0.8 * ph), fill=(255, 255, 255))


def main(work):
    lang = "ru" if "ru" in sys.argv[1:] else "en"
    out = os.path.join(ROOT, "docs", "demo.ru.gif" if lang == "ru" else "demo.gif")
    capture = os.environ.get("DEMO_CAPTURE")
    track = os.path.join(capture or work, lang + ".txt")
    if capture:
        with open(os.path.join(capture, lang + ".rgb"), "rb") as f:
            raw = f.read()
    else:
        subprocess.run(["make", "-s", "-C", SIM, "sim"], check=True)
        args = [os.path.join(SIM, "sim"), f"--track={track}", f"--until={UNTIL_MS}", lang]
        raw = subprocess.run(args, capture_output=True, check=True).stdout
    with open(track) as f:
        rows = [ln.split() for ln in f]
    n = len(rows)
    if len(raw) != n * W * H * 3 or not any(row[2] == "1" for row in rows):
        raise ValueError("Expected complete 320x240 RGB24 frames including a print")
    f_cap, f_small = font(28, True), font(24)
    cap_esp = "Printer screen" if lang == "en" else "Экран принтера"
    cap_proj = "Projection" if lang == "en" else "Проекция"
    CW, CH = 1200, 600
    sx, sy, sc = 40, 80, 2
    px, py, pw, ph = 736, 153, 424, 265
    k = 0
    for i in range(0, n, STEP):
        angle, lit = float(rows[i][1]), rows[i][2] == "1"
        frame = Image.frombytes("RGB", (W, H), raw[i * W * H * 3:(i + 1) * W * H * 3]).resize((W * sc, H * sc), Image.NEAREST)
        img = Image.new("RGB", (CW, CH), BG)
        d = ImageDraw.Draw(img)
        d.text((sx, 34), cap_esp, fill=TEXT, font=f_cap, anchor="lm")
        d.rounded_rectangle((sx - 16, sy - 16, sx + W * sc + 16, sy + H * sc + 16), 22, fill=PANEL, outline=LINE, width=2)
        img.paste(frame, (sx, sy))
        d.text((px, py - 38), cap_proj, fill=TEXT, font=f_cap, anchor="lm")
        projector(d, px, py, pw, ph, angle, lit)
        state = ("Light on" if lit else "Light off") if lang == "en" else ("Свет включён" if lit else "Свет выключен")
        d.text((px, py + ph + 36), state, fill=PINK if lit else DIM, font=f_small, anchor="lm")
        label = "Vial angle" if lang == "en" else "Угол колбы"
        d.text((px, py + ph + 76), label, fill=DIM, font=f_small, anchor="lm")
        d.text((px + pw, py + ph + 76), f"{angle % 360:.1f}°", fill=TEXT, font=f_small, anchor="rm")
        img.save(os.path.join(work, f"f{k:04d}.png"))
        k += 1
    fps = FPS_IN // STEP
    pal = os.path.join(work, "pal.png")
    ffmpeg = os.environ.get("FFMPEG", "ffmpeg")
    subprocess.run([ffmpeg, "-v", "error", "-y", "-framerate", str(fps), "-i", os.path.join(work, "f%04d.png"),
                    "-vf", "palettegen=max_colors=96:stats_mode=diff", pal], check=True)
    subprocess.run([ffmpeg, "-v", "error", "-y", "-framerate", str(fps), "-i", os.path.join(work, "f%04d.png"), "-i", pal,
                    "-lavfi", "paletteuse=dither=none:diff_mode=rectangle", "-loop", "0", out], check=True)
    print(f"{out}: {k} frames, {os.path.getsize(out) / 1e6:.1f} MB")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="spindemo") as work:
        main(work)
