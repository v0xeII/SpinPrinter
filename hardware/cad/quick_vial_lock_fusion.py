"""Update the current SpinPrinter assembly through its existing Fusion design."""

from math import pi
from zipfile import ZipFile

import adsk.core as core
import adsk.fusion as fusion

from build_fusion import BREP, annulus, join, translated
from finish_opencal_chamber import DRIVE, GUARD, X, Y, index, measure_overlap
from gear_trial import GEARS
from motor_foundation_fusion import BOLTS, rotated
from vial_mount_fusion import CARTRIDGE, load_inputs, m3


TRAVEL = 6.2
LOCK_STUD_Y = -39.5
GUIDES = ((-10, -35.4), (8.2, -35.4))
PAWL_MOUNT = (-14, -26.6)
THUMB = (-4.2, -31.8)
SPINDLE = "V03–V04 | M3 spindle and split collar"


def shifted(body, x=0, y=0, z=0):
    result = BREP.copy(body)
    assert BREP.transform(result, translated(x, y, z))
    return result


def upload(app, source, step, save=False):
    assert source.name == "SpinPrinter" and source.dataFile.isComplete and not source.isModified
    design = fusion.Design.cast(app.activeProduct)
    entries = index(design.rootComponent)
    cartridge, rotor = (entries[name].component for name in (CARTRIDGE, SPINDLE))
    obsolete = [cartridge.bRepBodies.itemByName(name) for name in
                ("V05 | Indexed removable pilot", "M3 x 8 | Cartridge lock")]
    obsolete.append(rotor.bRepBodies.itemByName("V03 | M3 keyed spindle"))
    assert all(obsolete)
    new_spindle, pilot, plate, latch, button, long, small_l, small_r = load_inputs(app, source, step, count=8)
    parts = (
        (rotor, "V03 | Spindle with fixed latch post", new_spindle, "aluminum"),
        (cartridge, "V05 | Pilot for sliding lock", pilot, "aluminum"),
        (cartridge, "V10 | Captive steel lock", plate, "steel"),
        (rotor, "V11a | Lock post sleeve", long, "steel"),
        (cartridge, "V11b | Left slide guide sleeve", small_l, "steel"),
        (cartridge, "V11b | Right slide guide sleeve", small_r, "steel"),
        (cartridge, "V12a | Flexible release catch", latch, "white"),
        (cartridge, "V12b | Sliding lock button", button, "accent"),
    )
    post_y = Y+LOCK_STUD_Y
    screws = [
        (rotor, "M3 x 12 | Permanent lock post", m3((X,post_y,145.05),(0,-1),12,3), "steel"),
        (rotor, "Ø7 washer | Lock post", annulus(X,post_y,144.55,7,3.2,.5), "steel"),
        (cartridge, "M3 x 6 | Release catch", m3((X+PAWL_MOUNT[0],Y+PAWL_MOUNT[1],144.4),(0,-1),6), "steel"),
        (cartridge, "M3 x 5 | Slider button", m3((X+THUMB[0]+TRAVEL,Y+THUMB[1],147.15),(0,-1),5), "steel"),
    ]
    for dx, dy in GUIDES:
        screws.append((cartridge, "M3 x 6 | Captive slider guide", m3((X+dx,Y+dy,144.75),(0,-1),6,3), "steel"))
        screws.append((cartridge, "Ø7 washer | Slider guide", annulus(X+dx,Y+dy,144.25,7,3.2,.5), "steel"))

    ignored = {body.entityToken for body in obsolete}
    keep_hidden = (GUARD, "Wet roof and loading hinge", "Black chamber lid with serviceable hinges")
    existing = [b for occ in design.rootComponent.allOccurrences
                if occ.isVisible or occ.component.name in keep_hidden for b in occ.bRepBodies
                if b.isLightBulbOn and (b.nativeObject or b).entityToken not in ignored]
    checks = [(name, body) for _, name, body, _ in parts]
    clashes = []
    for i, (name, body) in enumerate(checks):
        for other_name, other in [*((b.name, b) for b in existing), *checks[:i]]:
            if name.startswith("V03") and other_name.startswith(("M3 x 5 | Torque key", "M3 x 8 | Low-head G01 screw")):
                continue  # Nominal screws overlap the minor-diameter bore of the modeled thread.
            if name.startswith("V05") and other_name.startswith("M3 x 6 | Pull loop"):
                continue
            volume = measure_overlap(body, other)
            if volume > .06:
                clashes.append((name, other_name, round(volume, 3)))
    port = [b for b in existing if any(key in b.name for key in ("Ø92 cartridge port", "loading port", "Wet roof"))]
    for name, body in [("V10 open", shifted(plate, x=-TRAVEL)), ("V12b open", shifted(button, x=-TRAVEL))]:
        for other in port:
            volume = measure_overlap(body, other)
            if volume > .06:
                clashes.append((name, other.name, round(volume, 3)))
    print("Closed and open positions:", clashes)
    assert not clashes, clashes
    if not save:
        return

    backup = step.parent / "SpinPrinter-before-sliding-lock.f3d"
    export_manager = design.exportManager
    assert export_manager.execute(export_manager.createFusionArchiveExportOptions(str(backup)))
    with ZipFile(backup) as z:
        assert z.testzip() is None
    for old in obsolete:
        assert old.deleteMe()
    for component, name, solid, finish in (*parts, *screws):
        added = component.bRepBodies.add(solid)
        added.name = name
        appearance = design.appearances.itemByName(f"SpinPrinter | {finish}")
        if appearance:
            added.appearance = appearance
    assert source.save("Fit the 30 mm vial cartridge with a captive sliding lock")


