"""Blend the outside of the F04 bridge before drilling and adding bearing posts."""
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.BRepBndLib import BRepBndLib
from OCP.Bnd import Bnd_Box
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from vial_mount_step import Solid,check

def fillet_plate(plate):
    refine=ShapeUpgrade_UnifySameDomain(plate.shape,True,True,False)
    refine.Build()
    shape=refine.Shape()
    for vertical in [True,False]:
        blend=BRepFilletAPI_MakeFillet(shape)
        edges=TopExp_Explorer(shape,TopAbs_EDGE)
        while edges.More():
            e=TopoDS.Edge_s(edges.Current())
            box=Bnd_Box()
            BRepBndLib.AddOptimal_s(e,box,False,False)
            x,y,z,u,v,t=box.Get()
            if vertical and t-z>7.99 and 51<(x*x+y*y)**.5<53 and abs(y)>1:
                blend.Add(5.0,e)
            if not vertical and t-z<.001 and u>67:
                blend.Add(.6,e)
                break
            edges.Next()
        blend.Build()
        assert blend.IsDone()
        shape=blend.Shape()
        check(shape)
    return Solid(shape)
