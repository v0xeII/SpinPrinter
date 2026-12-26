"""Install the reversible spur-gear trial and the rear DC switch mount."""

from math import cos, pi, sin
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import adsk.core as core
import adsk.fusion as fusion

from build_fusion import (
    Assembly, BREP, MATRIX, VECTOR, XY, annulus, box, cylinder, join, plate, point, subtract, taper,
)
from finish_opencal_chamber import DRIVE, GUARD, X, Y, index, measure_overlap, replace_body
from prepare_print_release import verify as verify_service
from refine_opencal_assembly import PANELS, add_screw
from revise_opencal_panels import decal, outer_face
from spur_profile import (
    DRIVEN_TEETH, IDLER_OFFSET, IDLER_PHASE, IDLER_TEETH, MOTOR_OFFSET, PINION_PHASE, PINION_TEETH, RING_PHASE, outline,
)


GEARS = "05 | Reversible module 1 spur-gear trial"
SWITCH = "Rear DC switch | interchangeable Ø20 carrier"
REAR = "One-piece rear enclosure and Pi aperture"
RING = "G01 | Driven gear 92T ASA"
IDLER = "G02 | Idler 36T PETG"
PINION = "G03 | Motor gear 23T ASA"
BRIDGE = "G04 | Idler bridge ASA"
BEZEL = "G05 | DC switch carrier"
SPINDLE = "75 mm spindle and keyed seat | 144T pitch envelope"
HUB = "Keyed spindle with removable Ø75 gear register"


def extrusion(component, z, points, thickness):
    sketches = component.sketches
    sketch = sketches.add(component.xYConstructionPlane)
    sketch.isComputeDeferred = True
    coords = [point(x, y, 0) for x, y in points]
    lines = sketch.sketchCurves.sketchLines
    first = lines.addByTwoPoints(coords[0], coords[1])
    last = first
    for position in coords[2:]:
        last = lines.addByTwoPoints(last.endSketchPoint, position)
    lines.addByTwoPoints(last.endSketchPoint, first.startSketchPoint)
    sketch.isComputeDeferred = False
    assert sketch.profiles.count == 1, sketch.profiles.count
    feature_set = component.features.extrudeFeatures
    setup = feature_set.createInput(sketch.profiles.item(0), fusion.FeatureOperations.NewBodyFeatureOperation)
    assert setup.setOneSideExtent(fusion.DistanceExtentDefinition.create(core.ValueInput.createByReal(thickness / 10)),
                                  fusion.ExtentDirections.PositiveExtentDirection)
    feature = feature_set.add(setup)
    body = feature.bodies.item(0)
    shape = BREP.copy(body)
    move = MATRIX()
    move.translation = VECTOR(0, 0, z / 10)
    assert BREP.transform(shape, move)
    assert body.deleteMe()
    assert sketch.deleteMe()
    return shape


def gear_blank(component, count, phase, y):
    return extrusion(component, 126, [(X + x, Y + y + dy) for x, dy in outline(count, phase)], 6)


def set_materials(a):
    for label, name in (("steel", "SpinPrinter | steel"), ("aluminum", "SpinPrinter | aluminum"),
                        ("graphite", "Concept | matte graphite #141217"), ("accent", "SpinPrinter | accent")):
        a.materials[label] = a.design.appearances.itemByName(name)
        assert a.materials[label], name
    for label, rgb in (("asa", (235, 232, 218)), ("petg", (114, 155, 157))):
        name = f"Gear trial | {label.upper()} display color"
        appearance = a.design.appearances.itemByName(name) or a.design.appearances.add(name)
        appearance.color = core.Color.create(*rgb, 255)
        a.materials[label] = appearance


