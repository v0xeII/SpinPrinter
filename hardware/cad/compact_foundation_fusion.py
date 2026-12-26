"""Rebuild the hardware surrounding the existing printed F04 beams."""

import json
from math import hypot, pi
from zipfile import ZipFile

import adsk.core as core
import adsk.fusion as fusion

from build_fusion import BREP, XY, XZ, annulus, box, box_center, cylinder, join, plate, subtract, translated
from finish_opencal_chamber import DRIVE, GUARD, index, measure_overlap
from gear_trial import BRIDGE, GEARS
from motor_foundation_fusion import (
    ADAPTER, BEARING, BEAM_X, BRACKET, FRONT, MOTOR_Y, NAME, REAR, X, Y, bracket,
    intersection, positioned, rotated,
)
from printed_foundation_fusion import ADAPTER_HOLES, PRINTED, STL_NAMES
from spur_profile import IDLER_OFFSET


CRADLE = "F02 | Motor and idler mount"
MOTOR_SCREWS = "Motor face fasteners"
OLD_MOTOR_PARTS = ("Slotted motor mount for belt tension", "Motor rail | M3 idler bridge bolt")
OLD_IDLER_FASTENERS = ("5.3 mm bridge spacer", "M3 x 18 through bridge, rail and nut",
                       "M3 hex nut under motor rail")
IDLER_RAIL_Y = Y + IDLER_OFFSET - 5.5
FACE, TOP = 109.5, 114.8
EXPORT_NAMES = ("F01-frame-bracket", "F02-motor-idler-mount", "F03-bearing-crossplate")


def new_hanger():
    result = bracket()
    subtract(result, plate((0, 3, 112.6), 10.4, 29, 6.4, XZ, 2.3))
    for sign in (-1, 1):
        x = sign*9
        join(result, plate((x, 7.7, 109.5), 4.5, 27, 4, XZ, 2))
    assert result.isSolid and result.lumps.count == 1
    return result


def plan_plate(x, y, width, depth, lo, hi, corner):
    return plate((x, y, (lo+hi)/2), width, depth, hi-lo, XY, corner)


def slot(x, y, diameter):
    run = 1.2
    z, h = FACE-.1, TOP-FACE+.2
    return join(cylinder(x, y-run, z, diameter, h),
                cylinder(x, y+run, z, diameter, h),
                box(x-diameter/2, y-run, z, diameter, 2*run, h))


def new_cradle():
    shape = plan_plate(X, MOTOR_Y-2, 70, 47, FACE, TOP, 5)
    m3 = []
    for sign, x in zip((-1, 1), BEAM_X):
        for y in ADAPTER_HOLES:
            join(shape, plan_plate(x, y, 18, 15, 94, TOP, 2.5),
                 plan_plate(X+sign*44.5, y, 39, 15, FACE, TOP, 3))
            subtract(shape, cylinder(x, y, 93.8, 5.5, 21.2),
                     cylinder(x, y, 104, 10.8, 11))
        y = IDLER_RAIL_Y
        ux = X+sign*29
        join(shape, plan_plate(ux, (y+80)/2, 16, 80-y+11, FACE, TOP, 3))
        m3.append((ux, y))
    subtract(shape, slot(X, MOTOR_Y, 22.8),
             cylinder(X, Y+IDLER_OFFSET, FACE-.1, 17, TOP-FACE+.2))
    for dx in (-15.5, 15.5):
        for dy in (-15.5, 15.5):
            subtract(shape, slot(X+dx, MOTOR_Y+dy, 3.4))
    for x, y in m3:
        subtract(shape, cylinder(x, y, FACE-.1, 3.5, TOP-FACE+.2))
    for beam_x in BEAM_X:
        for offset in (-9, 9):
            # Leave room for the ribs on the rear frame hangers.
            subtract(shape, box(beam_x+offset-2.5, REAR-10, 95.7, 5, 6, 22))
    assert shape.isSolid and shape.lumps.count == 1
    return shape


def new_crossplate(original):
    mask = cylinder(X, Y, 93.8, 108, 8.4)
    for sign, bx in zip((-1, 1), BEAM_X):
        for front in (-1, 1):
            end_y = Y+front*45
            start = (X+sign*24, Y+front*20)
            dx, dy = bx-start[0], end_y-start[1]
            length = hypot(dx, dy)
            arm = box_center(((bx+start[0])/2, (end_y+start[1])/2, 98),
                             (length+4, 20, 8.4), (dx/length, dy/length, 0), (-dy/length, dx/length, 0))
            join(mask, arm, plan_plate(bx, end_y, 23, 24, 93.8, 102.2, 3))
    result = intersection(BREP.copy(original), mask)
    assert result.isSolid and result.lumps.count == 1 and result.volume < original.volume*.75
    bearing_seat = annulus(X, Y, 94.2, 106, 88.05, 7.5)
    assert measure_overlap(result, bearing_seat) > bearing_seat.volume*995
    return result


def find_sources(model):
    e = index(model.rootComponent)
    assert NAME in e and PRINTED in e and CRADLE not in e
    bracket_group, motor_group, bearing_group = (e[n].component for n in (BRACKET, ADAPTER, DRIVE))
    old_cross = bearing_group.bRepBodies.itemByName(BEARING)
    assert old_cross
    motor = [b for b in bearing_group.bRepBodies if b.name.startswith(OLD_MOTOR_PARTS)]
    screws = list(e[MOTOR_SCREWS].component.bRepBodies)
    idler_bolts = [b for b in e[GEARS].component.bRepBodies if b.name.startswith(OLD_IDLER_FASTENERS)]
    assert [len(g) for g in (list(bracket_group.bRepBodies), list(motor_group.bRepBodies), motor, screws, idler_bolts)] == [4,2,3,4,6]
    return e, old_cross, [*bracket_group.bRepBodies, *motor_group.bRepBodies,
                         *motor, *screws, *idler_bolts, old_cross]


