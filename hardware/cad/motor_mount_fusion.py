"""Fit the printable G06 pattern to the existing SpinPrinter gear-drive assembly."""

import json
from math import pi
from pathlib import Path
from zipfile import ZipFile

import adsk.core as core
import adsk.fusion as fusion

from build_fusion import BREP, MATRIX, VECTOR, XY, annulus, box, cylinder, join, plate, point, subtract, translated
from finish_opencal_chamber import DRIVE, GUARD, index, measure_overlap
from gear_trial import BRIDGE, GEARS, IDLER, PINION, RING
from refine_opencal_assembly import add_screw
from build_fusion import Assembly


X, Y, Z = -212.5, 95.1139, 109.5
STOCK = "Slotted motor mount for belt tension"
CARRIER = "G06 | NEMA17 motor plate"
MOUNT_LABEL = "G06-NEMA17-mount"
NEW_UNIT = "G06 | Motor plate and rail fasteners"
ARM = "Motor rail | M3 idler bridge bolt"
RAIL_HOLES = tuple((x, y) for x in (-29., 29.) for y in (-17.5, 17.5))
MOTOR_HOLES = tuple((x, y) for x in (-15.5, 15.5) for y in (-15.5, 15.5))


def slot(x, y, d, travel):
    a, b = y - travel / 2, y + travel / 2
    return join(cylinder(x, a, Z - .1, d, 5.2), cylinder(x, b, Z - .1, d, 5.2),
                box(x - d / 2, a, Z - .1, d, travel, 5.2))


def make_plate():
    shape = plate((X, Y, Z + 2.5), 76, 49, 5, XY, 5)
    subtract(shape, slot(X, Y, 22.8, 2.4))
    for x, y in MOTOR_HOLES:
        subtract(shape, slot(X + x, Y + y, 3.4, 2.4))
    for x, y in RAIL_HOLES:
        subtract(shape, cylinder(X + x, Y + y, Z - .1, 3.5, 5.2))
    assert shape.isSolid and shape.lumps.count == 1
    return shape


def source_arms(occ):
    bodies = sorted((body for body in occ.component.bRepBodies if body.name.startswith(ARM)),
                    key=lambda body: body.boundingBox.minPoint.x)
    assert len(bodies) == 2 and all(body.isVisible for body in bodies)
    return bodies


def verify_fit(model):
    entries = index(model.rootComponent)
    drive = entries[DRIVE]
    original = drive.component.bRepBodies.itemByName(STOCK)
    assert original and original.isVisible and NEW_UNIT not in entries
    new = make_plate()
    arms = source_arms(drive)
    rail_seats = []
    for arm, x in zip(arms, (-29., 29.)):
        assert abs(arm.boundingBox.maxPoint.z * 10 - Z) < .02
        drilled = BREP.copy(arm)
        for dy in (-17.5, 17.5):
            shank = cylinder(X + x, Y + dy, 103.8, 3.5, 5.9)
            assert 51 < measure_overlap(drilled, shank) < 55
            subtract(drilled, shank)
            washer = annulus(X+x, Y+dy, Z+5, 7, 3.3, .5)
            screw = cylinder(X+x, Y+dy, Z-10.5, 3, 18)
            for entry in (entries[GEARS], entries[GUARD], drive):
                for body in entry.bRepBodies:
                    if body.isVisible and not body.name.startswith((ARM, STOCK)):
                        assert measure_overlap(screw, BREP.copy(body)) < .03, (body.name, x, dy)
                        assert measure_overlap(washer, BREP.copy(body)) < .03, (body.name, x, dy)
        rail_seats.append((arm, drilled))

    start = new.boundingBox
    for o in model.rootComponent.allOccurrences:
        if not o.isVisible:
            continue
        for b in o.bRepBodies:
            if not b.isVisible or (o.component == drive.component and b.name == STOCK):
                continue
            bound = b.boundingBox
            if all(a < d and c < e for a, d, c, e in zip(start.minPoint.asArray(), bound.maxPoint.asArray(),
                                                        bound.minPoint.asArray(), start.maxPoint.asArray())):
                assert measure_overlap(new, BREP.copy(b)) < .03, (o.name, b.name)
    return original, rail_seats, new


