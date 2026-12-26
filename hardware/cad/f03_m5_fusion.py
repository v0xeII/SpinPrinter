"""Apply the F03/F04 M5 mounting update to the existing Fusion assembly."""

from math import pi
from zipfile import ZipFile

import adsk.core as core
import adsk.fusion as fusion

from build_fusion import BREP, cylinder, subtract, translated
from finish_opencal_chamber import DRIVE, GUARD, index, measure_overlap
from motor_foundation_fusion import BEAM_X, BEARING, BOLTS, UPPER, fastener, rotated
from printed_foundation_fusion import CROSS_HOLES, PRINTED, STL_NAMES, make_beam
from short_screw_foundation_fusion import HEAD_POCKET, M5_WASHER, SEAT_TOP


F03 = "F03-bearing-crossplate"
FASTENER = "M5 x 10 | F03 to printed beam"


def export(app, source, output, solids):
    output.mkdir(parents=True, exist_ok=True)
    doc = app.documents.add(core.DocumentTypes.FusionDesignDocumentType)
    try:
        design = fusion.Design.cast(app.activeProduct)
        design.designType = fusion.DesignTypes.DirectDesignType
        manager = design.exportManager
        for name, solid in zip((F03, *STL_NAMES), solids):
            corner = solid.boundingBox.minPoint
            assert BREP.transform(solid, translated(*(-10*v for v in corner.asArray())))
            body = design.rootComponent.bRepBodies.add(solid)
            body.name = name
            options = manager.createSTLExportOptions(body, str(output/f"{name}.stl"))
            options.meshRefinement = fusion.MeshRefinementSettings.MeshRefinementHigh
            assert manager.execute(options)
            assert manager.execute(manager.createSTEPExportOptions(str(output/f"{name}.step")))
            assert body.deleteMe()
    finally:
        doc.close(False)
        source.activate()


def prepare(app, output, install=False):
    doc = app.activeDocument
    assert doc.name == "SpinPrinter" and doc.dataFile.isComplete
    design = fusion.Design.cast(app.activeProduct)
    entries = index(design.rootComponent)
    beams = entries[PRINTED].component
    bolts = entries[BOLTS].component
    drive = entries[DRIVE].component
    source = drive.bRepBodies.itemByName(BEARING)
    old_beams = [beams.bRepBodies.itemByName(label) for label in STL_NAMES]
    old_bolts = [b for b in bolts.bRepBodies if b.name.startswith("M4 x 16 | printed beam and nut")]
    assert source and all(old_beams) and len(old_bolts) == 4
    plate = BREP.copy(source)
    loose_beams = [make_beam(side, crossplate_m5=True) for side in (-1, 1)]
    mounted_beams = []
    new_bolts = []
    for x, beam in zip(BEAM_X, loose_beams):
        body = BREP.copy(beam)
        assert BREP.transform(body, translated(x, 0, 0))
        mounted_beams.append(body)
        for y in CROSS_HOLES:
            subtract(plate, cylinder(x, y, SEAT_TOP, HEAD_POCKET, 7))
            new_bolts.append(fastener((x, y, SEAT_TOP), (0, 0, -1), 10, M5_WASHER))
    assert plate.isSolid and plate.lumps.count == 1
    assert 1300 < (source.volume-plate.volume)*1000 < 2000
    assert abs(SEAT_TOP-UPPER-2.8) < .001

    replaced = (source, *old_beams, *old_bolts)
    skip = {b.entityToken for b in replaced}
    additions = [plate, *mounted_beams, *new_bolts]
    for i, body in enumerate(additions):
        for other in additions[:i]:
            assert measure_overlap(body, other) < .08
    for occurrence in design.rootComponent.allOccurrences:
        if not occurrence.isVisible and occurrence.component.name not in (
                GUARD, "Wet roof and loading hinge", "Black chamber lid with serviceable hinges"):
            continue
        for body in occurrence.bRepBodies:
            if not body.isLightBulbOn or (body.nativeObject or body).entityToken in skip:
                continue
            for other in additions:
                hit = measure_overlap(other, body)
                assert hit < .08, (body.name, hit)

    copies = (BREP.copy(plate), rotated(loose_beams[0], pi/2, (0, 1, 0)),
              rotated(loose_beams[1], -pi/2, (0, 1, 0)))
    export(app, doc, output, copies)
    if not install:
        return
    backup = output/"SpinPrinter-before-F03-M5.f3d"
    if not backup.exists():
        mgr = design.exportManager
        assert mgr.execute(mgr.createFusionArchiveExportOptions(str(backup)))
        with ZipFile(backup) as z:
            assert z.testzip() is None

    for old, new in zip((source, *old_beams), (plate, *mounted_beams)):
        comp, name, appearance = old.parentComponent, old.name, old.appearance
        assert old.deleteMe()
        body = comp.bRepBodies.add(new)
        body.name, body.appearance = name, appearance
    for old in old_bolts:
        assert old.deleteMe()
    steel = design.appearances.itemByName("SpinPrinter | steel")
    for screw in new_bolts:
        body = bolts.bRepBodies.add(screw)
        body.name, body.appearance = FASTENER, steel
    assert doc.save("Mount F03 on F04 with M5 x 10 and the existing nut pockets")
