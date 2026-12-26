"""Build and check the Ø30 cartridge and spindle mount at SpinPrinter assembly height."""

from math import cos, radians, sin
from pathlib import Path
from shutil import copy2

import manifold3d as md
import numpy as np
import trimesh

from f03_m5_print import check_fasteners, load_part


ROOT = Path(__file__).parent / "opencal"
OUTPUT = ROOT / "vial-mount"
INSERT = 4.7  # Socket for a Ø5 mm M3 heat-set insert. Confirm with the coupon.
SEAT = 95.2
WALL_TOP = 124.2
KEEPER_TOP = 126.0
GLASS_OD = 30
GRIP_BORE = 31.6
EAR_ANGLE = (-153, -27, 42, 138)
DRIVE_KEYS = (-38, 40.5)
LOCK_Y = -39.5


def block(x, y, z, width, depth, height):
    return md.Manifold.cube((width, depth, height)).translate((x, y, z))


def cylinder(diameter, bottom, top, x=0, y=0, upper=None):
    return md.Manifold.cylinder(top-bottom, diameter/2, -1 if upper is None else upper/2,
                                circular_segments=240).translate((x, y, bottom))


def ring(outer, inner, bottom, top, *, cylinder=cylinder):
    return cylinder(outer, bottom, top) - cylinder(inner, bottom-.1, top+.1)


def polar(radius, angle):
    return radius*cos(radians(angle)), radius*sin(radians(angle))


def y_hole(diameter, x, z, start, end, *, cylinder=cylinder):
    return cylinder(diameter, 0, end-start).rotate((-90, 0, 0)).translate((x, start, z))


def beams(kit):
    left = load_part(kit / "F04-left-beam.stl")
    right = load_part(kit / "F04-right-beam.stl")
    return left, right


def placed_beams(kit):
    left, right = beams(kit)
    return (
        left.transform(((0, 0, -1, -48), (0, 1, 0, -117), (1, 0, 0, 74))),
        right.transform(((0, 0, 1, 48), (0, 1, 0, -117), (-1, 0, 0, 94))),
    )


def support():
    kit = ROOT / "motor-foundation"
    f03 = load_part(kit / "F03-bearing-crossplate.stl").translate((-69.5, -57, 94))
    # Recess at the top face keeps the printed bearing seat off the seal.
    support = (f03 + housing()) - cylinder(91.5, 100.8, 102.001)
    support -= cylinder(SEAT, 102, 124.3)
    check_fasteners(*beams(kit), support.translate((69.5, 57, -94)))
    return support, keeper()


def housing(cylinder=cylinder):
    shell = ring(106, SEAT, 101.8, WALL_TOP, cylinder=cylinder)
    for angle in EAR_ANGLE:
        x, y = polar(53, angle)
        shell += cylinder(3.2, 102, 108.04, x, y, upper=9.4) + cylinder(9.4, 108, WALL_TOP, x, y)
        shell -= cylinder(INSERT, 117.8, WALL_TOP+.1, x, y)
    return shell


def keeper(cylinder=cylinder):
    lid = ring(106, 91.5, WALL_TOP, KEEPER_TOP, cylinder=cylinder)
    for angle in EAR_ANGLE:
        x, y = polar(53, angle)
        lid += cylinder(9.4, WALL_TOP, KEEPER_TOP, x, y)
        lid -= cylinder(3.4, WALL_TOP-.1, KEEPER_TOP+.1, x, y)
    return lid - cylinder(95.2, 125.5, 126.1)


def spindle(cylinder=cylinder, *, screw_keys=True):
    rotor = (cylinder(75, 86.85, 132.04) + cylinder(79.4, 124, 126)
             + cylinder(100, 132, 138))
    rotor -= cylinder(68, 86.7, 138.1) + cylinder(68, 136.8, 138.01, upper=70.42)
    rotor -= ring(76, 72, 91.35, 94, cylinder=cylinder)
    for angle in (45, 135, 225, 315):
        x, y = polar(41.5, angle)
        rotor -= cylinder(2.5, 131.8, 137.25, x, y)
    if screw_keys:
        for x in DRIVE_KEYS:
            rotor -= cylinder(2.5, 132.5, 138.1, x)
        rotor -= cylinder(2.5, 133.2, 138.1, 0, LOCK_Y)
    return rotor


