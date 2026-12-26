"""SpinPrinter NEMA17 face plate and dry-fit gauge, with print-ready exports."""

import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
from shapely.geometry import LineString, Point, Polygon
import trimesh as tm

from bath_base_print import box, common, cut, extrude, move, upright, volume, write
from spur_profile import (
    DRIVEN_TEETH, IDLER_OFFSET, IDLER_PHASE, IDLER_TEETH, MOTOR_OFFSET, PINION_PHASE, PINION_TEETH, RING_PHASE, outline,
)


AXIS = (-212.5, 1.5 + MOTOR_OFFSET, 109.5)
MOTOR_HOLE_PITCH = 31
PILOT_DIAMETER = 22.8
MOTOR_TRAVEL = 2.4
PLATE_THICKNESS = 5
RAIL_X = 29
RAIL_Y = 17.5
RAIL_HOLES = tuple((x, y) for x in (-RAIL_X, RAIL_X) for y in (-RAIL_Y, RAIL_Y))
HALF_PITCH = MOTOR_HOLE_PITCH / 2
MOTOR_HOLES = tuple((x, y) for x in (-HALF_PITCH, HALF_PITCH) for y in (-HALF_PITCH, HALF_PITCH))
MOUNT = "G06-NEMA17-mount"
GAUGE = "G07-NEMA17-fit"


def rounded_rect(width, length, corner):
    a, b = width / 2, length / 2
    return Polygon(((-a + corner, -b), (a - corner, -b), (a, -b + corner),
                    (a, b - corner), (a - corner, b), (-a + corner, b),
                    (-a, b - corner), (-a, -b + corner)))


def capsule(x, y, diameter, travel=0):
    centerline = LineString(((x, y - travel / 2), (x, y + travel / 2))) if travel else Point(x, y)
    return centerline.buffer(diameter / 2, quad_segs=24)


def mount_outline():
    face = rounded_rect(76, 49, 5)
    face = face.difference(capsule(0, 0, PILOT_DIAMETER, MOTOR_TRAVEL))
    for x, y in MOTOR_HOLES:
        face = face.difference(capsule(x, y, 3.4, MOTOR_TRAVEL))
    for x, y in RAIL_HOLES:
        face = face.difference(capsule(x, y, 3.5))
    assert face.is_valid and len(face.interiors) == 9
    return face


def gauge_outline():
    # Two opposite motor screws and the centre opening check the face.
    # The hole at the lower right checks the pinion's Ø5.15 mm shaft bore.
    face = rounded_rect(42, 42, 3)
    face = face.difference(capsule(0, 0, PILOT_DIAMETER))
    for x, y, diameter in ((-HALF_PITCH, -HALF_PITCH, 3.4),
                           (HALF_PITCH, HALF_PITCH, 3.4), (HALF_PITCH, -HALF_PITCH, 5.15)):
        face = face.difference(capsule(x, y, diameter))
    assert face.is_valid and len(face.interiors) == 4
    return face


def verify_mount(face):
    for x, y in RAIL_HOLES:
        shoulder = capsule(x, y, 7).difference(capsule(x, y, 3.5))
        assert face.covers(shoulder)
        assert y + AXIS[1] + 3.5 < 116.5  # Rear bridge rail front face.
        assert y + AXIS[1] - 3.5 > 1.5 + IDLER_OFFSET - 5.5 + 3.5  # Original G04 hole.
    for displacement in (-MOTOR_TRAVEL / 2, 0, MOTOR_TRAVEL / 2):
        assert face.intersection(capsule(0, displacement, 22.65)).area < .01
        for x, y in MOTOR_HOLES:
            assert face.intersection(capsule(x, y + displacement, 3.25)).area < .01
            washer_floor = capsule(x, y + displacement, 8).difference(
                capsule(x, y + displacement, 3.4))
            assert face.intersection(washer_floor).area > .79 * washer_floor.area
    assert AXIS[1] - 49 / 2 > 1.5 + 53.1  # Stationary Ø106.2 housing.


def verify_gear_mesh(shapes):
    from shapely.affinity import rotate, translate

    gears = [Polygon(outline(teeth, phase)) for teeth, phase, _, _ in shapes]
    for angle in np.linspace(0, 360 / PINION_TEETH, 61):
        pieces = [translate(rotate(gear, a, origin=(0, 0)), 0, spec[2])
                  for gear, a, spec in zip(gears, (angle / 4, -angle * 23 / 36, angle), shapes)]
        assert pieces[0].intersection(pieces[1]).area < .005
        assert pieces[1].intersection(pieces[2]).area < .005