def export_solids(app, folder, model, shape):
    parts = index(model.rootComponent)[GEARS].bRepBodies
    names = {name.split(" | ")[0]: BREP.copy(parts.itemByName(name))
             for name in (RING, IDLER, PINION, BRIDGE)}
    for name in names:
        assert names[name].isSolid and names[name].lumps.count == 1
    names[MOUNT_LABEL] = BREP.copy(shape)
    temp = app.documents.add(core.DocumentTypes.FusionDesignDocumentType)
    try:
        design = fusion.Design.cast(app.activeProduct)
        design.designType = fusion.DesignTypes.DirectDesignType
        for name, body in names.items():
            if name == "G03":
                pose = MATRIX()
                pose.setToRotation(pi, VECTOR(1, 0, 0), point(0, 0, 0))
                assert BREP.transform(body, pose)
            lo = body.boundingBox.minPoint
            assert BREP.transform(body, translated(-lo.x * 10, -lo.y * 10, -lo.z * 10))
            stored = design.rootComponent.bRepBodies.add(body)
            stored.name = name
            exporter = design.exportManager
            config = exporter.createSTLExportOptions(stored, str(folder / f"{name}.stl"))
            config.meshRefinement = fusion.MeshRefinementSettings.MeshRefinementHigh
            config.isBinaryFormat = True
            assert exporter.execute(config)
            if name == MOUNT_LABEL:
                assert exporter.execute(exporter.createSTEPExportOptions(str(folder / f"{name}.step")))
            assert stored.deleteMe()
    finally:
        temp.close(False)


def install(app, run):
    doc = app.activeDocument
    assert doc.name == "SpinPrinter" and doc.dataFile and not doc.isModified
    model = fusion.Design.cast(app.activeProduct)
    assert model.designType == fusion.DesignTypes.DirectDesignType
    source, arms, shape = verify_fit(model)
    before = run / "SpinPrinter-before-G06.f3d"
    assert not before.exists()
    exporter = model.exportManager
    assert exporter.execute(exporter.createFusionArchiveExportOptions(str(before)))
    with ZipFile(before) as archive:
        assert archive.testzip() is None

    a = Assembly(model)
    a.group(NEW_UNIT)
    a.add(NEW_UNIT, CARRIER, shape, "aluminum")
    for source_rail, shape_rail in arms:
        name, appearance = source_rail.name, source_rail.appearance
        body = source_rail.parentComponent.bRepBodies.add(shape_rail)
        body.appearance = appearance
        assert source_rail.deleteMe()
        body.name = name
    assert source.deleteMe()

    for x, y in RAIL_HOLES:
        cx, cy = X+x, Y+y
        a.add(NEW_UNIT, "M3 washer above motor plate", annulus(cx, cy, Z+5, 7, 3.3, .5), "steel")
        add_screw(a, NEW_UNIT, "M3 x 16 motor plate to rail",
                  (cx, cy, Z+5.5), (cx, cy, Z-10.5), 3, 2.7, 2)
        a.add(NEW_UNIT, "M3 locknut below rail", annulus(cx, cy, Z-9, 6, 3, 3), "steel")

    number = doc.dataFile.versionNumber
    assert doc.save("Mount NEMA17 on a removable G06 plate and four rail screws")
    export_solids(app, run, model, shape)
    doc.activate()
    result = {"prior_version": number, "mount_mm": [76, 49, 5], "pilot_mm": 22.8,
              "nema_hole_pitch_mm": 31, "rail_hole_pitch_mm": [58, 35]}
    (run / "saved.json").write_text(json.dumps(result), encoding="utf-8")
    print(result)
