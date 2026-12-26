"""Fit a continuous front bezel to the existing SpinPrinter control module."""

from math import sqrt

import adsk.fusion as fusion

from build_fusion import BREP, join, plate, subtract, taper
from finish_opencal_chamber import index, measure_overlap
from prepare_print_release import CONSOLE
from revise_opencal_panels import MATTE_GRAPHITE


SINE = 0.4156
COSINE = sqrt(1 - SINE**2)
FACE_UV = ((1, 0, 0), (0, SINE, COSINE))
EDGE_UV = ((1, 0, 0), (0, -COSINE, SINE))
OLD_SHELL = "Console enclosure | screw-on interchangeable bezel"
OLD_FACE = "Plain console face with display insert and KY-023 opening"
OLD_CAP = "KY-023 black joystick cap"
SHELL = "Console shell | upper catches and underside screw pockets"
FACE = "One-piece console bezel | rear-mounted GMT024"
CAP = "KY-023 | low-profile joystick cap"


def at(depth, lateral, height):
    return (102.5 + lateral, -154.844 - depth * COSINE + height * SINE,
            138 + depth * SINE + height * COSINE)


def planar(depth, x, h, width, height, thickness, corner=0):
    return plate(at(depth, x, h), width, height, thickness, FACE_UV, corner)


def edge(depth, x, h, width, depth_span, height):
    return plate(at(depth, x, h), width, depth_span, height, EDGE_UV)


def axial(x, h, start, end, radius, outer=None):
    return taper(at(start, x, h), at(end, x, h), radius, outer)


def build(component):
    shell = BREP.copy(component.bRepBodies.itemByName(OLD_SHELL))
    # Clear the old four front screw posts only inside the existing cavity.
    cavity = planar(17.5, 0, 12, 152, 67, 29, 5)
    for x in (-73.5, 73.5):
        for h in (-17, 41):
            post = axial(x, h, 23.8, 29.55, 4.15)
            assert BREP.booleanOperation(post, BREP.copy(cavity), fusion.BooleanTypes.IntersectionBooleanType)
            subtract(shell, post)

    face = join(planar(30.4, 0, 12, 160, 75, 1.8, 7),
                planar(31.65, 0, 12, 157.5, 72.5, 1.0, 6.4))
    subtract(face, planar(31, -25.5, 12, 50.6, 38.4, 5, 0.9),
             axial(44, 12, 28.5, 33, 13, 13.6))

    black_parts = {SHELL: shell, FACE: face}
    steel_parts = {}
    for x in (-65, 65):
        # Upper hooks sit behind the wall and lift out after removing the lower screws.
        subtract(shell, edge(23.5, x, 45.6, 11, 8, 3.8))
        join(face, edge(25.9, x, 42.8, 9, 8.0, 3.6),
             edge(22.8, x, 45.15, 9, 2.5, 4.0))

        # The screw heads are recessed on the bottom edge of the original shell.
        join(face, edge(25.8, x, -18.2, 9, 8.3, 5.4))
        subtract(shell, edge(25.8, x, -22.25, 10.0, 9.6, 2.0))
        seat = at(25.4, x, -24.05)
        screw_tip = at(25.4, x, -16.05)
        subtract(shell, taper(at(25.4, x, -26), seat, 3.15),
                 taper(at(25.4, x, -24.2), at(25.4, x, -20), 1.7))
        subtract(face, taper(at(25.4, x, -21.2), at(25.4, x, -15.2), 1.27))
        steel_parts[f"M3 x 8 underside bezel screw | {x:+}"] = join(
            taper(seat, screw_tip, 1.5), taper(at(25.4, x, -25.45), seat, 2.75))

    # Both boards retain their existing geometry and get removable rear edge clamps.
    for label, x, h_offset, width, screws, plane in (
        ("GMT024", -23, 21.25, 84.0, (-62.7, 16.7), 26.15),
        ("KY-023", 44, 18.25, 46.0, (24.25, 63.75), 21.0),
    ):
        for side in (-1, 1):
            h = 12 + side * h_offset
            clamp = planar(plane - 0.85, x, h, width, 5.2, 1.7, 0.75)
            for screw_x in screws:
                join(face, axial(screw_x, h, plane - 0.04, 30.15, 2.45))
                subtract(face, axial(screw_x, h, plane - 0.2, plane + 4.5, 1.025))
                subtract(clamp, axial(screw_x, h, plane - 2.2, plane + 0.5, 1.4))
                steel_parts[f"M2.5 x 6 PCB screw | {label} {side:+} {screw_x:+}"] = join(
                    axial(screw_x, h, plane - 1.7, plane + 4.3, 1.25),
                    axial(screw_x, h, plane - 3.2, plane - 1.7, 2.1))
            black_parts[f"{label} rear edge clamp | {side:+}"] = clamp
    for h in (12 - 21.8, 12 + 21.8):
        join(face, planar(28.825, -23, h, 63, 3, 2.15, 0.6))
    for h in (12 - 18.2, 12 + 18.2):
        join(face, planar(26.55, 44, h, 28, 3.2, 7.1, 0.6))

    cap = join(axial(44, 12, 29.0, 34.1, 5.2, 7.2),
               axial(44, 12, 33.4, 35, 9.7, 11.0), axial(44, 12, 35, 39.5, 11, 10.35))
    subtract(cap, axial(44, 12, 28.6, 34.2, 3.05),
             axial(44, 12, 38.05, 40, 5.2, 8.5))
    black_parts[CAP] = cap
    return black_parts, steel_parts


def overhaul(model):
    entries = index(model.rootComponent)
    component = entries[CONSOLE].component
    graphite = model.appearances.itemByName(MATTE_GRAPHITE)
    steel = model.appearances.itemByName("SpinPrinter | steel")
    shapes, fixtures = build(component)
    old = [body for body in component.bRepBodies if body.name in (OLD_SHELL, OLD_FACE, OLD_CAP)
           or body.name.startswith(("GMT024 v1.3 | edge cradle", "M3 x 8 console fascia screw",
                                    "M3 x 6 removable insert screw", "Circuit-board rear edge clamp"))]
    assert len(old) == 14
    keep = [b for b in component.bRepBodies if b not in old]
    assert all(shape.isSolid and shape.lumps.count == 1 for shape in (*shapes.values(), *fixtures.values()))
    assert measure_overlap(shapes[SHELL], shapes[FACE]) < 0.1
    assert measure_overlap(shapes[FACE], shapes[CAP]) < 0.1
    original_shell = BREP.copy(component.bRepBodies.itemByName(OLD_SHELL))
    for shape_name, shape in shapes.items():
        for part in keep:
            if part.name.startswith(("GMT024", "ST7789", "KY-023", "ESP32")):
                part_shape = BREP.copy(part)
                overlap = measure_overlap(shape, part_shape)
                baseline = measure_overlap(original_shell, part_shape) if shape_name == SHELL else 0
                assert overlap <= baseline + 0.12, (shape_name, part.name, overlap, baseline)
    for name, shape in shapes.items():
        part = component.bRepBodies.add(shape)
        part.name, part.appearance = name, graphite
    for name, shape in fixtures.items():
        part = component.bRepBodies.add(shape)
        part.name, part.appearance = name, steel
    for part in old:
        assert part.deleteMe()
    return len(old), len(shapes) + len(fixtures)
