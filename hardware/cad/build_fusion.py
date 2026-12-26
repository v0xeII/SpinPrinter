"""Build the SpinPrinter mechanical assembly inside Autodesk Fusion.

Run `build(app, output_directory)` in Fusion's Python runtime. All design
dimensions below are in mm, with the front at Y=0 and the projector facing -X.
The RangeVision module, power block and PCB carriers are layout envelopes.
"""

from math import asin, cos, pi, sin, sqrt
from pathlib import Path

import adsk.core as core
import adsk.fusion as fusion


FRAME = (650, 290, 290)
PROFILE = 20
WET_END = 205
AXIS = (108, 145)
OPTICAL_Z = 141
VAT_OUTSIDE = 75
VAT_WALL = 3
VAT_Z = 92
VIAL_DIAMETER = 30
VIAL_BOTTOM = {30: 111, 60: 116}
VIAL_TOP = {30: 173, 60: 178}
VIAL_LIFT = 198
DRIVE_BORE = 68
DRIVE_SEAT = 280
BELT_PITCH = 2
BELT_LENGTH = 380
DRIVE_TEETH = 144
MOTOR_TEETH = 36
PROJECTOR_RAIL = 505
PROJECTOR_ENVELOPE = (125, 88, 68)
POWER_ENVELOPE = (157, 100, 45)
OPEN_CAL_STLS = Path(__file__).resolve().with_name("opencal")

COLORS = {
    "aluminum": (109, 117, 127),
    "steel": (168, 176, 187),
    "frame": (53, 57, 66),
    "panel": (32, 35, 43),
    "door": (43, 47, 57),
    "dark": (19, 21, 27),
    "accent": (202, 73, 117),
    "drive": (216, 131, 69),
    "light": (231, 216, 221),
    "glass": (167, 219, 233, 52),
    "demfer": (126, 194, 212, 56),
    "resin": (241, 180, 88, 115),
    "board": (47, 108, 77),
    "driver": (77, 66, 125),
    "display": (26, 41, 54),
    "lens": (124, 155, 187),
}

POINT = core.Point3D.create
VECTOR = core.Vector3D.create
MATRIX = core.Matrix3D.create
BREP = fusion.TemporaryBRepManager.get()


def point(x, y, z):
    return POINT(x / 10, y / 10, z / 10)


def box_center(center, size, u=(1, 0, 0), v=(0, 1, 0)):
    return BREP.createBox(core.OrientedBoundingBox3D.create(
        point(*center), VECTOR(*u), VECTOR(*v), *(length / 10 for length in size)
    ))


def box(x, y, z, sx, sy, sz):
    return box_center((x + sx / 2, y + sy / 2, z + sz / 2), (sx, sy, sz))


def taper(start, end, radius, end_radius=None):
    return BREP.createCylinderOrCone(
        point(*start), radius / 10, point(*end),
        (radius if end_radius is None else end_radius) / 10,
    )


def cylinder(x, y, z, diameter, height):
    return taper((x, y, z), (x, y, z + height), diameter / 2)


def subtract(solid, *tools):
    for tool in tools:
        if not BREP.booleanOperation(solid, tool, fusion.BooleanTypes.DifferenceBooleanType):
            raise RuntimeError("Solid subtraction failed.")
    return solid


def join(solid, *additions):
    for addition in additions:
        if not BREP.booleanOperation(solid, addition, fusion.BooleanTypes.UnionBooleanType):
            raise RuntimeError("Solid union failed.")
    return solid


def plate(center, width, height, thickness, uv, corner=0):
    u, v = uv
    solid = box_center(center, (width, height, thickness), u, v)
    if corner:
        for su, sv in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            n = tuple((su * a + sv * b) / sqrt(2) for a, b in zip(u, v))
            tangent = tuple((-sv * a + su * b) / sqrt(2) for a, b in zip(u, v))
            trim = tuple(c + su * width / 2 * a + sv * height / 2 * b
                         + (16 - corner / sqrt(2)) * d
                         for c, a, b, d in zip(center, u, v, n))
            subtract(solid, box_center(trim, (32, 48, thickness + 2), n, tangent))
    return solid


XY = ((1, 0, 0), (0, 1, 0))
XZ = ((1, 0, 0), (0, 0, 1))
YZ = ((0, 1, 0), (0, 0, 1))


def extruded_profile(length):
    rail = box(-10, -10, 0, 20, 20, length)
    for x, y, w, h in ((-3, 8, 6, 3), (-5, 5.5, 10, 2.6),
                       (-3, -11, 6, 3), (-5, -8.1, 10, 2.6),
                       (8, -3, 3, 6), (5.5, -5, 2.6, 10),
                       (-11, -3, 3, 6), (-8.1, -5, 2.6, 10)):
        subtract(rail, box(x, y, -1, w, h, length + 2))
    return subtract(rail, cylinder(0, 0, -1, 4.2, length + 2))


def place(solid, origin, axis):
    result = BREP.copy(solid)
    transform = MATRIX()
    if axis == "X":
        transform.setToRotation(pi / 2, VECTOR(0, 1, 0), point(0, 0, 0))
    if axis == "Y":
        transform.setToRotation(-pi / 2, VECTOR(1, 0, 0), point(0, 0, 0))
    transform.translation = VECTOR(*(value / 10 for value in origin))
    if not BREP.transform(result, transform):
        raise RuntimeError("Rail transform failed.")
    return result


def annulus(x, y, z, outside, inside, height):
    return subtract(cylinder(x, y, z, outside, height),
                    cylinder(x, y, z - 1, inside, height + 2))


def translated(x=0, y=0, z=0):
    result = MATRIX()
    result.translation = VECTOR(x / 10, y / 10, z / 10)
    return result


