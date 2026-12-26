"""Build the SpinPrinter lift-off control pod and its frame mount in Fusion."""

from math import asin, radians

import adsk.core as core
import adsk.fusion as fusion

from build_fusion import BREP, MATRIX, VECTOR, XY, box, cylinder, join, plate, point, subtract, taper
from finish_opencal_chamber import index, measure_overlap
from flush_console import FACE, SHELL, SINE, at, planar
from prepare_print_release import CONSOLE
from revise_opencal_panels import MATTE_GRAPHITE


ANGLE = 35
POD = "Remote controls | GMT024 and KY-023"
DOCK = "Lift-off dock | stock console connector"
HOUSING = "Remote housing | cable exit and captive mounting pockets"
DOCK_BODY = "Console dock | two locating pins and stock mount"
FOOT_X = (50.5, 154.5)
FOOT_Z = 95.0
PIN_Y = -192.0


def pose():
    transform = MATRIX()
    assert transform.setToRotation(asin(SINE) - radians(ANGLE), VECTOR(1, 0, 0), point(102.5, -183, 162))
    offset = transform.translation
    offset.add(VECTOR(0, -2.9, -1.8))
    transform.translation = offset
    return transform


def placed(shape, transform):
    copy = BREP.copy(shape)
    assert BREP.transform(copy, transform)
    return copy


def feet():
    result = []
    for sign, x in zip((-1, 1), FOOT_X):
        foot = plate((x, -195, FOOT_Z + 2.1), 18, 65, 4.2, XY, 3)
        join(foot, box(x - 7.5, -216.6, 98.9, 15, 17, 6.4))
        join(foot, cylinder(x, PIN_Y, 98.7, 12, 4.2))
        if sign < 0:
            bore = cylinder(x, PIN_Y, 94.8, 6.6, 7.2)
        else:
            bore = plate((x, PIN_Y, 98.4), 8.0, 6.6, 7.2, XY, 1.3)
        subtract(foot, bore)
        result.append(foot)
    return result


def dock_body():
    # Each arm has a mounting face at the original stock M4 connector.
    dock = plate((102.5, -194.25, 92), 135, 38, 4.8, XY, 5)
    for x in (72.5, 132.5):
        join(dock, box(x - 7, -179, 89.6, 14, 20.4, 4.8),
             box(x - 6, -165, 91, 12, 6.1, 46),
             box(x - 8.5, -164.8, 126, 17, 6.3, 21))
        # Horizontal fixing holes align with the existing two M4 x 16 screws.
        subtract(dock, taper((x, -180, 138), (x, -158.2, 138), 2.2))
    for x in FOOT_X:
        join(dock, cylinder(x, PIN_Y, 94.1, 16, .9))
        join(dock, cylinder(x, PIN_Y, 94.8, 5.8, 5.3))
    return dock


def geometry(model):
    entries = index(model.rootComponent)
    console = entries[CONSOLE]
    old_shell = console.component.bRepBodies.itemByName(SHELL)
    transform = pose()
    shell = subtract(BREP.copy(old_shell), planar(1.7, 39, 11, 18, 12, 8, 2))
    shell = placed(shell, transform)
    shell = join(shell, *feet())
    pod = []
    fixed = []
    for body in console.component.bRepBodies:
        if body.name.startswith("M4 x 16 stock LCD connector"):
            fixed.append(body)
        elif body.name != SHELL:
            pod.append((body.name, placed(body, transform), body.appearance))
    dock = dock_body()
    assert shell.isSolid and shell.lumps.count == 1
    assert dock.isSolid and dock.lumps.count == 1
    assert measure_overlap(shell, dock) < .12
    assert all(measure_overlap(dock, BREP.copy(screw)) < .12 for screw in fixed)
    for name, piece, _ in pod:
        assert piece.isSolid and measure_overlap(piece, dock) < .12, name
    for step in (.5, 2, 5, 12, 20):
        motion = MATRIX()
        motion.translation = VECTOR(0, 0, step / 10)
        assert measure_overlap(placed(shell, motion), dock) < .12, step
    return entries, console, shell, pod, dock, fixed


