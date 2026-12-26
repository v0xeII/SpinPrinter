"""Update enclosure, service access and wet bay in the current OpenCAL archive."""

from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import adsk.core as core
import adsk.fusion as fusion

from adapt_opencal_fusion import required, signature
from build_fusion import (
    Assembly, BREP, MATRIX, VECTOR, XY, YZ, box, camera, cylinder, join, plate,
    point, subtract, taper, translated,
)
from revise_opencal_panels import (
    MATTE_GRAPHITE, PI_COMPONENT, REAR_FACE, collision_check, decal, outer_face,
)


TITLE = "SpinPrinter | serviceable OpenCAL assembly"
FRONT = "Original front plate | smooth"
REAR = "SpinPrinter | full-width removable rear panel"
LEFT = "Original left plate | smooth"
RIGHT = "Original right plate | smooth"
UPPER_WET = "SpinPrinter | original top plate with new loading cutout"
UPPER_DRY = "SpinPrinter | vented removable roof above Raspberry Pi"
ACCESS = "Rear Raspberry Pi service hatch"
PI_TRAY = "Raspberry Pi service shelf"
PANELS = "01 | Removable enclosure panels"
WET_BAY = "02 | Front-service immersion bath"
TRAY = "Bath cassette and spill tray"


def add_screw(a, group, label, start, end, diameter, head_radius, head_height):
    direction = VECTOR(*(b - c for c, b in zip(start, end)))
    assert direction.normalize()
    top = tuple(coordinate - head_height * dv for coordinate, dv in zip(start, direction.asArray()))
    shank = taper(start, end, diameter / 2)
    head = taper(top, start, head_radius)
    return a.add(group, label, join(shank, head), "steel")


def slot_nut(a, group, label, mouth, across, lengthwise, depth):
    shape = join(box(-4.8, -7, 1.8, 9.6, 14, 1.4),
                 box(-3, -7, 3.1, 6, 14, 2.3))
    subtract(shape, cylinder(0, 0, 1, 4.2, 5))
    transform = MATRIX()
    assert transform.setWithCoordinateSystem(point(*mouth), VECTOR(*across),
                                             VECTOR(*lengthwise), VECTOR(*depth))
    assert BREP.transform(shape, transform)
    return a.add(group, label, shape, "steel")


def clear_stock_interface(body, stock):
    overlap = BREP.copy(body)
    state = BREP.booleanOperation(overlap, BREP.copy(stock),
                                 fusion.BooleanTypes.IntersectionBooleanType)
    assert not state or not overlap.faces.count or overlap.volume < 0.0001, (
        body.name, stock.name, round(overlap.volume * 1000, 3)
    )


def use_roof_clearance(a, old, name, x, handle_group):
    a.group(name)
    for body in old.bRepBodies:
        shape = BREP.copy(body)
        if body.boundingBox.maxPoint.x * 10 - body.boundingBox.minPoint.x * 10 > 150:
            edge_x = 305 if x > 0 else -326
            strip_x = 305.5 if x > 0 else -326
            strip_width = 20.5
            strip = BREP.copy(shape)
            assert BREP.booleanOperation(strip, box(strip_x, -145, 147, strip_width, 296, 6),
                                         fusion.BooleanTypes.IntersectionBooleanType)
            subtract(shape, box(edge_x, -145, 147, 21, 296, 6))
            for y in (-73.5, 76.5):
                subtract(strip, cylinder(x, y, 147, 8.2, 6))
                sleeve = subtract(cylinder(x, y, 148, 8, 3.175),
                                  cylinder(x, y, 147, 5.5, 6))
                a.add(handle_group, "Steel compression sleeve through edge trim", sleeve, "steel")
            a.add(handle_group, "Fixed short-edge trim under carry handle", strip, "graphite")
        a.add(name, body.name, shape, "graphite" if body.appearance.name == MATTE_GRAPHITE else "panel")
    old.isLightBulbOn = False


