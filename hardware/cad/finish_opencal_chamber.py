"""Fit the drop-in drive and white chamber trim to the current Fusion archive."""

from math import asin, degrees, radians
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import adsk.core as core
import adsk.fusion as fusion

from adapt_opencal_fusion import AXIS, signature
from build_fusion import (
    Assembly, BREP, MATRIX, VECTOR, XY, XZ, annulus, box, camera, cylinder,
    drive_dimensions, join, plate, point, subtract, taper, translated,
)
from refine_opencal_assembly import PANELS, add_screw, verify_service_motion
from vial_pull import BODY_NAME, SCREW_OFFSET, make_pull_tab


TITLE = "SpinPrinter | finished print chamber"
DRIVE = "04 | Top-load belt drive"
ROTOR = "Open-bore rotor and axial retention"
CARTRIDGES = "Top-loading glass cartridges"
TRIM = "03 | White PLA chamber trim"
GUARD = "P07 | Removable chamber roof"
FASCIA = "White front chamber surround"
HATCH = "SpinPrinter | top loading hatch"
X, Y = AXIS


def index(root):
    return {o.component.name: o for o in root.allOccurrences}


def replace_body(a, body, name, shape, finish=None):
    # This imported design is direct. Add the replacement in the same local
    # coordinate system, then disable the archived source body.
    location = body.assemblyContext
    if location:
        to_local = location.transform2.copy()
        assert to_local.invert() and BREP.transform(shape, to_local)
    native = body.nativeObject or body
    result = native.parentComponent.bRepBodies.add(shape)
    assert result
    result.name = name
    result.appearance = a.pigment(finish) if finish else native.appearance
    native.isLightBulbOn = False
    return result


