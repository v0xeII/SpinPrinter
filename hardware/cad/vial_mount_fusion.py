"""Install the Ø30 vial mount in the existing SpinPrinter Fusion document."""

from math import cos, pi, sin
from zipfile import ZipFile

import adsk.core as core
import adsk.fusion as fusion

from build_fusion import BREP, cylinder, join, subtract, taper, translated
from finish_opencal_chamber import DRIVE, GUARD, X, Y, index, measure_overlap
from gear_trial import GEARS, RING
from motor_foundation_fusion import BEAM_X, BEARING, BOLTS, fastener
from printed_foundation_fusion import CROSS_HOLES, PRINTED, STL_NAMES, make_beam
from short_screw_foundation_fusion import HEAD_POCKET, M5_WASHER, SEAT_TOP
from vial_pull import make_pull_tab


CARTRIDGE = "Drop-in cartridge Ø30 mm"
SPINDLE = "Coaxial keyed spindle and detents"


def load_inputs(app, source, step, count=11):
    scratch = app.documents.add(core.DocumentTypes.FusionDesignDocumentType)
    try:
        scratch_design = fusion.Design.cast(app.activeProduct)
        scratch_design.designType = fusion.DesignTypes.DirectDesignType
        root = scratch_design.rootComponent
        importer = app.importManager
        assert importer.importToTarget2(importer.createSTEPImportOptions(str(step)), root)
        bodies = list(root.bRepBodies)
        for occurrence in root.allOccurrences:
            bodies += list(occurrence.bRepBodies)
        assert len(bodies) == count, [(body.name, body.volume) for body in bodies]
        bodies.sort(key=lambda body: body.boundingBox.minPoint.x)
        solids = []
        for i, body in enumerate(bodies):
            solid = BREP.copy(body)
            assert solid.isSolid and solid.lumps.count == 1
            assert BREP.transform(solid, translated(X-i*160, Y, 0))
            solids.append(solid)
        return solids
    finally:
        scratch.close(False)
        source.activate()


def m3(point, direction, length, head_height=2.8):
    x, y, z = point
    dy, dz = direction
    shoulder = (x, y, z)
    tip = (x, y+dy*length, z+dz*length)
    head = (x, y-dy*head_height, z-dz*head_height)
    return join(taper(shoulder, tip, 1.49), taper(head, shoulder, 2.75))