class Assembly:
    def __init__(self, design):
        self.design = design
        self.root = design.rootComponent
        self.materials = {}
        self.groups = {}
        self.solid_count = 0

    def group(self, name, parent=None):
        component = self.groups[parent].component if parent else self.root
        occurrence = component.occurrences.addNewComponent(MATRIX())
        occurrence.component.name = name
        self.groups[name] = occurrence
        return occurrence

    def pigment(self, color):
        if color not in self.materials:
            values = COLORS[color]
            appearance = self.design.appearances.add(
                f"SpinPrinter | {color}", core.AppearanceSurfaceTypes.TransparentAppearanceSurface
            ) if len(values) == 4 else self.design.appearances.add(f"SpinPrinter | {color}")
            appearance.color = core.Color.create(*values) if len(values) == 4 else core.Color.create(*values, 255)
            self.materials[color] = appearance
        return self.materials[color]

    def add(self, group, name, solid, color):
        if not solid or not solid.isSolid:
            raise RuntimeError(f"Missing solid: {name}")
        body = self.groups[group].component.bRepBodies.add(solid)
        if not body:
            raise RuntimeError(f"Could not add: {name}")
        body.name = name
        body.appearance = self.pigment(color)
        self.solid_count += 1
        return body

    def boxes(self, group, color, items):
        for name, dimensions in items:
            self.add(group, name, box(*dimensions), color)

    def import_opencal(self, name, parent, filename, origin, color):
        path = OPEN_CAL_STLS / filename
        occurrence = self.group(name, parent)
        component = occurrence.component
        mesh = component.meshBodies.add(str(path), fusion.MeshUnits.MillimeterMeshUnit).item(0)
        converter = component.features.meshConvertFeatures
        setup = converter.createInput([mesh])
        setup.meshConvertMethodType = fusion.MeshConvertMethodTypes.FacetedMeshConvertMethodType
        setup.meshConvertOperationType = fusion.MeshConvertOperationTypes.BaseFeatureMeshConvertOperationType
        converter.add(setup)
        body = component.bRepBodies.item(0)
        if not body or not body.isSolid:
            raise RuntimeError(f"Could not convert {filename} to a solid.")
        body.name = filename
        body.appearance = self.pigment(color)
        self.pose(name, translated(*origin))
        self.solid_count += 1

    def pose(self, group, transform):
        occurrences = self.root.allOccurrencesByComponent(self.groups[group].component)
        occurrences.item(0).transform2 = transform

    def bounds(self, group, body):
        occurrences = self.root.allOccurrencesByComponent(self.groups[group].component)
        return occurrences.item(0).bRepBodies.itemByName(body).boundingBox


def frame(a):
    name = "01 | 2020 frame"
    a.group(name)
    length, depth, height = FRAME
    long = extruded_profile(length)
    short = extruded_profile(depth - 2 * PROFILE)
    for z, deck in ((10, "Lower"), (height - 10, "Upper")):
        for y, edge in ((10, "front"), (depth - 10, "rear")):
            a.add(name, f"{deck} {edge} | 650 mm", place(long, (0, y, z), "X"), "frame")
        cross_members = (10, WET_END, length - 10, PROJECTOR_RAIL) if z == 10 else (10, WET_END, length - 10)
        for index, x in enumerate(cross_members, 1):
            a.add(name, f"{deck} crossmember {index} | 250 mm", place(short, (x, 20, z), "Y"), "frame")
    for x, row in ((10, "Left"), (WET_END, "Partition"), (640, "Right")):
        for y, edge in ((10, "front"), (280, "rear")):
            a.add(name, f"{row} {edge} post | 250 mm", place(short, (x, y, 20), "Z"), "frame")
    for x in (32, 320, 618):
        for y in (10, 280):
            a.add(name, "Elastomer foot", cylinder(x, y, -12, 19, 12), "dark")
    for x in (24, WET_END + 2, 610):
        for y in (20, 258):
            for z in (20, 250):
                bracket = subtract(box(x, y, z, 16, 12, 20), box(x + 3, y - 1, z + 3, 14, 14, 18))
                a.add(name, "2020 internal corner angle", bracket, "steel")


