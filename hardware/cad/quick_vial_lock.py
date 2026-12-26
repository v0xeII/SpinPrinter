"""Captive horizontal latch for the SpinPrinter Ø30 mm cartridge."""

from pathlib import Path

import numpy as np
import trimesh

from f03_m5_print import load_part
from vial_mount import OUTPUT, LOCK_Y, block, cartridge, cylinder, ring, spindle


TRAVEL = 6.2
GUIDES = ((-10, -35.4), (8.2, -35.4))
PAWL_MOUNT = (-14, -26.6)
PAWL_X = 6.9
THUMB = (-4.2, -31.8)
WASHER_Z = 144.55
GATE_Z = 142


def capsule(x1, x2, y, d, z1, z2, cyl, box):
    return (cyl(d, z1, z2, x1, y) + cyl(d, z1, z2, x2, y)
            + box(x1, y-d/2, z1, x2-x1, d, z2-z1))


def rotor_and_pilot(cyl=cylinder, box=block, insert=4.7):
    rotor = spindle(cyl) - cyl(2.5, 132.65, 138.1, 0, LOCK_Y)
    pilot, _ = cartridge(cyl, box, insert=insert)
    pilot -= cyl(7.85, 137.75, 142.1, 0, LOCK_Y)
    for x, y in (*GUIDES, PAWL_MOUNT):
        pilot -= cyl(2.5, 138.12, 142.1, x, y)
    return rotor, pilot


def gate(cyl=cylinder, box=block):
    body = box(-18.8, -43.45, GATE_Z, 31.7, 12.2, 2)
    body += cyl(6.7, GATE_Z, GATE_Z+2, *THUMB)
    body ^= cyl(87.8, 141.9, 144.1)
    body ^= cyl(87.8, 141.9, 144.1, -TRAVEL)
    body -= cyl(7.8, 141.9, 144.1, 0, LOCK_Y)
    body -= capsule(-TRAVEL, 0, LOCK_Y, 4.65, 141.9, 144.1, cyl, box)
    for x, y in GUIDES:
        body -= capsule(x-TRAVEL, x, y, 4.35, 141.9, 144.1, cyl, box)
    for x in (PAWL_X, PAWL_X-TRAVEL):
        body -= box(x-1.05, -32.95, 141.9, 2.1, 4.1, 2.2)
    body -= cyl(2.5, 141.9, 144.1, *THUMB)
    return body


def pawl(cyl=cylinder, box=block):
    shape = cyl(6.3, 142, 144.4, *PAWL_MOUNT)
    shape += box(-13.9, -27.3, 142, 21.75, 1.15, 2.4)
    shape += box(PAWL_X-.79, -32.7, 142, 1.58, 6.4, 2.4)
    shape += cyl(3, 142.1, 146.2, PAWL_X, -26.55)
    return shape - cyl(3.4, 141.9, 144.5, *PAWL_MOUNT)


def thumb(cyl=cylinder):
    return (cyl(6.3, 144, 147.15, *THUMB, upper=5.6)
            - cyl(3.4, 143.9, 147.25, *THUMB))


def sleeve(outer, top, cyl=cylinder):
    return ring(outer, 3.2, 0, top, cylinder=cyl)


def hardware(cyl=cylinder):
    post = (cyl(4.2, 138, WASHER_Z, 0, LOCK_Y)
            + cyl(7, WASHER_Z, WASHER_Z+.5, 0, LOCK_Y)
            + cyl(5.5, WASHER_Z+.5, WASHER_Z+3.5, 0, LOCK_Y))
    guides = tuple(cyl(4, 142, 144.25, x, y)
                   + cyl(7, 144.25, 144.75, x, y)
                   + cyl(5.5, 144.75, 147.75, x, y) for x, y in GUIDES)
    return post, guides


def check():
    rotor, pilot = rotor_and_pilot()
    plate, catch, button = gate(), pawl(), thumb()
    post, guides = hardware()
    assert (post ^ rotor).volume() < .001 and (post ^ pilot).volume() < .001
    port = cylinder(130, 142, 151) - cylinder(92, 141.8, 151.2)
    for offset in np.linspace(0, TRAVEL, 32):
        slider = plate.translate((offset, 0, 0))
        handle = button.translate((offset, 0, 0))
        for fixed in (pilot, post, *guides, port):
            assert (slider ^ fixed).volume() < .008, ("slide", offset)
            assert (handle ^ fixed).volume() < .008, ("button", offset)
        displaced = catch.translate((0, 1.75, 0))
        assert (slider ^ displaced).volume() < .008, ("release", offset)
    for offset in (0, TRAVEL):
        assert (plate.translate((offset, 0, 0)) ^ catch).volume() < .008
        assert (button.translate((offset, 0, 0)) ^ catch).volume() < .008
    assert (plate.translate((TRAVEL-.3, 0, 0)) ^ catch).volume() > .1
    for lift in np.linspace(0, 7, 36):
        assert (plate.translate((0, 0, lift)) ^ post).volume() < .008
        assert (pilot.translate((0, 0, lift)) ^ post).volume() < .008
    assert (plate.translate((TRAVEL, 0, .7)) ^ post).volume() > .5
    assert (catch ^ port).volume() < .008


def export_mesh(part, path):
    x, y, z, *_ = part.bounding_box()
    data = part.translate((-x, -y, -z)).to_mesh()
    mesh = trimesh.Trimesh(data.vert_properties[:, :3], data.tri_verts, validate=True)
    assert mesh.is_volume and len(mesh.split()) == 1, path
    path.parent.mkdir(parents=True, exist_ok=True)
    mesh.export(path)
    assert np.isclose(load_part(path).volume(), part.volume(), rtol=.0001), path


def build(output=OUTPUT):
    check()
    rotor, pilot = rotor_and_pilot()
    fit_models = {"V03-spindle": rotor.rotate((180, 0, 0)),
                  "V05-cartridge-pilot": pilot.rotate((180, 0, 0)), "V10-sliding-lock": gate(),
                  "V11a-lock-post-sleeve": sleeve(4.2, 6.55), "V11b-slider-guide-sleeve": sleeve(4, 2.25)}
    for name, body in fit_models.items():
        export_mesh(body, output / "fit-only" / f"{name}.stl")
    for name, body in (("V12a-release-catch", pawl()), ("V12b-slider-button", thumb().rotate((180, 0, 0)))):
        export_mesh(body, output / f"{name}.stl")
    # Test the snap action with just the sector of the two expensive turned parts.
    sector = block(-23, -48, 132, 44, 27, 16)
    export_mesh(rotor ^ sector, output / "fit-only" / "V00-lock-spindle-sector.stl")
    part = (pilot ^ sector).rotate((180, 0, 0))
    export_mesh(part, output / "fit-only" / "V00-lock-cartridge-sector.stl")


if __name__ == "__main__":
    build(Path(OUTPUT))
