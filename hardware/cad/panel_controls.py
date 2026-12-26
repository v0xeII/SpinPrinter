"""Recess the controls into the front sheet and mount their boards to the frame."""

from math import asin

import adsk.core as core
import adsk.fusion as fusion

from build_fusion import BREP, MATRIX, VECTOR, XZ, box, join, plate, point, subtract, taper
from finish_opencal_chamber import index, measure_overlap
from flush_console import SINE, at as old_at
from prepare_print_release import CONSOLE
from refine_opencal_assembly import FRONT
from revise_opencal_panels import MATTE_GRAPHITE, outer_face


PANEL_Y = -146.675
DISPLAY_X, STICK_X, HEIGHT = 75.0, 144.5, 104.0
PCB = "GMT024 v1.3 PCB envelope 71 x 46.9"
DISPLAY = "ST7789 display area"
JOYSTICK = "KY-023 PCB envelope"
CAP = "KY-023 | low-profile joystick cap"
ESP = "ESP32-S3 Super Mini envelope | USB toward right"
TRAY = "Internal console carrier | rail mounting and board guides"
SCREEN_X = 77.5


def face_plate(x, h, y, width, height, thickness, corner=0):
    return plate((x, y, h), width, height, thickness, XZ, corner)


def face_axis(x, h, start, end, radius, end_radius=None):
    return taper((x, start, h), (x, end, h), radius, end_radius)


def relocate(body, depth_offset=0):
    result = BREP.copy(body)
    matrix = MATRIX()
    assert matrix.setToRotation(asin(SINE), VECTOR(1, 0, 0), point(*old_at(0, 0, 0)))
    shift = matrix.translation
    shift.add(VECTOR(-.2, (39.394 - depth_offset) / 10, -4.6))
    matrix.translation = shift
    assert BREP.transform(result, matrix)
    return result


def notch_fill():
    # Replace the former top notch, including its deeper wire relief.
    return box(26, PANEL_Y, 121.675, 166.175, 3.175, 29.5)


def controls_cutouts():
    cuts = [face_plate(DISPLAY_X, HEIGHT, -144.75, 51.1, 38.9, 5.3, .4),
            face_axis(STICK_X, HEIGHT, -148, -144.45, 14.05, 12.8),
            face_axis(STICK_X, HEIGHT, -144.6, -142.6, 9.0)]
    cuts.extend(face_axis(x, z, -145.85, -143.2, 1.65)
                for x in (39.1, 115.9) for z in (82.4, 125.6))
    return cuts


def combine(component, body, shapes, operation):
    tools = core.ObjectCollection.create()
    for shape in shapes:
        tools.add(component.bRepBodies.add(shape))
    features = component.features.combineFeatures
    request = features.createInput(body, tools)
    request.operation = operation
    request.isKeepToolBodies = False
    features.add(request)


def art(component):
    return [(d.name, d.isVisible, tuple(round(v, 6) for v in d.transform.asArray()))
            for d in component.decals]


