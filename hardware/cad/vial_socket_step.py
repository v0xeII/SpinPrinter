"""Analytic neck, socket and installed hardware for the current Fusion assembly."""
from math import pi
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire, BRepBuilderAPI_MakeFace
from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Elips, gp_Pnt
from OCP.TopoDS import TopoDS_Compound
from vial_mount_step import Solid, block, check, cylinder, export
from vial_socket import RUN, Z_OUTER, BELT_GROOVES, socket, glass
from vial_mount import ring


def outer_seal(z):
    # Installed envelope, preserving cross-sectional volume to first order.
    plane=gp_Ax2(gp_Pnt(15.85,0,z),gp_Dir(0,1,0),gp_Dir(0,0,1))
    ellipse=gp_Elips(plane,16/15.85/.85,.85)
    wire=BRepBuilderAPI_MakeWire()
    for i in range(4):
        wire.Add(BRepBuilderAPI_MakeEdge(ellipse,i*pi/2,(i+1)*pi/2).Edge())
    face=BRepBuilderAPI_MakeFace(wire.Wire()).Face()
    half=Solid(BRepPrimAPI_MakeRevol(face,gp_Ax1(gp_Pnt(),gp_Dir(0,0,1)),pi).Shape())
    return half+half.rotate((0,0,180))


def belt_parts():
    yield socket(cylinder,block)[1]
    for z,d in BELT_GROOVES:
        od=min(d+2,25 if z>27 else 26)
        height=2/(od-d)
        yield ring(od,d,z-height/2,z+height/2,cylinder=cylinder)


def build():
    RUN.mkdir(exist_ok=True,parents=True)
    pack=TopoDS_Compound()
    builder=BRep_Builder()
    builder.MakeCompound(pack)
    for i,body in enumerate(belt_parts()):
        shape=body.translate((160*i,0,0)).shape
        check(shape)
        builder.Add(pack,shape)
    export(pack,RUN/'belts.step')


if __name__=='__main__':
    build()
