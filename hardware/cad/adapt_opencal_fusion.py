"""Adapt the complete Onshape Main Assembly STEP inside Autodesk Fusion.

The original optical geometry, frame and OpenCAL projector adjustment stage
remain in their imported positions. All added interface dimensions are in mm.
"""

import importlib.util
from pathlib import Path
from math import pi, sqrt

import adsk.core as core
import adsk.fusion as fusion


BASE = Path(__file__).with_name("build_fusion.py")
spec = importlib.util.spec_from_file_location("spinprinter_drive_builder", BASE)
parts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parts)
Assembly = parts.Assembly
box, plate, taper, cylinder = parts.box, parts.plate, parts.taper, parts.cylinder
point, subtract, translated = parts.point, parts.subtract, parts.translated
XY, XZ = parts.XY, parts.XZ

SOURCE_TITLE = "OpenCAL | exact Main Assembly base"
DESIGN_TITLE = "SpinPrinter | original OpenCAL Main Assembly"
AXIS = (-212.5, 1.5)
# Midpoint of the glass vial and the top of the bottom 2020 profiles in
# the imported assembly. The retained shroud has its own optical Z=3 datum.
DRIVE_ORIGIN = (AXIS[0] - parts.AXIS[0], AXIS[1] - parts.AXIS[1], -142)
OPTICAL_Z = 3


class MountedDrive(Assembly):
    def add(self, group, name, solid, color):
        if not parts.BREP.transform(solid, translated(*DRIVE_ORIGIN)):
            raise RuntimeError(f"Cannot position drive part {name}")
        return super().add(group, name, solid, color)


def required(occurrences, name):
    matches = [o for o in occurrences if o.component.name == name]
    if len(matches) != 1:
        raise RuntimeError(f"Expected exactly one OpenCAL {name!r}, found {len(matches)}")
    return matches[0]


def signature(occ, geometry=False):
    result = []
    for body in occ.bRepBodies:
        bb = body.boundingBox
        coords = tuple(round(t, 8) for p in (bb.minPoint, bb.maxPoint) for t in (p.x, p.y, p.z))
        shape = (round(body.volume, 8), body.faces.count) if geometry else ()
        result.append((body.name, coords, shape))
    return tuple(result)