def carrying_handles(a, by_name):
    alloy = "Frame-mounted carry handles"
    a.group(alloy)
    use_roof_clearance(a, by_name[UPPER_WET], "Wet roof and loading hinge", -315, alloy)
    use_roof_clearance(a, by_name[UPPER_DRY], "Dry roof and ventilation slots", 315, alloy)
    for x, side in ((-315, "left"), (315, "right")):
        rail_suffix = ":3" if x < 0 else ":7"
        rail = next(o for o in a.root.allOccurrences
                    if o.fullPathName.endswith("+25cm Aluminum Extrusion (1)" + rail_suffix))
        handle = plate((x, 1.5, 172.425), 168, 41, 14, YZ, 7)
        subtract(handle, plate((x, 1.5, 166.925), 132, 37, 17, YZ, 6))
        for y in (-73.5, 76.5):
            foot = box(x - 6, y - 7, 151.175, 12, 14, 3)
            join(handle, foot)
            subtract(handle, cylinder(x, y, 145, 5.5, 50))
            # Access the socket from the top through a 9 mm counterbore.
            subtract(handle, cylinder(x, y, 154, 9, 40))
            screw = add_screw(a, alloy, f"{side} | M5 x 12 handle socket screw",
                              (x, y, 154), (x, y, 142), 5, 4.25, 5)
            nut = slot_nut(a, alloy, f"{side} | M5 2020 slide-in T-nut",
                           (x, y, 148), (1, 0, 0), (0, -1, 0), (0, 0, -1))
            for fastener in (nut, screw):
                clear_stock_interface(fastener, rail.bRepBodies.item(0))
        a.add(alloy, f"{side} | metal carry handle, 132 mm grip", handle, "graphite")


def rear_service(a, by_name, source, stock):
    pi = by_name[PI_COMPONENT]
    old_bracket = by_name["SpinPrinter | Raspberry Pi upper extrusion bracket"]
    old_bracket.isLightBulbOn = False
    transform = MATRIX()
    assert transform.setWithCoordinateSystem(
        point(230, -14, -9.6), VECTOR(-1, 0, 0), VECTOR(0, 0, 1), VECTOR(0, 1, 0)
    )
    if pi.isGrounded:
        pi.isGrounded = False
    for body in tuple(pi.component.bRepBodies):
        if not body.name.startswith("Pi M2.5 standoff"):
            continue
        bounds = body.boundingBox
        x = 5 * (bounds.maxPoint.x + bounds.minPoint.x)
        z = 5 * (bounds.maxPoint.z + bounds.minPoint.z)
        spaced = subtract(BREP.copy(body), taper((x, 104, z), (x, 109, z), 1.05))
        name, appearance = body.name, body.appearance
        assert body.deleteMe()
        replacement = pi.component.bRepBodies.add(spaced)
        replacement.name, replacement.appearance = name, appearance
    pi.transform2 = transform
    a.group(PI_TRAY)
    tray = box(202, 42, 91.9, 92, 94, 3)
    rack_mount_x = (209, 280.5)
    for x in rack_mount_x:
        join(tray, box(x - 3.5, 123.5, 92, 7, 3, 52))
    for x in (223.5, 272.5):
        for y in (51.5, 109.5):
            subtract(tray, cylinder(x, y, 90.9, 2.8, 6))
            add_screw(a, PI_TRAY, "M2.5 x 6 PCB screw", (x, y, 100),
                      (x, y, 94), 2.5, 2.15, 1.5)
    rail = next(o for o in stock if o.fullPathName.endswith("+65cm Aluminum Extrusion:2"))
    for x in rack_mount_x:
        subtract(tray, taper((x, 122.5, 138), (x, 127.5, 138), 2.75))
        screw = add_screw(a, PI_TRAY, "M5 x 8 rear upper profile bracket",
                          (x, 123.5, 138), (x, 131.5, 138), 5, 4.25, 5)
        nut = slot_nut(a, PI_TRAY, "M5 rear upper extrusion T-nut",
                       (x, 126.5, 138), (0, 0, 1), (1, 0, 0), (0, 1, 0))
        for fastener in (nut, screw):
            clear_stock_interface(fastener, rail.bRepBodies.item(0))
    shelf_body = a.add(PI_TRAY, "Rear accessible Pi carrier, 3 mm folded aluminium", tray, "graphite")
    # Assert socket orientation and keep a plug-in/access volume free behind it.
    usb_bodies = [b for b in pi.bRepBodies if b.name.startswith(("USB", "Ethernet"))]
    assert len(usb_bodies) == 3
    assert all(abs(b.boundingBox.maxPoint.y * 10 - 133) < 0.05 for b in usb_bodies)
    old_rear = by_name[REAR]
    old_rear.isLightBulbOn = False
    connector_access = box(217, 133, 98, 62, 17, 21)
    collision_check(a.root, pi, shelf_body, stock, {PI_COMPONENT}, (connector_access,))

    blank = BREP.copy(old_rear.bRepBodies.item(0))
    cut = plate((249, 148, 107.15), 102, 35, 8, ((1, 0, 0), (0, 0, 1)), 2)
    subtract(blank, cut)
    for x in (195, 303):
        subtract(blank, taper((x, 144, 107), (x, 153, 107), 1.65))
    replacement = "One-piece rear enclosure and Pi aperture"
    rear = a.group(replacement)
    sheet = a.add(replacement, "650 mm rear sheet with 102 x 35 mm service cutout", blank, "graphite")
    assert outer_face(sheet, 1, REAR_FACE).loops.count == 14
    clear_stock_interface(sheet, connector_access)
    decal(rear.component, outer_face(sheet, 1, REAR_FACE), source / "panel_2_spinslicer.png",
          (0, REAR_FACE, -6.5875), 570, 171.515, (-1, 0, 0), (0, 1, 0))

    a.group(ACCESS)
    hatch = plate((249, 150.675, 107.15), 114, 45, 2, ((1, 0, 0), (0, 0, 1)), 3)
    for x in (195, 303):
        subtract(hatch, taper((x, 148, 107), (x, 153, 107), 1.65))
        add_screw(a, ACCESS, "M3 x 8 service cover screw", (x, 151.675, 107),
                  (x, 143.675, 107), 3, 3.2, 2.5)
        mounting = subtract(taper((x, 143, 107), (x, 146.5, 107), 2.7),
                            taper((x, 142.5, 107), (x, 147, 107), 1.25))
        a.add(replacement, "M3 rear cover nut", mounting, "steel")
    a.add(ACCESS, "Low-profile rear access cover", hatch, "graphite")


