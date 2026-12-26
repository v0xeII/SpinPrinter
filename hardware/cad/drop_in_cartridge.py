"""Axial, keyed vial cartridge with a passive O-ring detent."""

import numpy as np

from quick_vial_lock import export_mesh
from vial_mount import OUTPUT, GRIP_BORE, block, cylinder, ring, spindle


KEY_X, KEY_WIDTH = 39.4, 9.2
LAND = 67.8
FDM_LAND = 67.55
DETENT_ROOT = 65.45
HANDLE_X = (-12, 12)


def rounded(x, y, width, length, radius, bottom, top, cyl, box):
    profile = box(x-width/2, y-length/2+radius, bottom, width, length-2*radius, top-bottom)
    profile += box(x-width/2+radius, y-length/2, bottom, width-2*radius, length, top-bottom)
    for dx in (-width/2+radius, width/2-radius):
        for dy in (-length/2+radius, length/2-radius):
            profile += cyl(2*radius, bottom, top, x+dx, y+dy)
    return profile


def coupling(cyl=cylinder, box=block, *, fdm=False, detent=True):
    rotor = spindle(cyl, screw_keys=False)
    if detent:
        rotor -= cyl(68, 127.65, 128.45, upper=68.43) + cyl(68.43, 128.43, 130.95)
        rotor -= cyl(68.43, 130.93, 131.75, upper=68)
    diameter = FDM_LAND if fdm else LAND
    pilot = (cyl(65.9, 121.5, 123.15, upper=diameter) + cyl(diameter, 123.13, 136.88)
             + cyl(diameter, 136.85, 138.05, upper=69.85) + cyl(88, 138, 142))
    if detent:
        pilot -= ring(68.5, DETENT_ROOT, 128.65, 130.75, cylinder=cyl)
    clearance = .25 if fdm else .12
    rotor -= rounded(KEY_X, 0, 6.4+2*clearance, KEY_WIDTH+2*clearance, 1.18,
                     134.9, 138.1, cyl, box)
    rotor -= rounded(KEY_X, 0, 7.25, KEY_WIDTH+.85, 1.3, 137.75, 138.1, cyl, box)
    pilot += rounded(KEY_X, 0, 6.4, KEY_WIDTH, 1.18, 135.55, 138.07, cyl, box)
    rotor -= cyl(1.15, 137.55, 138.1, 45.05)
    # Both grip screws are installed through the underside and hidden by the spindle.
    for x in HANDLE_X:
        pilot -= cyl(6.2, 121.35, 137.2, x) + cyl(3.35, 137.1, 142.1, x)
    pilot -= cyl(2.3, 141.52, 142.1, KEY_X)
    pilot -= box(-6.18, -5.18, 121.4, 12.36, 10.36, 17.6)
    pilot -= cyl(3.4, 138.9, 142.1) + cyl(6.1, 139.6, 142.1)
    return rotor, pilot


def grip(cyl=cylinder, box=block):
    foot = rounded(0, 0, 34, 9, 1.05, 142, 149.05, cyl, box)
    foot -= cyl(4.7, 141.9, 147.25, HANDLE_X[0]) + cyl(4.7, 141.9, 147.25, HANDLE_X[1])
    handle = rounded(0, 0, 16, 8, 1.25, 148.95, 155.0, cyl, box)
    handle += rounded(0, 0, 26, 10, 2, 154.99, 158, cyl, box)
    return foot + handle


