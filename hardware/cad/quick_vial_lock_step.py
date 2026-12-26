"""Write editable STEP parts and a spaced STEP for the Fusion update."""

from argparse import ArgumentParser
from pathlib import Path

from OCP.BRep import BRep_Builder
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopoDS import TopoDS_Compound

from quick_vial_lock import OUTPUT, GUIDES, LOCK_Y, TRAVEL, gate, pawl, rotor_and_pilot, sleeve, thumb
from vial_mount_step import block, check, cylinder, export


def build(fusion_input):
    rotor, pilot = rotor_and_pilot(cylinder, block, insert=2.5)
    plate = gate(cylinder, block)
    long = sleeve(4.2, 6.55, cylinder)
    short = sleeve(4, 2.25, cylinder)
    models = {
        "V03-spindle": (rotor, 86.85), "V05-cartridge-pilot": (pilot, 130),
        "V10-sliding-lock": (plate, 142), "V11a-lock-post-sleeve": (long, 0),
        "V11b-slider-guide-sleeve": (short, 0),
    }
    for name, (model, base) in models.items():
        path = OUTPUT / "metal-step" / f"{name}.step"
        shape = model.translate((0, 0, -base)).shape
        check(shape)
        export(shape, path)
        reader = STEPControl_Reader()
        assert reader.ReadFile(str(path)) == IFSelect_RetDone and reader.TransferRoots() == 1
        check(reader.OneShape())
    working = (rotor, pilot, plate.translate((TRAVEL, 0, 0)), pawl(cylinder, block),
               thumb(cylinder).translate((TRAVEL, 0, 0)), long.translate((0, LOCK_Y, 138)),
               *(short.translate((x, y, 142)) for x, y in GUIDES))
    builder = BRep_Builder()
    compound = TopoDS_Compound()
    builder.MakeCompound(compound)
    for i, body in enumerate(working):
        shape = body.translate((160*i, 0, 0)).shape
        check(shape)
        builder.Add(compound, shape)
    export(compound, fusion_input)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("fusion_input", type=Path)
    build(parser.parse_args().fusion_input)