def carrier():
    # Open-backed carrier with separate mechanical stops for each PCB.
    base = face_plate(104, 103.0, -135.65, 164, 47.6, 2.4, 2)
    subtract(base, face_plate(SCREEN_X, HEIGHT, -135.65, 63, 38, 5, 2),
             face_plate(STICK_X, HEIGHT, -135.65, 34.7, 40.7, 5, 2))
    clips = {}
    screws = {}
    for label, x, edge_z, board_width, post_x, front, rear in (
        ("GMT024", SCREEN_X, 21.6, 71, (39.1, 115.9), -142.55, -140.95),
        ("KY-023", STICK_X, 18.2, 34, (124.85, 164.15), -138.45, -136.45),
    ):
        for side in (-1, 1):
            z = HEIGHT + side * edge_z
            start = rear + .02
            clip = face_plate(x, z, rear + .7, post_x[1] - post_x[0] + 4.7, 4.8, 1.4, .6)
            for sign, post in zip((-1, 1), post_x):
                join(base, face_plate(post + sign * 4.15, z, (front - .35 - 134.8) / 2,
                                      5.5, 7, -134.8 - front + .35, .4))
                join(base, face_axis(post, z, -134.8, front - .72, 2.5))
                subtract(base, face_axis(post, z, start - .1, -134.15, 2.47),
                         face_axis(post, z, start + .1, front - .88, 1.025))
                subtract(clip, face_axis(post, z, rear - .3, rear + 1.6, 1.4))
                stem = face_axis(post, z, rear + 1.4, rear - 4.6, 1.25)
                screws[f"PCB clamp screw | {label} {post} {side:+}"] = join(
                    stem, face_axis(post, z, rear + 1.4, rear + 2.8, 2.1))
            join(base, face_plate(x, z, front - .46, board_width + 8.8, 3.6, .92, .45))
            subtract(base, face_plate(x, z, rear + .7, post_x[1] - post_x[0] + 4.9, 5, 1.65, .6))
            clips[f"Rear edge clamp | {label} {side:+}"] = clip

    # Crossbars from the carrier to the underside of the stock 2020 profile.
    for x in (29.5, 178.5):
        join(base, box(x - 5.0, -140.2, 117.5, 10, 5.6, 10.35),
             box(x - 5.0, -140.2, 124.8, 10, 12, 3.05))
        subtract(base, taper((x, -133.5, 123.7), (x, -133.5, 128.4), 2.7))
        screws[f"M5 x 8 carrier to upper 2020 | {x}"] = join(
            taper((x, -133.5, 124.8), (x, -133.5, 132.8), 2.5),
            taper((x, -133.5, 121.8), (x, -133.5, 124.8), 4.0))
        nut = join(box(x - 7, -138.3, 129.55, 14, 9.6, 1.55),
                   box(x - 7, -136.2, 130.9, 14, 5.4, 2.4))
        screws[f"M5 upper 2020 slide-in nut | {x}"] = subtract(
            nut, taper((x, -133.5, 129.3), (x, -133.5, 133.45), 2.08))

    # ESP32 rear shelf stays accessible under the shared carrier.
    for x in (109.2, 130.8):
        join(base, box(x - 1.48, -135.7, 90, 2.96, 8.8, 28))
    join(base, face_plate(120, 104, -128.0, 24.6, 27, 1.8, 1))
    strap_z = 111
    strap = face_plate(120, strap_z, -124.55, 25.8, 5, 1.4, .6)
    for x in (108.6, 131.4):
        join(base, face_axis(x, strap_z, -127.35, -125.20, 2.1))
        subtract(base, face_axis(x, strap_z, -128.75, -124.8, 1.025))
        subtract(strap, face_axis(x, strap_z, -126, -123.3, 1.4))
        screws[f"M2.5 x 6 ESP32 clamp screw | {x}"] = join(
            face_axis(x, strap_z, -123.85, -129.85, 1.25),
            face_axis(x, strap_z, -123.85, -122.45, 2.05))
    clips["ESP32 | removable rear strap"] = strap
    subtract(base, box(19, -144, 127.9, 170, 22, 4))
    return base, clips, screws


def verify_motion(front, cap, blank):
    assert measure_overlap(front, cap) < .1
    for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        tilted = BREP.copy(cap)
        swing = MATRIX()
        assert swing.setToRotation(.34906585, VECTOR(dx, 0, dz), point(STICK_X, -142.95, HEIGHT))
        assert BREP.transform(tilted, swing)
        assert measure_overlap(front, tilted) < .1 and measure_overlap(blank, tilted) < .1


