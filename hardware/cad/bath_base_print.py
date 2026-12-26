"""Build the modular SpinPrinter bath base from the verified millimetre STL interfaces."""

import argparse
from math import pi
from pathlib import Path

import numpy as np
from shapely.geometry import Polygon
import trimesh as tm


TOP, PROFILE_TOP, PROFILE_BOTTOM = -118.8, -122.0, -142.0
BATH_SURFACE = -52.5
AXIS = (-212.5, 1.5)
STAND_X = (-267.0, -158.0)
STAND_Y = (-85.5, 88.5)
JOINTS = ((-89., -1), (92., 1))
JOINT_X = (-242.5, -183.5)
M5_DIAMETER, M5_HEAD, M5_DEPTH = 5.5, 12.5, 1.05
FRAME_HOLES = (
    ((-315., -58.5, 0), (-315., 61.5, 0), (-110., -83.88516, 0), (-110., 86.88516, 0)),
    ((-252.5, -133.5, 0), (-172.5, -133.5, 0)),
    ((-252.5, 133.5, 6), (-172.5, 133.15, 6)),
)


def move(mesh, xyz):
    return mesh.copy().apply_translation(xyz)


def box(lo, hi):
    lo, hi = np.asarray(lo), np.asarray(hi)
    return tm.creation.box(extents=hi-lo).apply_translation((hi+lo)/2)


def cyl(start, end, radius, sections=64):
    return tm.creation.cylinder(radius=radius, segment=(start, end), sections=sections)


def union(*parts):
    return tm.boolean.union(parts, engine="manifold")


def cut(body, *tools):
    return tm.boolean.difference([body, *tools], engine="manifold")


def common(a, b):
    return tm.boolean.intersection((a, b), engine="manifold")


def volume(mesh):
    return abs(mesh.volume) if len(mesh.faces) else 0


def extrude(poly, low, high):
    return tm.creation.extrude_polygon(poly, high-low, engine="manifold").apply_translation((0, 0, low))


def section(mesh, z):
    loops = mesh.section(plane_origin=(0, 0, z), plane_normal=(0, 0, 1)).discrete
    solid = Polygon()
    for loop in loops:
        solid = solid.symmetric_difference(Polygon(np.round(loop[:, :2], 5)).simplify(.004))
    return solid


def pocket_shape(x, y, travel, z, roof, diam):
    first = cyl((x, y, z), (x, y, roof), diam/2)
    if travel == 0:
        return first
    return union(first, move(first, (0, travel, 0)), box((x-diam/2, y, z), (x+diam/2, y+travel, roof)))


def source_meshes(kit):
    floor = tm.load_mesh(kit / "P04-ribbed-chamber-floor.stl")
    floor.apply_transform(tm.transformations.rotation_matrix(pi, (1, 0, 0)))
    floor.apply_translation((*AXIS, -112.2))
    front = move(tm.load_mesh(kit / "P16-front-bath-support.stl"), (-297.728935, -143.5, -137))
    rear = move(tm.load_mesh(kit / "P17-rear-bath-support.stl"), (-297.728935, 78.2, -137))
    return floor, front, rear


def upright(x, y, lo, hi, diameter):
    return cyl((x,y,lo),(x,y,hi),diameter/2)


def frame_mount(body, x, y, travel):
    return cut(body, pocket_shape(x,y,travel,PROFILE_BOTTOM-.1,TOP+.1,M5_DIAMETER),
               pocket_shape(x,y,travel,TOP-M5_DEPTH,TOP+.1,M5_HEAD))


def make_base(kit):
    old_floor, *old_ends = source_meshes(kit)
    outline = Polygon(section(old_floor, -113.4).exterior)
    center = extrude(outline, PROFILE_TOP, TOP)
    ends = []
    for stock in old_ends:
        top_outline = Polygon(section(stock, -112.25).exterior)
        low_outline = section(stock, -130.)
        shape = union(extrude(low_outline, PROFILE_BOTTOM, PROFILE_TOP+.2),
                      extrude(top_outline, PROFILE_TOP, TOP))
        assert shape.is_volume
        ends.append(shape)

    # The end shelves support the flat floor from underneath. The pins are
    # integral to the end parts, so the floor can be lowered from above.
    uncut_floor = center.copy()
    for i,(y,direction) in enumerate(JOINTS):
        end_edge = -95. if direction<0 else 98.
        inner_edge = -75.2 if direction<0 else 78.2
        y0,y1=sorted((end_edge-.4,inner_edge)) if direction<0 else sorted((end_edge+.4,inner_edge))
        ends[i]=union(ends[i],box((-278,y0,-125.1),(-147,y1,PROFILE_TOP)))
        ends[i]=cut(ends[i],uncut_floor,move(uncut_floor,(0,.18*direction,0)))
        for x in JOINT_X:
            ends[i]=union(ends[i],upright(x,y,PROFILE_TOP-.7,TOP-.25,5.0))
            center=cut(center,upright(x,y,PROFILE_TOP-.1,TOP+.1,5.5))

    # Each M5 head pocket leaves a shoulder around the smaller shank bore.
    base=[center,*ends]
    for i,holes in enumerate(FRAME_HOLES):
        for x,y,travel in holes:
            base[i]=frame_mount(base[i],x,y,travel)
    center,*ends=base

    # A slip fit here keeps the bonded upper unit removable as one piece.
    for i, y in enumerate(STAND_Y):
        for x in STAND_X:
            ends[i]=union(ends[i],upright(x,y,TOP-9,PROFILE_TOP,11))
            receiver=upright(x,y,TOP-7.5,TOP+.1,6.55)
            ends[i]=cut(ends[i],receiver)
            center=cut(center,receiver,
                       box((x-7.4,y-.25,TOP-.4),(x-4.2,y+.25,TOP+.05)),
                       box((x+4.2,y-.25,TOP-.4),(x+7.4,y+.25,TOP+.05)),
                       box((x-.25,y-7.4,TOP-.4),(x+.25,y-4.2,TOP+.05)),
                       box((x-.25,y+4.2,TOP-.4),(x+.25,y+7.4,TOP+.05)))
    return center,*ends