def immersion_cassette(a, by_name):
    location_x, location_y = -212.5, 1.5
    wet = by_name["SpinPrinter | stationary immersion vat"]
    wet.isLightBulbOn = False
    a.group(WET_BAY)
    tray_occ = a.group(TRAY, WET_BAY)
    fixed = "Two bath guide rails and base fasteners"
    a.group(fixed, WET_BAY)
    for x in (-273.5, -151.5):
        lip_x = x - 6 if x < location_x else x + 3.5
        rail = join(box(x - 6, -104, -60, 12, 169, 4),
                    box(lip_x, -104, -56, 2.5, 169, 7))
        for y in (-98.5, 100):
            if y > 0:
                join(rail, box(x - 6, 63, -60, 12, 49, 4))
            web = box(x - 2, y - 10, -112, 4, 20, 53)
            foot = box(x - 10, y - 13, -112, 20, 26, 4)
            join(rail, web, foot)
            # Access to the base screw stays on the inboard side of each web.
            inward = 6.5 if x < location_x else -6.5
            subtract(rail, cylinder(x + inward, y, -113, 4.5, 9))
            add_screw(a, fixed, "M4 x 10 base rail bolt",
                      (x + inward, y, -108), (x + inward, y, -118), 4, 3.5, 3)
        if x > location_x:
            stop = box(x - 3, 58.5, -56, 8, 4, 6)
            keeper = box(-153.75, -53, -56, 5, 8, 11)
            join(rail, stop, keeper)
            subtract(rail, taper((-151.5, -54, -50), (-151.5, -45, -50), 1.25))
        a.add(fixed, "One-piece flanged bath guide", rail, "graphite")

    pan = subtract(box(location_x - 58.5, location_y - 57, -56, 117, 114, 10),
                   box(location_x - 56, location_y - 54.5, -52.5, 112, 109, 8))
    for x in (location_x - 46, location_x + 32):
        join(pan, box(x, -57, -52, 14, 8, 6))
    grip = subtract(plate((location_x, -62.5, -50), 51, 16, 5, XY, 3),
                    plate((location_x, -64, -50), 32, 5, 7, XY, 1))
    join(pan, grip)
    join(pan, box(-157, -59.5, -56, 8.25, 6.5, 11))
    subtract(pan, taper((-151.5, -61, -50), (-151.5, -52, -50), 1.65))
    add_screw(a, TRAY, "M3 x 12 cassette retention thumbscrew", (-151.5, -59.5, -50),
              (-151.5, -47.5, -50), 3, 4, 3)
    a.add(TRAY, "Closed-bottom drip cassette with finger grip", pan, "graphite")
    pad = plate((location_x, location_y, -51.25), 74, 74, 2.5, XY, 3)
    a.add(TRAY, "Bottom silicone cushion", pad, "dark")
    for sign in (-1, 1):
        a.add(TRAY, "Slip-fit elastomer guide",
              box(location_x + sign * 39.5 - 2, -35.5, -52, 4, 74, 6), "dark")
    a.add(TRAY, "Rear bath elastomer datum", box(location_x - 36, 39.5, -52, 72, 3, 6), "dark")
    for name, color in (("75 mm stationary glass vat", "glass"),
                        ("HARZ immersion liquid working envelope", "demfer")):
        a.add(TRAY, name, BREP.copy(wet.bRepBodies.itemByName(name)), color)
    # M4 threads are cut into the existing support blocks, not floating below a rail.
    for y, name in ((-98.5, "Front Base Plate"), (100, "Back Base Plate")):
        original = by_name[name]
        replacement = f"{name} | two M4 bath rail threads"
        a.group(replacement, WET_BAY)
        base = BREP.copy(original.bRepBodies.item(0))
        for x in (-267, -158):
            subtract(base, cylinder(x, y, -121, 3.3, 10))
        a.add(replacement, f"{name} | original interface and two M4 tap drills", base, "aluminum")
        original.isLightBulbOn = False
    return tray_occ


