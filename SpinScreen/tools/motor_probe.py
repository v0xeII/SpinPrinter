"""Read STEP edges and EN/DIR from SpinScreen built with -DSPIN_MOTOR_DIAG=1.

    python motor_probe.py COM3

Only queries the ESP32. No motion commands. The counter sees the STEP pad,
not the far end of the cable or the shaft.
"""
import argparse
import time

import serial


def query(port, command, prefix):
    port.write((command + "\n").encode("ascii"))
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        line = port.readline().decode("ascii", "replace").strip()
        if line.startswith(prefix):
            return line
        if line.startswith("ERR "):
            raise RuntimeError(line)
    raise TimeoutError(f"No {prefix.strip()} reply to {command}")


def sample(port):
    line = query(port, "MOTORIO", "MOTORIO ")
    return {k: int(v) for k, v in (pair.split("=") for pair in line.split()[1:])}


def frequency(a, b):
    elapsed = b["us"] - a["us"]
    if elapsed <= 0 or b["edges"] < a["edges"]:
        raise ValueError("Counter restarted during sampling")
    return (b["edges"] - a["edges"]) * 1_000_000 / elapsed


def measure(port):
    print(query(port, "GET", "CFG "))
    a = sample(port)
    time.sleep(2)
    b = sample(port)
    print(f"STEP {frequency(a, b):.2f} Hz, EN {a['en']} -> {b['en']}, DIR {a['dir']} -> {b['dir']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port")
    args = parser.parse_args()
    link = serial.Serial(None, 115200, timeout=0.25, write_timeout=1)
    link.port = args.port
    link.dtr = link.rts = False
    with link:
        link.dtr = True
        time.sleep(0.3)
        print(query(link, "PING", "PONG SpinScreen "))
        print(query(link, "PINS", "SPINPINS "))
        measure(link)