def vat_and_loading_port(a, original_panel):
    x, y = AXIS
    vat = "SpinPrinter | stationary immersion vat"
    hatch = "SpinPrinter | top loading hatch"
    a.group(vat)
    a.group(hatch)
    # Printed front and back base plates in the original end at Z=-112.
    # The four feet sit inside their visible flat top surfaces.
    for xx in (x - 58, x + 58):
        for yy in (-116, 116 + 3):
            a.add(vat, "Foot on original OpenCAL base plate", box(xx - 12, yy - 10, -112, 24, 20, 4), "aluminum")
            a.add(vat, "Static support", box(xx - 8, yy - 8, -108, 16, 16, 51), "frame")
        a.add(vat, "Front to rear fixed support rail", box(xx - 8, -126, -66, 16, 255, 8), "frame")
    tray = subtract(plate((x, y, -54), 155, 151, 8, XY, 7),
                    plate((x, y, -49), 143, 141, 8, XY, 5))
    a.add(vat, "Fixed spill tray on stock base plates", tray, "panel")
    a.add(vat, "Cuvette elastomer seat", plate((x, y, -51.5), 84, 84, 3, XY, 5), "dark")
    for side in (-1, 1):
        a.add(vat, "Side stop", box(x + side * 40 - 2, y - 35, -52, 4, 70, 6), "accent")
    a.add(vat, "Rear stop", box(x - 37.5, y + 38, -52, 75, 4, 6), "accent")
    glass = subtract(box(x - 37.5, y - 37.5, -50, 75, 75, 75),
                     box(x - 34.5, y - 34.5, -47, 69, 69, 73))
    a.add(vat, "75 mm stationary glass vat", glass, "glass")
    bath = subtract(box(x - 34.4, y - 34.4, -46.9, 68.8, 68.8, 62.8),
                    cylinder(x, y, -31.1, 30.2, 60))
    fluid = a.add(vat, "HARZ immersion liquid working envelope", bath, "demfer")

    # Copy the actual roof panel, then remove only the extra material required
    # by the new cartridge. The original panel remains in the imported tree.
    source_body = original_panel.bRepBodies.item(0)
    widened_roof = parts.BREP.copy(source_body)
    original_volume = source_body.volume
    aperture = plate((x, y, 149.5), 104, 112, 12, XY, 6)
    subtract(widened_roof, aperture)
    if not 0 < widened_roof.volume < original_volume:
        raise RuntimeError("The original roof could not be machined for the loading opening.")
    top = "SpinPrinter | original top plate with new loading cutout"
    a.group(top)
    lid = a.add(top, "Original Top Vial Panel | enlarged cartridge opening", widened_roof, "panel")
    if source_body.appearance:
        lid.appearance = source_body.appearance

    hatch_skin = subtract(plate((x, y, 160.3), 120, 128, 18, XY, 8),
                          plate((x, y, 153.2), 110, 118, 25, XY, 6))
    a.add(hatch, "Opaque overlap hatch", hatch_skin, "door")
    a.add(hatch, "Hatch thumb tab", plate((x, y - 63, 166.3), 34, 15, 4, XY, 4), "accent")
    pivot_y, pivot_z = y + 65, 156.3
    for offset in (-40, 40):
        xx = x + offset
        a.add(top, "Hatch hinge axle", taper((xx - 8, pivot_y, pivot_z),
                                            (xx + 8, pivot_y, pivot_z), 2), "steel")
        a.add(top, "Hatch hinge base", box(xx - 8, pivot_y + 1, 151.175, 16, 8, 6.125), "frame")
        a.add(hatch, "Moving hinge barrel", taper((xx - 6, pivot_y, pivot_z),
                                                  (xx + 6, pivot_y, pivot_z), 4.5), "aluminum")
    return vat, hatch, top, fluid, (pivot_y, pivot_z)


def projector_adapter(a, factory_stage):
    group = "SpinPrinter | RangeVision adapter to factory XYZ stage"
    a.group(group)
    # The original NexiGo-specific bracket is a replaceable interface in
    # OpenCAL. The factory XYZ stage and auxiliary tower still carry the load.
    shoe = plate((148, 31, -34), 139, 98, 6, XY, 5)
    for yy in (8, 59):
        subtract(shoe, plate((148, yy, -34), 85, 5.5, 10, XY, 2.2))
    a.add(group, "Slotted RangeVision cradle footprint", shoe, "aluminum")
    a.add(group, "Adapting support pad on original height-adjustable tower",
          plate((168.5, 29.7, -43.4), 24, 24, 12.7, XY, 2), "dark")
    factory_body = factory_stage.bRepBodies.item(0)
    stage_clearance = parts.BREP.copy(factory_body)
    if not parts.BREP.transform(stage_clearance, translated(y=0.3)):
        raise RuntimeError("Could not create the projector stage clearance tool.")
    upright = subtract(box(159, -18.5, -32, 39, 7.2, 52),
                       parts.BREP.copy(factory_body), parts.BREP.copy(stage_clearance))
    a.add(group, "Adapter upright with clearance to stock XYZ stage", upright, "frame")
    land = plate((178.8, -15.5, 5), 38, 40, 5.5, XZ, 3)
    for bx in (171, 187):
        subtract(land, taper((bx, -20, 6), (bx, -11, 6), 1.65))
    subtract(land, parts.BREP.copy(factory_body), stage_clearance)
    a.add(group, "Adapter landing face on retained OpenCAL stage", land, "drive")
    a.add(group, "RangeVision Spectrum housing envelope, measurements pending",
          plate((148.5, 33, 3), 125, 88, 68, XY, 5), "dark")
    a.add(group, "RangeVision lens axis at the original shutter centreline",
          taper((71, AXIS[1], OPTICAL_Z), (86, AXIS[1], OPTICAL_Z), 15.5), "steel")
    a.add(group, "Projector lens envelope",
          taper((69, AXIS[1], OPTICAL_Z), (71, AXIS[1], OPTICAL_Z), 12.6), "lens")