def enclosure_group(a, stock, by_name):
    case = a.group(PANELS)
    frame = by_name["Frame Assembly <1>"]
    names = {
        "R Bottom Acrylic Panel", "L Bottom Acrylic Panel", "Back Vial Panel",
        "Back Projector Panel", "Side Vial Panel", "Door Assembly <1>",
        "LCD Panel Assembly <1>", "Side Projector Panel Assembly <1>",
        "Top Vial Panel Assembly <1>", "Top Projector Panel Assembly <1>",
    }
    panels = [o for o in stock if o.component.name in names and
              o.fullPathName.startswith(frame.fullPathName + "+") and o.fullPathName.count("+") == 1]
    panels += [by_name[n] for n in (FRONT, RIGHT, LEFT, REAR, UPPER_DRY, UPPER_WET,
                                    "SpinPrinter | top loading hatch", "LCD Enclosure <1>",
                                    "SpinPrinter | ST7789 and KY-023 on original LCD connector")]
    panels.extend(a.groups[n] for n in ("Wet roof and loading hinge", "Dry roof and ventilation slots",
                                         "One-piece rear enclosure and Pi aperture", ACCESS))
    for o in panels:
        before = o.transform2.asArray()
        light = o.isLightBulbOn
        moved = o.moveToComponent(case)
        assert moved
        moved.isLightBulbOn = light
        assert max(abs(x - y) for x, y in zip(before, moved.transform2.asArray())) < 0.001
    frame.isLightBulbOn = True
    for child in frame.childOccurrences:
        assert child.component.name not in names
    return case


def verify_service_motion(root):
    occurrences = {o.component.name: o for o in root.allOccurrences}
    frame = occurrences["Frame Assembly <1>"]
    panels = occurrences[PANELS]
    door = occurrences["Door Assembly <1>"]
    front = occurrences[FRONT]
    cassette = occurrences[TRAY]
    panels.isLightBulbOn = False
    try:
        assert frame.isVisible and not front.isVisible
        assert occurrences["Frame-mounted carry handles"].isVisible and cassette.isVisible
    finally:
        panels.isLightBulbOn = True

    # The roof lifts straight up past the fixed trim and handle hardware.
    handles = occurrences["Frame-mounted carry handles"]
    for cover_name in ("Wet roof and loading hinge", "Dry roof and ventilation slots"):
        cover = max(occurrences[cover_name].bRepBodies, key=lambda b: b.volume)
        for body in handles.bRepBodies:
            lo, hi = cover.boundingBox, body.boundingBox
            assert lo.maxPoint.x < hi.minPoint.x or lo.minPoint.x > hi.maxPoint.x, (
                cover_name, body.name
            )

    # Withdraw the stationary bath through the open door with the vial removed.
    test_travel = 210
    positions = range(0, test_travel + 1, 5)
    moving = [b for b in cassette.bRepBodies if "thumbscrew" not in b.name]
    door_was_on = door.isLightBulbOn
    door.isLightBulbOn = False
    cartridges = occurrences["Top-loading glass cartridges"]
    was_on = cartridges.isLightBulbOn
    cartridges.isLightBulbOn = False
    try:
        live = [b for o in root.allOccurrences if o.isVisible and o.component.name != TRAY
                for b in o.bRepBodies if b.isLightBulbOn]
        fixed = [(BREP.copy(body), body.name, body.boundingBox)
                 for body in live if body.boundingBox.maxPoint.x > -27.3
                 and body.boundingBox.minPoint.x < -14.8
                 and body.boundingBox.maxPoint.z > -5.601
                 and body.boundingBox.minPoint.z < 2.501]
        for y in positions:
            for body in moving:
                travel = BREP.copy(body)
                assert BREP.transform(travel, translated(y=-y))
                bb = travel.boundingBox
                for obstacle, name, limit in fixed:
                    if any(bb.maxPoint.asArray()[i] <= limit.minPoint.asArray()[i] + 0.001
                           or bb.minPoint.asArray()[i] >= limit.maxPoint.asArray()[i] - 0.001 for i in range(3)):
                        continue
                    test = BREP.copy(travel)
                    if BREP.booleanOperation(test, obstacle, fusion.BooleanTypes.IntersectionBooleanType):
                        assert not test.faces.count or test.volume < 0.0001, (
                            y, body.name, name, round(test.volume * 1000, 3)
                        )
        assert cassette.boundingBox.maxPoint.y * 10 - test_travel < -146.675
    finally:
        door.isLightBulbOn = door_was_on
        cartridges.isLightBulbOn = was_on
    return {"sampled_positions": len(positions), "tray_travel_mm": test_travel}