def export_guard_and_layout(app, source, output):
    design = fusion.Design.cast(app.activeProduct)
    entries = index(design.rootComponent)
    guard, gear, drive, cart, rotor, bolts = (entries[name] for name in (GUARD, GEARS, DRIVE, CARTRIDGE, SPINDLE, BOLTS))
    roof = guard.bRepBodies.itemByName("P07 | Full chamber roof and gear skirt")
    shell = roof or guard.bRepBodies.itemByName("P07 | One-piece gear guard and Ø92 light baffle")
    if not shell:
        split_shell = guard.bRepBodies.itemByName("Matte white PLA belt cover with Ø92 cartridge port")
        baffle = guard.bRepBodies.itemByName("Matte black light baffle at the loading port")
        shape = join(BREP.copy(split_shell), BREP.copy(baffle))
        assert shape.isSolid and shape.lumps.count == 1
        shell = guard.component.bRepBodies.add(shape)
        shell.name = "P07 | One-piece gear guard and Ø92 light baffle"
        shell.appearance = split_shell.appearance
        assert (split_shell.nativeObject or split_shell).deleteMe()
        assert (baffle.nativeObject or baffle).deleteMe()
        assert source.save("Integrate the loading-port baffle into the gear guard")
    post = guard.bRepBodies.itemByName("Steel cover standoff M3 | 42.5 mm")
    assert shell and (roof or post or guard.bRepBodies.itemByName("P07b-1"))
    bodies = []
    for occ in entries.values():
        hatch = occ.component.name == "P07C | Люк колбы"
        if hatch or occ in (gear, drive, cart, rotor, bolts, guard) or occ.component.name.startswith((
              "F01", "F02", "F04", "Open-bore rotor", "Motor face fasteners", "Glass vat and")):
            for body in occ.bRepBodies:
                if body.isLightBulbOn and not body.name.startswith(("HARZ immersion liquid", "Resin fill")):
                    bodies.append((body.name, BREP.copy(body), body.appearance, hatch or occ == guard))

    temp = app.documents.add(core.DocumentTypes.FusionDesignDocumentType)
    try:
        export_design = fusion.Design.cast(app.activeProduct)
        export_design.designType = fusion.DesignTypes.DirectDesignType
        root = export_design.rootComponent
        mgr = export_design.exportManager
        output.mkdir(parents=True, exist_ok=True)
        individual = [] if roof else [("P07-gear-guard", rotated(BREP.copy(shell), pi, (1, 0, 0)))]
        if post:
            individual.append(("P07c-M3-standoff-reference", BREP.copy(post)))
        for name, solid in individual:
            corner = solid.boundingBox.minPoint
            native = root.bRepBodies.add(shifted(solid, *(-10*v for v in corner.asArray())))
            native.name = name
            if name.endswith("reference"):
                assert mgr.execute(mgr.createSTEPExportOptions(str(output / f"{name}.step")))
            else:
                opts = mgr.createSTLExportOptions(native, str(output / f"{name}.stl"))
                opts.meshRefinement = fusion.MeshRefinementSettings.MeshRefinementHigh
                assert mgr.execute(opts)
            assert native.deleteMe()
        casing = root.occurrences.addNewComponent(core.Matrix3D.create())
        casing.component.name = "Gear guard and hardware"
        for name, solid, appearance, guarded in bodies:
            target = casing.component if guarded else root
            native = target.bRepBodies.add(shifted(solid, -X, -Y, 50))
            native.name = name
            if appearance:
                native.appearance = (export_design.appearances.itemByName(appearance.name)
                                     or export_design.appearances.addByCopy(appearance, appearance.name))
        assert mgr.execute(mgr.createSTEPExportOptions(str(output / "SpinPrinter-vial-drive-layout.step")))
        print("Exported", len(bodies), "component bodies, gear guard and standoff")
    finally:
        temp.close(False)
        source.activate()