def install(app, step, save=False):
    doc = app.activeDocument
    assert doc.name == "SpinPrinter" and doc.dataFile.isComplete and not doc.isModified
    design = fusion.Design.cast(app.activeProduct)
    e = index(design.rootComponent)
    drive, gear, rotor, cart, beams, bolts = (e[n].component for n in (DRIVE, GEARS, SPINDLE, CARTRIDGE, PRINTED, BOLTS))
    old_f03 = drive.bRepBodies.itemByName(BEARING)
    old_beams = [beams.bRepBodies.itemByName(n) for n in STL_NAMES]
    old_bolts = [b for b in bolts.bRepBodies if b.name.startswith("M4 x 16 | printed beam and nut")]
    old_ring_screws = [b for b in gear.bRepBodies if b.name.startswith("M3 x 7 low-head ring fixing")]
    keep_cart = ("Glass vial wall and bottom", "Resin fill envelope", "Sealed cap interface to measure",
                 "Cap elastomer gasket")
    old_cart = [b for b in cart.bRepBodies if b.isLightBulbOn and b.name not in keep_cart]
    old_rotor = [b for b in rotor.bRepBodies if b.isLightBulbOn]
    replaced = [old_f03, *old_beams, *old_bolts, *old_ring_screws, *old_cart, *old_rotor,
                drive.bRepBodies.itemByName("Stationary bearing housing"),
                drive.bRepBodies.itemByName("Bearing outer race keeper")]
    assert all(replaced) and len(old_bolts) == len(old_ring_screws) == 4
    shell, lid, spindle, fixed, loose, inner, outer, pilot, stem, jaw, cap = load_inputs(app, doc, step)
    base = BREP.copy(old_f03)
    new_beams, m5_screws = [], []
    for x, side in zip(BEAM_X, (-1, 1)):
        beam = make_beam(side, crossplate_m5=True)
        assert BREP.transform(beam, translated(x, 0, 0))
        new_beams.append(beam)
        for y in CROSS_HOLES:
            subtract(base, cylinder(x, y, SEAT_TOP, HEAD_POCKET, 7), cylinder(x, y, 93.9, 5.5, 8.3))
            m5_screws.append(fastener((x, y, SEAT_TOP), (0, 0, -1), 10, M5_WASHER))
    join(base, shell)
    subtract(base, cylinder(X, Y, 100.8, 91.5, 1.201), cylinder(X, Y, 102, 95.2, 22.3))
    assert base.isSolid and base.lumps.count == 1

    parts = [
        (drive, "V01 | F03 and 61815 bearing housing", base, "white"),
        (drive, "V02 | Outer bearing keeper", lid, "white"),
        (rotor, "V03 | M3 keyed spindle", spindle, "aluminum"),
        (rotor, "V04a | Split collar, threaded half", fixed, "aluminum"),
        (rotor, "V04b | Split collar, clearance half", loose, "aluminum"),
        (rotor, "V04c | Inner race spacer 2 mm", inner, "steel"),
        (drive, "V04d | Outer race spacer 2 mm", outer, "steel"),
        (cart, "V05 | Indexed removable pilot", pilot, "aluminum"),
        (cart, "V06 | Keyed cartridge stem", stem, "aluminum"),
        (cart, "V07 | Ø30 fixed jaw and bridge", jaw, "white"),
        (cart, "V08 | Ø30 moving jaw", cap, "white"),
        (cart, "P08 | Flat-print vial pull tab", make_pull_tab(X, Y), "white"),
        *((beams, name, model, "white") for name, model in zip(STL_NAMES, new_beams)),
    ]
    for x in (-22.5, 22.5):
        parts.append((cart, "M3 x 12 | Glass clamp", m3((X+x,Y-8,24.5),(1,0),12), "steel"))
    for x in (-43.2, 43.2):
        parts.append((rotor, "M3 x 12 | Split collar", m3((X+x,Y-5.8,90.3),(1,0),12), "steel"))
    for x in (-38, 40.5):
        parts.append((rotor, "M3 x 5 | Torque key", m3((X+x,Y,138),(0,-1),5), "steel"))
    parts.append((cart, "M3 x 8 | Cartridge lock", m3((X,Y-39.5,142),(0,-1),8), "steel"))
    parts.append((cart, "M3 x 8 | Upper stem", m3((X,Y,139.6),(0,-1),8,2.4), "steel"))
    parts.append((cart, "M3 x 8 | Lower stem", m3((X,Y,43),(0,1),8,2.4), "steel"))
    for x in (-12, 12):
        parts.append((cart, "M3 x 6 | Pull loop", m3((X+x,Y,145),(0,-1),6), "steel"))
    for angle in (-153, -27, 42, 138):
        t = angle*pi/180
        parts.append((drive, "M3 x 8 | Outer bearing keeper", m3((X+53*cos(t),Y+53*sin(t),126),(0,-1),8), "steel"))
    for angle in (45, 135, 225, 315):
        t = angle*pi/180
        parts.append((gear, "M3 x 8 | Low-head G01 screw", m3((X+41.5*cos(t),Y+41.5*sin(t),128.65),
                                                            (0,1), 8, 2.25), "steel"))
    parts += [(bolts,"M5 x 10 | V01 to printed beam", solid, "steel") for solid in m5_screws]

    skip = {b.entityToken for b in replaced}
    stationary = []
    for occ in design.rootComponent.allOccurrences:
        if not occ.isVisible and occ.component.name != GUARD:
            continue
        stationary += [b for b in occ.bRepBodies if b.isLightBulbOn and (b.nativeObject or b).entityToken not in skip]
    clashes = []
    structural = [(name, solid) for _, name, solid, _ in parts if name.startswith(("V", "F04", "P08"))]
    for i, (name, solid) in enumerate(structural):
        for other_name, other in [*((b.name, b) for b in stationary), *structural[:i]]:
            hit = measure_overlap(solid, other)
            if hit > .1:
                clashes.append((name, other_name, round(hit, 3)))
    print("parts", len(parts), "geometry clashes", clashes)
    assert not clashes, clashes
    if not save:
        return

    backup = step.parent / "SpinPrinter-before-vial-mount.f3d"
    exporter = design.exportManager
    assert exporter.execute(exporter.createFusionArchiveExportOptions(str(backup)))
    with ZipFile(backup) as z:
        assert z.testzip() is None
    for old in replaced:
        assert old.deleteMe()
    rotor.name = "V03–V04 | M3 spindle and split collar"
    for component, name, solid, finish in parts:
        body = component.bRepBodies.add(solid)
        body.name = name
        appearance = design.appearances.itemByName(f"SpinPrinter | {finish}")
        if appearance:
            body.appearance = appearance
    assert gear.bRepBodies.itemByName(RING)
    assert doc.save("Complete 30 mm vial mount using M3 and M5")
    print("Saved", doc.name, doc.dataFile.versionNumber)