def housing(a):
    cover = "02 | SpinPrinter enclosure"
    door = "Wet bay access door"
    top = "Removable top covers"
    hatch = "Hinged top loading hatch"
    right = "Removable optics side"
    a.group(cover)
    a.group(door, cover)
    a.group(top, cover)
    a.group(hatch, top)
    a.group(right, cover)

    a.add(door, "Opaque chamfered wet bay door", plate((109, -3, 145), 170, 242, 3, XZ, 7), "door")
    a.add(door, "Door inner light overlap", plate((109, -0.5, 145), 159, 231, 2, XZ, 6), "dark")
    a.add(door, "Door inset", plate((105, -5, 146), 145, 208, 1.4, XZ, 15), "panel")
    a.add(door, "Vertical pull, grip bridge", plate((164, -15, 146), 12, 68, 5, XZ, 3), "accent")
    a.boxes(door, "accent", [("Grip upper spacer", (159, -15, 169, 10, 11, 7)),
                              ("Grip lower spacer", (159, -15, 116, 10, 11, 7))])
    for z in (57, 233):
        a.add(door, "Moving hinge barrel", cylinder(22, -4, z, 10, 18), "aluminum")
        a.add(cover, "Fixed hinge pin", cylinder(22, -4, z - 5, 4, 28), "steel")
        a.add(cover, "Fixed hinge leaf", box(12, -6, z - 4, 7, 6, 7), "aluminum")
    a.boxes(cover, "dark", [("Left light seal jamb", (19, 2, 19, 9, 4, 250)),
                             ("Right light seal jamb", (191, 2, 19, 17, 4, 250)),
                             ("Upper light seal", (19, 2, 260, 189, 4, 12)),
                             ("Lower light seal", (19, 2, 18, 189, 4, 4))])

    a.add(cover, "Left solid side", plate((-2, 145, 145), 266, 252, 3, YZ, 9), "panel")
    a.add(cover, "Left removable access insert", plate((-4, 146, 146), 216, 203, 1.4, YZ, 16), "door")
    a.add(cover, "Left panel accent", plate((-5, 145, 58), 177, 4, 1.0, YZ, 1), "accent")
    a.add(cover, "Wet rear splash panel", plate((106, 292, 145), 182, 252, 3, XZ, 8), "panel")
    a.add(cover, "Wet bay bottom catch liner", box(23, 22, 20, 163, 247, 2), "dark")

    vent = plate((651, 145, 145), 266, 252, 3, YZ, 11)
    for y in range(56, 226, 17):
        subtract(vent, plate((651, y, 65), 6, 41, 7, YZ, 2))
    a.add(right, "Vented chamfered right access panel", vent, "panel")
    a.add(right, "Vent light shield offset 13 mm", plate((638, 140, 65), 197, 64, 2, YZ, 5), "dark")
    a.add(right, "Right panel accent", plate((653, 145, 228), 187, 4, 1.5, YZ, 1), "accent")
    a.add(right, "Raised side insert", plate((653, 145, 167), 204, 96, 1.6, YZ, 14), "door")
    rear = plate((416, 292, 145), 430, 252, 3, XZ, 8)
    for x in range(324, 522, 19):
        subtract(rear, plate((x, 292, 63), 7, 32, 7, XZ, 2))
    subtract(rear, plate((565, 292, 111), 95, 37, 7, XZ, 3))
    a.add(cover, "Dry bay rear with low vents", rear, "panel")
    a.add(cover, "Rear vent light shield", box(307, 277, 43, 225, 2, 44), "dark")
    rear_plate = plate((565, 295, 111), 109, 49, 3, XZ, 4)
    for x in (522, 608):
        subtract(rear_plate, taper((x, 292, 111), (x, 298, 111), 1.7))
    a.add(cover, "Removable blank rear connector plate", rear_plate, "frame")
    a.add(cover, "Dry bay floor", box(216, 20, 20, 412, 250, 2), "dark")

    lid = plate((102, 145, 292), 204, 270, 4, XY, 5)
    subtract(lid, plate((108, 145, 292), 104, 112, 10, XY, 6))
    a.add(top, "Wet bay roof with top insertion opening", lid, "panel")
    hood = subtract(plate((108, 145, 303), 120, 128, 18, XY, 8),
                    plate((108, 145, 296), 110, 118, 25, XY, 6))
    a.add(hatch, "Opaque top hatch with overlap skirt", hood, "door")
    a.add(hatch, "Shallow top hatch pull tab", plate((108, 82, 309), 34, 15, 4, XY, 4), "accent")
    for x in (68, 148):
        a.add(top, "Fixed top hinge axle", taper((x - 8, 210, 299), (x + 8, 210, 299), 2), "steel")
        a.add(hatch, "Moving top hinge barrel", taper((x - 6, 210, 299), (x + 6, 210, 299), 4.5), "aluminum")
        a.add(top, "Top hinge standoff", box(x - 8, 211, 294, 16, 8, 6), "frame")
    a.add(top, "Dry bay roof", plate((428, 145, 292), 444, 270, 4, XY, 5), "panel")
    a.add(top, "Roof seam trim", plate((406, 34, 295), 366, 4, 2, XY, 1), "accent")
    a.add(cover, "Central front stile", plate((203, -3, 145), 16, 242, 3, XZ, 3), "dark")

    a.add(cover, "Opaque dry bay front panel", plate((422, -3, 145), 419, 252, 3, XZ, 9), "panel")
    a.add(cover, "Front decorative strip", plate((416, -5, 48), 374, 4, 1.5, XZ, 1), "accent")
    a.add(cover, "Front inset bevel", plate((319, -5, 159), 130, 78, 1.4, XZ, 11), "door")
    a.add(cover, "SpinPrinter emblem ring",
          subtract(taper((319, -7, 159), (319, -5, 159), 20),
                   taper((319, -8, 159), (319, -4, 159), 16)), "accent")
    for angle in (0, 2 * pi / 3, 4 * pi / 3):
        a.add(cover, "Emblem vane", box_center(
            (319 + 7 * cos(angle), -6.2, 159 + 7 * sin(angle)), (17, 3.2, 1.2),
            (cos(angle + 0.45), 0, sin(angle + 0.45)),
            (-sin(angle + 0.45), 0, cos(angle + 0.45))), "light")
    return door, top, hatch, right