def reroute_controls(entries):
    routes = (
        ("J1 | Pi USB to front ESP32", 6,
         [(248, -104, 93), (216, -102, 100), (165, -105, 100), (143, -119, 104),
          (136.5, -126.1, 104), (129.2, -126.1, 104)]),
        ("J5 | console STEP DIR EN harness", 0,
         [(121, -122.5, 94), (120, -116.5, 83), (109, -115, 73), (109, -115, -72), (86, -115, -91)]),
    )
    for name, keep, points in routes:
        component = entries[name].component
        bodies = sorted(component.bRepBodies, key=lambda solid: int(solid.name.split()[-1]))
        finish = bodies[0].appearance
        for body in bodies[keep:]:
            assert body.deleteMe()
        for i, (start, end) in enumerate(zip(points, points[1:]), start=keep + 1):
            wire = component.bRepBodies.add(taper(start, end, 2.4))
            wire.name, wire.appearance = f"Jacket centreline envelope {i}", finish


def overhaul(model):
    root = model.rootComponent
    entries = index(root)
    panel = entries[FRONT].component
    body = panel.bRepBodies.item(0)
    marks = art(panel)
    original_face = outer_face(body, 1, PANEL_Y)
    prior_loops = original_face.loops.count
    assert len(marks) == 2 and next(loop for loop in original_face.loops if loop.isOuter).edges.count == 12

    old = entries[CONSOLE].component
    relocated = {name: relocate(old.bRepBodies.itemByName(name), -.65 if name in (PCB, DISPLAY) else 0)
                 for name in (PCB, DISPLAY, JOYSTICK, CAP)}
    esp = face_plate(120, HEIGHT, -126.1, 18, 23, 1.6, 1)
    relocated[ESP] = esp

    base, clips, screws = carrier()
    trial = join(BREP.copy(body), notch_fill())
    assert next(loop for loop in outer_face(trial, 1, PANEL_Y).loops if loop.isOuter).edges.count == 4
    subtract(trial, *controls_cutouts())
    assert trial.isSolid and outer_face(trial, 1, PANEL_Y).loops.count == prior_loops + 2
    assert base.isSolid and base.lumps.count == 1
    verify_motion(trial, relocated[CAP], base)
    for name, part in relocated.items():
        for boundary in (trial, base, *clips.values()):
            overlap = measure_overlap(part, boundary)
            assert overlap < .1, (name, overlap)

    # The old cantilever's connector occupies the repaired top notch.
    connector = entries["Connector"]
    blockers = []
    for o in root.allOccurrences:
        if not o.isVisible or o.component.name in (FRONT, CONSOLE, "Connector"):
            continue
        for item in o.bRepBodies:
            if not item.isVisible:
                continue
            adjacent = item.boundingBox
            if adjacent.minPoint.z > 15.2 or adjacent.maxPoint.z < 7.8 or adjacent.minPoint.y > -12.1 or adjacent.maxPoint.y < -15.6:
                continue
            if adjacent.minPoint.x > 19.4 or adjacent.maxPoint.x < 2:
                continue
            obstacle = BREP.copy(item)
            for label, piece in {TRAY: base, **relocated, **screws}.items():
                overlap = measure_overlap(piece, obstacle)
                if overlap > .2:
                    blockers.append((o.component.name, label, overlap))
    assert not blockers, blockers

    combine(panel, body, [notch_fill()], fusion.FeatureOperations.JoinFeatureOperation)
    combine(panel, panel.bRepBodies.item(0), controls_cutouts(), fusion.FeatureOperations.CutFeatureOperation)
    assert panel.bRepBodies.count == 1 and art(panel) == marks
    assert abs(panel.bRepBodies.item(0).volume - trial.volume) < 1e-6

    previous_parts = list(old.bRepBodies)
    graphite = model.appearances.itemByName(MATTE_GRAPHITE)
    steel = model.appearances.itemByName("SpinPrinter | steel")
    replacements = {}
    for name, shape in {TRAY: base, **clips, **screws, **relocated}.items():
        new = old.bRepBodies.add(shape)
        original = old.bRepBodies.itemByName(name)
        new.appearance = (original.appearance if name in relocated else steel if name in screws else graphite)
        replacements[name] = new
    for item in previous_parts:
        assert item.deleteMe()
    for name, new in replacements.items():
        new.name = name
    assert (connector.nativeObject or connector).deleteMe()
    reroute_controls(entries)
    return len(previous_parts), old.bRepBodies.count
