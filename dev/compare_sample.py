"""Build a test-only SpinSlicer archive for dev/check_browser.py. No hardware needed.

Run with a SpinSlicer 0.9 checkout on PYTHONPATH, using its environment.
The frames are orthographic projections of a trefoil, not a resin dose solution.
"""

import tempfile
from pathlib import Path

import numpy as np

from spinslicer.projector_canvas import CanvasGeometry
from spinslicer.spin_format import PrintJob, mp4_comment, read_spin, render_preview, write_spin
from spinslicer.workers import VideoExportWorker


def trefoil():
    """Surface and centreline of a tube, discretised for the preview and the X-rays."""
    n, m = 384, 16
    t = np.arange(n) * (2 * np.pi / n)
    points = 45 * np.column_stack((np.sin(t) + 2 * np.sin(2*t), np.cos(t) - 2 * np.cos(2*t),
                                   -1.35 * np.sin(3*t)))
    tangent = np.roll(points, -1, 0) - np.roll(points, 1, 0)
    tangent /= np.linalg.norm(tangent, axis=1, keepdims=True)
    u = np.cross(tangent, np.array([0, 0, 1.]))
    u /= np.linalg.norm(u, axis=1, keepdims=True)
    v = np.cross(tangent, u)
    phi = (np.arange(m) * 2 * np.pi / m)[None, :, None]
    vertices = points[:, None] + 16 * (u[:, None] * np.cos(phi) + v[:, None] * np.sin(phi))
    a = np.arange(n*m).reshape(n, m)
    b = np.roll(a, -1, 0)
    c, d = np.roll(b, -1, 1), np.roll(a, -1, 1)
    faces = np.vstack((np.stack((a, b, d), 2), np.stack((d, b, c), 2)))
    return points, vertices, faces


def project(points, angle):
    # A sum of soft spheres on the centreline. The image is intentionally asymmetric.
    x = points[:, 0] * np.cos(angle) - points[:, 1] * np.sin(angle)
    y = -points[:, 2]
    frame = np.zeros((400, 400), np.float32)
    rows, cols = np.mgrid[-16:17, -16:17]
    radius2 = ((16 ** 2) - rows**2 - cols**2).clip(min=0)
    beam = np.sqrt(radius2).astype(np.float32)
    for i, j in np.round(np.stack((y, x), axis=1) + 200).astype(int):
        frame[i-16:i+17, j-16:j+17] += beam
    return (np.minimum(255, frame * 1.25)).astype(np.uint8)


def main():
    directory = Path(__file__).resolve().parents[1] / "build"
    directory.mkdir(exist_ok=True)
    path = directory / "Трилистник.spin"
    canvas = CanvasGeometry(1280, 800, 4, 0)
    job = PrintJob("Трилистник", 360, 24., canvas.width, canvas.height,
                   printer={"projector": {"vial_width_px": 400}}, offset_px=(4, 0),
                   resin={"name": "Демонстрация"},
                   plan={"frame_exposure_total_s": 5.55 / 24, "exposure_tolerance_pct": 5.,
                         "warnings": ["Тест интерфейса. Для печати не подходит."]})
    points, vertices, faces = trefoil()
    frames = [project(points, a) for a in np.arange(job.frames) * (2 * np.pi / job.frames)]
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        video = Path(tmp) / "trefoil.mp4"
        worker = VideoExportWorker(frames, job.fps, str(video), canvas=canvas, for_spin=True,
                                   comment=mp4_comment(job))
        errors = []
        worker.failed.connect(errors.append)
        worker.run()
        if errors:
            raise RuntimeError("\n".join(errors))
        write_spin(path, job, video, preview_png=render_preview(vertices, faces))
        assert read_spin(path).read("video.mp4") == video.read_bytes()
    print(path, path.stat().st_size)


if __name__ == "__main__":
    main()
