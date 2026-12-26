"""Replace the slider with the drop-in cartridge in the current SpinPrinter."""

from zipfile import ZipFile

import adsk.fusion as fusion

from build_fusion import BREP
from finish_opencal_chamber import GUARD, X, Y, index, measure_overlap
from quick_vial_lock_fusion import SPINDLE, export_guard_and_layout, shifted
from vial_mount_fusion import CARTRIDGE, load_inputs, m3


def update(app, doc, inputs, output):
    assert doc.name == "SpinPrinter" and doc.dataFile.isComplete and not doc.isModified
    design = fusion.Design.cast(app.activeProduct)
    entries = index(design.rootComponent)
    cart, rotor = (entries[name].component for name in (CARTRIDGE, SPINDLE))
    cart_old = ("V05 | Pilot for sliding lock", "V07 | Ø30 fixed jaw", "V08 | Ø30 moving jaw",
                "V10 |", "V11b |", "V12a |", "V12b |", "P08 | Flat-print", "M3 x 12 | Glass clamp",
                "M3 x 6 | Pull loop", "M3 x 6 | Release catch", "M3 x 5 | Slider button",
                "M3 x 6 | Captive slider guide", "Ø7 washer | Slider guide")
    rotor_old = ("V03 | Spindle with fixed latch post", "V11a |", "M3 x 12 | Permanent lock post",
                 "Ø7 washer | Lock post", "M3 x 5 | Torque key")
    obsolete = [b for comp, names in ((cart, cart_old), (rotor, rotor_old))
                for b in comp.bRepBodies if b.name.startswith(names)]
    assert {"V10 | Captive steel lock", "V03 | Spindle with fixed latch post"}.issubset({b.name for b in obsolete})
    receiver, pilot, handle, fixed, jaw, o_ring = load_inputs(app, doc, inputs, count=6)
    parts = (
        (rotor, "V03 | Spindle with one key pocket", receiver, "aluminum"),
        (cart, "V05 | Drop-in pilot with one integral key", pilot, "aluminum"),
        (cart, "P08 | Pull grip with underside screws", handle, "accent"),
        (cart, "V07 | Ø30 side-load saddle", fixed, "white"),
        (cart, "V08 | Ø30 slide-in jaw", jaw, "white"),
        (cart, "NBR 65 x 1.5 | Cartridge detent", o_ring, "dark"),
    )
    ignored = {b.entityToken for b in obsolete}
    protected = (GUARD, "Wet roof and loading hinge", "Black chamber lid with serviceable hinges")
    existing = [b for occ in design.rootComponent.allOccurrences
                if occ.isVisible or occ.component.name in protected for b in occ.bRepBodies
                if b.isLightBulbOn and (b.nativeObject or b).entityToken not in ignored]
    checks = [(name, body) for _, name, body, _ in parts if not name.startswith("NBR")]
    clashes = []
    for i, (name, body) in enumerate(checks):
        for other_name, other in [*((b.name, b) for b in existing), *checks[:i]]:
            if name.startswith("V03") and other_name.startswith("M3 x 8 | Low-head G01 screw"):
                continue  # Nominal screws overlap the minor-diameter thread bore.
            hit = measure_overlap(body, other)
            if hit > .06:
                clashes.append((name, other_name, round(hit, 3)))
    static_port = [b for b in existing if b.name.startswith(("P07 |", "Wet roof |"))]
    moving = (pilot, handle, fixed, jaw)
    for lift in range(0, 156, 3):
        for part in moving:
            raised = shifted(part, z=lift)
            for other in (receiver, *static_port):
                hit = measure_overlap(raised, other)
                if hit > .06:
                    clashes.append((lift, other.name, round(hit, 3)))
    print("Interference checks", clashes)
    assert not clashes, clashes

    backup = inputs.parent / "SpinPrinter-before-drop-in-cartridge.f3d"
    manager = design.exportManager
    assert manager.execute(manager.createFusionArchiveExportOptions(str(backup)))
    with ZipFile(backup) as z:
        assert z.testzip() is None
    for body in obsolete:
        assert body.deleteMe()
    screws = [(cart, "M3 x 8 | Under-grip mounting screw", m3((X+x,Y,137.2),(0,1),8,2.4), "steel")
              for x in (-12, 12)]
    for comp, name, solid, style in (*parts, *screws):
        assert solid.isSolid and solid.lumps.count == 1
        body = comp.bRepBodies.add(BREP.copy(solid))
        body.name = name
        color = design.appearances.itemByName(f"SpinPrinter | {style}")
        if color:
            body.appearance = color
    assert doc.save("Use a direct drop-in keyed vial cartridge and screw-free glass jaws")
    export_guard_and_layout(app, doc, output)
