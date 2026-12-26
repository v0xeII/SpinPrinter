"""Replace the obsolete LED base with a ribbed floor on the original interfaces."""

from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import adsk.core as core
import adsk.fusion as fusion

from adapt_opencal_fusion import signature
from build_fusion import BREP, MATRIX, VECTOR, XY, box, cylinder, join, plate, point, subtract
from finish_opencal_chamber import index, measure_overlap
from prepare_print_release import FLOOR, verify
from refine_opencal_assembly import PANELS


PART = "Chamber floor | flat top, open underside ribs"
REFERENCE = "Mid Base Plate"
VACATED = (
    "Front Base Plate | two M4 bath rail threads",
    "Back Base Plate | two M4 bath rail threads",
)


def build_floor(root):
    entries = index(root)
    original = entries[REFERENCE].bRepBodies.item(0)
    source = BREP.copy(original)
    old_mm3 = source.volume * 1000
    assert 670_000 < old_mm3 < 690_000, old_mm3

    # Bridge over the entire former LED recess in one continuous skin, with
    # relief at the original adjoining front and rear support plates.
    skin = box(-303, -77, -119.4, 169, 158.5, 7.2)
    for name in VACATED:
        support = next(b for b in entries[name].bRepBodies if b.isLightBulbOn)
        if measure_overlap(skin, BREP.copy(support)) > 0.1:
            subtract(skin, BREP.copy(support))
    join(source, skin)
    # Remove also the now-unused blind fastener bores of the LED plate. Two
    # fall inside the ribs, where a closed air pocket serves no purpose.
    for x, y in ((-241.306, -48.553), (-154.75, 1.579), (-241.444, 51.473)):
        join(source, cylinder(x, y, -130.25, 4.55, 11.35))

    # Retain side ledges and their counterbores. Open pockets in the solid
    # under the deck leave a 4 mm skin and continuous 6 mm cross ribs.
    for x in (-269.5, -212.5, -155.5):
        for y in (-55.5, 1.5, 58.5):
            cutter = plate((x, y, -128.7), 51, 51, 25, XY, 3)
            subtract(source, cutter)
    assert source.isSolid
    new_mm3 = source.volume * 1000
    assert 0.35 < new_mm3 / old_mm3 < 0.65, new_mm3

    def extents(b):
        return [round(v * 10, 4) for p in (b.boundingBox.minPoint, b.boundingBox.maxPoint) for v in p.asArray()]

    assert extents(source) == extents(original), (extents(source), extents(original))
    top_faces = [f for f in source.faces if abs(f.boundingBox.minPoint.z * 10 + 112.2) < 0.001
                 and abs(f.boundingBox.maxPoint.z * 10 + 112.2) < 0.001]
    top = max(top_faces, key=lambda f: f.area)
    for x in (-267, -212.5, -158):
        for y in (-49, 1.5, 51.5):
            found, p = top.evaluator.getParameterAtPoint(point(x, y, -112.2))
            assert found and top.evaluator.isParameterOnFace(p), (x, y)

    for name in ("Col Lens Bottom Mount", *VACATED):
        for body in entries[name].bRepBodies:
            if body.isLightBulbOn:
                old = measure_overlap(BREP.copy(original), BREP.copy(body))
                new = measure_overlap(source, BREP.copy(body))
                assert new <= old + 0.1, (name, old, new)
    siblings = entries[FLOOR].bRepBodies
    blank = next(b for b in siblings if b.name.startswith("Blank cover"))
    added = {"before_mm3": round(old_mm3 + blank.volume * 1000, 1),
             "floor_only_before_mm3": round(old_mm3, 1),
             "after_mm3": round(new_mm3, 1)}
    return source, added


def apply(model):
    root = model.rootComponent
    entries = index(root)
    source, result = build_floor(root)
    optical_names = ("Projector Shroud", "Col Lens", "XYZ Stage")
    prior = [signature(entries[n], True) for n in optical_names]
    occ = entries.get(PART)
    previous = occ.component.bRepBodies.item(0) if occ else None
    if not occ:
        occ = root.occurrences.addNewComponent(MATRIX())
        occ.component.name = PART
    body = occ.component.bRepBodies.add(source)
    body.name = PART
    original = entries[REFERENCE]
    body.appearance = original.bRepBodies.item(0).appearance
    if previous:
        assert previous.deleteMe()
    entries[FLOOR].isLightBulbOn = False
    entries[REFERENCE].isLightBulbOn = False
    entries["LED"].isLightBulbOn = False
    assert [signature(entries[n], True) for n in optical_names] == prior
    assert body.isVisible and not entries[FLOOR].isVisible
    return result


def export_print(app, shape, destination):
    turn = MATRIX()
    turn.setToRotation(pi, VECTOR(1, 0, 0), point(0, 0, 0))
    assert BREP.transform(shape, turn)
    b = shape.boundingBox
    offset = MATRIX()
    offset.translation = VECTOR(-(b.maxPoint.x + b.minPoint.x) / 2,
                                -(b.maxPoint.y + b.minPoint.y) / 2, -b.minPoint.z)
    assert BREP.transform(shape, offset)
    print_doc = app.documents.add(core.DocumentTypes.FusionDesignDocumentType)
    try:
        model = fusion.Design.cast(app.activeProduct)
        model.designType = fusion.DesignTypes.DirectDesignType
        body = model.rootComponent.bRepBodies.add(shape)
        body.name = PART
        options = model.exportManager.createSTLExportOptions(body, str(destination))
        options.meshRefinement = fusion.MeshRefinementSettings.MeshRefinementHigh
        options.isBinaryFormat = True
        assert model.exportManager.execute(options)
    finally:
        print_doc.close(False)


def publish(app, archive_path):
    begin = perf_counter()
    archive = Path(archive_path)
    assert archive.is_file()
    live = app.activeDocument
    assert live.name == "SpinPrinter" and live.dataFile
    active_design = fusion.Design.cast(app.activeProduct)
    with TemporaryDirectory(prefix=".floor-", dir=archive.parent) as tmp:
        folder = Path(tmp)
        seed = folder / "before.f3d"
        export = active_design.exportManager
        assert export.execute(export.createFusionArchiveExportOptions(str(seed)))
        importer = app.importManager
        draft = importer.importToNewDocument(importer.createFusionArchiveImportOptions(str(seed)))
        assert draft
        try:
            sample = fusion.Design.cast(app.activeProduct)
            result = apply(sample)
            index(sample.rootComponent)[PANELS].isLightBulbOn = True
            verification = verify(sample.rootComponent)
            floor = index(sample.rootComponent)[PART].bRepBodies.item(0)
            stl = folder / "P04-ribbed-chamber-floor.stl"
            export_print(app, BREP.copy(floor), stl)
        finally:
            draft.close(False)
            live.activate()
        assert apply(active_design) == result
        final = folder / archive.name
        assert export.execute(export.createFusionArchiveExportOptions(str(final)))
        assert final.stat().st_size > 1_000_000 and stl.stat().st_size > 1000
        final.replace(archive)
        stl.replace(archive.parent / "print-prep" / stl.name)
        saved = live.save("Flat ribbed chamber floor and retained factory mounting interfaces")
        assert saved, "Fusion cloud save failed. Local assembly export succeeded."
    return {**result, **verification, "cloud_saved": saved, "seconds": round(perf_counter() - begin, 2)}
