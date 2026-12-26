"""Export analytic manufacturing reference solids from the vial mount dimensions."""

from argparse import ArgumentParser
from math import radians
from pathlib import Path

from OCP.BRep import BRep_Builder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.TopAbs import TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Compound

from vial_mount import OUTPUT, cartridge, housing, jaws, keeper, ring, shaft_collar, spindle


class Solid:
    def __init__(self, shape):
        self.shape = shape

    def __add__(self, other):
        return Solid(BRepAlgoAPI_Fuse(self.shape, other.shape).Shape())

    def __sub__(self, other):
        return Solid(BRepAlgoAPI_Cut(self.shape, other.shape).Shape())

    def __xor__(self, other):
        return Solid(BRepAlgoAPI_Common(self.shape, other.shape).Shape())

    def translate(self, offset):
        transform = gp_Trsf()
        transform.SetTranslation(gp_Vec(*offset))
        return Solid(BRepBuilderAPI_Transform(self.shape, transform, True).Shape())

    def mirror(self, normal):
        transform = gp_Trsf()
        transform.SetMirror(gp_Ax2(gp_Pnt(), gp_Dir(*normal)))
        return Solid(BRepBuilderAPI_Transform(self.shape, transform, True).Shape())

    def rotate(self, angles):
        result = self
        for i, angle in enumerate(angles):
            if angle:
                axis = gp_Ax1(gp_Pnt(), gp_Dir(*(int(j == i) for j in range(3))))
                transform = gp_Trsf()
                transform.SetRotation(axis, radians(angle))
                result = Solid(BRepBuilderAPI_Transform(result.shape, transform, True).Shape())
        return result


def cylinder(diameter, bottom, top, x=0, y=0, upper=None):
    axis = gp_Ax2(gp_Pnt(x, y, bottom), gp_Dir(0, 0, 1))
    if upper is None or upper == diameter:
        return Solid(BRepPrimAPI_MakeCylinder(axis, diameter/2, top-bottom).Shape())
    return Solid(BRepPrimAPI_MakeCone(axis, diameter/2, upper/2, top-bottom).Shape())


def block(x, y, z, width, depth, height):
    return Solid(BRepPrimAPI_MakeBox(gp_Pnt(x, y, z), width, depth, height).Shape())


def check(shape):
    assert BRepCheck_Analyzer(shape).IsValid()
    solids = TopExp_Explorer(shape, TopAbs_SOLID)
    assert solids.More()
    solids.Next()
    assert not solids.More()


def export(shape, path):
    writer = STEPControl_Writer()
    assert writer.Transfer(shape, STEPControl_AsIs) == IFSelect_RetDone, path
    assert writer.Write(str(path)) == IFSelect_RetDone, path


def build():
    pilot, stem = cartridge(cylinder, block, insert=2.5)
    collar_fixed, collar_loose = shaft_collar(cylinder, block, insert=2.5)
    models = {
        "V03-spindle": (spindle(cylinder), 86.85),
        "V04a-shaft-collar-fixed": (collar_fixed, 86.8),
        "V04b-shaft-collar-loose": (collar_loose, 86.8),
        "V04c-middle-inner-spacer": (ring(79.4, 75.15, 112, 114, cylinder=cylinder), 112),
        "V04d-middle-outer-spacer": (ring(94.98, 91.5, 112, 114, cylinder=cylinder), 112),
        "V05-cartridge-pilot": (pilot, 130),
        "V06-cartridge-stem": (stem, 45),
    }
    output = OUTPUT / "metal-step"
    output.mkdir(parents=True, exist_ok=True)
    for name, (solid, base) in models.items():
        shape = solid.translate((0, 0, -base)).shape
        check(shape)
        filename = output / f"{name}.step"
        export(shape, filename)
        reader = STEPControl_Reader()
        assert reader.ReadFile(str(filename)) == IFSelect_RetDone, name
        assert reader.TransferRoots() == 1, name
        check(reader.OneShape())


def export_fusion_inputs(path):
    models = (housing(cylinder), keeper(cylinder), spindle(cylinder),
              *shaft_collar(cylinder, block, insert=2.5),
              ring(79.4, 75.15, 112, 114, cylinder=cylinder),
              ring(94.98, 91.5, 112, 114, cylinder=cylinder),
              *cartridge(cylinder, block, insert=2.5), *jaws(cylinder, block))
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    for i, solid in enumerate(models):
        shape = solid.translate((i*160, 0, 0)).shape
        check(shape)
        builder.Add(compound, shape)
    export(compound, path)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--fusion-input", type=Path)
    args = parser.parse_args()
    build()
    if args.fusion_input:
        export_fusion_inputs(args.fusion_input)