def driver(a, entries):
    rotor = entries[ROTOR]
    group = "Coaxial keyed spindle and detents"
    a.group(group)
    for b in rotor.component.bRepBodies:
        if not b.name.startswith("61815 bearing"):
            b.isLightBulbOn = False

    solid = join(annulus(X, Y, 86.85, 75, 68, 45.15),
                 annulus(X, Y, 124, 81, 68, 2),
                 annulus(X, Y, 126, 91.67, 68, 6),
                 annulus(X, Y, 132, 100, 68, 6))
    subtract(solid, taper((X, Y, 136.8), (X, Y, 138.2), 34, 35.4),
             annulus(X, Y, 91.35, 76, 72, 2.65))
    for side, diameter in ((-1, 4), (1, 5)):
        x = X + side * 39
        subtract(solid, cylinder(x, Y, 132, diameter + 0.18, 6.5),
                 taper((x, Y, 136.5), (x, Y, 138.2), (diameter + 0.18) / 2, (diameter + 3.1) / 2))
    for side in (-1, 1):
        # Ganter GN 615-M5, L=12, ball 3, travel 0.9. Nominal working
        # compression on the pilot is 0.55 mm at the specified set depth.
        subtract(solid, taper((X, Y + side * 32, 135.25), (X, Y + side * 51, 135.25), 2.1))
        a.add(group, "GN 615-M5 x 12 spring plunger envelope",
              taper((X, Y + side * 36.05, 135.25), (X, Y + side * 48.05, 135.25), 2.1), "steel")
        a.add(group, "3 mm sprung detent ball",
              BREP.createSphere(point(X, Y + side * 34.55, 135.25), 0.15), "steel")
    a.add(group, "75 mm spindle and keyed seat | 144T pitch envelope", solid, "aluminum")
    spaced = annulus(X, Y, 94, 81, 75.15, 8)
    clip = annulus(X, Y, 91.5, 86, 72.05, 2.5)
    for dy in (-8, 8):
        join(clip, cylinder(X + 40.1, Y + dy, 91.5, 10, 2.5))
        subtract(clip, cylinder(X + 40.1, Y + dy, 91, 3, 4))
    subtract(clip, box(X + 32, Y - 3, 91, 17, 6, 4))
    a.add(group, "Ø81 tubular spacer to lower bearing inner race", spaced, "steel")
    a.add(group, "DIN 471-75 external retaining ring | groove Ø72 x 2.65", clip, "steel")
    a.add(group, "Pink unique index at the 5 mm pin", box(X + 46.5, Y - 1, 138, 2.3, 2, 0.3), "accent")

    for diameter in (30, 60):
        name = f"Drop-in cartridge Ø{diameter} mm"
        old = entries[name]
        a.groups[name] = old.nativeObject or old
        for body in old.component.bRepBodies:
            if body.name.startswith(("Self-centering pilot", "Cartridge alignment", "Positive torque", "Mini finger")):
                body.isLightBulbOn = False
        profile = join(
            taper((X, Y, 130), (X, Y, 132.2), 31.9, 33.6),
            cylinder(X, Y, 132.1, 67.2, 1.9),
            taper((X, Y, 133.95), (X, Y, 134.7), 33.6, 32.75),
            cylinder(X, Y, 134.65, 65.5, 1.2),
            taper((X, Y, 135.8), (X, Y, 136.55), 32.75, 33.6),
            cylinder(X, Y, 136.5, 67.2, 0.42),
            taper((X, Y, 136.9), (X, Y, 137.0), 33.55, 34.125),
            taper((X, Y, 136.99), (X, Y, 138.02), 34.115, 35.145),
            cylinder(X, Y, 138, 88, 4),
        )
        for side, pin in ((-1, 4), (1, 5)):
            center = X + side * 39
            subtract(profile, cylinder(center, Y, 137, pin, 6))
            a.add(name, f"Steel dowel Ø{pin} x 8 | single indexed orientation",
                  join(taper((center, Y, 134), (center, Y, 134.5), pin / 2 - 0.35, pin / 2),
                       cylinder(center, Y, 134.45, pin, 7.55)), "steel")
        # A 12 mm stem continues into the blind socket in the metal pilot.
        subtract(profile, cylinder(X, Y, 128, 12.15, 13))
        existing_stem = old.bRepBodies.itemByName("Rigid 12 mm cartridge stem")
        stem_bottom = existing_stem.boundingBox.minPoint.z * 10
        subtract(profile, taper((X - 35, Y, 132.6), (X + 10, Y, 132.6), 1.5))
        stem = subtract(cylinder(X, Y, stem_bottom, 12, 141 - stem_bottom),
                        taper((X - 7, Y, 132.6), (X + 7, Y, 132.6), 1.5))
        replace_body(a, existing_stem, "Ø12 stem with pinned top spigot", stem, "aluminum")
        # Blind from one radial side, so the pin cannot reach the running bore.
        a.add(name, "Ø3 x 40 steel cross-pin retaining the stem",
              taper((X - 31, Y, 132.6), (X + 9, Y, 132.6), 1.5), "steel")
        a.add(name, "Turned pilot with axial detent groove and dowel bores", profile, "aluminum")
        handle = make_pull_tab(X, Y)
        for off in (-SCREW_OFFSET, SCREW_OFFSET):
            subtract(profile, cylinder(X + off, Y, 139.5, 2.5, 3))
            add_screw(a, name, "M3 x 5 low-profile grip screw",
                      (X + off, Y, 145), (X + off, Y, 140), 3, 2.8, 2)
        a.add(name, BODY_NAME, handle, "accent")
        a.add(name, "Pink index line above the large dowel", box(X + 38, Y - 1.7, 142, 3, 3.4, 0.35), "accent")