def front_console(a):
    group = "SpinPrinter | ST7789 and KY-023 on original LCD connector"
    a.group(group)
    # Measured inclined face normal of the original OpenCAL LCD Connector.
    s = 0.4156
    c = sqrt(1 - s * s)
    u, v = (1, 0, 0), (0, s, c)
    uv = (u, v)

    def at(depth=0, lateral=0, height=0):
        return 102.5 + lateral, -154.844 - depth * c + height * s, 138 + depth * s + height * c

    chest = subtract(plate(at(10, 0, 11), 131, 68, 22, uv, 7),
                     plate(at(12, 0, 11), 123, 60, 21, uv, 5))
    a.add(group, "Single housing with rear connector face", chest, "frame")
    cover = subtract(plate(at(22, 0, 11), 131, 68, 3, uv, 7),
                     plate(at(22, -24, 11), 49.8, 37.7, 6, uv, 1.4),
                     taper(at(19, 34, 11), at(25, 34, 11), 10.4))
    a.add(group, "Removable display and joystick bezel", cover, "door")
    a.add(group, "Wide ST7789 screen", plate(at(21, -24, 11), 49, 36.9, 2, uv, 1), "display")
    a.add(group, "ST7789 module envelope", plate(at(16, -24, 11), 61, 44, 1.6, uv, 2), "board")
    a.add(group, "KY-023 joystick PCB envelope", plate(at(13, 34, 11), 34, 40, 2.0, uv, 2), "board")
    a.add(group, "Joystick boot", taper(at(22, 34, 11), at(28, 34, 11), 10, 4.5), "dark")
    a.add(group, "Joystick shaft", taper(at(19, 34, 11), at(32, 34, 11), 4), "steel")
    a.add(group, "Joystick cap", taper(at(31, 34, 11), at(42, 34, 11), 8.5, 12), "accent")
    a.add(group, "Console accent trim", plate(at(23.8, 0, -16), 105, 2.4, 0.8, uv, 0.4), "accent")


def electronics(a):
    power = "SpinPrinter | PSU and controller on original dry base"
    pi_board = "SpinPrinter | Raspberry Pi 3 Model B+"
    a.group(power)
    a.group(pi_board)
    tray = plate((44, 0, -115), 109, 175, 3, XY, 4)
    for x in (-1, 89):
        for y in (-73, 73):
            subtract(tray, plate((x, y, -115), 5.8, 15, 7, XY, 2))
    a.add(power, "Slotted power tray on original bottom plates", tray, "aluminum")
    a.add(power, "User power supply envelope 157 x 100 x 45",
          plate((44, 0, -91), 100, 157, 45, XY, 2), "frame")
    a.add(power, "TMC2209 and ESP32 slotted low-voltage carrier",
          subtract(plate((43, -111, -115), 121, 47, 3, XY, 4),
                   plate((13, -111, -115), 5, 32, 7, XY, 2),
                   plate((69, -111, -115), 5, 32, 7, XY, 2)), "aluminum")
    a.boxes(power, "board", [("ESP32-S3 Super Mini envelope", (2, -126, -106, 18, 23, 1.6)),
                              ("TMC2209 expansion board envelope", (43, -126, -106, 47, 30, 1.6))])
    a.add(power, "TMC2209 driver module", box(53, -120, -100, 18, 21, 2), "driver")
    a.add(power, "TMC2209 heat sink", box(55, -118, -98, 14, 16, 5), "steel")

    px, py, pz = -46, 108, 62
    u, v = (0, 0, 1), (1, 0, 0)
    pcb = plate((px + 28, py + 0.8, pz + 42.5), 85, 56, 1.6, (u, v), 2)
    for dx in (3.5, 52.5):
        for dz in (3.5, 61.5):
            subtract(pcb, taper((px + dx, py - 1, pz + dz), (px + dx, py + 3, pz + dz), 1.375))
            a.add(pi_board, "Pi M2.5 standoff", taper((px + dx, 104.5, pz + dz),
                                                      (px + dx, py, pz + dz), 3), "steel")
    a.add(pi_board, "Official 85 x 56 mm PCB and 58 x 49 mm mounts", pcb, "board")
    a.boxes(pi_board, "steel", [("USB stack", (px + 3.5, py + 1.6, pz + 66, 13.3, 16, 19)),
        ("USB stack", (px + 21, py + 1.6, pz + 66, 13.3, 16, 19)),
        ("Ethernet", (px + 40, py + 1.6, pz + 64, 15.0, 13.5, 21)),
        ("HDMI", (px, py + 1.6, pz + 25, 11, 6.5, 15)),
        ("Micro USB", (px, py + 1.6, pz + 7, 6, 3, 8)),
        ("SoC heat spreader", (px + 20, py + 1.6, pz + 33, 14, 2, 14))])
    a.add(pi_board, "GPIO header", box(px + 49, py + 1.6, pz + 6, 5, 9, 50), "dark")


