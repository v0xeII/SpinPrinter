# Projector output by vial angle

[Русский](README.md) · **English**

A small C program. On every projector refresh (vsync) it puts up the frame that belongs to the
vial's current angle. The ESP32 estimates the angle from the motor steps.
The service on the Raspberry Pi sends it to the player 20 times a second.

```
ESP32 (motor steps) ──USB──► Pi service ──"A angle rpm time"──► player ──HDMI──► projector
```

The program predicts the angle at the next refresh. A missed vsync holds the previous frame
longer. The next refresh picks the frame for the new angle. Output switches to black once
the estimated angle covers the requested number of turns or the board stops reporting its
angle for a second.

Before a print one turn of frames is unpacked into RAM: 8-bit gray, LZ4-compressed. Any file
ffmpeg reads works: MP4 (OpenCAL's too), lossless MKV (FFV1), PNG sequences, lossless H.264 from SpinSlicer.

## Outputs

| `--out` | where | for |
|---|---|---|
| `drm` | the projector on the Raspberry (DRM/KMS, page flip) | printing |
| `sdl` | a window on a PC | looking at it on a PC |
| `null` | nowhere, an exact virtual 60 Hz | self-tests |

## Build

```bash
make                 # finds SDL2 and libdrm itself; without them only null is built
make NO_SDL=1        # on the Raspberry
```
Needs gcc, make, liblz4 (Raspberry Pi OS: `sudo apt install liblz4-dev libdrm-dev`).

## Measuring on the Raspberry

Connect a projector or monitor over HDMI. Stop the printer service before the test and restart it afterwards.

```bash
sudo systemctl stop spinprinter
sudo /opt/spinprinter/player bench --rt --cpu 3                      # synthetic CAL-like frames
sudo /opt/spinprinter/player bench --rt --cpu 3 --video print.mp4    # your real video
sudo systemctl start spinprinter
```
It shows the memory for one turn, how many such frames fit in RAM, the milliseconds to unpack a
frame, how even the vsyncs are and how many were missed. The last line `RESULT …` has all the numbers.

**Numbers from a PC say nothing about the Raspberry.** On the development PC a 1280×800 frame takes
1.5–3 ms; on a Raspberry it will be slower (a Pi 3 more than a Pi 5). Only measuring tells how much.

## Player commands (stdin)

| command | does |
|---|---|
| `LOAD <frames per turn> <file>` | unpack one turn into RAM (in the background) |
| `LOADFIT n w h sw sh sx span x width file` | Check video dimensions `sw × sh` and map `[sx, sx+span)` to `[x, x+width)` on the `w × h` output at uniform scale. The player checks and caches all frames before exposure. It skips any later `OFFSET` for this job. |
| `A <angle°> <rpm> <time ns> [round trip ns]` | the angle from the ESP32; time on `CLOCK_MONOTONIC` (Python's `time.monotonic_ns()`); slow answers are trusted less |
| `ARM <turns>` | from the next vsync, light for exactly that many turns |
| `STOP` / `BLACK` | dark |
| `IMAGE <file.pgm>` | a test picture (grid, center…) |
| `OFFSET <px>` | shift the picture sideways (centering on the rotation axis) |
| `PHASE <°>` | the angle that shows frame 0 (default 0, the service sends `frame0_angle_deg` from the `.spin`) |
| `REVERSE <0\|1>` | 1: the video was sliced for the other turning direction, frames go backwards (frame 0 stays at `PHASE`). The service sends this command before `LOAD` |
| `PING` / `QUIT` | |

| reply (stdout) | when |
|---|---|
| `READY <output> <width> <height> <Hz> fit=1` | The player accepts `LOADFIT`. |
| `LOADING i n` · `LOADED n w h raw_MB lz4_MB seconds [FIT]` | Preparation and readiness. For a fitted job the controller requires the `FIT` acknowledgement and matching dimensions. |
| `LIGHT <angle>` | light on |
| `STAT <degrees done> <frames> <missed vsync> <max ms per frame> <angle jitter ms>` | twice a second while lit |
| `DONE <frames> <missed> <min> <max> <mean> <max ms> <presented>` | The first six values are unchanged. `presented` counts distinct source frames shown at least once over the entire job. |
| `STOPPED` · `ERR text` · `INFO text` | |

## Even dose

The average refresh count per projection is `60 × Hz / (frames per turn × rpm)`.
Use the speed after exposure adjustment. With 360 frames and 60 Hz, 4 rpm gives
2.5 refreshes per projection and 5 rpm gives 2. Above 10 rpm some projections
will be skipped on each turn even when `missed_vsync = 0`.
