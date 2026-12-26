"""Clean the live assembly, prepare print bodies and retain measured interfaces."""

import json
from math import asin, dist, pi, radians, sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import adsk.core as core
import adsk.fusion as fusion

from build_fusion import Assembly, BREP, MATRIX, VECTOR, XY, box, box_center, camera, cylinder, join, plate, point, subtract, taper
from finish_opencal_chamber import FASCIA, GUARD, HATCH, X, Y, index, measure_overlap, replace_body
from refine_opencal_assembly import ACCESS, FRONT, PANELS, RIGHT, TRAY, add_screw, verify_service_motion
from revise_opencal_panels import MATTE_GRAPHITE, decal, outer_face
from vial_pull import BODY_NAME as PULL_TAB


TITLE = "SpinPrinter | manufacturing review"
MACRO = "Printed chamber and service hardware"
CONSOLE = "Console | GMT024-08-SPI8P v1.3"
LID = "Black chamber lid with serviceable hinges"
FLOOR = "Smooth cover for former bottom LED bay"
CLIP = "Plain magnetic panel clip"
WIRING = "Low-voltage harness | routes and service slack"


ROUTES = {
    "J1 | Pi USB to front ESP32": [(257, 134, 107), (257, 142, 107), (257, 140, 89),
                                  (251, 121, 89), (248, 95, 93), (248, -104, 93),
                                  (242, -116, 110), (194, -126, 132), (151, -145, 155), (145, -166, 160)],
    "J2 | Pi HDMI to projector service exit": [(225, 85, 103), (211, 85, 103), (198, 88, 83),
                                               (198, 91, 45), (218, 89, 34)],
    "J3 | Pi 5 V feed from dry DC tray": [(225, 55, 102), (207, 53, 103), (195, 88, 100),
                                         (134, 112, 104), (126, 112, 87), (126, 112, -90), (80, 98, -94)],
    "J4 | motor phase pairs on rear upper profile": [(-231, 107, 82), (-249, 115, 82), (-253, 115, 103),
                                                   (103, 115, 110), (106, 115, -86), (109, -102, -86),
                                                   (85, -111, -96)],
    "J5 | console STEP DIR EN harness": [(148, -164, 155), (164, -143, 133), (133, -120, 112), (109, -118, 93),
                                         (109, -118, -72), (86, -115, -91)],
}


def graphic_update(a, entries, folder):
    front = entries[FRONT]
    right = entries[RIGHT]
    for o, axis, surface, origin, pixels, size, tangent, norm in (
        (front, 1, -146.675, (107.5, -146.675, 45), "panel_front_spinprinter.png",
         (400, 77), (1, 0, 0), (0, -1, 0)),
        (right, 0, 328.175, (328.175, 1.5, 47.175), "panel_right_spinprinter.png",
         (138, 27), (0, 1, 0), (1, 0, 0)),
    ):
        for old in tuple(o.component.decals):
            assert old.deleteMe()
        decal(o.component, outer_face(o.component.bRepBodies.item(0), axis, surface), folder / pixels,
              origin, *size, tangent, norm)
    stock_treatment = entries["SpinPrinter | custom treatment on original side panels"]
    stock_treatment.isLightBulbOn = False
    clip = entries["Magnet holder"].component
    plain = BREP.copy(clip.bRepBodies.item(0))
    functional_face = outer_face(plain, 2, 4.5).loops.count
    join(plain, box(4.8, -5.95, 0, 15, 11.9, 1.12))
    assert outer_face(plain, 2, 0).loops.count == 1
    assert outer_face(plain, 2, 4.5).loops.count == functional_face
    result = replace_body(a, clip.bRepBodies.item(0), "Smooth clip | preserved lugs and magnet pocket", plain, "graphite")
    clip.name = CLIP
    return result


