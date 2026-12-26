"""Side-printed V08b springs captured by the V07 floor and V08 carrier.

Run with cadquery-ocp, manifold3d and trimesh. Origin and mm match Fusion.
Free and installed springs are deliberately separate. Never print the installed STEP.
"""
from pathlib import Path
import numpy as np
import trimesh
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeWire, BRepBuilderAPI_MakeEdge,
                              BRepBuilderAPI_MakeFace)
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepBndLib import BRepBndLib
from OCP.Bnd import Bnd_Box
from OCP.GC import GC_MakeArcOfCircle
from OCP.gp import gp_Vec,gp_Pnt
from OCP.TopoDS import TopoDS,TopoDS_Compound
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp_Explorer
from OCP.StlAPI import StlAPI_Writer
from vial_mount_step import Solid, block, check, cylinder, export
from vial_socket import V08
from vial_mount import cylinder as cyl, ring
from f03_m5_print import load_part
from vial_socket import socket, glass

RUN=Path(__file__).resolve().parents[2]/'work/fusion-runs/vial-mount/leaf8'
ANGLES=(0,120,240)
CLIP='V08b-flat-spring'
WIDTH=4.0


def carrier():
    # Flat rim hard stop replaces the loose washer. The three keyways
    # are open from above and relief slots continue down to the mouth.
    hub=cylinder(28.6,31,32)+cylinder(22,31.9,40.8)
    hub-=cylinder(7,30.9,39)+cylinder(3.5,38.9,41)
    for angle in ANGLES:
        cut=block(7.6,-2.25,30,9,4.5,12)+block(4.6,-2.25,37.8,8,4.5,4)
        hub-=cut.rotate((0,0,angle))
    return hub


def path(stroke, long_pad=False):
    # The stroke is an approximate deflection at the shoulder, not a force.
    points=[(4.6,40.8,.22),(10.78,40.8,.35),(10.78,34.4,1.35),
            (11.85,31.0,.95),(12.78,30.1,.52),(13.15,25.0,.22),
            (13.90,24.48,.21),(13.90,24.12,.21),(11.97,23,.25),
            (11.27,23,.22),(11.38,30,.85),(9.33,34.2,1.45),
            (9.33,36.4,0),(7.93,37.8,0),(4.6,37.8,.22)]
    if long_pad:
        # Keep the shoulder at the same depth. Continue the contact face
        # for another 2 mm, compensating the estimated installed slope.
        points[7:10]=[(14.14,22.12,.21),(12.21,21,.25),(11.51,21,.22)]
    for i,(x,z,r) in enumerate(points):
        t=max(0,(37.8-z)/(37.8-24.4))
        f=t*t*(3-t)/2 if t<=1 else 1+1.5*(t-1)
        points[i]=(x-stroke*f,z,r)
    return points


def leaf(stroke=0, long_pad=False):
    pts=path(stroke, long_pad)
    coords=np.array([p[:2] for p in pts])
    def p(v):return gp_Pnt(v[0],-WIDTH/2,v[1])
    wire=BRepBuilderAPI_MakeWire()
    spans=[]
    for i,v in enumerate(coords):
        u=coords[i-1]-v
        w=coords[(i+1)%len(pts)]-v
        u,w=u/np.linalg.norm(u),w/np.linalg.norm(w)
        half=np.arccos(np.clip(u@w,-1,1))/2
        r=pts[i][2]
        t=r/np.tan(half)
        mid=v+(u+w)/np.linalg.norm(u+w)*r*(1/np.sin(half)-1)
        spans.append((v+u*t,mid,v+w*t))
    for i,(a,m,b) in enumerate(spans):
        last=spans[i-1][2]
        if i==13: # R1.4 tangent inside corner between arm and heel
            arc=GC_MakeArcOfCircle(p(last),p((7.93+1.4/2**.5,36.4+1.4/2**.5)),p(a)).Value()
            wire.Add(BRepBuilderAPI_MakeEdge(arc).Edge())
        else:
            assert (a-last)@(coords[i]-coords[i-1])>0,i
            wire.Add(BRepBuilderAPI_MakeEdge(p(last),p(a)).Edge())
        if pts[i][2]:
            wire.Add(BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(p(a),p(m),p(b)).Value()).Edge())
    face=BRepBuilderAPI_MakeFace(wire.Wire()).Face()
    shape=BRepPrimAPI_MakePrism(face,gp_Vec(0,WIDTH,0)).Shape()
    # Tangential contour, ease the edges touching the glass on both sides.
    fillet=BRepFilletAPI_MakeFillet(shape)
    edges=TopExp_Explorer(shape,TopAbs_EDGE)
    sides=set()
    while edges.More():
        edge=TopoDS.Edge_s(edges.Current())
        bb=Bnd_Box()
        BRepBndLib.AddOptimal_s(edge,bb,False,False)
        x,y,z,x2,y2,z2=bb.Get()
        if z>40.69 and x2-x>3 and round(y) not in sides:
            fillet.Add(.18,edge)
            sides.add(round(y))
        edges.Next()
    assert len(sides)==2
    fillet.Build()
    assert fillet.IsDone()
    return Solid(fillet.Shape())


