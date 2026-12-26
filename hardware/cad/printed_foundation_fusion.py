"""Use printed replacement beams in the existing SpinPrinter foundation."""

import json
from math import cos, pi, sin, sqrt
from zipfile import ZipFile

import adsk.core as core
import adsk.fusion as fusion

from build_fusion import BREP, box, box_center, cylinder, join, subtract, translated
from finish_opencal_chamber import DRIVE, index, measure_overlap
from motor_foundation_fusion import (
    ADAPTER, BEAM, BEAM_X, BOLTS, BRACKET, END_MARGIN, FRONT, LOWER, MOTOR_Y, NAME, REAR, UPPER,
    fastener, intersection, rotated,
)


PRINTED = "F04 | Printed longitudinal beams"
FACE_DEPTH = 8.8
NUT_GAP = 2.6
LOWER_HOLES = (FRONT+16, FRONT+30, REAR-30, REAR-16)
ADAPTER_HOLES = (MOTOR_Y-17.5, MOTOR_Y+17.5)
CROSS_HOLES = (-43.5, 46.5)
STL_NAMES = ("F04-left-beam", "F04-right-beam")


def nut_witness(y, z, side, across, height):
    a = side * 0.02
    witness = box(-5 + a, y - across/2, z, 10, across, height)
    for angle in (-pi / 3, pi / 3):
        x, v = cos(angle), sin(angle)
        slab = box_center((a, y, z + height/2), (25, across, height), (x, v, 0), (-v, x, 0))
        intersection(witness, slab)
    return witness


def threaded_opening(y, lo, hi, side, diameter):
    drill = cylinder(0, y, lo, diameter, hi-lo)
    c = 1 / sqrt(2)
    diamond = box_center((0, y, (lo+hi)/2), (diameter, diameter, hi-lo),
                          (c, c, 0), (-c, c, 0))
    a = diameter * c / 2
    x = a if side > 0 else -a - 2.1
    roof = intersection(diamond, box(x, y-diameter/2, lo, 2.1, diameter, hi-lo))
    return join(drill, roof)


def make_beam(side, crossplate_m5=False):
    shape = box(-10, FRONT+END_MARGIN, LOWER, 20, REAR-FRONT-2*END_MARGIN, 20)
    pocket_x = -4.85 if side > 0 else -10.2
    witnesses = []
    cross = (5.5, 8., 4.) if crossplate_m5 else (4.5, 7., 3.2)
    mounts = ((LOWER_HOLES, LOWER, 1, 5.5, 8., 4.),
              (ADAPTER_HOLES, UPPER, -1, 5.5, 8., 4.),
              (CROSS_HOLES, UPPER, -1, *cross))
    for holes, face, sense, diameter, nut_w, nut_h in mounts:
        width, height = nut_w+.35, nut_h+.4
        pocket_z = min(face + sense*NUT_GAP, face + sense*(NUT_GAP+height))
        bore_min, bore_max = sorted((face - sense*.1, face + sense*FACE_DEPTH))
        for y in holes:
            pocket = box(pocket_x, y-width/2, pocket_z, 15.05, width, height)
            subtract(shape, threaded_opening(y, bore_min, bore_max, side, diameter), pocket)
            witnesses.append((y, nut_witness(y, pocket_z+.18, side, nut_w, nut_h)))
    assert shape.isSolid and shape.lumps.count == 1
    for y, h in witnesses:
        assert measure_overlap(shape, h) < .02, y
        outward = BREP.copy(h)
        assert BREP.transform(outward, translated(side*7, 0, 0))
        assert measure_overlap(shape, outward) < .02, y
    return shape