def belt_guard(a, entries):
    a.group(TRIM)
    a.group(GUARD, TRIM)
    shell = subtract(plate((X, 31, 136.25), 118, 176, 21.5, XY, 11),
                     plate((X, 31, 132), 111, 169, 25, XY, 9),
                     cylinder(X, Y, 128, 92, 24))
    cross = entries[DRIVE].bRepBodies.itemByName("Bearing cross plate")
    support = BREP.copy(cross)
    for dx in (-54, 54):
        for dy in (-51, 52):
            x, y = X + dx, Y + dy
            # A compact steel standoff supports the cover without loading the PLA.
            post = subtract(cylinder(x, y, 102, 7, 42.5), cylinder(x, y, 101, 2.5, 45))
            a.add(GUARD, "Steel cover standoff M3 | 42.5 mm", post, "steel")
            boss = subtract(cylinder(x, y, 142.5, 8, 4.5),
                            cylinder(x, y, 141.5, 3.5, 6.5))
            join(shell, boss)
            subtract(shell, cylinder(x, y, 141.5, 3.5, 6.5))
            subtract(support, cylinder(x, y, 99, 2.5, 4))
            add_screw(a, GUARD, "M3 x 6 belt-cover screw", (x, y, 147),
                      (x, y, 141), 3, 2.8, 1.8)
    replace_body(a, cross, "Bearing bridge | four M3 belt-cover seats", support)
    a.add(GUARD, "Matte white PLA belt cover with Ø92 cartridge port", shell, "white")
    ring = annulus(X, Y, 143.5, 105, 92, 1)
    a.add(GUARD, "Matte black light baffle at the loading port", ring, "dark")

    drive = entries[DRIVE]
    group = "Motor face fasteners"
    a.group(group)
    _, _, center = drive_dimensions()
    motor = drive.bRepBodies.itemByName("Stationary 42 mm NEMA17")
    metal = BREP.copy(motor)
    for dx in (-15.5, 15.5):
        for dy in (-15.5, 15.5):
            x, y = X + dx, Y + center + dy
            subtract(metal, cylinder(x, y, 105, 2.5, 5))
            add_screw(a, group, "M3 x 8 motor screw in tension slot", (x, y, 114.5),
                      (x, y, 106.5), 3, 2.75, 2.4)
    replace_body(a, motor, "NEMA17 | four M3 face threads", metal)


def print_fascia(a, entries):
    a.group(FASCIA, TRIM)
    outer = plate((X, -93, -5.5), 178, 180, 3, XZ, 9)
    subtract(outer, plate((X, -93, 5), 138, 142, 6, XZ, 8))
    # Four short returns stiffen the surround without entering the light path.
    for side in (-1, 1):
        x = X + side * 82
        join(outer, box(x - 2, -92, -81, 4, 14, 148))
    # The lower attachments use the original front base plate. The upper ones
    # use the underside of the existing bridge rails at the same optical datum.
    base_occ = entries["Front Base Plate | two M4 bath rail threads"]
    base = base_occ.bRepBodies.item(0)
    base_shape = BREP.copy(base)
    for side, rail_name in ((-1, "Left upper bridge rail"), (1, "Right upper bridge rail")):
        top_x = X + side * 58
        bottom_x = X + side * 75
        upper = join(box(top_x - 6, -91.5, 74, 12, 3, 16),
                     box(top_x - 6, -91.5, 87, 12, 14, 3))
        lower = join(box(bottom_x - 5, -91.5, -112, 10, 3, 34),
                     box(bottom_x - 5, -91.5, -112, 10, 15, 3))
        rail = entries[DRIVE].bRepBodies.itemByName(rail_name)
        rail_shape = BREP.copy(rail)
        subtract(rail_shape, cylinder(top_x, -82, 89, 2.5, 7))
        replace_body(a, rail, rail_name + " | M3 fascia bracket seat", rail_shape)
        subtract(upper, cylinder(top_x, -82, 86, 3.3, 5))
        add_screw(a, FASCIA, "M3 x 6 upper fascia bracket bolt", (top_x, -82, 87),
                  (top_x, -82, 93), 3, 2.8, 2)
        subtract(lower, cylinder(bottom_x, -82, -113, 3.3, 5))
        subtract(base_shape, cylinder(bottom_x, -82, -119, 2.5, 8))
        add_screw(a, FASCIA, "M3 x 8 lower fascia bracket bolt", (bottom_x, -82, -109),
                  (bottom_x, -82, -117), 3, 2.8, 2)
        for x, z, holder in ((top_x, 78, upper), (bottom_x, -85, lower)):
            subtract(outer, taper((x, -96, z), (x, -87, z), 1.7))
            subtract(holder, taper((x, -95, z), (x, -87, z), 1.25))
            add_screw(a, FASCIA, "M3 x 6 front-access surround screw", (x, -94.5, z),
                      (x, -88.5, z), 3, 2.8, 2)
        a.add(FASCIA, "Upper angle on aluminium bridge", upper, "aluminum")
        a.add(FASCIA, "Lower angle on the OpenCAL base", lower, "aluminum")
    replace_body(a, base, "Original front base | bath rails and two fascia holes", base_shape)
    a.add(FASCIA, "White PLA chamber face with removable bath opening", outer, "white")
    valance = plate((X, -94.85, -76), 72, 3.2, 0.7, XZ, 1)
    a.add(FASCIA, "SpinPrinter pink trim below service opening", valance, "accent")


