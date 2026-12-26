"""Revise the decorated full OpenCAL assembly in the Fusion Python runtime."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import adsk.core as core
import adsk.fusion as fusion

from adapt_opencal_fusion import required, signature
from build_fusion import (
    Assembly, BREP, MATRIX, VECTOR, XY, box, camera, join, plate, point, subtract, taper,
)


REAR_WIDTH = 650
REAR_HEIGHT = 293.175
REAR_FACE = 149.675
SHEET = 3.175
REAR_BOTTOM = -145.175
PI_COMPONENT = "SpinPrinter | Raspberry Pi 3 Model B+"
MATTE_GRAPHITE = "Concept | matte graphite #141217"


def prepare_art(source, output):
    layout = json.loads((source / "panel-layout.json").read_text(encoding="utf-8"))
    brand = "panel_2_spinslicer"
    old = layout[brand]
    width = 570
    scale = width / old["art_mm"][0]
    cx, cy = old["center_mm"]
    raw = (source / f"{brand}.svg").read_text(encoding="utf-8")
    paths = raw[raw.index(">") + 1:raw.rindex("</svg>")]
    center_x = REAR_WIDTH / 2
    center_y = REAR_HEIGHT / 2
    (output / f"{brand}.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{REAR_WIDTH}mm" height="{REAR_HEIGHT}mm" viewBox="0 0 {REAR_WIDTH} {REAR_HEIGHT}">'
        f'<g transform="translate({center_x} {center_y}) scale({scale}) translate({-cx} {-cy})">'
        f'{paths}</g></svg>\n',
        encoding="utf-8",
    )
    return width, old["art_mm"][1] * scale


def outer_face(body, coordinate_index, plane):
    return max(
        (face for face in body.faces
         if abs(face.boundingBox.minPoint.asArray()[coordinate_index] * 10 - plane) < 0.003
         and abs(face.boundingBox.maxPoint.asArray()[coordinate_index] * 10 - plane) < 0.003),
        key=lambda face: face.area,
    )


def decal(component, face, path, center, width, height, right, normal):
    location = point(*center)
    found, uv = face.evaluator.getParameterAtPoint(location)
    assert found and face.evaluator.isParameterOnFace(uv), path
    transform = MATRIX()
    assert transform.setWithCoordinateSystem(
        location, VECTOR(*(i * width / 10 for i in right)), VECTOR(0, 0, height / 10), VECTOR(*normal)
    )
    settings = component.decals.createInput(str(path), [face], location)
    settings.transform = transform
    settings.isChainFaces = False
    image = component.decals.add(settings)
    assert image and image.isVisible, path
    image.name = path.stem


def replace_engraved_panel(a, original, label, axis, plane, fill):
    old = original.bRepBodies.item(0)
    tangent_axes = [i for i in range(3) if i != axis]
    fill_bounds = fill.boundingBox
    low = fill_bounds.minPoint.asArray()
    high = fill_bounds.maxPoint.asArray()

    def loop_bounds(body, offset):
        bounds = []
        for loop in outer_face(body, axis, offset).loops:
            if not loop.isOuter:
                bounds.append(tuple(
                    (round(min(e.boundingBox.minPoint.asArray()[i] for e in loop.edges), 3),
                     round(max(e.boundingBox.maxPoint.asArray()[i] for e in loop.edges), 3))
                    for i in tangent_axes
                ))
        return sorted(bounds)

    inner_plane = plane - SHEET if plane > 0 else plane + SHEET
    before = loop_bounds(old, plane)
    clear_outside = [loop for loop in before if not all(
        low[i] < lower and upper < high[i] for i, (lower, upper) in zip(tangent_axes, loop)
    )]
    blank = join(BREP.copy(old), fill)
    assert blank.isSolid and blank.volume > old.volume
    after = loop_bounds(blank, plane)
    assert after == clear_outside and len(after) < len(before), (
        label, sorted(set(after) - set(clear_outside)), sorted(set(clear_outside) - set(after))
    )
    assert loop_bounds(blank, inner_plane) == loop_bounds(old, inner_plane), label
    occ = a.group(label)
    body = a.add(label, label, blank, "graphite")
    original.isLightBulbOn = False
    return occ, body


def relocate_pi(a, raspberry_pi, old_roof):
    # Old board axes X/Y/Z become Y/Z/X in the upper dry bay. The USB and
    # Ethernet ports point right, with the HDMI and power plugs facing forward.
    transform = MATRIX()
    assert transform.setWithCoordinateSystem(
        point(93, 110, 6.25), VECTOR(0, 1, 0), VECTOR(0, 0, 1), VECTOR(1, 0, 0)
    )
    if raspberry_pi.isGrounded:
        raspberry_pi.isGrounded = False
    raspberry_pi.transform2 = transform
    raw = old_roof.bRepBodies.item(0)
    roof = join(BREP.copy(raw), box(-48.5, 90.5, 148, 62, 37, SHEET))
    # The vents sit above the Pi heat spreader, while the projector's stock
    # cover, optical divider and attachment points retain their locations.
    for x in range(162, 228, 9):
        slot = join(box(x - 2, 101, 147, 4, 16, 6),
                    taper((x, 101, 147), (x, 101, 153), 2),
                    taper((x, 117, 147), (x, 117, 153), 2))
        subtract(roof, slot)
    roof_group = "SpinPrinter | vented removable roof above Raspberry Pi"
    a.group(roof_group)
    a.add(roof_group, "Stock roof with Pi 5 opening closed and upper vents", roof, "graphite")
    old_roof.isLightBulbOn = False

    group = "SpinPrinter | Raspberry Pi upper extrusion bracket"
    a.group(group)
    bracket = join(plate((197.5, 91.5, 109.25), 99, 70, 3, XY, 3),
                   box(148, 123.5, 108, 99, 3, 38))
    for x in (158.5, 216.5):
        for y in (67.5, 116.5):
            subtract(bracket, taper((x, y, 107), (x, y, 112), 1.4))
    for x in (157, 238):
        subtract(bracket, taper((x, 122, 138), (x, 128, 138), 2.75))
    mount = a.add(group, "3 mm L bracket | M5 extrusion and M2.5 Pi holes", bracket, "graphite")
    return mount


def collision_check(root, pi, mount, stock, excluded, connector_envelopes=None):
    def overlaps(lhs, rhs):
        return all(
            lhs.minPoint.asArray()[i] < rhs.maxPoint.asArray()[i] - 0.001
            and rhs.minPoint.asArray()[i] < lhs.maxPoint.asArray()[i] - 0.001
            for i in range(3)
        )

    test_shapes = [BREP.copy(b) for b in pi.bRepBodies]
    test_shapes.append(BREP.copy(mount))
    if connector_envelopes is None:
        connector_envelopes = (box(240, 62, 112, 38, 60, 23),
                               box(160, 32, 112, 38, 32, 12))
    test_shapes.extend(connector_envelopes)
    test_bounds = [shape.boundingBox for shape in test_shapes]
    path_index = {o.fullPathName: o for o in root.allOccurrences}
    interfering = []
    for occ in stock:
        segments = occ.fullPathName.split("+")
        if (occ.component.name in excluded or any(
                not path_index["+".join(segments[:i])].isLightBulbOn for i in range(1, len(segments) + 1)
        )):
            continue
        for b in occ.bRepBodies:
            if not b.isLightBulbOn:
                continue
            for shape, bounds in zip(test_shapes, test_bounds):
                if not overlaps(bounds, b.boundingBox):
                    continue
                overlap = BREP.copy(shape)
                state = BREP.booleanOperation(overlap, BREP.copy(b), fusion.BooleanTypes.IntersectionBooleanType)
                if state and overlap.faces.count and overlap.volume > 0.0001:
                    interfering.append((occ.fullPathName, round(overlap.volume * 1000, 2)))
    if interfering:
        raise RuntimeError(f"Raspberry Pi, bracket or connector clearance: {interfering}")


def revise(app, source_folder, output_folder):
    source = Path(source_folder)
    output = Path(output_folder)
    output.mkdir(parents=True, exist_ok=True)
    importer = app.importManager
    doc = importer.importToNewDocument(importer.createFusionArchiveImportOptions(
        str(source / "SpinPrinter-OpenCAL-panels.f3d")
    ))
    doc.name = "SpinPrinter | full-width rear panel"
    design = fusion.Design.cast(app.activeProduct)
    a = Assembly(design)
    stock = list(a.root.allOccurrences)
    get = lambda name: required(stock, name)
    protected = [get(name) for name in ("Projector Shroud", "Col Lens", "XYZ Stage")]
    references = [signature(o, geometry=True) for o in protected]
    a.materials["graphite"] = design.appearances.itemByName(MATTE_GRAPHITE)
    assert a.materials["graphite"]
    for occ in stock:
        name = occ.component.name
        if name in ("Magnet holder", "Panel Handle") or ("hinge" in name.lower() and "door" in name.lower()):
            for body in occ.component.bRepBodies:
                body.appearance = a.materials["graphite"]

    front, panel = replace_engraved_panel(a, get("LCD Panel"), "Original front plate | smooth",
                                         1, -146.675, box(2, -146.675, -30, 215, 2, 66))
    decal(front.component, outer_face(panel, 1, -146.675), source / "panel_1_opencal.png",
          (118, -146.675, 63), 302, 52.45, (1, 0, 0), (0, -1, 0))
    right, panel = replace_engraved_panel(a, get("Back Projector V.2"), "Original right plate | smooth",
                                         0, 328.175, box(326.175, -118, -120, 2, 138, 76))
    decal(right.component, outer_face(panel, 0, 328.175), source / "panel_3_legend.png",
          (328.175, 1.5, 47.175), 130, 25.435, (0, 1, 0), (1, 0, 0))
    replace_engraved_panel(a, get("Side Vial Panel"), "Original left plate | smooth",
                          0, -328.175, box(-328.175, -16, -121, 2, 138, 76))

    get("RP5 Assy 2 <1>").isLightBulbOn = False
    get("RP5 Acrylic Guard").isLightBulbOn = False
    pi = get(PI_COMPONENT)
    bracket = relocate_pi(a, pi, get("Top Projector Panel"))
    collision_check(a.root, pi, bracket, stock, {PI_COMPONENT})
    rear = box(-325, REAR_FACE - SHEET, REAR_BOTTOM, REAR_WIDTH, SHEET, REAR_HEIGHT)
    # Use the matching stock perimeter and frame holes, leaving the old Pi
    # enclosure and its perforations outside the new sheet.
    rear_holes = [(-315, 138), (-127, 138), (39, 138), (315, 138),
                  (-315, -132), (-127, -132), (-110, -132), (102.5, -132), (315, -132), (315, 3)]
    for x, z in rear_holes:
        subtract(rear, taper((x, 145, z), (x, 151, z), 2.9))
    rear_group = "SpinPrinter | full-width removable rear panel"
    rear_occ = a.group(rear_group)
    panel = a.add(rear_group, "650 x 293.175 x 3.175 | single rear sheet", rear, "graphite")
    face = outer_face(panel, 1, REAR_FACE)
    assert face.loops.count == len(rear_holes) + 1
    width, height = prepare_art(source, output)
    decal(rear_occ.component, face, source / "panel_2_spinslicer.png",
          (0, REAR_FACE, REAR_BOTTOM + REAR_HEIGHT / 2), width, height, (-1, 0, 0), (0, 1, 0))
    get("Back Projector Panel").isLightBulbOn = False
    get("Back Vial Panel").isLightBulbOn = False
    assert [signature(o, geometry=True) for o in protected] == references
    return doc


def publish(app, archive_path):
    archive = Path(archive_path)
    assert archive.is_file(), archive
    working = app.activeDocument
    assert working.name == "SpinPrinter | full-width rear panel", working.name
    exporter = fusion.Design.cast(app.activeProduct).exportManager
    importer = app.importManager
    with TemporaryDirectory(prefix=".opencal-", dir=archive.parent) as stage:
        staging = Path(stage) / archive.name
        assert exporter.execute(exporter.createFusionArchiveExportOptions(str(staging)))
        assert staging.stat().st_size > 100000
        reopened = importer.importToNewDocument(importer.createFusionArchiveImportOptions(str(staging)))
        assert reopened
        try:
            design = fusion.Design.cast(app.activeProduct)
            stock = list(design.rootComponent.allOccurrences)
            occurrences = {o.component.name: o for o in stock}
            rear = occurrences["SpinPrinter | full-width removable rear panel"]
            face = outer_face(rear.bRepBodies.item(0), 1, REAR_FACE)
            assert face.loops.count == 11
            assert abs(face.boundingBox.maxPoint.x * 20 - REAR_WIDTH) < 0.001
            assert not occurrences["Back Projector Panel"].isLightBulbOn
            assert not occurrences["Back Vial Panel"].isLightBulbOn
            assert not occurrences["RP5 Assy 2 <1>"].isLightBulbOn
            assert occurrences[PI_COMPONENT].boundingBox.minPoint.x * 10 > 150
            decals = [(o.component.name, image.name) for o in stock for image in o.component.decals
                      if o.isLightBulbOn and image.isVisible]
            assert sorted(name for _, name in decals) == [
                "panel_1_opencal", "panel_2_spinslicer", "panel_3_legend"
            ], decals
            latch = occurrences["Magnet holder"].component.bRepBodies.item(0)
            assert latch.appearance.name == MATTE_GRAPHITE
            app.userInterface.activeSelections.clear()
            core.Application.get().activeViewport.visualStyle = core.VisualStyles.ShadedVisualStyle
            core.Application.get().activeViewport.refresh()
            shots = (
                ("SpinPrinter-concept-front.png", (650, -900, 565)),
                ("SpinPrinter-concept-rear.png", (440, 1120, 375)),
            )
            for name, eye in shots:
                camera(app, eye, (0, 1, 0), 1920, 1200, Path(stage) / name)
                assert (Path(stage) / name).stat().st_size > 10000
        finally:
            reopened.close(False)
            working.activate()
        staging.replace(archive)
        for name, _ in shots:
            (Path(stage) / name).replace(archive.parent / name)
    return {"archive": str(archive), "bytes": archive.stat().st_size, "decals": decals}