def chamber(a, entries):
    assert entries[FASCIA].nativeObject.deleteMe()
    for name in ("Left upper bridge rail", "Right upper bridge rail"):
        d = entries["04 | Top-load belt drive"].component.bRepBodies
        d.itemByName(name).isLightBulbOn = True
        d.itemByName(name + " | M3 fascia bracket seat").isLightBulbOn = False
    base = entries["Front Base Plate | two M4 bath rail threads"].component.bRepBodies
    base.itemByName("Front Base Plate | original interface and two M4 tap drills").isLightBulbOn = True
    base.itemByName("Original front base | bath rails and two fascia holes").isLightBulbOn = False
    entries["LED"].isLightBulbOn = False
    a.group(FLOOR, MACRO)
    floor = cylinder(X, Y, -117.1, 86, 3.5)
    original = entries["Mid Base Plate"].bRepBodies.item(0)
    for fx, fy in ((-28.806, -50.053), (57.75, 0.079), (-28.944, 49.973)):
        distance = sqrt(fx * fx + fy * fy)
        u = (fx / distance, fy / distance, 0)
        v = (-u[1], u[0], 0)
        join(floor, box_center((X + fx / 2, Y + fy / 2, -115.35), (distance, 13, 3.5), u, v),
             cylinder(X + fx, Y + fy, -117.1, 13, 3.5))
        subtract(floor, cylinder(X + fx, Y + fy, -118, 4.3, 6))
        add_screw(a, FLOOR, "M4 x 10 bottom insert screw", (X + fx, Y + fy, -113.6),
                  (X + fx, Y + fy, -123.6), 4, 3.8, 2.6)
    insert = a.add(FLOOR, "Blank cover | three existing M4 locations", floor, "graphite")
    overlap = measure_overlap(BREP.copy(insert), BREP.copy(original))
    assert overlap < 0.1, overlap
    return insert


def hinge(a, entries):
    roof = entries["Wet roof and loading hinge"]
    old = entries[HATCH]
    original = roof.bRepBodies.itemByName("Original Top Vial Panel | enlarged cartridge opening")
    roof_plate = BREP.copy(original)
    old.isLightBulbOn = False
    for b in roof.component.bRepBodies:
        if b.name.startswith("Hatch hinge"):
            b.isLightBulbOn = False
    a.groups[PANELS] = entries[PANELS]
    a.group(LID, PANELS)
    lid = BREP.copy(old.bRepBodies.itemByName("Opaque overlap hatch"))
    join(lid, plate((X, Y - 63.1, 165.5), 30, 13, 4, XY, 3))
    pin_y, pin_z = 66.5, 156.3
    for dx in (-40, 40):
        cx = X + dx
        knuckle = taper((cx - 7, pin_y, pin_z), (cx + 7, pin_y, pin_z), 4.6)
        cut = taper((cx - 20, pin_y, pin_z), (cx + 20, pin_y, pin_z), 2.12)
        join(lid, knuckle)
        subtract(lid, cut)
        for offset in (-16.7, 7.35):
            subtract(lid, box(cx + offset, 59.5, 150, 9.35, 15, 21))
        bracket = box(cx - 16, 66, 151.175, 32, 16, 3)
        for sign in (-1, 1):
            side = sorted((cx + sign * 8, cx + sign * 16))
            join(bracket, taper((side[0], pin_y, pin_z), (side[1], pin_y, pin_z), 4.6))
            sx = cx + sign * 11
            subtract(bracket, cylinder(sx, 77, 150, 3.3, 5))
            subtract(roof_plate, cylinder(sx, 77, 147, 3.3, 6))
            add_screw(a, LID, "M3 x 10 fixed hinge screw with M3 nut",
                      (sx, 77, 154.175), (sx, 77, 144.175), 3, 2.75, 1.8)
        subtract(bracket, cut)
        # Give the moving barrel 0.45 mm radial clearance above the bridge.
        subtract(bracket, taper((cx - 7.75, pin_y, pin_z), (cx + 7.75, pin_y, pin_z), 5.05))
        a.add(LID, "Fixed fork hinge | two M3 screws", bracket, "graphite")
        a.add(LID, "Steel hinge pin Ø4 x 32", taper((cx - 16, pin_y, pin_z),
                                                   (cx + 16, pin_y, pin_z), 2), "steel")
    replace_body(a, original, "Wet roof | four Ø3.3 hinge fixings", roof_plate, "graphite")
    return a.add(LID, "Black PLA shell | integral pull and moving knuckles", lid, "graphite")