def update(app, archive_path):
    source = Path(archive_path)
    importer = app.importManager
    doc = importer.importToNewDocument(importer.createFusionArchiveImportOptions(str(source)))
    assert doc
    doc.name = TITLE
    design = fusion.Design.cast(app.activeProduct)
    a = Assembly(design)
    entries = index(a.root)
    for key in ("steel", "aluminum", "dark", "accent"):
        a.materials[key] = design.appearances.itemByName(f"SpinPrinter | {key}")
    appearance = design.appearances.itemByName("White PLA | satin")
    if not appearance:
        appearance = design.appearances.add("White PLA | satin")
        appearance.color = core.Color.create(242, 242, 238, 255)
    a.materials["white"] = appearance
    protected = [entries[name] for name in ("Projector Shroud", "Col Lens", "XYZ Stage")]
    before = [signature(occ, True) for occ in protected]

    driver(a, entries)
    belt_guard(a, entries)
    print_fascia(a, entries)
    hatch = entries[HATCH].component.bRepBodies.itemByName("Opaque overlap hatch")
    hatch.appearance = appearance
    assert [signature(occ, True) for occ in protected] == before
    return doc


def measure_overlap(lhs, rhs):
    a, b = lhs.boundingBox, rhs.boundingBox
    for i in range(3):
        if a.maxPoint.asArray()[i] <= b.minPoint.asArray()[i] + 1e-6:
            return 0
        if b.maxPoint.asArray()[i] <= a.minPoint.asArray()[i] + 1e-6:
            return 0
    result = BREP.copy(lhs)
    if BREP.booleanOperation(result, rhs, fusion.BooleanTypes.IntersectionBooleanType) and result.faces.count:
        return result.volume * 1000
    return 0


def verify(root):
    entries = index(root)
    assert entries[TRIM].isVisible and entries[GUARD].isVisible
    carrier = entries["Coaxial keyed spindle and detents"]
    spindle = BREP.copy(carrier.bRepBodies.itemByName("75 mm spindle and keyed seat | 144T pitch envelope"))
    balls = [BREP.copy(b) for b in carrier.bRepBodies if b.name.startswith("3 mm sprung")]
    assert len(balls) == 2
    guard = entries[GUARD]
    stationary = [BREP.copy(b) for b in guard.bRepBodies]
    guard_shell = guard.bRepBodies.itemByName("Matte white PLA belt cover with Ø92 cartridge port")
    motor_drive = entries[DRIVE]
    for b in motor_drive.bRepBodies:
        if b.isLightBulbOn and b.name.startswith(("GT2 ", "36T ", "Stationary bearing", "Bearing outer", "Motor pulley")):
            assert measure_overlap(BREP.copy(guard_shell), BREP.copy(b)) < 0.1, b.name

    # Check one complete revolution with the rotor and engaged cartridge
    # sharing the same angle. Then lift the cartridge straight up.
    for diameter in (30, 60):
        occ = entries[f"Drop-in cartridge Ø{diameter} mm"]
        bodies = [(b.name, BREP.copy(b)) for b in occ.bRepBodies
                  if b.isLightBulbOn and not b.name.startswith(("Cap elastomer", "Resin fill"))]
        pins = [(name, solid) for name, solid in bodies if name.startswith("Steel dowel")]
        assert len(pins) == 2
        for name, b in bodies:
            assert measure_overlap(b, spindle) < 0.1, (diameter, name, "seated in spindle", measure_overlap(b, spindle))
            for ball in balls:
                assert measure_overlap(b, ball) < 0.1, (diameter, name, "detent", measure_overlap(b, ball))
        for angle in range(0, 360, 30):
            turn = MATRIX()
            turn.setToRotation(radians(angle), VECTOR(0, 0, 1), point(X, Y, 0))
            for name, body in [("spindle", spindle)] + bodies:
                rotated = BREP.copy(body)
                assert BREP.transform(rotated, turn)
                for fixed in stationary:
                    assert measure_overlap(rotated, fixed) < 0.1, (diameter, name, angle, "belt guard")
        for dz in (0, 1, 2, 3, 4, 5, 8, 14, 25, 42, 58, 80, 105, 125, 155, 185, 200):
            for name, body in bodies:
                moving = BREP.copy(body)
                assert BREP.transform(moving, translated(z=dz))
                for fixed in [spindle] + stationary:
                    assert measure_overlap(moving, fixed) < 0.1, (diameter, name, dz, "vertical lift")
        assert occ.bRepBodies.itemByName("Glass vial wall and bottom").boundingBox.minPoint.z * 10 + 200 > 151.175

    result = verify_service_motion(root)
    large, small, center = drive_dimensions()
    result.update({
        "vials_mm": [30, 60],
        "rotations_per_vial": 12,
        "vertical_positions_per_vial": 17,
        "drive_center_mm": round(center, 2),
        "small_pulley_wrap_deg": round(180 - 2 * degrees(asin((large - small) / center)), 1),
        "detent_compression_mm": round(33.6 - (34.55 - 1.5), 2),
    })
    return result