def hardware(a, entries):
    group = a.groups[GEARS].component
    drive = entries[DRIVE].component.bRepBodies
    for body in drive:
        if body.name.startswith(("36T GT2", "Motor pulley retaining", "GT2 380")):
            body.isLightBulbOn = False
    spindle = entries["Coaxial keyed spindle and detents"].bRepBodies.itemByName(SPINDLE)
    rotor = BREP.copy(spindle)
    subtract(rotor, annulus(X, Y, 126, 104, 75, 6))
    driven = gear_blank(group, DRIVEN_TEETH, RING_PHASE, 0)
    subtract(driven, cylinder(X, Y, 125, 75.35, 8))
    for angle in (pi/4, 3*pi/4, 5*pi/4, 7*pi/4):
        x, y = X + 41.5*cos(angle), Y + 41.5*sin(angle)
        subtract(driven, cylinder(x, y, 125, 3.3, 8), cylinder(x, y, 125.9, 5.8, 2.75))
        subtract(rotor, cylinder(x, y, 131.8, 2.5, 4.2))
        add_screw(a, GEARS, "M3 x 7 low-head ring fixing",
                  (x, y, 128.65), (x, y, 135.65), 3, 2.65, 2.25)
    replace_body(a, spindle, HUB, rotor, "aluminum")
    a.add(GEARS, RING, driven, "asa")

    m = Y + MOTOR_OFFSET
    pinion = gear_blank(group, PINION_TEETH, PINION_PHASE, MOTOR_OFFSET)
    join(pinion, cylinder(X, m, 116.6, 17.8, 9.75))
    subtract(pinion, cylinder(X, m, 115, 5.15, 18),
             box(X+4.1, m-2.85, 116.4, 2.65, 5.7, 7.5),
             taper((X+2.4, m, 121), (X+9.4, m, 121), 1.65))
    a.add(GEARS, PINION, pinion, "asa")
    a.add(GEARS, "M3 x 6 grub screw | motor shaft flat", taper((X+2.5, m, 121),
                                                              (X+8.5, m, 121), 1.5), "steel")
    nut = subtract(plate((X+5.4, m, 121), 5.5, 5.5, 2.4, ((0, 1, 0), (0, 0, 1)), 0.6),
                   taper((X+3.9, m, 121), (X+6.9, m, 121), 1.25))
    a.add(GEARS, "Captured M3 hex-nut envelope", nut, "steel")

    iy = Y + IDLER_OFFSET
    middle = gear_blank(group, IDLER_TEETH, IDLER_PHASE, IDLER_OFFSET)
    join(middle, cylinder(X, iy, 122, 22, 14))
    subtract(middle, cylinder(X, iy, 121, 6.2, 16),
             cylinder(X, iy, 121.9, 16.15, 5.2), cylinder(X, iy, 130.95, 16.15, 5.2))
    a.add(GEARS, IDLER, middle, "petg")
    for z in (122, 131):
        a.add(GEARS, "625 bearing | 5 x 16 x 5", annulus(X, iy, z, 16, 5, 5), "steel")
    for z, length in ((120.2, 1.8), (127, 4), (136, 1.5)):
        a.add(GEARS, "Ø8 inner-race spacer | Ø5.1 bore", annulus(X, iy, z, 8, 5.1, length), "steel")
    add_screw(a, GEARS, "M5 x 30 smooth shoulder axle and washer",
              (X, iy, 137.5), (X, iy, 107.5), 5, 3.9, 3.4)

    bridge = bridge_geometry()
    a.add(GEARS, "Ø10 clamp washer for idler axle", annulus(X, iy, 119, 10, 5.3, 1.2), "steel")
    for side in (-1, 1):
        x, y = X+29*side, iy-5.5
        extension = entries[DRIVE].bRepBodies.itemByName(
            "Motor mount extension" if side < 0 else "Motor mount extension (1)"
        )
        pad = BREP.copy(extension)
        subtract(pad, cylinder(x, y, 103.5, 3.4, 7))
        replace_body(a, extension, "Motor rail | M3 idler bridge bolt", pad)
        add_screw(a, GEARS, "M3 x 18 through bridge, rail and nut",
                  (x, y, 119), (x, y, 101), 3, 2.65, 2)
        a.add(GEARS, "M3 hex nut under motor rail", annulus(x, y, 101.9, 6.1, 2.5, 2.4), "steel")
    # Shims between the bridge and the existing aluminium arms.
    for side in (-1, 1):
        x, y = X+29*side, iy-5.5
        a.add(GEARS, "5.3 mm bridge spacer", annulus(x, y, 109.5, 7, 3.3, 5.3), "steel")
    a.add(GEARS, "M5 locknut under idler bridge", annulus(X, iy, 111.6, 8.9, 4.2, 3.2), "steel")
    a.add(GEARS, BRIDGE, bridge, "asa")