def frame_side(x):
    # The top bar and columns form one part. Side printing keeps the whole
    # profile in the layer plane, including the braces.
    front,rear=STAND_Y
    outline=[(front-6,TOP),(front-6,-57.5),(rear+6,-57.5),(rear+6,TOP),
             (rear-6,TOP),(rear-6,-78),(rear-16,-66),
             (front+16,-66),(front+6,-78),(front+6,TOP)]
    flat = extrude(Polygon(outline),-5.5,5.5)
    flat.apply_transform(np.array([[0,0,1,x],[1,0,0,0],[0,1,0,0],[0,0,0,1]]))
    for y in STAND_Y:
        flat=union(flat,upright(x,y,TOP-7,TOP+.7,6.0),
                   upright(x,y,-58.2,-54.2,5.0))
    return flat


def make_platform():
    tray = box((-283,-94,-57.5),(-142,97,BATH_SURFACE))
    for x in STAND_X:
        for y in STAND_Y:
            tray=cut(tray,upright(x,y,-57.6,-53.9,5.5))
    x,y=AXIS
    for lo,hi in (((x-10,y-.3,-53.0),(x+10,y+.3,-52.4)),
                  ((x-.3,y-10,-53.0),(x+.3,y+10,-52.4))):
        tray = cut(tray,box(lo,hi))
    return tray


def write(mesh, path, rotate=None):
    assert mesh.is_volume and len(mesh.split())==1,path.name
    solid=mesh.copy()
    if rotate is not None:
        solid.apply_transform(rotate)
    solid.apply_translation(-solid.bounds[0])
    # Collapse microscopic edges left where the stock outline meets its extension.
    solid.vertices = np.round(solid.vertices, 4)
    solid.merge_vertices()
    solid.update_faces(solid.nondegenerate_faces())
    solid.remove_unreferenced_vertices()
    assert max(solid.extents[:2])+10 < 256,(path.name,solid.extents)
    solid.export(path)
    readback=tm.load_mesh(path)
    assert readback.is_volume and len(readback.split())==1
    assert np.allclose(solid.extents,readback.extents,atol=.005)
    print(path.name,np.round(readback.extents,2).tolist(),round(readback.volume/1000,1))


def main(kit, destination):
    floor,front,rear=make_base(kit)
    left,right=map(frame_side,STAND_X)
    tray=make_platform()
    measured = (floor,front,rear,left,right,tray)
    for i,p in enumerate(measured):
        for j,q in enumerate(measured[i+1:],i+1):
            assert volume(common(p,q))<.3,(i,j,volume(common(p,q)))
    planted=union(front,rear,floor)
    assert np.allclose(planted.extents,(225,290,23.2),atol=.05),planted.extents
    assert abs(tray.bounds[1,2]-BATH_SURFACE)<.005
    assert (round(front.bounds[0,2],2),round(rear.bounds[0,2],2))==(-142.,-142.)
    for side in (left,right):
        assert np.all(side.bounds[0,:2]>=tray.bounds[0,:2])
        assert np.all(side.bounds[1,:2]<=tray.bounds[1,:2])
    for body, holes in zip((floor,front,rear),FRAME_HOLES):
        for x,y,travel in holes:
            shank=pocket_shape(x,y,travel,PROFILE_TOP+.15,TOP-M5_DEPTH-.1,5.4)
            head=pocket_shape(x,y,travel,TOP-M5_DEPTH+.1,TOP+.1,M5_HEAD-.1)
            seat=cut(pocket_shape(x,y,travel,TOP-M5_DEPTH-.2,TOP-M5_DEPTH-.1,9),
                     pocket_shape(x,y,travel,TOP-M5_DEPTH-.3,TOP-M5_DEPTH,5.6))
            assert volume(common(body,shank))<.01 and volume(common(body,head))<.01
            assert volume(common(body,seat))>seat.volume*.98,(x,y)
    gauge=frame_mount(box((0,0,PROFILE_TOP),(20,20,TOP)),10,10,0)
    destination.mkdir(parents=True,exist_ok=True)
    face_down=tm.transformations.rotation_matrix(pi,(1,0,0))
    left_down=tm.transformations.rotation_matrix(-pi/2,(0,1,0))
    right_down=tm.transformations.rotation_matrix(pi/2,(0,1,0))
    parts=(('P21-center-floor',floor,face_down),('P22-front-base',front,None),
           ('P23-rear-base',rear,None),('P24-left-rail-frame',left,left_down),
           ('P25-right-rail-frame',right,right_down),('P26-bath-platform',tray,None),
           ('P28-M5-head-fit',gauge,None))
    for name,shape,orientation in parts:
        write(shape,destination/(name+'.stl'),orientation)
    scene=tm.Scene()
    origin=np.array([AXIS[0],AXIS[1],PROFILE_BOTTOM])
    for name,shape,_ in parts[:6]:
        scene.add_geometry(move(shape,-origin),geom_name=name)
    scene.export(destination/'SpinPrinter-bath-layout.3mf')


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kit', type=Path)
    parser.add_argument('destination', type=Path)
    args=parser.parse_args()
    main(args.kit,args.destination)