def console(a, entries):
    old = entries["SpinPrinter | ST7789 and KY-023 on original LCD connector"]
    old.isLightBulbOn = False
    a.group(CONSOLE, PANELS)
    s = 0.4156
    c = sqrt(1 - s * s)
    uv = ((1, 0, 0), (0, s, c))

    def at(depth, lateral, height):
        return 102.5 + lateral, -154.844 - depth * c + height * s, 138 + depth * s + height * c

    # Preserve the original inclined interface. The frame accepts a
    # replaceable screen insert, which clamps the PCB edges at its corners.
    housing = subtract(plate(at(15, 0, 12), 160, 75, 29, uv, 7),
                       plate(at(17.5, 0, 12), 152, 67, 29, uv, 5),
                       plate(at(1, 0, 12), 66, 23, 4, uv, 3))
    for x in (72.5, 132.5):
        pad = box(x - 6, -166, 132, 12, 10.173, 12)
        join(housing, pad)
        subtract(housing, taper((x, -167, 138), (x, -154, 138), 2.25))
        add_screw(a, CONSOLE, "M4 x 16 stock LCD connector fixing",
                  (x, -166, 138), (x, -150, 138), 4, 3.7, 2.7)
    stock_mount = BREP.copy(entries["Connector"].bRepBodies.item(0))
    if measure_overlap(housing, stock_mount) > 0.1:
        subtract(housing, stock_mount)
    fascia = subtract(plate(at(31, 0, 12), 160, 75, 3, uv, 7),
                      plate(at(31, -23, 12), 80.6, 55.6, 6, uv, 3),
                      taper(at(28, 44, 12), at(35, 44, 12), 10.5))
    for bx in (-73.5, 73.5):
        for h in (-17, 41):
            pillar = taper(at(24, bx, h), at(29.5, bx, h), 4.1)
            join(housing, pillar)
            subtract(housing, taper(at(23, bx, h), at(30, bx, h), 1.25))
            subtract(fascia, taper(at(29, bx, h), at(34, bx, h), 1.65))
            add_screw(a, CONSOLE, "M3 x 8 console fascia screw", at(32.5, bx, h),
                      at(24.5, bx, h), 3, 2.7, 1.8)
    insert = subtract(plate(at(31, -23, 12), 80, 55, 3, uv, 3),
                      plate(at(31, -25.5, 12), 50.2, 38, 6, uv, 0.9))
    for dx in (-35.65, 35.65):
        for dy in (-23.55, 23.55):
            join(insert, plate(at(28.65, -23 + dx * 1.065, 12 + dy),
                               4.6, 6, 2.2, uv, 0.45))
            join(insert, plate(at(27.9, -23 + dx, 12 + dy * 1.085),
                               7, 4, 3.7, uv, 0.4))
    for dx in (-37.4, 37.4):
        for dy in (-25.2, 25.2):
            # The insert screws have their own mounting strip. No hole
            # pattern is assumed on the revision 1.3 display.
            bx = -23 + dx
            h = 12 + dy
            post = taper(at(25, bx, h), at(29.6, bx, h), 3.5)
            join(fascia, post)
            subtract(insert, taper(at(28, bx, h), at(34, bx, h), 1.65))
            subtract(fascia, taper(at(24, bx, h), at(31, bx, h), 1.25))
            add_screw(a, CONSOLE, "M3 x 6 removable insert screw",
                      at(32.5, bx, h), at(26.5, bx, h), 3, 2.45, 1.8)
    for side in (-1, 1):
        edge_y = 12 + side * 22
        clamp = plate(at(25.45, -23, edge_y), 80, 7, 1.4, uv, 0.5)
        for bx in (-60.4, 14.4):
            subtract(clamp, taper(at(24.5, bx, 12 + side * 24.3),
                                  at(26.5, bx, 12 + side * 24.3), 1.7))
        a.add(CONSOLE, "Circuit-board rear edge clamp", clamp, "white")
    # Locate the ESP beside the display so SPI and joystick leads remain short.
    old_esp = entries["SpinPrinter | PSU and controller on original dry base"].component.bRepBodies.itemByName(
        "ESP32-S3 Super Mini envelope"
    )
    old_esp.isLightBulbOn = False
    for lateral in (6.8, 31.2):
        join(housing, plate(at(5.5, lateral, 12), 3.5, 26, 10, uv, 1))
    join(housing, plate(at(10, 19, 12), 29.2, 27, 2, uv, 1))
    for offset in (-9.75, 9.75):
        join(housing, plate(at(12, 19 + offset, 12), 2, 23, 3, uv, 0.3))
    for off in (-12.2, 12.2):
        subtract(housing, taper(at(8, 19 + off, 12), at(14, 19 + off, 12), 1.25))
        add_screw(a, CONSOLE, "M2.5 x 6 ESP32 clamp screw", at(15.5, 19 + off, 12),
                  at(9.5, 19 + off, 12), 2.5, 2.2, 1.6)
    a.add(CONSOLE, "ESP32-S3 Super Mini envelope | USB toward right",
          plate(at(11.8, 19, 12), 18, 23, 1.6, uv, 1), "board")
    a.add(CONSOLE, "ESP32 strap | two M2.5 screws",
          subtract(plate(at(14.5, 19, 12), 29.2, 6, 2, uv, 1),
                   *(taper(at(12, 19 + off, 12), at(16, 19 + off, 12), 1.4) for off in (-12.2, 12.2))), "white")
    subtract(fascia, plate(at(26.95, -23, 12), 71.6, 47.5, 4.7, uv, 0))
    a.add(CONSOLE, "Console enclosure | screw-on interchangeable bezel", housing, "graphite")
    a.add(CONSOLE, "Plain console face with display insert and KY-023 opening", fascia, "graphite")
    screen = a.add(CONSOLE, "GMT024 v1.3 | edge cradle and bezel", insert, "graphite")
    a.add(CONSOLE, "GMT024 v1.3 PCB envelope 71 x 46.9", plate(at(26.95, -23, 12), 71, 46.9, 1.6, uv, 0.5), "board")
    a.add(CONSOLE, "ST7789 display area", plate(at(29.45, -25.5, 12), 49.66, 37.42, 2, uv, 0.5), "display")
    a.add(CONSOLE, "KY-023 PCB envelope", plate(at(22, 44, 12), 34, 40, 2, uv, 2), "board")
    a.add(CONSOLE, "KY-023 black joystick cap", taper(at(33, 44, 12), at(43, 44, 12), 10, 12), "graphite")
    return screen