def apply(model):
    entries, console, shell, pod, dock, fasteners = geometry(model)
    graphite = model.appearances.itemByName(MATTE_GRAPHITE)
    enclosure = console.component
    dock_node = enclosure.occurrences.addNewComponent(MATRIX())
    pod_node = enclosure.occurrences.addNewComponent(MATRIX())
    dock_node.component.name = DOCK
    pod_node.component.name = POD
    for name, shape, finish in [(HOUSING, shell, graphite), *pod]:
        body = pod_node.component.bRepBodies.add(shape)
        body.name, body.appearance = name, finish
    body = dock_node.component.bRepBodies.add(dock)
    body.name, body.appearance = DOCK_BODY, graphite
    for screw in fasteners:
        part = dock_node.component.bRepBodies.add(BREP.copy(screw))
        part.name, part.appearance = screw.name, screw.appearance
    for body in list(enclosure.bRepBodies):
        assert body.deleteMe()
    assert entries["Connector"].isVisible
    assert pod_node.component.bRepBodies.itemByName(FACE)
    return dock_node, pod_node


def print_parts(app, model, folder):
    entries = index(model.rootComponent)
    pod = entries[POD].component.bRepBodies
    dock = entries[DOCK].component.bRepBodies
    parts = [
        ("S03-face", BREP.copy(pod.itemByName(FACE)), 125),
        ("S04-housing", BREP.copy(pod.itemByName(HOUSING)), 125),
        ("S05-dock", BREP.copy(dock.itemByName(DOCK_BODY)), -90),
        ("S02-joystick-cap", BREP.copy(pod.itemByName("KY-023 | low-profile joystick cap")), -55),
    ]
    peg = box(-17, -6, 0, 20, 12, 2.4)
    join(peg, cylinder(-7, 0, 2.2, 5.8, 5.3))
    sockets = box(9, -6, 0, 25, 12, 6.5)
    subtract(sockets, cylinder(15.5, 0, -.5, 6.6, 8),
             plate((27, 0, 3.25), 8, 6.6, 8, XY, 1.3))
    parts.insert(0, ("S01-dock-fit-coupon", join(peg, sockets), 0))
    for label in ("GMT024", "KY-023"):
        for side in (-1, 1):
            clamp = BREP.copy(pod.itemByName(f"{label} rear edge clamp | {side:+}"))
            parts.append((f"S06-{label}-{'lower' if side < 0 else 'upper'}-clamp", clamp, 125))
    parts.append(("S06-ESP32-strap", BREP.copy(pod.itemByName("ESP32 strap | two M2.5 screws")), 125))

    original = app.activeDocument
    print_doc = app.documents.add(core.DocumentTypes.FusionDesignDocumentType)
    try:
        design = fusion.Design.cast(app.activeProduct)
        design.designType = fusion.DesignTypes.DirectDesignType
        exporter = design.exportManager
        for name, shape, angle in parts:
            turn = MATRIX()
            assert turn.setToRotation(radians(angle), VECTOR(1, 0, 0), point(0, 0, 0))
            assert BREP.transform(shape, turn)
            bounds = shape.boundingBox
            shift = MATRIX()
            shift.translation = VECTOR(-bounds.minPoint.x, -bounds.minPoint.y, -bounds.minPoint.z)
            assert BREP.transform(shape, shift)
            body = design.rootComponent.bRepBodies.add(shape)
            body.name = name
            target = folder / f"{name}.stl"
            opts = exporter.createSTLExportOptions(body, str(target))
            opts.meshRefinement = fusion.MeshRefinementSettings.MeshRefinementHigh
            opts.isBinaryFormat = True
            assert exporter.execute(opts) and target.stat().st_size > 84, name
            assert body.deleteMe()
    finally:
        original.activate()
        print_doc.close(False)