def side_panel_finish(a, stock):
    group = "SpinPrinter | custom treatment on original side panels"
    a.group(group)
    for name in ("Door Panel", "Side Vial Panel", "Back Projector V.2"):
        required(stock, name).bRepBodies.item(0).appearance = a.pigment("panel")
    for x in (-328.45, 328.45):
        a.add(group, "On-stock side graphic strip",
              plate((x, 7, 67), 184, 3.2, 0.55, parts.YZ, 0.6), "accent")
        a.add(group, "On-stock tapered lower stripe",
              plate((x, 7, 60), 130, 1.8, 0.55, parts.YZ, 0.4), "accent")
    a.add(group, "Wet compartment door accent",
          plate((-279, -147, -78), 63, 3.4, 0.65, XZ, 0.7), "accent")


def adapt(app, output_directory):
    if not app.activeDocument or app.activeDocument.name != SOURCE_TITLE:
        raise RuntimeError("Activate the untouched OpenCAL Main Assembly STEP import first.")
    doc = app.activeDocument
    design = fusion.Design.cast(app.activeProduct)
    design.designType = fusion.DesignTypes.DirectDesignType
    root = design.rootComponent
    stock = tuple(root.allOccurrences)
    if len(stock) != 363:
        raise RuntimeError("The original 363-occurrence Onshape import was not found.")
    output = Path(output_directory)

    protected_paths = [
        o for o in stock
        if o.component.name in ("Projector Shroud", "Col Lens", "Col Lens Side Mount", "Col Lens Bottom Mount")
        or o.fullPathName.startswith("Mount Assy - NexiGo Nova Mini")
        and o.component.name not in ("NexiGo Nova Mini", "Projector Interface (NexiGo Nova Mini)")
        or "Aluminum Extrusion" in o.component.name and o.fullPathName.startswith("Frame Assembly")
    ]
    before = {o.fullPathName: signature(o, True) for o in protected_paths}

    for name in ("Thin Vial Assembly <1>", "Rotational Element <1>", "Calibration Assembly <1>",
                 "Stepper", "Hex Shaft New", "Top Plate with Motor Mount <1>", "Optoma ML1080",
                 "Mount Assy - Optoma ML1080 <1>", "NexiGo Nova Mini",
                 "Projector Interface (NexiGo Nova Mini)", "Motor Wire Guard",
                 "RP5", "24V 25A Transformer", "19V Converter Assem <1>", "Top Electronics Housing <1>",
                 "Transformer Clamp", "Switch", "LCD Knob", "LCD Screen", "LCD Base", "LCD Top", "LCD Top Cap"):
        matches = [o for o in stock if o.component.name == name]
        if not matches:
            raise RuntimeError(f"Missing replaced stock equipment {name!r}")
        for o in matches:
            o.isLightBulbOn = False
    for o in stock:
        if o.fullPathName in ("Y spacer (NexiGo Nova Mini):5", "Y spacer (NexiGo Nova Mini):6"):
            o.isLightBulbOn = False
        if o.fullPathName.startswith("Top Electronics Housing") and o.component.name.startswith("tic-t429"):
            o.isLightBulbOn = False

    a = Assembly(design)
    source_panel = required(stock, "Top Vial Panel")
    vat, hatch, top, fluid, hinge = vat_and_loading_port(a, source_panel)
    source_panel.isLightBulbOn = False
    drive = MountedDrive(design)
    drive.materials = a.materials
    drive_group, rotor, vial = parts.spindle(drive, anchor_offset=58)
    factory_stage = required(stock, "XYZ Stage")
    projector_adapter(a, factory_stage)
    front_console(a)
    electronics(a)
    side_panel_finish(a, stock)

    after = {o.fullPathName: signature(o, True) for o in protected_paths}
    if before != after:
        raise RuntimeError("Stock optical or frame geometry changed during adaptation.")
    if not all(o.isVisible for o in protected_paths):
        raise RuntimeError("Native window, optics, stock drive support or frame is hidden unexpectedly.")
    nominal_bath = a.bounds(vat, "75 mm stationary glass vat")
    if not abs((nominal_bath.maxPoint.x + nominal_bath.minPoint.x) * 5 - AXIS[0]) < 0.05:
        raise RuntimeError("The new bath is off the original vial axis.")
    cap = drive.bounds("Drop-in cartridge Ø60 mm", "Sealed cap interface to measure")
    if (cap.maxPoint.x - cap.minPoint.x) * 10 > parts.DRIVE_BORE - 3.9:
        raise RuntimeError("The 60 mm cartridge cannot clear the drive bore.")

    swing = core.Matrix3D.create()
    swing.setToRotation(-pi * 0.57, core.Vector3D.create(1, 0, 0), point(AXIS[0], *hinge))
    a.pose(hatch, swing)
    drive.pose(vial, translated(z=parts.VIAL_LIFT + 10))
    fluid.isLightBulbOn = False
    lifted_bottom = drive.bounds(vial, "Glass vial wall and bottom").minPoint.z * 10
    if lifted_bottom < 151.175 + 12:
        raise RuntimeError("The lifted cartridge has not cleared the original roof.")
    parts.camera(app, (-570, -830, 625), (-40, 0, 55), 1600, 1000,
                 output / "SpinPrinter-original-top-load.png")
    a.pose(hatch, core.Matrix3D.create())
    drive.pose(vial, core.Matrix3D.create())
    fluid.isLightBulbOn = True

    preview_targets = [required(stock, name) for name in (
        "LCD Panel Assembly <1>", "Door Assembly <1>", "Top Projector Panel Assembly <1>",
        "Side Projector Panel Assembly <1>", "Side Vial Panel",
    )]
    for o in preview_targets:
        o.isLightBulbOn = False
    for name in (top, hatch, "SpinPrinter | custom treatment on original side panels"):
        a.groups[name].isLightBulbOn = False
    parts.camera(app, (600, -910, 570), (0, 1, 0), 1600, 1000,
                 output / "SpinPrinter-original-cutaway.png")
    for o in preview_targets:
        o.isLightBulbOn = True
    for name in (top, hatch, "SpinPrinter | custom treatment on original side panels"):
        a.groups[name].isLightBulbOn = True

    doc.name = DESIGN_TITLE
    parts.camera(app, (650, -900, 565), (0, 1, 0), 1600, 1000,
                 output / "SpinPrinter-original-closed.png")
    exporter = design.exportManager
    archive = output / "SpinPrinter-OpenCAL.f3d"
    step = output / "SpinPrinter-OpenCAL.step"
    if not exporter.execute(exporter.createFusionArchiveExportOptions(str(archive))):
        raise RuntimeError("Fusion archive export failed.")
    if not exporter.execute(exporter.createSTEPExportOptions(str(step))):
        raise RuntimeError("STEP assembly export failed.")
    return {
        "occurrences_imported": len(stock), "verified_stock_occurrences": len(before),
        "added_solids": a.solid_count + drive.solid_count,
        "vial_clear_above_roof_mm": round(lifted_bottom - 151.175, 2),
        "motor_ratio": parts.DRIVE_TEETH / parts.MOTOR_TEETH,
        "files": [str(archive), str(step)],
    }