def harness(a):
    branch = a.group(WIRING)
    a.materials["wire"] = a.design.appearances.itemByName("Low-voltage loom | teal")
    if not a.materials["wire"]:
        a.materials["wire"] = a.design.appearances.add("Low-voltage loom | teal")
        a.materials["wire"].color = core.Color.create(65, 162, 173, 255)
    for name, route in ROUTES.items():
        a.group(name, WIRING)
        for i, (start, end) in enumerate(zip(route, route[1:]), start=1):
            a.add(name, f"Jacket centreline envelope {i}", taper(start, end, 2.4), "wire")
    branch.isLightBulbOn = False


def clip_for_cable(a):
    name = "Cable tie saddle for 2020 slot"
    a.group(name, MACRO)
    saddle = plate((0, 0, 3), 29, 18, 6, XY, 2)
    for x in (-8, 8):
        subtract(saddle, box(x - 2, -10, 2, 4, 20, 2.2))
    subtract(saddle, cylinder(0, 0, -1, 5.4, 8))
    result = a.add(name, "M5 tie saddle | 4 x 2.2 strap pockets", saddle, "white")
    a.groups[name].isLightBulbOn = False
    return result


def update(app, folder, checkpoint=None):
    path = Path(folder)
    importer = app.importManager
    source = checkpoint or path / "SpinPrinter-OpenCAL-panels.f3d"
    doc = importer.importToNewDocument(importer.createFusionArchiveImportOptions(str(source)))
    assert doc
    doc.name = TITLE
    model = fusion.Design.cast(app.activeProduct)
    a = Assembly(model)
    entries = index(a.root)
    for key in ("steel", "board", "display", "dark"):
        a.materials[key] = model.appearances.itemByName(f"SpinPrinter | {key}")
    a.materials["graphite"] = model.appearances.itemByName(MATTE_GRAPHITE)
    a.materials["white"] = model.appearances.itemByName("White PLA | satin")
    a.group(MACRO)
    graphic_update(a, entries, path)
    chamber(a, entries)
    hinge(a, entries)
    console(a, entries)
    harness(a)
    clip_for_cable(a)
    return doc