def wet_bay(a):
    support = "03 | Fixed vat bed"
    bath = "Glass vat 75 x 75 x 75"
    a.group(support)
    a.group(bath, support)
    x, y = AXIS
    half = VAT_OUTSIDE / 2
    inside = VAT_OUTSIDE - 2 * VAT_WALL
    a.boxes(support, "frame", [
        ("Static left riser", (30, 72, 30, 14, 146, 55)),
        ("Static right riser", (172, 72, 30, 14, 146, 55)),
        ("Left floor anchor", (23, 70, 26, 28, 150, 4)),
        ("Right floor anchor", (165, 70, 26, 28, 150, 4)),
    ])
    for y_anchor in (79, 211):
        span = box(5, y_anchor - 9, 22, 205, 18, 4)
        for sx in (10, WET_END):
            subtract(span, cylinder(sx, y_anchor, 21, 5.4, 6))
            a.add(support, "Vat shelf M5 anchor", cylinder(sx, y_anchor, 26, 8.5, 2.8), "steel")
            a.add(support, "Vat shelf floor shim", annulus(sx, y_anchor, 20, 14, 5.4, 2), "aluminum")
        a.add(support, "Vat shelf base cross strap", span, "aluminum")
    tray = subtract(plate((x, y, 87), 155, 151, 8, XY, 7),
                    plate((x, y, 93), 145, 141, 8, XY, 5))
    a.add(support, "Stationary spill tray", tray, "panel")
    a.add(support, "Cuvette elastomer seat", plate((x, y, 90.5), 85, 85, 3, XY, 5), "dark")
    a.boxes(support, "accent", [
        ("Left cuvette locating stop", (x - half - 4.5, y - half, 90, 4, 71, 5)),
        ("Right cuvette locating stop", (x + half + 0.5, y - half, 90, 4, 71, 5)),
        ("Rear cuvette locating stop", (x - half, y + half + 0.5, 90, 75, 4, 5)),
    ])
    outer = box(x - half, y - half, VAT_Z, VAT_OUTSIDE, VAT_OUTSIDE, VAT_OUTSIDE)
    cavity = box(x - inside / 2, y - inside / 2, VAT_Z + VAT_WALL, inside, inside, VAT_OUTSIDE)
    a.add(bath, "Fixed glass cuvette, open at top", subtract(outer, cavity), "glass")
    fluid = box(x - inside / 2 + 0.1, y - inside / 2 + 0.1, VAT_Z + VAT_WALL + 0.1,
                inside - 0.2, inside - 0.2, 62.8)
    fluid = subtract(fluid, cylinder(x, y, VIAL_BOTTOM[VIAL_DIAMETER] - 0.1, VIAL_DIAMETER + 0.2, 60))
    a.add(bath, "HARZ immersion liquid working level", fluid, "demfer")
    return bath


def drive_dimensions():
    large, small = (n * BELT_PITCH / (2 * pi) for n in (DRIVE_TEETH, MOTOR_TEETH))
    delta = large - small
    low, high = 70.0, 115.0
    for _ in range(32):
        center = (low + high) / 2
        length = 2 * sqrt(center**2 - delta**2) + pi * (large + small) + 2 * delta * asin(delta / center)
        if length < BELT_LENGTH:
            low = center
        else:
            high = center
    return large, small, (low + high) / 2


def belt_blank(x, y, z, large, small, center, width):
    sine = (large - small) / center
    cosine = sqrt(1 - sine**2)
    hull = box(x - large, y, z, 2 * large, center + small * sine, width)
    for sign in (-1, 1):
        normal = (sign * cosine, sine, 0)
        tangent = (-sine, sign * cosine, 0)
        clip = box_center((x + (large + 75) * normal[0], y + (large + 75) * normal[1], z + width / 2),
                          (150, 350, width + 2), normal, tangent)
        subtract(hull, clip)
    return join(hull, cylinder(x, y, z, 2 * large, width),
                cylinder(x, y + center, z, 2 * small, width))


def lugs(x, y, z, radial, tangential, height):
    for angle in (pi / 2, 7 * pi / 6, 11 * pi / 6):
        u = (cos(angle), sin(angle), 0)
        v = (-sin(angle), cos(angle), 0)
        yield box_center((x + 37.5 * u[0], y + 37.5 * u[1], z), (radial, tangential, height), u, v)