def cartridge(cylinder=cylinder, block=block, insert=INSERT):
    pilot = (cylinder(63.8, 130, 132.2, upper=67.2) + cylinder(67.2, 132.18, 137.03)
             + cylinder(67.2, 137, 138.05, upper=70.18) + cylinder(88, 138, 142))
    for x in DRIVE_KEYS:
        pilot -= cylinder(6.05, 137.9, 141.35, x)
    pilot -= cylinder(3.4, 137.8, 142.1, 0, LOCK_Y)
    for x in (-12, 12):
        pilot -= cylinder(insert, 136.8, 142.1, x)
    pilot -= cylinder(2.5, 141.55, 142.1, 43)
    pilot -= block(-6.18, -5.18, 129.9, 12.36, 10.36, 9.1)
    pilot -= cylinder(3.4, 138.9, 142.1) + cylinder(6.1, 139.6, 142.1)
    # Pilot and jaw both key to flats on the spacer, leaving the screws in tension.
    stem = block(-6, -5, 45, 12, 10, 93.9) + block(-9, -5, 48, 18, 10, 3)
    stem -= cylinder(insert, 44.9, 52.2) + cylinder(insert, 131.4, 139.1)
    return pilot, stem


def jaws(cylinder=cylinder, block=block):
    band = ring(39, GRIP_BORE, 20, 29, cylinder=cylinder)
    front_ear = block(15.5, -8, 20, 11.5, 16, 9)
    band += front_ear + front_ear.mirror((1, 0, 0))
    fixed = band ^ block(-29, .3, 19.9, 58, 17.7, 9.3)
    fixed += block(-25, 16.3, 20, 50, 1.7, 9)
    loose = band ^ block(-29, -25, 19.9, 58, 24.7, 9.3)
    for x in (-22.5, 22.5):
        leg = block(x-4.5, 2, 28.5, 9, 16, 19.5)
        # Leg continues to the 5 mm bridge. Keep the 40 mm lid below its underside.
        leg -= cylinder(41, 28.9, 43.001)
        fixed += leg
        fixed -= y_hole(INSERT, x, 24.5, .2, 5.55, cylinder=cylinder)
        fixed -= y_hole(3.4, x, 24.5, 5.4, 8.15, cylinder=cylinder)
        loose -= y_hole(3.4, x, 24.5, -8.1, -.2, cylinder=cylinder)
    bridge = block(-27, -6.5, 43, 54, 24.5, 5)
    bridge -= block(-6.18, -5.18, 44.85, 12.36, 10.36, 3.3)
    bridge -= cylinder(3.4, 42.9, 45)
    fixed += bridge
    return fixed, loose


def shaft_collar(cylinder=cylinder, block=block, insert=INSERT):
    collar = (ring(79.4, 75.15, 88, 102, cylinder=cylinder)
              + ring(79.4, 72.25, 91.55, 93.85, cylinder=cylinder))
    ear = block(38, -5.8, 86.8, 9.5, 11.6, 7)
    collar += ear + ear.mirror((1, 0, 0))
    fixed = collar ^ block(-48, .2, 86.7, 96, 42, 15.4)
    loose = collar ^ block(-48, -42, 86.7, 96, 41.8, 15.4)
    for x in (-43.2, 43.2):
        fixed -= y_hole(insert, x, 90.3, .1, 5.45, cylinder=cylinder)
        fixed -= y_hole(3.4, x, 90.3, 5.3, 6, cylinder=cylinder)
        loose -= y_hole(3.4, x, 90.3, -6, -.1, cylinder=cylinder)
    return fixed, loose


