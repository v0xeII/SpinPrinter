#!/usr/bin/env python3
"""Build a Windows kit from the tagged source and the actual release binaries."""
import argparse
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "controller"))
sys.path.insert(0, str(ROOT / "firmware" / "tools"))
import build_profiles  # noqa: E402
import offline_update  # noqa: E402
import server  # noqa: E402

VERSION = server.VERSION
NAME = f"SpinPrinter-{VERSION}-Windows"


def windows(text):
    return text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8")


def firmware_files(base, site):
    """Allow only the four expected flash regions and validated app variants."""
    files = {}
    merged = Path(f"{base}.merged.bin").read_bytes()
    parts = {0: "bootloader", 0x8000: "partitions", 0xe000: "boot_app0", 0x10000: "firmware"}
    for offset, name in parts.items():
        if name == "boot_app0":
            data = merged[offset:0x10000]
        else:
            suffix = "" if name == "firmware" else "." + name
            data = Path(f"{base}{suffix}.bin").read_bytes()
        if not data or data != merged[offset:offset + len(data)] or not data.strip(b"\xff"):
            raise ValueError(f"{name} does not match the release image")
        files[f"site/fw/{name}.bin"] = data

    for profile in ("", *build_profiles.PROFILES):
        variant = f"-{profile}" if profile else ""
        manifest = f"manifest{variant}.json"
        raw = (site / manifest).read_bytes()
        desc = json.loads(raw)
        build, = desc["builds"]
        if desc["version"] != VERSION or build["chipFamily"] != "ESP32-C3":
            raise ValueError(f"Unexpected version or chip in {manifest}")
        expected = [{"path": f"fw/{name}{variant if offset == 0x10000 else ''}.bin", "offset": offset}
                    for offset, name in parts.items()]
        if build["parts"] != expected:
            raise ValueError(f"Unexpected flash layout in {manifest}")
        path = site / f"fw/firmware{variant}.bin" if profile else Path(f"{base}.bin")
        image = server.firmware_info(str(path), "release")
        _, _, display, controls = build_profiles.PROFILES[profile or "standard"]
        pins = f"{display},-1,1,40,0,0,1,{controls}"
        if (not image or image["version"] != VERSION or image["merged"] or image["pins"] != pins or
                image["app_len"] != image["size"] or image["size"] > 0x140000 or
                image["build"] != ("profile" if profile else "release")):
            raise ValueError(f"Unexpected app, wiring or flash size in {path.name}")
        files[f"site/{manifest}"] = raw
        if profile:
            files[f"site/fw/firmware{variant}.bin"] = path.read_bytes()
    return files


def package(base, site, output):
    files = firmware_files(base, site)
    for name in ("LICENSE", "controller/offline_update.py", "controller/server.py", "controller/web/index.html",
                 "docs/INSTALL.md", "docs/INSTALL.ru.md", "docs/OFFLINE_UPDATE.ru.md", "docs/wiring.svg",
                 "docs/wiring.ru.svg"):
        files[name] = (ROOT / name).read_bytes()
    offline_update.validate(files["controller/server.py"], files["controller/web/index.html"])
    for name, body in offline_update.read_sources(ROOT / "projector").items():
        files[f"projector/{name}"] = body
    files["site/index.html"] = (ROOT / "flasher/index.html").read_bytes()
    for name in ("wiring.svg", "wiring.ru.svg"):
        files[f"site/{name}"] = files[f"docs/{name}"]
    template = ROOT / "dev/windows"
    files["start.py"] = (template / "start.py").read_bytes()
    files["README.txt"] = windows((template / "README.txt").read_text(encoding="utf-8").replace("@VERSION@", VERSION))
    for label, arg in (("ESP32", "esp"), ("Raspberry Pi", "pi")):
        files[f"{label}.cmd"] = windows('@echo off\nchcp 65001 >nul\ncd /d "%~dp0" || exit /b 1\n'
                                        f'python -B -X utf8 start.py {arg}\npause\n')
    output.mkdir(parents=True, exist_ok=True)
    target = output / f"{NAME}.zip"
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, data in sorted(files.items()):
            archive.writestr(f"{NAME}/{name}", data)
    with zipfile.ZipFile(target) as archive:
        if archive.testzip() is not None:
            raise ValueError("Invalid archive")
    print(f"{target}: {len(files)} files")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=ROOT / "build/board.ino", help="Arduino output prefix")
    parser.add_argument("--site", type=Path, required=True, help="Directory produced by build_profiles.py")
    parser.add_argument("--output", type=Path, default=ROOT / "build")
    options = parser.parse_args()
    package(options.base, options.site, options.output)