def update(app, source_folder):
    source = Path(source_folder)
    path = source / "SpinPrinter-OpenCAL-panels.f3d"
    importer = app.importManager
    document = importer.importToNewDocument(importer.createFusionArchiveImportOptions(str(path)))
    assert document
    document.name = TITLE
    design = fusion.Design.cast(app.activeProduct)
    a = Assembly(design)
    for key in ("panel", "steel", "aluminum", "dark", "glass", "demfer"):
        appearance = design.appearances.itemByName(f"SpinPrinter | {key}")
        if appearance:
            a.materials[key] = appearance
    a.materials["graphite"] = design.appearances.itemByName(MATTE_GRAPHITE)
    stock = list(a.root.allOccurrences)
    by_name = {o.component.name: o for o in stock}
    by_name["Frame Assembly <1>"].isLightBulbOn = True
    reference = [required(stock, n) for n in ("Projector Shroud", "Col Lens", "XYZ Stage")]
    signatures = [signature(o, True) for o in reference]
    front = by_name[FRONT]
    source_decal = front.component.decals.item(0)
    decal(front.component, outer_face(front.bRepBodies.item(0), 1, -146.675),
          source / "panel_1_opencal.png", (107.5, -146.675, 57), 405, 70.3386, (1, 0, 0), (0, -1, 0))
    assert source_decal.deleteMe()

    carrying_handles(a, by_name)
    rear_service(a, by_name, source, stock)
    immersion_cassette(a, by_name)
    enclosure_group(a, stock, by_name)
    assert [signature(o, True) for o in reference] == signatures
    return document


def publish(app, archive_path):
    start = perf_counter()
    archive = Path(archive_path)
    assert archive.is_file()
    working = app.activeDocument
    assert working.name == TITLE, working.name
    model = fusion.Design.cast(app.activeProduct)
    exporter = model.exportManager
    importer = app.importManager
    with TemporaryDirectory(prefix=".opencal-", dir=archive.parent) as private_stage:
        stage = Path(private_stage)
        staging_archive = stage / archive.name
        assert exporter.execute(exporter.createFusionArchiveExportOptions(str(staging_archive)))
        opened = importer.importToNewDocument(importer.createFusionArchiveImportOptions(str(staging_archive)))
        assert opened
        try:
            checked = fusion.Design.cast(app.activeProduct)
            occurrences = {o.component.name: o for o in checked.rootComponent.allOccurrences}
            result = verify_service_motion(checked.rootComponent)
            result["panel_components"] = occurrences[PANELS].childOccurrences.count
            result["front_art_mm"] = round(occurrences[FRONT].component.decals.item(0)
                                           .transform.getAsCoordinateSystem()[1].length * 10, 1)
            assert result["front_art_mm"] == 405
            assert occurrences[ACCESS].isVisible
            assert occurrences[PI_COMPONENT].isVisible
            assert occurrences[TRAY].isVisible
            app.userInterface.activeSelections.clear()
            app.activeViewport.visualStyle = core.VisualStyles.ShadedVisualStyle
            app.activeViewport.refresh()
            views = (
                ("SpinPrinter-concept-rear.png", (440, 1120, 375)),
                ("SpinPrinter-concept-front.png", (650, -900, 565))
            )
            for name, angle in views:
                camera(app, angle, (0, 1, 0), 1920, 1200, stage / name)
                assert (stage / name).stat().st_size > 10000
        finally:
            opened.close(False)
            working.activate()
        staging_archive.replace(archive)
        for name, _ in views:
            (stage / name).replace(archive.parent / name)
    result["save_check_seconds"] = round(perf_counter() - start, 2)
    return result
