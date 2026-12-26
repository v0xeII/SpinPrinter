"""Install and export the load-bearing SpinPrinter upper frame foundation."""

import json
from math import pi, sqrt
from pathlib import Path
from zipfile import ZipFile

import adsk.core as core
import adsk.fusion as fusion

from build_fusion import (
    Assembly, BREP, MATRIX, VECTOR, XY, XZ, annulus, box, box_center, cylinder,
    extruded_profile, join, place, plate, point, subtract, taper, translated,
)
from finish_opencal_chamber import DRIVE, index, measure_overlap
from spur_profile import MOTOR_OFFSET


NAME = "06 | Motor and spindle foundation"
BRACKET = "F01 | 2020 frame bracket"
ADAPTER = "F02 | Motor rail support"
BEAM = "2020 longitudinal profile | 234 mm"
BOLTS = "M5 screws | frame and supports"
BEARING = "Bearing bridge | four M3 belt-cover seats"
LEGACY = ("Left upper bridge rail", "Right upper bridge rail", "Rear motor bridge rail",
          "Drop bracket anchored to upper 2020", "M5 upper 2020 anchor")
X, Y = -212.5, 1.5
MOTOR_Y = Y + MOTOR_OFFSET
BEAM_X = (X - 58, X + 58)
FRONT, REAR = -123.5, 126.5
LOWER, UPPER = 74., 94.
END_MARGIN = 8.
RAIL_LENGTH = REAR - FRONT - 2 * END_MARGIN
BRACKET_WIDTH = 26.6


def intersection(target, tool):
    assert BREP.booleanOperation(target, tool, fusion.BooleanTypes.IntersectionBooleanType)
    return target


def bracket():
    half = BRACKET_WIDTH / 2
    result = plate((0, 3, 107.75), BRACKET_WIDTH, 79.5, 6, XZ, 1.6)
    shelf = plate((0, 19, 71), BRACKET_WIDTH, 38, 6, XY, 2)
    join(result, shelf)
    slope = sqrt(20**2 + 29**2)
    nx, nz = 20 / slope, 29 / slope
    for sign in (-1, 1):
        x = sign * 11.9
        gusset = box(min(sign * 10.5, sign * half), 5.8, 73.8, half - 10.5, 30, 20)
        cutter = box_center((x, 20.5 + 15*nx, 83.8 + 15*nz),
                            (30, 20, 90), (0, nx, nz), (1, 0, 0))
        subtract(gusset, cutter)
        join(result, gusset)
    for x in (-7.5, 7.5):
        subtract(result, taper((x, -.2, 138), (x, 6.2, 138), 2.75),
                 taper((x, 3.2, 138), (x, 6.2, 138), 5.25))
    radius = 2.75
    diag = 1 / sqrt(2)
    for y in (16., 30.):
        drill = cylinder(0, y, 67.8, 2*radius, 6.4)
        diamond = box_center((0, y, 71.), (2*radius, 2*radius, 6.4),
                              (diag, diag, 0), (-diag, diag, 0))
        start = y + radius * diag
        roof = intersection(diamond, box(-radius, start, 67.8, 2*radius, 2.1, 6.4))
        subtract(result, join(drill, roof))
    assert result.lumps.count == 1
    return result


def cradle():
    result = plate((0, 0, 5), 42, 48, 10, XY, 3)
    for y in (-17.5, 17.5):
        subtract(result, cylinder(14.5, y, -.2, 5.5, 10.4),
                 cylinder(-14.5, y, -.2, 3.5, 10.4))
    return result


def rotated(shape, angle, axis):
    new = BREP.copy(shape)
    pose = MATRIX()
    pose.setToRotation(angle, VECTOR(*axis), point(0, 0, 0))
    assert BREP.transform(new, pose)
    return new


def positioned(shape, xyz, half_turn=False):
    new = rotated(shape, pi, (0, 0, 1)) if half_turn else BREP.copy(shape)
    assert BREP.transform(new, translated(*xyz))
    return new


def originals(model):
    entries = index(model.rootComponent)
    drive = entries[DRIVE]
    stale = [b for b in drive.bRepBodies if b.name.startswith(LEGACY)]
    assert len(stale) == 11 and all(b.isVisible for b in stale), [b.name for b in stale]
    assert NAME not in entries
    return entries, stale


def fastener(seat, direction, length, washer=.8):
    head = tuple(p - washer * u for p, u in zip(seat, direction))
    tip = tuple(p + length * u for p, u in zip(head, direction))
    cap = tuple(p - 2.75 * u for p, u in zip(head, direction))
    shank = taper(head, tip, 2.48)
    result = join(shank, taper(head, cap, 4.75 if washer == 0 else 4))
    if washer:
        join(result, taper(head, seat, 5))
    return result