def export_layout(folder, legacy):
    gears = ((DRIVEN_TEETH, RING_PHASE, 0, 126), (IDLER_TEETH, IDLER_PHASE, IDLER_OFFSET, 122),
             (PINION_TEETH, PINION_PHASE, MOTOR_OFFSET, 116.6))
    verify_gear_mesh(gears)
    parts = {}
    for number, (teeth, phase, y, z) in enumerate(gears, 1):
        x0, y0 = np.min(outline(teeth, phase), axis=0)
        name = f"G{number:02}"
        parts[name] = move(tm.load_mesh(legacy / f"{name}.stl"), (x0, y + y0, z))
    parts["G04"] = move(tm.load_mesh(folder / "G04.stl"), (-35, IDLER_OFFSET - 10.7, 114.8))
    parts["G06"] = extrude(mount_outline(), 109.5, 114.5).apply_translation((0, MOTOR_OFFSET, 0))
    parts["NEMA17 корпус"] = extrude(rounded_rect(42, 42, 2.5), 69.5, 109.5).apply_translation((0, MOTOR_OFFSET, 0))
    parts["Бурт мотора"] = upright(0, MOTOR_OFFSET, 109.5, 111.5, 22)
    shaft = upright(0, MOTOR_OFFSET, 111.5, 133.5, 5)
    parts["Вал мотора"] = shaft
    for side in (-1, 1):
        x = side * RAIL_X
        blank = box((x - 4, 8, 104), (x + 4, 116, 109.5))
        holes = [upright(x, MOTOR_OFFSET + y, 103.9, 109.6, 3.5) for y in (-RAIL_Y, RAIL_Y)]
        holes.append(upright(x, IDLER_OFFSET - 5.5, 103.9, 109.6, 3.4))
        parts[f"Алюминиевая рейка {side:+}"] = cut(
            blank, upright(0, 0, 103.9, 109.6, 106.2), *holes)
    for z in (122, 131):
        parts[f"Подшипник 625 · {z}"] = cut(upright(0, IDLER_OFFSET, z, z + 5, 16),
                                          upright(0, IDLER_OFFSET, z - .1, z + 5.1, 5))

    for i, (name, body) in enumerate(parts.items()):
        assert body.is_volume, name
        for other_name, other in list(parts.items())[i+1:]:
            if np.all(np.minimum(body.bounds[1], other.bounds[1])
                      - np.maximum(body.bounds[0], other.bounds[0]) > .0001):
                overlap = volume(common(body, other))
                assert overlap < .2, (name, other_name, overlap)

    scene = tm.Scene()
    for name, body in parts.items():
        scene.add_geometry(move(body, (0, 0, -69.5)), geom_name=name)
    path = folder / "SpinPrinter-motor-layout.3mf"
    scene.export(path)
    assert len(tm.load_scene(path).geometry) == len(parts)


def main(folder, legacy):
    folder.mkdir(parents=True, exist_ok=True)
    face = mount_outline()
    verify_mount(face)
    write(extrude(face, 0, PLATE_THICKNESS), folder / f"{MOUNT}.stl")
    write(extrude(gauge_outline(), 0, 2.4), folder / f"{GAUGE}.stl")
    for number in range(1, 5):
        name = f"G{number:02}"
        old = tm.load_mesh(legacy / f"{name}.stl")
        # A broad gear face can carry the narrow pinion hub during printing.
        if number == 3:
            old.apply_transform(tm.transformations.rotation_matrix(np.pi, (1, 0, 0)))
        write(old, folder / f"{name}.stl")
    export_layout(folder, legacy)


def package(folder):
    names = [name for name in sorted(p.name for p in folder.iterdir())
             if name != "G04.stl" and Path(name).suffix in {".stl", ".step", ".md", ".png", ".3mf"}]
    target = folder / "SpinPrinter-motor.zip"
    with ZipFile(target, "w", ZIP_DEFLATED) as archive:
        for name in names:
            archive.write(folder / name, name)
    with ZipFile(target) as archive:
        assert archive.testzip() is None


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("folder", type=Path)
    args.add_argument("legacy", type=Path)
    config = args.parse_args()
    main(config.folder, config.legacy)