def verify(root):
    parts = index(root)
    assert not parts["LED"].isLightBulbOn
    assert FASCIA not in parts
    assert parts[LID].isVisible and parts[CONSOLE].isVisible
    assert {dx.name for dx in parts[FRONT].component.decals} == {"panel_front_spinprinter"}
    clip = parts[CLIP].component.bRepBodies.itemByName("Smooth clip | preserved lugs and magnet pocket")
    assert outer_face(clip, 2, 0).loops.count == 1
    lid = parts[LID]
    shell = lid.bRepBodies.itemByName("Black PLA shell | integral pull and moving knuckles")
    roof = parts["Wet roof and loading hinge"].bRepBodies.itemByName("Wet roof | four Ø3.3 hinge fixings")
    obstacles = [BREP.copy(roof)] + [BREP.copy(b) for b in lid.bRepBodies if b.name.startswith("Fixed fork")]
    for angle in range(0, 101, 10):
        opened = BREP.copy(shell)
        pose = MATRIX()
        pose.setToRotation(-radians(angle), VECTOR(1, 0, 0), point(X, 66.5, 156.3))
        assert BREP.transform(opened, pose)
        for test in obstacles:
            clash = measure_overlap(opened, test)
            assert clash < 0.1, ("lid", angle, clash)
    console = parts[CONSOLE].bRepBodies
    pcb = console.itemByName("GMT024 v1.3 PCB envelope 71 x 46.9")
    for name in ("GMT024 v1.3 | edge cradle and bezel",
                 "Plain console face with display insert and KY-023 opening",
                 "Console enclosure | screw-on interchangeable bezel"):
        overlap = measure_overlap(BREP.copy(pcb), BREP.copy(console.itemByName(name)))
        assert overlap < 0.1, (name, overlap)
    protected = [BREP.copy(b) for name in ("Projector Shroud", "Col Lens", "XYZ Stage", TRAY)
                 for b in parts[name].bRepBodies if b.isLightBulbOn]
    for route in ROUTES:
        for cable in parts[route].bRepBodies:
            loom = BREP.copy(cable)
            for other in protected:
                hit = measure_overlap(loom, other)
                assert hit < 0.1, (route, cable.name, hit)
    result = verify_service_motion(root)
    result.update({"hinge_positions": 11, "magnet_clips": sum(
        o.isVisible for o in root.allOccurrences if o.component.name == CLIP
    )})
    return result


def pour_print_parts(app, output):
    design = fusion.Design.cast(app.activeProduct)
    parts = index(design.rootComponent)
    tilt = pi / 2 + asin(0.4156)
    specs = (
        ("P01-magnetic-clip", CLIP, "Smooth clip | preserved lugs and magnet pocket", 14, 0, True, "black", "M02"),
        ("P02-frame-magnet-insert", "Magnet Frame Insert", "Body1", 14, 0, True, "black", "M02"),
        ("P03-side-panel-pull", "Panel Handle", "Body1", 4, -pi / 2, True, "black", "M03"),
        ("P04-bottom-led-blank", FLOOR, "Blank cover | three existing M4 locations", 1, 0, False, "black", "M04"),
        ("P05-top-hatch", LID, "Black PLA shell | integral pull and moving knuckles", 1, pi, False, "black", "M05"),
        ("P06-fixed-hinge-fork", LID, "Fixed fork hinge | two M3 screws", 2, 0, False, "black", "M05"),
        ("P07-belt-cover", GUARD, "Matte white PLA belt cover with Ø92 cartridge port", 1, pi, False, "white", "M06"),
        ("P08-vial-pull-loop", "Drop-in cartridge Ø30 mm", PULL_TAB, 2, pi / 2, False, "pink", "M06"),
        ("P09-rear-pi-hatch", ACCESS, "Low-profile rear access cover", 1, -pi / 2, False, "black", "M07"),
        ("P10-cable-tie-saddle", "Cable tie saddle for 2020 slot", "M5 tie saddle | 4 x 2.2 strap pockets", 8, 0, False, "white", "M08"),
        ("P11-screen-cradle-ver13", CONSOLE, "GMT024 v1.3 | edge cradle and bezel", 1, tilt, False, "black", "M09"),
        ("P12-console-bezel-ver13", CONSOLE, "Plain console face with display insert and KY-023 opening", 1,
         tilt, False, "black", "M09"),
        ("P13-console-housing", CONSOLE, "Console enclosure | screw-on interchangeable bezel", 1,
         tilt + pi, False, "black", "M09"),
        ("P14-screen-edge-clamp", CONSOLE, "Circuit-board rear edge clamp", 2, tilt, False, "white", "M09"),
        ("P15-esp32-strap", CONSOLE, "ESP32 strap | two M2.5 screws", 1, tilt, False, "white", "M09"),
    )
    about = []
    solids = []
    for ident, component, label, qty, rotation, native, color, join_ref in specs:
        source = parts[component].component.bRepBodies if native else parts[component].bRepBodies
        body = source.itemByName(label)
        assert body and body.isSolid, (ident, label)
        solids.append(BREP.copy(body))
        about.append({"part": ident, "qty": qty, "color": color, "joint": join_ref})
    target = app.documents.add(core.DocumentTypes.FusionDesignDocumentType)
    try:
        model = fusion.Design.cast(app.activeProduct)
        model.designType = fusion.DesignTypes.DirectDesignType
        root = model.rootComponent
        for values, shape, row in zip(specs, solids, about):
            ident, _, _, _, rotation, _, _, _ = values
            turning = MATRIX()
            turning.setToRotation(rotation, VECTOR(1, 0, 0), point(0, 0, 0))
            assert BREP.transform(shape, turning)
            a, b = shape.boundingBox.minPoint, shape.boundingBox.maxPoint
            row["bounds_mm"] = [round((end - start) * 10, 3) for start, end in zip(a.asArray(), b.asArray())]
            placement = MATRIX()
            placement.translation = VECTOR(-(a.x + b.x) / 2, -(a.y + b.y) / 2, -a.z)
            assert BREP.transform(shape, placement)
            stored = root.bRepBodies.add(shape)
            stored.name = ident
            exporter = model.exportManager
            options = exporter.createSTLExportOptions(stored, str(output / f"{ident}.stl"))
            options.meshRefinement = fusion.MeshRefinementSettings.MeshRefinementHigh
            options.isBinaryFormat = True
            assert exporter.execute(options)
            assert stored.deleteMe()
    finally:
        target.close(False)
    return about