def verify_mating(model):
    entries = index(model.rootComponent)
    assert NAME in entries and BEAM in entries and PRINTED not in entries
    body = entries[BEAM].component.bRepBodies
    existing = sorted(body, key=lambda a: a.boundingBox.minPoint.x)
    assert len(existing) == 2
    new = []
    for sign, x, old in zip((-1, 1), BEAM_X, existing):
        beam = make_beam(sign)
        assert BREP.transform(beam, translated(x, 0, 0))
        for k in ("minPoint", "maxPoint"):
            assert getattr(beam.boundingBox, k).distanceTo(getattr(old.boundingBox, k)) < .002
        new.append(beam)

    anchor_bolts = entries[BOLTS].component.bRepBodies
    replace = [b for b in anchor_bolts if (b.boundingBox.minPoint.z*10 < 66
                                           or 90 < b.boundingBox.minPoint.z*10 < 93)]
    cross = [b for b in entries[DRIVE].component.bRepBodies
             if b.name.startswith("M5 bearing cross plate fastener")]
    assert len(replace) == 12 and len(cross) == 4
    staged = []
    for x, beam in zip(BEAM_X, new):
        for holes, face, direction, length in ((LOWER_HOLES, 68, 1, 14), (ADAPTER_HOLES, 104, -1, 18)):
            for y in holes:
                body = fastener((x, y, face), (0, 0, direction), length)
                assert measure_overlap(beam, body) < .03, (x, y, length)
                staged.append((f"M5 x {length}", body))
        for y in CROSS_HOLES:
            screw = join(cylinder(x, y, 86, 3.98, 16), cylinder(x, y, 102, 7, 4))
            assert measure_overlap(beam, screw) < .03, (x,y)
            staged.append(("M4 x 16", screw))

    skip = {b.entityToken for b in (*existing, *replace, *cross)}
    for occ in model.rootComponent.allOccurrences:
        if not occ.isVisible and occ.component.name != "Removable white belt guard":
            continue
        for body in occ.bRepBodies:
            native = body.nativeObject or body
            if not body.isLightBulbOn or native.entityToken in skip:
                continue
            for new_beam in new:
                assert measure_overlap(new_beam, body) < .075, body.name
            for _, screw in staged:
                assert measure_overlap(screw, body) < .075, (screw.boundingBox.minPoint.asArray(), body.name)
    return entries, existing, replace + cross, new, staged


def export_parts(app, folder):
    left, right = make_beam(-1), make_beam(1)
    coupon = intersection(BREP.copy(right), box(-10.2, 102, LOWER-.1, 20.4, 17, 20.2))
    parts = (*zip(STL_NAMES, (left, right), (-1, 1)), ("F04-nut-fit", coupon, 1))
    doc = app.documents.add(core.DocumentTypes.FusionDesignDocumentType)
    try:
        design = fusion.Design.cast(app.activeProduct)
        design.designType = fusion.DesignTypes.DirectDesignType
        exporter = design.exportManager
        for name, body, sign in parts:
            oriented = rotated(body, -sign*pi / 2, (0, 1, 0))
            minimum = oriented.boundingBox.minPoint
            assert BREP.transform(oriented, translated(*(-value * 10 for value in minimum.asArray())))
            stored = design.rootComponent.bRepBodies.add(oriented)
            stored.name = name
            options = exporter.createSTLExportOptions(stored, str(folder / f"{name}.stl"))
            options.meshRefinement = fusion.MeshRefinementSettings.MeshRefinementHigh
            options.isBinaryFormat = True
            assert exporter.execute(options)
            if name in STL_NAMES:
                assert exporter.execute(exporter.createSTEPExportOptions(str(folder / f"{name}.step")))
            assert stored.deleteMe()
    finally:
        doc.close(False)


def apply(app, run, folder):
    doc = app.activeDocument
    assert doc.name == "SpinPrinter" and doc.dataFile.versionNumber == 22 and not doc.isModified
    model = fusion.Design.cast(app.activeProduct)
    assert model.designType == fusion.DesignTypes.DirectDesignType
    entries, old, legacy_bolts, beams, screws = verify_mating(model)
    export_parts(app, folder)
    doc.activate()
    backup = run / "SpinPrinter-before-printed-beams.f3d"
    assert not backup.exists()
    exporter = model.exportManager
    assert exporter.execute(exporter.createFusionArchiveExportOptions(str(backup)))
    with ZipFile(backup) as archive:
        assert archive.testzip() is None

    beam_component = entries[BEAM].component
    bolts_component = entries[BOLTS].component
    plastic = model.appearances.itemByName("White PLA | satin")
    fastener_appearance = model.appearances.itemByName("SpinPrinter | steel")
    for part, label in zip(beams, STL_NAMES):
        body = beam_component.bRepBodies.add(part)
        body.name = label
        if plastic:
            body.appearance = plastic
    for label, screw in screws:
        body = bolts_component.bRepBodies.add(screw)
        body.name = f"{label} | printed beam and nut"
        body.appearance = fastener_appearance
    for body in old + legacy_bolts:
        assert (body.nativeObject or body).deleteMe()
    beam_component.name = PRINTED
    assert beam_component.bRepBodies.count == 2 and bolts_component.bRepBodies.count == 24
    assert entries[BRACKET].bRepBodies.count == 4 and entries[ADAPTER].bRepBodies.count == 2
    assert doc.save("Replace added 2020 profiles with printed beams with captive M5 nuts")
    (run/"saved.json").write_text(json.dumps({"prior_version":22,"beams":2,"M5_nuts":12,"M4_nuts":4}),encoding="utf-8")