def spindle(a, anchor_offset=72):
    drive = "04 | Top-load belt drive"
    rotor = "Open-bore rotor and axial retention"
    cartridges = "Top-loading glass cartridges"
    a.group(drive)
    a.group(rotor, drive)
    a.group(cartridges)
    x, y = AXIS
    large, small, center = drive_dimensions()
    motor_y = y + center

    bridge = subtract(plate((x, y, 240), 172, 122, 8, XY, 8), cylinder(x, y, 234, 88, 13))
    for dx in (-anchor_offset, anchor_offset):
        for dy in (-45, 45):
            subtract(bridge, cylinder(x + dx, y + dy, 234, 5.4, 13))
            a.add(drive, "M5 bearing cross plate fastener", cylinder(x + dx, y + dy, 244, 8.5, 3), "steel")
    a.add(drive, "Bearing cross plate", bridge, "aluminum")
    a.boxes(drive, "frame", [
        ("Left upper bridge rail", (x - anchor_offset - 7.5, 20, 232, 15, 250, 7)),
        ("Right upper bridge rail", (x + anchor_offset - 7.5, 20, 232, 15, 250, 7)),
        ("Rear motor bridge rail", (32, 260, 245, 155, 10, 7)),
    ])
    for dx in (-anchor_offset, anchor_offset):
        for attachment_y, ledge_y in ((23, 20), (267, 252)):
            pin = taper((x + dx, attachment_y - 5, 280), (x + dx, attachment_y + 5, 280), 2.7)
            body = subtract(plate((x + dx, attachment_y, 256), 18, 55, 5, XZ, 4), pin)
            join(body, box(x + dx - 9, ledge_y, 228.5, 18, 18, 5))
            a.add(drive, "Drop bracket anchored to upper 2020", body, "aluminum")
            a.add(drive, "M5 upper 2020 anchor", taper(
                (x + dx, attachment_y - 2, 280), (x + dx, attachment_y + 2, 280), 4.2), "steel")
    a.add(drive, "Stationary bearing housing", annulus(x, y, 244, 106, 95.2, 22), "frame")
    a.add(drive, "Bearing outer race keeper", annulus(x, y, 266, 106, 91, 2), "aluminum")
    for i, z in enumerate((244, 256), 1):
        a.add(drive, f"61815 bearing {i} outer ring", annulus(x, y, z, 95, 90.5, 10), "steel")
        a.add(rotor, f"61815 bearing {i} inner ring", annulus(x, y, z, 80, 75, 10), "steel")
        a.add(drive, f"61815 bearing {i} seal", annulus(x, y, z + 0.3, 90.4, 80.1, 9.4), "dark")
    a.add(rotor, "Continuous 68 mm drop-through bore", annulus(x, y, 241, 75, DRIVE_BORE, 28), "aluminum")
    a.add(rotor, "Lower shoulder retaining the rotor", annulus(x, y, 241, 83, DRIVE_BORE, 3), "aluminum")
    a.add(rotor, "144T GT2 driven ring pitch envelope", annulus(x, y, 268, 2 * large, DRIVE_BORE, 6), "drive")

    seat = annulus(x, y, 274, 96, DRIVE_BORE, DRIVE_SEAT - 274)
    subtract(seat, *lugs(x, y, 279.1, 7.3, 7.2, 5), *(
        taper((x + side * 33, y, 277.3), (x + side * 50, y, 277.3), 2.5)
        for side in (-1, 1)
    ))
    a.add(rotor, "Indexing seat with three positive torque pockets", seat, "frame")
    for side in (-1, 1):
        a.add(rotor, "M5 spring plunger insert",
              taper((x + side * 36.2, y, 277.3), (x + side * 48, y, 277.3), 2.5), "steel")
        a.add(rotor, "Spring detent ball",
              BREP.createSphere(point(x + side * 34.5, y, 277.3), 0.15), "steel")
    for angle in (pi / 2, 7 * pi / 6, 11 * pi / 6):
        u, v = (cos(angle), sin(angle), 0), (-sin(angle), cos(angle), 0)
        a.add(rotor, "Torque pocket alignment mark",
              box_center((x + 44.5 * u[0], y + 44.5 * u[1], 280.2), (3, 3, 0.4), u, v), "light")

    motor_mount = plate((x, motor_y, 254), 76, 53, 5, XY, 5)
    subtract(motor_mount, plate((x, motor_y, 254), 23, 31, 9, XY, 3))
    for dx in (-15.5, 15.5):
        for dy in (-15.5, 15.5):
            subtract(motor_mount, plate((x + dx, motor_y + dy, 254), 3.5, 10, 9, XY, 1.25))
    a.add(drive, "Slotted motor mount for belt tension", motor_mount, "aluminum")
    for dx in (-29, 29):
        bridge_arm = box(x + dx - 4, 153, 246, 8, 108, 5.5)
        subtract(bridge_arm, cylinder(x, y, 245, 106.2, 8))
        a.add(drive, "Motor mount extension", bridge_arm, "frame")
    a.add(drive, "Stationary 42 mm NEMA17", plate((x, motor_y, 231.5), 42, 42, 40, XY, 2.5), "dark")
    a.add(drive, "NEMA17 5 mm shaft", cylinder(x, motor_y, 251.5, 5, 24), "steel")
    a.add(drive, "36T GT2 motor pulley pitch envelope", annulus(x, motor_y, 268, 2 * small, 5, 6), "steel")
    a.add(drive, "Motor pulley retaining flange", annulus(x, motor_y, 274, 2 * small + 2, 5, 1.3), "aluminum")
    belt = belt_blank(x, y, 268, large + 2.6, small + 2.6, center, 6)
    belt = subtract(belt, belt_blank(x, y, 267, large, small, center, 8))
    a.add(drive, "GT2 380 mm belt, 6 mm wide", belt, "dark")

    selected = None
    for diameter in (30, 60):
        group = f"Drop-in cartridge Ø{diameter} mm"
        occurrence = a.group(group, cartridges)
        bottom, top = VIAL_BOTTOM[diameter], VIAL_TOP[diameter]
        a.add(group, "Glass vial wall and bottom",
              subtract(cylinder(x, y, bottom, diameter, top - bottom),
                       cylinder(x, y, bottom + 2, diameter - 4, top - bottom)), "glass")
        a.add(group, "Resin fill envelope", cylinder(x, y, bottom + 2.1, diameter - 4.2, 155 - bottom - 2.1), "resin")
        a.add(group, "Sealed cap interface to measure", cylinder(x, y, top, diameter + 4, 7), "accent")
        a.add(group, "Cap elastomer gasket", annulus(x, y, top - 1.2, diameter + 1, diameter - 4, 1.2), "dark")
        a.add(group, "Rigid 12 mm cartridge stem", cylinder(x, y, top + 7, 12, 272 - top - 7), "aluminum")
        pilot = join(
            taper((x, y, 270), (x, y, 273), 32.3, 33.7),
            cylinder(x, y, 272.95, 67.4, 4.1),
        )
        join(pilot, cylinder(x, y, 276.95, 65.6, 1.2), cylinder(x, y, 278.1, 67.4, 2.1),
             cylinder(x, y, 280, 82, 4))
        a.add(group, "Self-centering pilot, detent groove and shoulder", pilot, "accent")
        a.add(group, "Cartridge alignment mark", box(x - 1.5, y + 35, 284, 3, 4, 0.4), "light")
        for key in lugs(x, y, 278.55, 6, 6, 2.9):
            a.add(group, "Positive torque lug", key, "drive")
        handle = join(plate((x, y, 299), 34, 10, 5, XY, 3),
                      box(x - 15, y - 4, 284, 5, 8, 15),
                      box(x + 10, y - 4, 284, 5, 8, 15))
        a.add(group, "Mini finger pull handle", handle, "accent")
        occurrence.isLightBulbOn = diameter == VIAL_DIAMETER
        if diameter == VIAL_DIAMETER:
            selected = group
    return drive, rotor, selected