def new_fasteners():
    for dx in (-15.5, 15.5):
        for dy in (-15.5, 15.5):
            x, y = X+dx, MOTOR_Y+dy
            # M3 x 8, 0.5 mm washer, Ø8 outer diameter.
            seat = TOP+.5
            yield "M3 x 8 | Motor face", join(
                cylinder(x, y, seat-8, 2.48, 8.02), cylinder(x, y, seat, 5.5, 2.2),
                annulus(x, y, TOP, 8, 3.1, .5))
    for x in (X-29, X+29):
        y = IDLER_RAIL_Y
        yield "M3 x 14 | G04 idler bracket", join(
            cylinder(x, y, 105, 2.98, 14), cylinder(x, y, 119, 5.5, 2.1))
        yield "M3 nut | G04 idler bracket", annulus(x, y, 107.1, 6.2, 3.1, 2.4)


def verify(model):
    entries, original, old = find_sources(model)
    hanger, cradle, cross = new_hanger(), new_cradle(), new_crossplate(original)
    supports = [positioned(hanger, (x, y, 0), y == REAR) for x in BEAM_X for y in (FRONT, REAR)]
    parts = [(BRACKET, b) for b in supports]+[(CRADLE, cradle), (BEARING, cross)]
    bolts = list(new_fasteners())
    skip = {b.entityToken for b in old}
    for occurrence in model.rootComponent.allOccurrences:
        if not occurrence.isVisible and occurrence.component.name not in (
                GUARD, "Wet roof and loading hinge", "Black chamber lid with serviceable hinges"):
            continue
        for b in occurrence.bRepBodies:
            native = b.nativeObject or b
            if not b.isLightBulbOn or native.entityToken in skip:
                continue
            for name, new in parts + bolts:
                hit = measure_overlap(new, b)
                assert hit < .08, (name, b.name, round(hit, 3))
    for i, (name, body) in enumerate(parts + bolts):
        for name2, other in (parts + bolts)[:i]:
            assert measure_overlap(body, other) < .08, (name, name2)
    print("New solids, mm3:",[(label,round(b.volume*1000)) for label,b in parts])
    return entries, parts, bolts, old, (hanger, cradle, cross)


def export_parts(app, folder, parts):
    hanger, cradle, cross = parts
    local = [rotated(hanger, pi/2, (1,0,0)), rotated(cradle, pi, (1,0,0)), BREP.copy(cross)]
    doc = app.documents.add(core.DocumentTypes.FusionDesignDocumentType)
    try:
        design = fusion.Design.cast(app.activeProduct)
        design.designType = fusion.DesignTypes.DirectDesignType
        manager = design.exportManager
        for name, shape in zip(EXPORT_NAMES, local):
            lo = shape.boundingBox.minPoint
            assert BREP.transform(shape, translated(*(-v*10 for v in lo.asArray())))
            body = design.rootComponent.bRepBodies.add(shape)
            body.name = name
            opts = manager.createSTLExportOptions(body, str(folder/f"{name}.stl"))
            opts.meshRefinement = fusion.MeshRefinementSettings.MeshRefinementHigh
            assert manager.execute(opts)
            assert manager.execute(manager.createSTEPExportOptions(str(folder/f"{name}.step")))
            assert body.deleteMe()
    finally:
        doc.close(False)


def apply(app, run, folder):
    doc = app.activeDocument
    assert doc.name == "SpinPrinter" and doc.dataFile.versionNumber == 23
    model = fusion.Design.cast(app.activeProduct)
    assert model.designType == fusion.DesignTypes.DirectDesignType
    entry, parts, bolts, deleted, local = verify(model)
    initial_modified = doc.isModified
    export_parts(app, folder, local)
    doc.activate()
    backup = run/"SpinPrinter-before-compact-foundation.f3d"
    assert not backup.exists()
    exporter = model.exportManager
    assert exporter.execute(exporter.createFusionArchiveExportOptions(str(backup)))
    with ZipFile(backup) as archive:
        assert archive.testzip() is None

    beam_tokens = {b.entityToken for b in entry[PRINTED].component.bRepBodies}
    old_cross = entry[DRIVE].component.bRepBodies.itemByName(BEARING)
    groups = {BRACKET: entry[BRACKET].component, CRADLE: entry[ADAPTER].component,
              BEARING: entry[DRIVE].component}
    cross = None
    for name,b in parts:
        shape = groups[name].bRepBodies.add(b)
        shape.name = name
        shape.appearance = old_cross.appearance if name == BEARING else model.appearances.itemByName("Concept | matte graphite #141217")
        if name == BEARING:
            cross = shape
    for name,b in bolts:
        group = entry[MOTOR_SCREWS if "Motor face" in name else GEARS].component
        shape = group.bRepBodies.add(b)
        shape.name = name
        shape.appearance = model.appearances.itemByName("SpinPrinter | steel")
    for body in deleted:
        assert (body.nativeObject or body).deleteMe()
    cross.name = BEARING
    groups[CRADLE].name = CRADLE
    assert {b.entityToken for b in entry[PRINTED].component.bRepBodies} == beam_tokens
    assert {b.name for b in entry[PRINTED].component.bRepBodies} == set(STL_NAMES)
    assert doc.save("Simplify the motor foundation around the existing F04 beams")
    (run/"saved.json").write_text(json.dumps({"prior_version":23,"modified_before":initial_modified,
                                             "beams_preserved":2}),encoding="utf-8")
