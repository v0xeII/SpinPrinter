"""Support-free P08 pull tab on the original cartridge screw pattern."""

from math import hypot, sqrt

import adsk.fusion as fusion

from build_fusion import BREP, XZ, box, box_center, cylinder, join, plate, subtract


BODY_NAME = "P08 | Flat-print vial pull tab"
BASE_Z = 142
SEAT_Z = 145
SCREW_OFFSET = 12
THICKNESS = 9
BORE = 3.4


def tapered_web(x, y, low, high, bottom, top):
    """Make an XZ trapezoid with a constant thickness along Y."""
    shape = box(x - max(bottom, top), y - THICKNESS / 2, low,
                2 * max(bottom, top), THICKNESS, high - low)
    span = hypot(top - bottom, high - low)
    for sign in (-1, 1):
        nx, nz = sign * (high - low) / span, (bottom - top) / span
        edge = x + sign * (bottom + top) / 2, y, (high + low) / 2
        cutter = box_center((edge[0] + 10 * nx, y, edge[2] + 10 * nz),
                            (20, 20, 40), (nx, 0, nz), (0, 1, 0))
        subtract(shape, cutter)
    return shape


def make_pull_tab(x, y):
    shape = plate((x, y, (BASE_Z + SEAT_Z) / 2), 34, SEAT_Z - BASE_Z,
                  THICKNESS, XZ, .6)
    join(shape, tapered_web(x, y, 144.8, 148, 7.2, 4.25),
         box(x - 4.25, y - THICKNESS / 2, 147.8, 8.5, THICKNESS, 3.0),
         tapered_web(x, y, 150.6, 154.6, 4.25, 8.6),
         plate((x, y, 155.65), 18.6, 4.3, THICKNESS, XZ, 1))

    radius = BORE / 2
    diag = 1 / sqrt(2)
    for offset in (-SCREW_OFFSET, SCREW_OFFSET):
        hole_x = x + offset
        # With the handle on its side the bore has a 45-degree roof.
        roof = box_center((hole_x, y, 143.5), (BORE, BORE, 5),
                          (diag, diag, 0), (-diag, diag, 0))
        clip = box(hole_x - radius, y + radius * diag, 141,
                   BORE, radius * diag + .1, 5)
        assert BREP.booleanOperation(roof, clip, fusion.BooleanTypes.IntersectionBooleanType)
        drill = join(cylinder(hole_x, y, 141, BORE, 5), roof)
        subtract(shape, drill)
    assert shape.isSolid and shape.lumps.count == 1
    return shape
