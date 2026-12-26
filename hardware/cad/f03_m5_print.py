"""Transfer the existing upper M5 pockets to F03's four beam attachment points."""

import argparse
from pathlib import Path

import manifold3d as md
import numpy as np
import trimesh


BEAMS = ("F04-left-beam", "F04-right-beam")
CROSSPLATE = "F03-bearing-crossplate"
TEMPLATE_Y = 193.1139
NEW_Y = (72, 162)
CROSSPLATE_HOLE_X = (11.5, 127.5)
CROSSPLATE_HOLE_Y = (12, 102)
HEAD_POCKET_DIAMETER = 11.5
HEAD_SEAT = 2.8


def box(origin, extents):
    return md.Manifold.cube(extents).translate(origin)


def load_part(path):
    mesh = trimesh.load_mesh(path)
    if not mesh.is_volume:
        raise ValueError(f"{path.name} is not a closed solid")
    solid = md.Manifold(md.Mesh(mesh.vertices.astype(np.float32), mesh.faces.astype(np.uint32)))
    if solid.status() != md.Error.NoError:
        raise ValueError(f"Could not load {path.name}: {solid.status()}")
    return solid


def write_part(solid, path):
    assert solid.status() == md.Error.NoError and len(solid.decompose()) == 1, path
    data = solid.to_mesh()
    mesh = trimesh.Trimesh(data.vert_properties[:, :3], data.tri_verts)
    assert mesh.is_volume and len(mesh.split()) == 1, path
    mesh.export(path)


def copy_m5_pockets(beam):
    # In the left beam's print orientation, z=20 is the outside and x=20 is the upper face.
    section = box((10.8, TEMPLATE_Y-5.8, -.2), (9.4, 11.6, 20.4))
    stock = box((0, 0, 0), (20, 234, 20))
    pocket_inside = (stock ^ section) - beam
    features = [part for part in pocket_inside.decompose() if part.volume() > 5]
    assert len(features) == 1, [part.volume() for part in features]
    pocket = features[0]
    assert 400 < pocket.volume() < 850, pocket.volume()
    result = beam
    for y in NEW_Y:
        copied = pocket.translate((0, y-TEMPLATE_Y, 0))
        assert (result ^ copied).volume() > 50
        result -= copied
        assert (result ^ copied).volume() < .001
    assert np.allclose(result.bounding_box(), beam.bounding_box(), atol=.001)
    removed = beam.volume()-result.volume()
    assert 250 < removed < 440, removed
    return result


def cut_head_pockets(plate):
    # Preserve the M3 holes for the cover posts and the full central bearing seat.
    original = plate
    for x in CROSSPLATE_HOLE_X:
        for y in CROSSPLATE_HOLE_Y:
            recess = md.Manifold.cylinder(8.2-HEAD_SEAT, HEAD_POCKET_DIAMETER/2,
                                          circular_segments=128)
            plate -= recess.translate((x, y, HEAD_SEAT))
    assert np.allclose(plate.bounding_box(), original.bounding_box(), atol=.001)
    assert 1300 < original.volume()-plate.volume() < 2000
    return plate


def check_fasteners(left, right, plate):
    head_land = HEAD_SEAT + .8
    bolt_start = head_land-10
    screw = md.Manifold.cylinder(10, 2.48, circular_segments=96).translate((0, 0, bolt_start))
    head = md.Manifold.cylinder(2.75, 4.75, circular_segments=96).translate((0, 0, head_land))
    washer = md.Manifold.cylinder(.8, 5, circular_segments=96).translate((0, 0, HEAD_SEAT))
    installed = (
        left.transform(((0, 0, -1, 21.5), (0, 1, 0, -60), (1, 0, 0, -20))),
        right.transform(((0, 0, 1, 117.5), (0, 1, 0, -60), (-1, 0, 0, 0))),
    )
    for beam, x in zip(installed, CROSSPLATE_HOLE_X):
        for y in CROSSPLATE_HOLE_Y:
            for solid in (screw, head, washer):
                placed = solid.translate((x, y, 0))
                assert (placed ^ beam).volume() < .001
                assert (placed ^ plate).volume() < .001
    assert abs(-2.6-bolt_start-3.8) < .001


def build(source, output):
    output.mkdir(parents=True, exist_ok=True)
    left, right = (load_part(source/f"{label}.stl") for label in BEAMS)
    reflected = left.mirror((1, 0, 0)).translate((20, 0, 0))
    assert (reflected-right).volume() < .001 and (right-reflected).volume() < .001
    left = copy_m5_pockets(left)
    right = left.mirror((1, 0, 0)).translate((20, 0, 0))
    plate = cut_head_pockets(load_part(source/f"{CROSSPLATE}.stl"))
    check_fasteners(left, right, plate)
    for label, beam in zip(BEAMS, (left, right)):
        write_part(beam, output/f"{label}.stl")
    write_part(plate, output/f"{CROSSPLATE}.stl")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.source, args.output)