def mesh(solid,name):
    check(solid.shape)
    BRepMesh_IncrementalMesh(solid.shape,.008,False,.11,True)
    writer=StlAPI_Writer()
    writer.ASCIIMode=False
    file=RUN/(name+'.stl')
    assert writer.Write(solid.shape,str(file))
    a=trimesh.load(file)
    print(name, a.is_volume, a.extents,a.volume,flush=True)
    assert a.is_volume and len(a.split())==1
    return load_part(file)


def compound(bodies,path):
    pack=TopoDS_Compound()
    builder=BRep_Builder()
    builder.MakeCompound(pack)
    for i,body in enumerate(bodies):
        shape=body.translate((160*i,0,0)).shape
        check(shape)
        builder.Add(pack,shape)
    export(pack,path)


def build():
    RUN.mkdir(parents=True,exist_ok=True)
    hub=carrier()
    clip=leaf()
    hub_mesh=mesh(hub.translate((0,0,-31)),V08).translate((0,0,31))
    free=mesh(clip.rotate((90,0,0)).translate((0,0,WIDTH/2)),CLIP)
    free=free.translate((0,0,-WIDTH/2)).rotate((-90,0,0))
    shell=socket()[0]
    reference=glass()
    assert (hub_mesh^shell).volume()<.002
    assert (hub_mesh^reference).volume()<.002
    assert (hub_mesh^cyl(5.5,36.6,39)).volume()<.002
    for z in np.arange(0,16,.25):
        assert (hub_mesh^free.translate((0,0,z))).volume()<.002
        for item in (free,hub_mesh):
            assert (item.translate((0,0,-z))^shell).volume()<.002
    v=trimesh.load(RUN/(CLIP+'.stl')).vertices
    print('peak free radius',np.hypot(v[:,0],v[:,2]-WIDTH/2).max())
    for delta in (0,1.09,1.58):
        bent=mesh(leaf(delta),'trial-'+str(delta))
        assert (bent^shell).volume()<.001 and (bent^hub_mesh).volume()<.001
        print('hits',(bent^reference).volume(),(bent^ring(32,25,24,31)).volume())
        if delta>=1.09:assert (bent^reference).volume()<.001
        if delta==1.58:assert (bent^ring(32,25,24,31)).volume()<.001
    compound([hub,leaf(1.09),clip,leaf(1.58)],RUN/'clamp.step')
    parts=[trimesh.load(RUN/(V08+'.stl'))]
    for i in range(3):
        a=trimesh.load(RUN/(CLIP+'.stl'))
        a.apply_translation([19+13*i-a.bounds[0,0],-8-a.bounds[0,1],0])
        parts.append(a)
    tray=trimesh.util.concatenate(parts)
    assert tray.is_volume and len(tray.split())==4
    tray.export(RUN/'V08-set.stl')
    trio=trimesh.util.concatenate(parts[1:])
    trio.apply_translation(-trio.bounds[0])
    trio.export(RUN/'V08b-x3.stl')


def trial10():
    global RUN
    RUN=RUN.with_name('leaf10')
    RUN.mkdir(exist_ok=True,parents=True)
    hub=mesh(carrier(),'hub-check')
    for d in (0,1.09,1.58):
        m=mesh(leaf(d,True),'long'+str(d))
        assert (m^hub).volume()<.001 and (m^socket()[0]).volume()<.001
        if d: assert (m^glass()).volume()<.001
        if d==1.58: assert (m^ring(32,25,19,31)).volume()<.001
    compound([leaf(d,True).rotate((0,0,a)) for d in (1.09,1.58) for a in ANGLES],RUN/'test.step')
    mesh(leaf(0,True).rotate((90,0,0)).translate((0,0,2)),CLIP)
    t=trimesh.load(RUN/(CLIP+'.stl'))
    t.apply_translation(-t.bounds[0])
    tray=trimesh.util.concatenate([t.copy().apply_translation([i*14,0,0]) for i in range(3)])
    assert tray.is_volume and len(tray.split())==3
    base=trimesh.load(RUN/'hub-check.stl')
    base.apply_translation([0,0,-31])
    tray.apply_translation([19,-9.9,0])
    package=trimesh.util.concatenate([base,tray])
    assert package.is_volume and len(package.split())==4
    package.export(RUN/'V08-set.stl')


if __name__=='__main__':
    trial10()