def bench_pictures(app, folder):
    entries = index(fusion.Design.cast(app.activeProduct).rootComponent)
    app.userInterface.activeSelections.clear()
    app.activeViewport.visualStyle = core.VisualStyles.ShadedVisualStyle
    camera(app, (600, -985, 575), (0, 0, 0), 1920, 1200, folder / "SpinPrinter-concept-front.png")
    camera(app, (520, 1090, 450), (0, 0, 0), 1920, 1200, folder / "SpinPrinter-concept-rear.png")
    door = entries["Door Assembly <1>"]
    door.isLightBulbOn = False
    try:
        view = app.activeViewport.camera
        view.isSmoothTransition = False
        view.cameraType = core.CameraTypes.OrthographicCameraType
        view.eye = point(-415, -795, 286)
        view.target = point(-213, -33, 30)
        view.upVector = VECTOR(0, 0, 1)
        view.isFitView = False
        assert view.setExtents(45.6, 38)
        app.activeViewport.camera = view
        app.activeViewport.refresh()
        import adsk
        adsk.doEvents()
        assert app.activeViewport.saveAsImageFile(str(folder / "SpinPrinter-chamber.png"), 1440, 1200)
    finally:
        door.isLightBulbOn = True


def publish(app, archive_path, package):
    start = perf_counter()
    archive = Path(archive_path)
    output = Path(package)
    output.mkdir(parents=True, exist_ok=True)
    working = app.activeDocument
    assert archive.is_file() and working.name == TITLE
    with TemporaryDirectory(prefix=".opencal-", dir=archive.parent) as private:
        folder = Path(private)
        new = folder / archive.name
        exporter = fusion.Design.cast(app.activeProduct).exportManager
        assert exporter.execute(exporter.createFusionArchiveExportOptions(str(new)))
        importer = app.importManager
        opened = importer.importToNewDocument(importer.createFusionArchiveImportOptions(str(new)))
        assert opened
        try:
            result = verify(fusion.Design.cast(app.activeProduct).rootComponent)
            bench_pictures(app, folder)
            catalog = pour_print_parts(app, output)
        finally:
            opened.close(False)
            working.activate()
        new.replace(archive)
        for name in ("SpinPrinter-concept-front.png", "SpinPrinter-concept-rear.png", "SpinPrinter-chamber.png"):
            (folder / name).replace(archive.parent / name)
    (output / "parts.json").write_text(json.dumps(catalog, indent=2) + "\n", encoding="utf-8")
    paths = {k: {"points_mm": seq, "centerline_mm": round(sum(dist(a, b) for a, b in zip(seq, seq[1:])), 1)}
             for k, seq in ROUTES.items()}
    (output / "wire-routes.json").write_text(json.dumps(paths, indent=2) + "\n", encoding="utf-8")
    return {**result, "print_parts": len(catalog), "seconds": round(perf_counter() - start, 2)}