def optics(a):
    group = "05 | OpenCAL optical mount adapted to RangeVision"
    stand = "OpenCAL-style projector stand and locators"
    stages = "XZ stage and RangeVision interface"
    support = "OpenCAL adjustable cantilever support"
    module = "RangeVision Spectrum | interface to measure"
    a.group(group)
    a.group(stand, group)
    a.group(stages, group)
    a.group(support, group)
    a.group(module, stages)
    _, y = AXIS
    firewall = subtract(box(WET_END, 21, 22, 3, 248, 247),
                        box(WET_END - 1, 94, 108, 5, 102, 61))
    a.add(group, "Light partition with optical aperture", firewall, "dark")
    a.add(group, "Open aperture frame for projector stock lens",
          subtract(box(208, 92, 106, 10, 106, 65), box(207, 94, 108, 12, 102, 61)), "frame")

    x = PROJECTOR_RAIL
    stand_y = 102
    foot = plate((x, stand_y, 23), 27, 78, 6, XY, 5)
    for cy in (stand_y - 30, stand_y + 30):
        subtract(foot, cylinder(x, cy, 19, 5.4, 8))
    a.add(stand, "Upright stand foot on the projector crossrail", foot, "aluminum")
    stand_body = join(plate((x, stand_y, 75), 22, 31, 100, XY, 4),
                      plate((x, stand_y, 110), 30, 32, 31, XY, 4))
    subtract(stand_body, box(x - 18, stand_y - 18, 116, 36, 36, 17))
    a.add(stand, "Projector stand, scaffold based on OpenCAL", stand_body, "aluminum")
    for cy in (stand_y - 30, stand_y + 30):
        locator = plate(((x + 640) / 2, cy, 23), 145, 15, 6, XY, 4)
        for bx in (x, 640):
            subtract(locator, cylinder(bx, cy, 19, 5.4, 8))
            a.add(stand, "M5 locator fastener", cylinder(bx, cy, 25.8, 8.5, 2.8), "steel")
        a.add(stand, "Y locator to the end rail", locator, "frame")
    a.add(stand, "X stop on the projector crossrail", plate((x, 44, 23), 19, 36, 6, XY, 3), "frame")
    a.import_opencal("Original XY stage core", stand, "xy-stage-core.stl", (x - 50, stand_y, 20), "steel")

    saddle = subtract(plate((x, stand_y, 131), 42, 48, 40, XY, 6),
                      plate((x, stand_y, 125), 34.2, 35.2, 34, XY, 2))
    a.add(stages, "Rebuilt XZ stage housing", saddle, "drive")
    for dx in (-12, 12):
        for z in (119, 139):
            a.add(stages, "40 mm guide pin",
                  taper((x + dx, stand_y - 20, z), (x + dx, stand_y + 20, z), 1.5), "steel")
    for z in (119, 139):
        a.add(stages, "Fine adjustment screw",
              taper((x, stand_y - 30, z), (x, stand_y - 23, z), 3), "steel")
    a.add(stages, "Retained top adjustment screw", cylinder(x + 11, stand_y + 6, 150, 6, 4), "steel")

    # The exact optical and bolt datum of the donor module is to be measured.
    shoe = subtract(plate((485, 138, 105), 96, 98, 6, XY, 6),
                    plate((466, 143, 105), 37, 5, 10, XY, 2),
                    plate((498, 143, 105), 20, 5, 10, XY, 2))
    a.add(stages, "Replaceable slotted RangeVision adapter", shoe, "aluminum")
    a.add(stages, "Interface shoulder linking adapter to XZ stage", box(512, 118, 108, 16, 18, 33), "frame")
    a.add(stages, "Back support for the RangeVision adapter", plate((531, 135, 130), 89, 50, 6, YZ, 4), "frame")

    # Native meshes share the same +Z direction. The printed post centers are
    # Y=-15 and Y=-16.078 in their respective files.
    a.add(support, "RangeVision-specific height spacer", box(x - 11, 127, 20, 22, 84, 15), "frame")
    a.import_opencal("Original projector support base", support, "projector-support-bottom.stl",
                     (x, 169, 35), "aluminum")
    a.import_opencal("Original adjustable projector support top", support, "projector-support-top.stl",
                     (x, 170.078, 63), "aluminum")
    a.add(support, "Adjustable support contact pad", plate((x, 154, 101.5), 24, 24, 1.5, XY, 2), "dark")

    sx, sy, sz = PROJECTOR_ENVELOPE
    a.add(module, "Provisional module keep-out", plate((410 + sx / 2, y, 108 + sz / 2),
                                                       sx, sy, sz, XY, 6), "dark")
    a.add(module, "Provisional optical nose",
          taper((397, y, OPTICAL_Z), (410, y, OPTICAL_Z), 17), "aluminum")
    a.add(module, "Lens datum facing the vial",
          taper((396, y, OPTICAL_Z), (398, y, OPTICAL_Z), 13), "lens")
    return group


