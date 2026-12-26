"""Write editable geometry for the keyed parts and first-party Fusion import."""

from argparse import ArgumentParser
from pathlib import Path

from OCP.BRep import BRep_Builder
from OCP.BRepPrimAPI import BRepPrimAPI_MakeTorus
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopoDS import TopoDS_Compound

from drop_in_cartridge import DETENT_ROOT, OUTPUT, coupling, grip, jaws
from vial_mount_step import Solid, block, check, cylinder, export


def build(fusion_input):
    rotor, pilot = coupling(cylinder, block)
    output = OUTPUT / "metal-step"
    for name, body, base in (("V03-spindle", rotor, 86.85), ("V05-cartridge-pilot", pilot, 121.5)):
        shape = body.translate((0, 0, -base)).shape
        check(shape)
        path = output / f"{name}.step"
        export(shape, path)
        reader = STEPControl_Reader()
        assert reader.ReadFile(str(path)) == IFSelect_RetDone and reader.TransferRoots() == 1
        check(reader.OneShape())
    axis = gp_Ax2(gp_Pnt(0, 0, 129.7), gp_Dir(0, 0, 1))
    o_ring = Solid(BRepPrimAPI_MakeTorus(axis, DETENT_ROOT/2+.745, .744).Shape())
    fixed, moving = jaws(cylinder, block)
    bodies = (rotor, pilot, grip(cylinder, block), fixed, moving, o_ring)
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    for i, body in enumerate(bodies):
        shape = body.translate((160*i, 0, 0)).shape
        check(shape)
        builder.Add(compound, shape)
    export(compound, fusion_input)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("fusion_input", type=Path)
    build(parser.parse_args().fusion_input)