def bridge_geometry():
    iy = Y + IDLER_OFFSET
    bridge = plate((X, iy-4.0, 116.9), 70, 13.4, 4.2, XY, 2)
    join(bridge, cylinder(X, iy-1.7, 114.8, 18, 4.2))
    subtract(bridge, box(X-40, iy-50, 114, 80, 39.25, 6))
    subtract(bridge, cylinder(X, iy-0.45, 114, 5.4, 6),
             cylinder(X, iy+0.45, 114, 5.4, 6), box(X-2.7, iy-0.45, 114, 5.4, 0.9, 6))
    for side in (-1, 1):
        subtract(bridge, cylinder(X+29*side, iy-5.5, 114, 3.4, 7))
    return bridge


def rear_switch(a, entries, artwork):
    rear = entries[REAR]
    panel = next(b for b in rear.bRepBodies if b.name.startswith("650 mm rear sheet"))
    modified = BREP.copy(panel)
    axis_x, axis_z = 249, -109
    uv = ((1, 0, 0), (0, 0, 1))
    subtract(modified, plate((axis_x, 148, axis_z), 24, 22, 8, uv, 2))
    for x in (axis_x-16, axis_x+16):
        subtract(modified, taper((x, 144, axis_z), (x, 151, axis_z), 1.65))
    assert outer_face(modified, 1, 149.675).loops.count == 17
    # Preserve the existing SpinSlicer decal without re-entering its transform.
    old_decal = rear.component.decals.item(0)
    original_name = panel.name
    new_body = replace_body(a, panel, original_name + " and DC switch cutout", modified, "graphite")
    assert artwork.is_file()
    assert old_decal.deleteMe()
    decal(rear.component, outer_face(new_body, 1, 149.675), artwork, (0,149.675,-6.5875),
          570, 171.515, (-1,0,0), (0,1,0))

    a.groups[PANELS] = entries[PANELS]
    a.group(SWITCH, PANELS)
    carrier = plate((axis_x,150.675,axis_z), 40, 26, 2, uv, 3)
    neck = plate((axis_x,148.425,axis_z), 23.5, 21.5, 2.75, uv, 2)
    join(carrier, neck)
    subtract(carrier, taper((axis_x,145,axis_z), (axis_x,154,axis_z), 10.1))
    for x in (axis_x-16, axis_x+16):
        subtract(carrier, taper((x,148,axis_z), (x,153,axis_z), 1.65))
        add_screw(a, SWITCH, "M3 x 8 switch carrier screw", (x,151.675,axis_z), (x,143.675,axis_z), 3, 2.7, 1.7)
        a.add(SWITCH, "M3 nut at inner panel face", subtract(taper((x,144,axis_z),(x,146.5,axis_z),2.7),
              taper((x,143.5,axis_z),(x,147,axis_z),1.25)), "steel")
    a.add(SWITCH, BEZEL, carrier, "graphite")
    a.add(SWITCH, "Nominal Ø20 DC rocker body | select by DC rating",
          join(taper((axis_x,138,axis_z),(axis_x,151.675,axis_z),9.9),
               taper((axis_x,151.675,axis_z),(axis_x,153.8,axis_z),11.2)), "graphite")
    a.add(SWITCH, "Red rocker paddle", plate((axis_x,154.4,axis_z),14,9,1.6,uv,1.2), "accent")
    return new_body


def apply(model, artwork):
    entries = index(model.rootComponent)
    assert GEARS not in entries
    a = Assembly(model)
    set_materials(a)
    a.group(GEARS)
    hardware(a, entries)
    rear_switch(a, entries, artwork)