def electronics(a):
    dry = "06 | Dry electronics deck"
    pi_board = "Raspberry Pi 3 Model B+"
    psu = "User power supply | envelope"
    controller = "ESP32-S3 Super Mini and TMC2209 carrier"
    a.group(dry)
    a.group(pi_board, dry)
    a.group(psu, dry)
    a.group(controller, dry)
    a.add(dry, "Removable low voltage carrier sheet", plate((328, 144, 27), 198, 218, 3, XY, 6), "frame")
    a.add(dry, "Cable trough along rear edge", box(240, 251, 30, 178, 13, 9), "dark")
    px, py, pz = 249, 51, 40
    # 85 x 56 PCB, four Ø2.75 holes on the official 58 x 49 pattern.
    pcb = plate((px + 42.5, py + 28, pz + 0.8), 85, 56, 1.6, XY, 2)
    for dx in (3.5, 61.5):
        for dy in (3.5, 52.5):
            subtract(pcb, cylinder(px + dx, py + dy, pz - 1, 2.75, 4))
            a.add(pi_board, "Pi M2.5 mounting standoff", annulus(px + dx, py + dy, 28.5, 6, 2.5, 11.5), "steel")
    a.add(pi_board, "Pi PCB with four mounting holes", pcb, "board")
    a.boxes(pi_board, "steel", [("USB stack 1", (px + 66, py + 4, pz + 1.6, 19, 13.3, 16)),
        ("USB stack 2", (px + 66, py + 22, pz + 1.6, 19, 13.3, 16)),
        ("Ethernet", (px + 64, py + 40, pz + 1.6, 21, 15, 13.5)),
        ("HDMI", (px + 25, py, pz + 1.6, 15, 11, 6.5)),
        ("Micro USB", (px + 7, py, pz + 1.6, 8, 6, 3)),
        ("SoC heat spreader", (px + 33, py + 20, pz + 1.6, 14, 14, 2))])
    a.boxes(pi_board, "dark", [("GPIO header envelope", (px + 6, py + 49, pz + 1.6, 50, 5, 9)),
                               ("microSD access", (px - 2, py + 18, pz - 2, 12, 13, 2))])

    sx, sy, sz = POWER_ENVELOPE
    seat = box(238, 140, 30, 169, 113, 3)
    for x in (251, 385):
        subtract(seat, plate((x, 150, 32), 12, 4, 7, XY, 1),
                 plate((x, 247, 32), 12, 4, 7, XY, 1))
    a.add(psu, "Slotted PSU mounting tray", seat, "aluminum")
    a.add(psu, "Provisional power supply volume", plate((244 + sx / 2, 145 + sy / 2, 33 + sz / 2),
                                                       sx, sy, sz, XY, 2), "frame")
    a.add(psu, "Protected connector clearance", box(259, 244, 41, 105, 10, 21), "dark")

    bracket = box(344, 44, 28.5, 59, 76, 3)
    for cx in (351, 396):
        subtract(bracket, plate((cx, 81, 30), 4, 63, 7, XY, 1))
    a.add(controller, "Common slotted electronics shelf", bracket, "aluminum")
    a.boxes(controller, "board", [("ESP32-S3 Super Mini envelope", (358, 55, 38, 18, 23, 1.6)),
                                  ("TMC2209 breakout envelope", (353, 88, 38, 44, 26, 1.6))])
    a.boxes(controller, "driver", [("TMC2209 module", (364, 89, 43, 16, 21, 2))])
    a.boxes(controller, "dark", [("ESP32 USB clearance", (363, 50, 39, 9, 8, 4)),
                                 ("Driver terminal envelope", (383, 89, 40, 13, 22, 9))])
    a.add(controller, "Driver heat sink", plate((372, 100, 48), 13, 16, 6, XY, 1), "steel")


def controls(a):
    mount = "07 | Top rail controller mount"
    pod = "23 degree display and joystick console"
    a.group(mount)
    a.group(pod, mount)
    x, y, z = 535, -34, 260
    sx, jx = x - 25, x + 30
    front = plate((x, y - 7, z), 119, 64, 3, XZ, 7)
    subtract(front, plate((sx, y - 7, z), 50.2, 38.2, 8, XZ, 2),
             taper((jx, y - 11, z), (jx, y - 3, z), 10.5))
    a.add(pod, "Common removable control face", front, "door")
    shell = subtract(plate((x, y + 4, z), 119, 64, 20, XZ, 7),
                     plate((x, y, z), 111, 56, 23, XZ, 6))
    a.add(pod, "Controller pod shell", shell, "frame")
    a.add(pod, "Landscape ST7789 active area envelope",
          plate((sx, y - 6, z), 49, 37, 2, XZ, 1), "display")
    a.add(pod, "ST7789 carrier envelope", plate((sx, y + 1, z), 61, 44, 1.6, XZ, 2), "board")
    a.add(pod, "Recessed KY-023 bezel ring",
          subtract(taper((jx, y - 9, z), (jx, y - 5, z), 14),
                   taper((jx, y - 10, z), (jx, y - 4, z), 10.5)), "frame")
    a.add(pod, "Opaque joystick boot",
          taper((jx, y - 5, z), (jx, y - 11.5, z), 10.4, 4.5), "dark")
    a.add(pod, "Joystick cap", taper((jx, y - 25, z), (jx, y - 13, z), 12, 9), "accent")
    a.add(pod, "Joystick stem", taper((jx, y - 13, z), (jx, y + 7, z), 4), "steel")
    a.add(pod, "KY-023 board envelope", plate((jx, y + 8, z), 34, 40, 2, XZ, 2), "board")
    a.add(pod, "Console trim line", plate((x, y - 9, z - 26), 85, 2, 0.8, XZ, 0.4), "accent")
    for bx in (492, 578):
        a.add(mount, "Cantilever to front top 2020 rail", plate((bx, -14, 279), 15, 36, 6, XY, 2.5), "frame")
        a.add(mount, "Console top rail M5 fastener", taper((bx, -8, 279), (bx, 1, 279), 4.2), "steel")
    tilt = MATRIX()
    tilt.setToRotation(-23 * pi / 180, VECTOR(1, 0, 0), point(x, y, z))
    a.pose(pod, tilt)
    return mount


