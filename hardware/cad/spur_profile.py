"""Printable involute outline for the SpinPrinter module-1 trial gears."""

from math import acos, cos, pi, sin, sqrt, tan


PRESSURE_ANGLE = 20 * pi / 180
FLANK_RELIEF_MM = 0.13
DRIVEN_TEETH, IDLER_TEETH, PINION_TEETH = 92, 36, 23
IDLER_OFFSET = 64.055
MOTOR_OFFSET = 93.6139
RING_PHASE = pi / 2
IDLER_PHASE = pi / 2 + pi / IDLER_TEETH
PINION_PHASE = -pi / 2


def outline(teeth, phase, flank_relief=FLANK_RELIEF_MM):
    pitch_radius = teeth / 2
    base_radius = pitch_radius * cos(PRESSURE_ANGLE)
    root = pitch_radius - 1.25
    tip = pitch_radius + 1
    start = max(root, base_radius)
    half_thickness = (pi / 4 - flank_relief / 2) / pitch_radius
    pitch = 2 * pi / teeth

    def flank(radius):
        angle = acos(min(1.0, base_radius / radius))
        return half_thickness + tan(PRESSURE_ANGLE) - PRESSURE_ANGLE - (tan(angle) - angle)

    tooth = [(root, -pitch / 2)]
    if root < start - 1e-8:
        tooth.append((root, -flank(start) - 0.08 * pitch))
    radii = [start + (tip - start) * i / 7 for i in range(8)]
    tooth.extend((r, -flank(r)) for r in radii)
    peak = flank(tip)
    tooth.extend((tip, -peak + 2 * peak * i / 3) for i in (1, 2))
    tooth.extend((r, flank(r)) for r in reversed(radii))
    if root < start - 1e-8:
        tooth.append((root, flank(start) + 0.08 * pitch))
    points = []
    for i in range(teeth):
        offset = phase + pitch * i
        points.extend((radius * cos(angle + offset), radius * sin(angle + offset))
                      for radius, angle in tooth)
    return points