def verify(model):
    entries = index(model.rootComponent)
    entries[PANELS].isLightBulbOn = True
    result = verify_service(model.rootComponent)
    parts = entries[GEARS].bRepBodies
    bearings = [b for b in parts if b.name.startswith("625 bearing")]
    for name, z in ((RING,126), (IDLER,122), (PINION,116.6), (BRIDGE,114.8)):
        b = parts.itemByName(name)
        assert b.isSolid and abs(b.boundingBox.minPoint.z * 10-z) < 0.01
    guard = [BREP.copy(b) for b in entries[GUARD].bRepBodies if b.isLightBulbOn]
    shapes = [BREP.copy(parts.itemByName(n)) for n in (RING,IDLER,PINION,BRIDGE)]
    for i, shape in enumerate(shapes):
        for other in guard:
            assert measure_overlap(shape, other) < 0.1, ("guard",i)
    for b in bearings:
        assert measure_overlap(shapes[1], BREP.copy(b)) < 0.1, b.name
    for b in entries[DRIVE].bRepBodies:
        if b.isLightBulbOn:
            assert measure_overlap(shapes[3], BREP.copy(b)) < 0.1, ("bridge", b.name)
    rear = entries[REAR]
    back = next(b for b in rear.bRepBodies if b.isLightBulbOn and b.name.startswith("650 mm rear"))
    carrier = entries[SWITCH].bRepBodies.itemByName(BEZEL)
    switch_housing = next(b for b in entries[SWITCH].bRepBodies if b.name.startswith("Nominal"))
    assert measure_overlap(BREP.copy(back), BREP.copy(carrier)) < 0.1
    assert measure_overlap(BREP.copy(carrier), BREP.copy(switch_housing)) < 0.1
    assert set(i.name for i in rear.component.decals) == {"panel_2_spinslicer"}
    result.update({"drive": "23 -> 36 -> 92", "gear_ratio": 4, "switch_slot_mm": [24,22], "idlers":len(bearings)})
    return result


def stls(app, model, folder):
    entries = index(model.rootComponent)
    items = {body.name: (BREP.copy(body), XY) for body in entries[GEARS].bRepBodies
             if body.name in (RING, IDLER, PINION, BRIDGE)}
    items[BEZEL] = (BREP.copy(entries[SWITCH].bRepBodies.itemByName(BEZEL)), None)
    temp = app.documents.add(core.DocumentTypes.FusionDesignDocumentType)
    try:
        d = fusion.Design.cast(app.activeProduct)
        d.designType = fusion.DesignTypes.DirectDesignType
        for label, (body, orientation) in items.items():
            if orientation is None:
                m = MATRIX()
                assert m.setToRotation(pi/2,VECTOR(1,0,0),point(0,0,0))
                assert BREP.transform(body,m)
            bounds = body.boundingBox
            origin = MATRIX()
            origin.translation = VECTOR(-bounds.minPoint.x, -bounds.minPoint.y, -bounds.minPoint.z)
            assert BREP.transform(body,origin)
            native = d.rootComponent.bRepBodies.add(body)
            filename = label.split(" | ")[0] + ".stl"
            f = d.exportManager.createSTLExportOptions(native,str(folder/filename))
            f.meshRefinement = fusion.MeshRefinementSettings.MeshRefinementHigh
            f.isBinaryFormat = True
            assert d.exportManager.execute(f)
            assert native.deleteMe()
    finally:
        temp.close(False)


def publish(app, archive_file, kit_dir):
    start = perf_counter()
    file = Path(archive_file)
    kit = Path(kit_dir)
    kit.mkdir(parents=True,exist_ok=True)
    live = app.activeDocument
    assert live.name=="SpinPrinter" and live.dataFile
    active = fusion.Design.cast(app.activeProduct)
    with TemporaryDirectory(prefix=".gear-",dir=file.parent) as folder:
        scratch = Path(folder)
        original = scratch/"seed.f3d"
        exp = active.exportManager
        assert exp.execute(exp.createFusionArchiveExportOptions(str(original)))
        imp = app.importManager
        doc = imp.importToNewDocument(imp.createFusionArchiveImportOptions(str(original)))
        assert doc
        try:
            draft = fusion.Design.cast(app.activeProduct)
            apply(draft,file.parent/"panel_2_spinslicer.png")
            result = verify(draft)
            stls(app,draft,scratch)
        finally:
            doc.close(False)
            live.activate()
        apply(active,file.parent/"panel_2_spinslicer.png")
        assert verify(active)==result
        final = scratch/file.name
        assert exp.execute(exp.createFusionArchiveExportOptions(str(final)))
        assert final.stat().st_size>1_000_000
        final.replace(file)
        for part in scratch.glob("G*.stl"):
            part.replace(kit/part.name)
        assert live.save("Test spur gear set 23/36/92 and rear DC rocker mount")
    return {**result,"seconds":round(perf_counter()-start,2)}
