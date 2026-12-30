#!/usr/bin/env python3
"""Build a self-contained offline viewer for two versions of the actual UI.

Run in a worktree with a compatible base revision and Zig 0.13:
    python dev/compare.py --base main --zig zig
The HTML contains both programs, their fonts and a virtual controller.
Nothing is uploaded to the printer. Rebuild after changing either UI.
"""
import argparse
import base64
import html
import io
import os
from pathlib import Path
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "dev" / "compare"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def extract_board(commit, destination):
    data = git("archive", "--format=zip", commit, "firmware/board", "controller/web/index.html")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        archive.extractall(destination)


def build(zig, src, dest):
    board = src / "firmware" / "board"
    obj = dest.with_suffix(".o")
    env = dict(os.environ, ZIG_GLOBAL_CACHE_DIR=str(ROOT / "build" / "zig-cache"),
               ZIG_LOCAL_CACHE_DIR=str(ROOT / "build" / "zig-local"))
    args = [zig, "cc", "-target", "wasm32-wasi", "-O2"]
    subprocess.run([*args, "-c", board / "qrcodegen.c", "-o", obj], check=True, env=env)
    subprocess.run([*args, "-mexec-model=reactor", "-DSPIN_RIBBON=1", "-fno-exceptions", "-fno-rtti", "-I", board,
                    board / "ui.cpp", ROOT / "firmware" / "sim" / "browser.cpp", obj, "-o", dest,
                    "-Wl,--strip-all"], check=True, env=env)
    print(f"{dest.name}: {dest.stat().st_size:,} bytes")


def contents(path):
    return base64.b64encode(path.read_bytes()).decode("ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, help="Local Git revision for the original UI")
    parser.add_argument("--zig", default="zig")
    parser.add_argument("--html-only", action="store_true", help="Reuse previously built Wasm modules")
    parser.add_argument("--web-first", action="store_true", help="Open the web panel initially")
    parser.add_argument("--sample", type=Path, help="Optional test archive created by compare_sample.py")
    parser.add_argument("--output", type=Path, default=ROOT / "build" / "Compare.html")
    args = parser.parse_args()
    base = git("rev-parse", "--verify", "--end-of-options", args.base + "^{commit}").decode().strip()
    preview = git("rev-parse", "HEAD").decode().strip()
    workspace = ROOT / "build" / "browser"
    before = workspace / base
    before.mkdir(parents=True, exist_ok=True)
    modules = (workspace / (base + ".wasm"), workspace / "preview.wasm")
    if not args.html_only:
        extract_board(base, before)
        build(args.zig, before, modules[0])
        build(args.zig, ROOT, modules[1])
    template = (ASSETS / "index.html").read_text(encoding="utf-8")
    page = template.replace("/*BOARD_JS*/", (ASSETS / "board.js").read_text(encoding="utf-8"))
    page = page.replace("/*SPIN_JS*/", (ASSETS / "spin.js").read_text(encoding="utf-8"))
    page = page.replace("/*OPTICS_JS*/", (ASSETS / "optics.js").read_text(encoding="utf-8"))
    panel = ROOT / "controller" / "web" / "index.html"
    # Keep one copy of the exact offline SVG in the source tree.
    brand = panel.read_text(encoding="utf-8").split('id="brandIcon"', 1)[1].split('href="', 1)[1].split('"', 1)[0]
    data = {
        "BRAND_ICON": html.escape(brand, quote=True),
        "SAMPLE": contents(args.sample) if args.sample else "",
        "START_TAB": "web" if args.web_first else "lcd",
        "BASE_ID": html.escape(base[:7]), "PREVIEW_ID": html.escape(preview[:7]),
        "BASE_HISTORY": str(b'"VIAL "' in (before / "firmware" / "board" / "ui.cpp").read_bytes()).lower(),
        "BASE_WASM": contents(modules[0]), "PREVIEW_WASM": contents(modules[1]),
        "WEB_DEMO": contents(ASSETS / "web.js"),
        "BASE_WEB": contents(before / "controller" / "web" / "index.html"),
        "PREVIEW_WEB": contents(panel),
    }
    for key, value in data.items():
        page = page.replace("@@" + key + "@@", value)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_bytes(page.encode())
    print(args.output)


if __name__ == "__main__":
    main()
