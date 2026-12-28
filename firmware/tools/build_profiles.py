#!/usr/bin/env python3
"""Build the two explicit wiring profiles for the USB flasher."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess


ROOT = Path(__file__).resolve().parents[2]
PROFILES = {
    "ribbon": ("SPIN_RIBBON", "CS RESET DC MOSI SCK", "9,8,6,7,5", "2,3,4,0,0,0,0,10,21"),
    "standard": ("SPIN_STANDARD", "SCK MOSI RESET DC CS", "5,6,7,8,9", "0,1,3,0,0,0,4,10,21"),
}


def publish(profile, binary, site):
    """Keep the bootloader, partition table and app offsets of the current release."""
    manifest = json.loads((site / "manifest.json").read_text(encoding="utf-8"))
    _, order, pins, controls = PROFILES[profile]
    data = binary.read_bytes()
    markers = (f"SPINPINS {pins},-1,1,40,0,0,1,{controls}", "SPINBUILD profile", "PONG SpinScreen " + manifest["version"])
    if not all(marker.encode() in data for marker in markers):
        raise ValueError(f"{profile}: wrong firmware, version or pin order")
    manifest["name"] = f"SpinPrinter · GPIO 5–9 · {order} · STEP {controls.split(',')[-3]}"
    build, = manifest["builds"]
    app, = [part for part in build["parts"] if part["offset"] == 0x10000]
    app["path"] = f"fw/spinscreen-{profile}.bin"
    (site / "fw").mkdir(exist_ok=True)
    shutil.copyfile(binary, site / app["path"])
    (site / f"manifest-{profile}.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", default="arduino-cli")
    parser.add_argument("--config-file")
    parser.add_argument("--fqbn", required=True)
    parser.add_argument("--build", required=True, type=Path)
    parser.add_argument("--site", required=True, type=Path)
    parser.add_argument("--sketch", type=Path, default=ROOT / "firmware" / "board")
    args = parser.parse_args()
    cli = [args.cli]
    if args.config_file:
        cli += ["--config-file", args.config_file]
    for profile, (flag, _, _, _) in PROFILES.items():
        build = (args.build / profile).resolve()
        flags = f"-DSPIN_RELEASE=1 -D{flag}=1"
        # Local previews use a neutral path, as in update_flasher.sh.
        if os.name != "nt":
            flags += f" -ffile-prefix-map={Path.home()}=/build -ffile-prefix-map={args.sketch.resolve()}=/src"
        subprocess.run(cli + ["compile", "--fqbn", args.fqbn, "--build-path", str(build),
                              "--build-property", "compiler.cpp.extra_flags=" + flags,
                              str(args.sketch.resolve())], check=True)
        publish(profile, build / (args.sketch.name + ".ino.bin"), args.site)


if __name__ == "__main__":
    main()