def jaws(cyl=cylinder, box=block):
    band = ring(39, GRIP_BORE, 20, 31, cylinder=cyl)
    ear = box(15.5, -8, 20, 11.5, 16, 11)
    band += ear + ear.mirror((1, 0, 0))
    behind = band ^ box(-29, .3, 19.9, 58, 17.7, 11.2)
    behind += box(-25, 16.3, 20, 50, 1.7, 11)
    front = band ^ box(-29, -25, 19.9, 58, 24.7, 11.2)
    for x in (-22.1, 22.1):
        leg = box(x-4.9, 2, 30.5, 9.8, 16, 17.5) - cyl(41, 30.49, 43.001)
        behind += leg
        behind -= box(x-1.6, .2, 19.9, 3.2, 2.2, 9.1)
        behind -= box(x-2.65, 1.55, 19.9, 5.3, 2.95, 9.1)
        front += box(x-1.35, -.55, 20.25, 2.7, 2.85, 8.55)
        front += box(x-2.35, 1.75, 20.25, 4.7, 2.45, 8.55)
    # One flexible tooth keeps the sliding jaw parked at its mechanical stop.
    behind -= box(24.2, .2, 27.1, 1.95, 1.25, 2.55)
    flex = box(24.2, -3.55, 21.7, 2.8, 3.5, 9.4)
    front -= flex
    front += box(24.36, -2.95, 20.9, 1.55, 1.05, 8.45)
    front += box(24.36, -2.05, 27.35, 1.55, 2.85, 1.65)
    bridge = box(-27, -6.5, 43, 54, 24.5, 5)
    bridge -= box(-6.18, -5.18, 44.85, 12.36, 10.36, 3.3) + cyl(3.4, 42.9, 45)
    behind += bridge
    return behind, front


def check():
    for fdm in (False, True):
        rotor, pilot = coupling(fdm=fdm)
        for lift in np.linspace(0, 18, 73):
            assert (rotor ^ pilot.translate((0, 0, lift))).volume() < .008, (fdm, lift)
        assert (rotor ^ pilot.rotate((0, 0, 180))).volume() > 5
        assert (rotor ^ pilot.rotate((0, 0, .45))).volume() > .015
        assert (rotor ^ pilot.translate((0, 0, -.10))).volume() > 5
    fixed, moving = jaws()
    assert (fixed ^ moving).volume() < .008
    tooth = block(24.36, -.05, 27.35, 1.55, .86, 1.65)
    for step in np.linspace(-12, 0, 49):
        assert (fixed ^ (moving-tooth).translate((0, 0, step))).volume() < .008, step
    assert (fixed ^ moving.translate((0, 0, 1))).volume() > 5
    assert (fixed ^ moving.translate((0, 0, -1))).volume() > .1
    vial, cap = cylinder(30, -31, 31), cylinder(40, 31, 41)
    for part in (fixed, moving):
        assert (part ^ vial).volume() < .008 and (part ^ cap).volume() < .008
    assert ((fixed+moving) ^ cylinder(40, 30.8, 31)).volume() > 2


def build():
    check()
    from vial_socket import V08
    from vial_leaf import RUN, CLIP, build as build_leaves
    from shutil import copy2
    build_leaves()
    rotor, pilot = coupling(fdm=True)
    for name, body in (("V03-spindle", rotor.rotate((180, 0, 0))),
                       ("V05-cartridge-pilot", pilot.rotate((180, 0, 0)))):
        export_mesh(body, OUTPUT/"fit-only"/f"{name}.stl")
    export_mesh(grip(), OUTPUT/"P08-vial-pull-loop.stl")
    for name in (V08, CLIP, 'V08-set'):
        copy2(RUN/(name+'.stl'), OUTPUT/(name+'.stl'))
    # Ring-shaped samples keep both the pilot and asymmetric key locations intact.
    coupon_receiver = (rotor ^ ring(101, 63, 124.8, 138)).rotate((180, 0, 0))
    export_mesh(coupon_receiver, OUTPUT/"fit-only"/"V00-keyed-receiver-fit.stl")
    coupon = (pilot ^ ring(89, 61.5, 121.4, 140)) - cylinder(2.3, 139.52, 140.1, KEY_X)
    export_mesh(coupon.rotate((180, 0, 0)), OUTPUT/"fit-only"/"V00-keyed-cartridge-fit.stl")


if __name__ == "__main__":
    build()