def render_chamber(app, path):
    model = fusion.Design.cast(app.activeProduct)
    entries = index(model.rootComponent)
    # Open the front service area for the preview, leaving the drive guard
    # and actual frame around the wet bay visible.
    opened = [entries[name] for name in ("Door Assembly <1>", "Original left plate | smooth",
                                        "Wet roof and loading hinge", HATCH)]
    old_state = [o.isLightBulbOn for o in opened]
    try:
        for occurrence in opened:
            occurrence.isLightBulbOn = False
        viewport = app.activeViewport
        viewport.visualStyle = core.VisualStyles.ShadedVisualStyle
        view = viewport.camera
        view.isSmoothTransition = False
        view.cameraType = core.CameraTypes.OrthographicCameraType
        view.eye = point(-345, -760, 327)
        view.target = point(-215, -10, 35)
        view.upVector = VECTOR(0, 0, 1)
        view.isFitView = False
        assert view.setExtents(41.4, 34.5)
        viewport.camera = view
        viewport.refresh()
        import adsk
        adsk.doEvents()
        assert viewport.saveAsImageFile(str(path), 1440, 1200)
    finally:
        for occurrence, visible in zip(opened, old_state):
            occurrence.isLightBulbOn = visible


def publish(app, archive_path):
    start = perf_counter()
    archive = Path(archive_path)
    assert archive.is_file()
    working = app.activeDocument
    assert working.name == TITLE
    exporter = fusion.Design.cast(app.activeProduct).exportManager
    importer = app.importManager
    with TemporaryDirectory(prefix=".opencal-", dir=archive.parent) as private:
        folder = Path(private)
        stage = folder / archive.name
        assert exporter.execute(exporter.createFusionArchiveExportOptions(str(stage)))
        opened = importer.importToNewDocument(importer.createFusionArchiveImportOptions(str(stage)))
        assert opened
        try:
            model = fusion.Design.cast(app.activeProduct)
            result = verify(model.rootComponent)
            app.userInterface.activeSelections.clear()
            render_chamber(app, folder / "SpinPrinter-chamber.png")
            camera(app, (440, 1120, 375), (0, 1, 0), 1920, 1200, folder / "SpinPrinter-concept-rear.png")
            camera(app, (650, -900, 565), (0, 1, 0), 1920, 1200, folder / "SpinPrinter-concept-front.png")
        finally:
            opened.close(False)
            working.activate()
        assert stage.stat().st_size > 100000
        stage.replace(archive)
        for name in ("SpinPrinter-chamber.png", "SpinPrinter-concept-rear.png", "SpinPrinter-concept-front.png"):
            (folder / name).replace(archive.parent / name)
    result["reopen_check_and_export_seconds"] = round(perf_counter() - start, 2)
    return result