def check(parts):
    support, lid, rotor, collar_fixed, collar_loose, between_inner, between_outer, pilot, stem, fixed, loose = parts
    ring_gear = load_part(ROOT / "motor-drive" / "G01.stl").translate((-46.9998512, -46.9998512, 126))
    lower_bearing = ring(95, 75, 102, 112)
    upper_bearing = ring(95, 75, 114, 124)
    cap = cylinder(40, 31, 41)
    vial = cylinder(GLASS_OD, -31, 31)
    # Live dimensions remain in the canonical motor and optical coordinate system.
    assert 34-np.linalg.norm([27, 18]) > 1.5  # Clearance of the jaws in the spindle bore.
    spin = (rotor, ring_gear, collar_fixed, collar_loose, between_inner, pilot, stem, fixed, loose)
    stationary = (support, lid, between_outer, *placed_beams(ROOT/"motor-foundation"))
    for other in (lower_bearing, upper_bearing, *stationary):
        for part in spin:
            for angle in (0, 45, 90, 135, 180, 225, 270, 315):
                assert (part.rotate((0, 0, angle)) ^ other).volume() < .04, (spin.index(part), angle)
    for i, part in enumerate(spin):
        for other in (*spin[i+1:], cap, vial):
            assert (part ^ other).volume() < .05, i
    for angle in EAR_ANGLE:
        x, y = polar(53, angle)
        assert (cylinder(2.98, 118, 126.3, x, y) ^ support).volume() < .001
        assert (cylinder(2.98, 118, 126.3, x, y) ^ lid).volume() < .001
    # Check the slide-in envelope separately from the M3 screw heads that index it.
    for height in range(0, 151, 3):
        for part in (pilot, stem, fixed, loose, cap, vial):
            assert (part.translate((0, 0, height)) ^ rotor).volume() < .05, height
    for x in DRIVE_KEYS:
        assert (cylinder(5.5, 138, 140.9, x) ^ pilot).volume() < .001
        assert (cylinder(5.5, 138, 140.9, x) ^ pilot.rotate((0, 0, 180))).volume() > 5
    assert (cylinder(2.98, 137.9, 142.1, 0, LOCK_Y) ^ pilot).volume() < .001
    return ring_gear


def build():
    support_part, lid = support()
    rotor = spindle()
    collar_fixed, collar_loose = shaft_collar()
    between_inner = ring(79.4, 75.15, 112, 114)
    between_outer = ring(94.98, 91.5, 112, 114)
    pilot, stem = cartridge()
    fixed, loose = jaws()
    parts = (support_part, lid, rotor, collar_fixed, collar_loose, between_inner, between_outer,
             pilot, stem, fixed, loose)
    check(parts)
    model_names = ("V01-F03-bearing-support", "V02-bearing-keeper", "V03-spindle",
                   "V04a-shaft-collar-fixed", "V04b-shaft-collar-loose", "V04c-middle-inner-spacer",
                   "V04d-middle-outer-spacer", "V05-cartridge-pilot", "V06-cartridge-stem",
                   "V07-vial30-fixed-jaw", "V08-vial30-moving-jaw")
    coupon = block(-5, -4.5, 0, 33, 9, 6.4)
    for x, bore in ((0, 4.5), (11.5, INSERT), (23, 4.9)):
        coupon -= cylinder(bore, 1, 6.5, x)
    trial = {"V00-bearing-fit-gauge": ring(102, SEAT, 0, 4), "V00-M3-insert-fit-gauge": coupon}
    trial.update(zip(model_names, parts))
    trial["V09-61815-check-dummy"] = ring(95, 75.5, 0, 10)
    for name, part in trial.items():
        if name.startswith(("V07-","V08-")):
            continue  # These are generated by vial_socket.print_set.
        folder = OUTPUT if name[:4] in ("V00-", "V01-", "V02-", "V07-", "V08-") else OUTPUT / "fit-only"
        folder.mkdir(parents=True, exist_ok=True)
        if name.startswith(("V03-", "V05-")):
            part = part.rotate((180, 0, 0))
        if name.startswith("V06-"):
            part = part.rotate((90, 0, 0))
        x, y, z, *_ = part.bounding_box()
        path = folder / f"{name}.stl"
        mesh_data = part.translate((-x, -y, -z)).to_mesh()
        mesh = trimesh.Trimesh(mesh_data.vert_properties[:, :3], mesh_data.tri_verts, validate=True)
        assert mesh.is_volume and len(mesh.split()) == 1, path
        mesh.export(path)
        assert np.isclose(load_part(path).volume(), part.volume(), rtol=.0001), path
    copy2(ROOT / "motor-drive" / "G01.stl", OUTPUT / "G01.stl")
    copy2(ROOT / "P08-vial-pull-loop.stl", OUTPUT / "P08-vial-pull-loop.stl")


if __name__ == "__main__":
    build()