def arrangement():
    anchor, block = bracket(), cradle()
    parts = []
    for x in BEAM_X:
        for end in (FRONT, REAR):
            parts.append((BRACKET, positioned(anchor, (x, end, 0), end == REAR), "frame"))
            inward = 1 if end == FRONT else -1
            for dx in (-7.5, 7.5):
                screw = fastener((x + dx, end + inward * 3.2, 138), (0, -inward, 0), 8, 0)
                parts.append((BOLTS, screw, "steel"))
            for offset in (16, 30):
                screw = fastener((x, end + inward * offset, 68), (0, 0, 1), 10)
                parts.append((BOLTS, screw, "steel"))
        member = place(extruded_profile(RAIL_LENGTH), (x, FRONT + END_MARGIN, 84), "Y")
        parts.append((BEAM, member, "aluminum"))
    for side in (-1, 1):
        parts.append((ADAPTER, positioned(block, (X + side*43.5, MOTOR_Y, UPPER), side < 0), "aluminum"))
        for offset in (-17.5, 17.5):
            screw = fastener((X + side*58, MOTOR_Y + offset, 104), (0, 0, -1), 14)
            parts.append((BOLTS, screw, "steel"))
    return parts


def verify(model):
    entries, stale = originals(model)
    parts = arrangement()
    old_names = {b.name for b in stale}
    obstructions = []
    for occ in model.rootComponent.allOccurrences:
        token = occ.component.name
        if not occ.isVisible and token not in {
            "Wet roof and loading hinge", "Black chamber lid with serviceable hinges",
            "Removable white belt guard", "Original left plate | smooth",
        }:
            continue
        for b in occ.bRepBodies:
            if b.isLightBulbOn and (token != DRIVE or b.name not in old_names):
                obstructions.append((b.name, b))
    for i, (name, body, _) in enumerate(parts):
        for label, other in obstructions + [(n, b) for n, b, _ in parts[:i]]:
            hit = measure_overlap(body, other)
            assert hit < .08, (name, label, round(hit, 3))

    cross = entries[DRIVE].bRepBodies.itemByName(BEARING)
    assert abs(cross.boundingBox.minPoint.z * 10 - UPPER) < .02
    for x in BEAM_X:
        for y in (Y-45, Y+45):
            screw = cylinder(x, y, UPPER-.01, 5.2, 8.03)
            assert measure_overlap(screw, cross) < .03, (x, y)
    return entries, stale, parts


def export_parts(app, folder, model):
    # Put the broad back of the bracket directly on the bed.
    solids = {"F01-frame-bracket": rotated(bracket(), pi/2, (1, 0, 0)),
              "F02-rail-support": cradle()}
    bridge = BREP.copy(index(model.rootComponent)[DRIVE].bRepBodies.itemByName(BEARING))
    solids["F03-bearing-crossplate"] = bridge
    temp = app.documents.add(core.DocumentTypes.FusionDesignDocumentType)
    try:
        design = fusion.Design.cast(app.activeProduct)
        design.designType = fusion.DesignTypes.DirectDesignType
        exporter = design.exportManager
        for name, shape in solids.items():
            lo = shape.boundingBox.minPoint
            assert BREP.transform(shape, translated(-lo.x*10, -lo.y*10, -lo.z*10))
            stored = design.rootComponent.bRepBodies.add(shape)
            stored.name = name
            if not name.startswith("F03"):
                stl = exporter.createSTLExportOptions(stored, str(folder / f"{name}.stl"))
                stl.meshRefinement = fusion.MeshRefinementSettings.MeshRefinementHigh
                stl.isBinaryFormat = True
                assert exporter.execute(stl)
            assert exporter.execute(exporter.createSTEPExportOptions(str(folder / f"{name}.step")))
            assert stored.deleteMe()
    finally:
        temp.close(False)


def install(app, run, folder):
    doc = app.activeDocument
    assert doc.name == "SpinPrinter" and doc.dataFile.versionNumber == 21
    model = fusion.Design.cast(app.activeProduct)
    assert model.designType == fusion.DesignTypes.DirectDesignType
    _, stale, parts = verify(model)
    was_modified = doc.isModified
    export_parts(app, folder, model)
    doc.activate()
    previous = run / "SpinPrinter-before-foundation.f3d"
    assert not previous.exists()
    exporter = model.exportManager
    assert exporter.execute(exporter.createFusionArchiveExportOptions(str(previous)))
    with ZipFile(previous) as archive:
        assert archive.testzip() is None

    a = Assembly(model)
    a.group(NAME)
    for tag in ("frame", "aluminum", "steel"):
        a.materials[tag] = model.appearances.itemByName(f"SpinPrinter | {tag}")
    for tag in (BRACKET, BEAM, ADAPTER, BOLTS):
        a.group(tag, NAME)
    for name, shape, color in parts:
        a.add(name, name, shape, color)
    for body in stale:
        assert (body.nativeObject or body).deleteMe()
    entries = index(model.rootComponent)
    assert entries[BRACKET].bRepBodies.count == 4
    assert entries[BEAM].bRepBodies.count == entries[ADAPTER].bRepBodies.count == 2
    assert entries[BOLTS].bRepBodies.count == 20
    assert doc.save("Mount the drive foundation to the top 2020 frame")
    (run / "saved.json").write_text(json.dumps({"previously_modified": was_modified,
        "beam_length_mm": RAIL_LENGTH, "brackets": 4, "supports": 2}), encoding="utf-8")