def camera(app, eye, target, width, height, path):
    viewport = app.activeViewport
    view = viewport.camera
    view.isSmoothTransition = False
    view.cameraType = core.CameraTypes.OrthographicCameraType
    view.eye = point(*eye)
    view.target = point(*target)
    view.upVector = VECTOR(0, 0, 1)
    view.isFitView = True
    viewport.camera = view
    viewport.refresh()
    adsk_do_events()
    if path and not viewport.saveAsImageFile(str(path), width, height):
        raise RuntimeError(f"Could not save preview {path.name}")


def adsk_do_events():
    import adsk
    adsk.doEvents()


def build(app, output_directory):
    output = Path(output_directory)
    output.mkdir(parents=True, exist_ok=True)
    doc = app.documents.add(core.DocumentTypes.FusionDesignDocumentType)
    doc.name = "SpinPrinter | R02 top-load"
    design = fusion.Design.cast(app.activeProduct)
    design.designType = fusion.DesignTypes.DirectDesignType
    try:
        return populate(app, doc, design, output)
    except Exception:
        doc.close(False)
        raise


def populate(app, doc, design, output):
    a = Assembly(design)
    frame(a)
    _, _, hatch, _ = housing(a)
    vat = wet_bay(a)
    drive, _, vial = spindle(a)
    projector = optics(a)
    electronics(a)
    control = controls(a)
    cover = "02 | SpinPrinter enclosure"
    frame_group = "01 | 2020 frame"
    control_group = "06 | Dry electronics deck"
    glass = "Glass vial wall and bottom"

    fit = {}
    for diameter in (30, 60):
        variant = f"Drop-in cartridge Ø{diameter} mm"
        cap = a.bounds(variant, "Sealed cap interface to measure")
        cap_diameter = (cap.maxPoint.x - cap.minPoint.x) * 10
        radial = (DRIVE_BORE - cap_diameter) / 2
        assert radial >= 1.95, f"The Ø{diameter} cartridge cannot pass the rotor."
        assert 34.5 - 1.5 - cap_diameter / 2 >= 0.95, f"The Ø{diameter} cap meets a detent ball."
        assert a.bounds(variant, "Mini finger pull handle").maxPoint.z * 10 <= 308.5 - 5
        fit[diameter] = round(radial, 2)
    surface = a.bounds(vat, "Fixed glass cuvette, open at top")
    assert 28 < surface.minPoint.x * 10 < surface.maxPoint.x * 10 < 191
    assert 22 < surface.minPoint.z * 10 < surface.maxPoint.z * 10 < 260
    assert (VAT_OUTSIDE - 2 * VAT_WALL - 60) / 2 == 4.5

    a.groups[cover].isLightBulbOn = False
    camera(app, (760, -820, 710), (325, 140, 150), 1600, 1000, output / "R02-internal.png")
    a.groups[cover].isLightBulbOn = True

    roof_swing = MATRIX()
    roof_swing.setToRotation(-pi * 0.57, VECTOR(1, 0, 0), point(108, 210, 299))
    a.pose(hatch, roof_swing)
    a.pose(vial, translated(z=VIAL_LIFT))
    lifted = a.bounds(vial, glass)
    assert lifted.minPoint.z * 10 >= 299 + 8
    assert abs(a.bounds(vat, "Fixed glass cuvette, open at top").minPoint.z - surface.minPoint.z) < 0.005
    a.groups[vat].component.bRepBodies.itemByName("HARZ immersion liquid working level").isLightBulbOn = False
    camera(app, (-520, -780, 590), (285, 120, 180), 1600, 1000, output / "R02-top-loading.png")

    a.groups[cover].isLightBulbOn = False
    for name in (frame_group, projector, control_group, control):
        a.groups[name].isLightBulbOn = False
    camera(app, (436, -400, 630), (108, 145, 245), 1600, 1000, output / "R02-drive.png")
    a.pose(vial, MATRIX())
    a.pose(hatch, MATRIX())
    a.groups[vat].component.bRepBodies.itemByName("HARZ immersion liquid working level").isLightBulbOn = True

    for name in (drive, "03 | Fixed vat bed", "Top-loading glass cartridges"):
        a.groups[name].isLightBulbOn = False
    a.groups[projector].isLightBulbOn = True
    a.groups[projector].component.bRepBodies.itemByName("Light partition with optical aperture").isLightBulbOn = False
    a.groups[projector].component.bRepBodies.itemByName("Open aperture frame for projector stock lens").isLightBulbOn = False
    camera(app, (648, -382, 355), (520, 145, 98), 1600, 1000, output / "R02-projector-mount.png")
    a.groups[projector].component.bRepBodies.itemByName("Light partition with optical aperture").isLightBulbOn = True
    a.groups[projector].component.bRepBodies.itemByName("Open aperture frame for projector stock lens").isLightBulbOn = True
    for name in (cover, frame_group, control_group, control, drive, "03 | Fixed vat bed", "Top-loading glass cartridges"):
        a.groups[name].isLightBulbOn = True
    camera(app, (720, -896, 610), (325, 140, 153), 1600, 1000, output / "R02-closed.png")

    exporter = design.exportManager
    archive = output / "SpinPrinter-R02.f3d"
    if not exporter.execute(exporter.createFusionArchiveExportOptions(str(archive))):
        raise RuntimeError("Fusion archive export failed.")
    step = output / "SpinPrinter-R02.step"
    if not exporter.execute(exporter.createSTEPExportOptions(str(step))):
        raise RuntimeError("STEP assembly export failed.")
    return {
        "document": doc.name, "solids": a.solid_count, "components": len(a.groups),
        "radial_loading_clearance_mm": fit, "motor_center_distance_mm": round(drive_dimensions()[2], 2),
        "ratio": DRIVE_TEETH / MOTOR_TEETH, "files": [str(archive), str(step)],
    }
