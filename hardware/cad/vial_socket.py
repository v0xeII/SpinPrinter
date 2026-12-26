"""Ø29/30 cartridge. Millimetres in the SpinPrinter local frame, mouth at Z31."""
from pathlib import Path
import numpy as np
from vial_mount import cylinder, block, ring, OUTPUT
from quick_vial_lock import export_mesh

RUN = Path(__file__).resolve().parents[2]/"work/fusion-runs/vial-mount/belt-fit"
Z_OUTER = (22.0,)
BELT_GROOVES = ((25.2,23.40),(29.0,23.30))
BELT_WIDTH = 1.6
V07 = "V07-vial30-fixed-jaw"
V08 = "V08-vial30-moving-jaw"


def glass(c=cylinder):
    outside = c(30,-31,27) + c(29,26.95,31)
    return outside - c(26,-29,27) - c(25,26.96,32)


def socket(c=cylinder,b=block,*,seated=False):
    # Print from the keyed end. One external belt squeezes eight petals.
    # Nominal seated envelope only. Free tips are 0.10 mm inboard.
    delta=0 if seated else .2
    bore,lip,seat=30-delta,33.8-delta,32.6-delta
    cup = c(33-delta,19.6,20,upper=lip) + c(lip,20,24)
    cup += c(lip,24,24.5,upper=33.6 if seated else None)+c(33.6,24.5,31)
    cup += c(33.6,31,34.2,upper=40)+c(40,34.2,47.2)+c(40,47.2,48,upper=38.4)
    cup -= c(31.8-delta,19.5,20.4,upper=bore)+c(bore,20.4,23.8)
    ramp_end=24.4+delta/2
    cup -= c(bore,23.8,ramp_end,upper=31.2)+c(31.2,ramp_end,32)
    for z in Z_OUTER:
        groove=c(36,z-1.3,z+1.3)
        groove-=c(lip,z-1.3,z-.7,upper=seat)+c(seat,z-.7,z+.7)+c(seat,z+.7,z+1.3,upper=lip)
        cup-=groove
    slot=b(14,-.65,19,5,1.3,11.8)+c(2,14,19).rotate((0,90,0)).translate((0,0,30.8))
    for angle in range(0,360,45):
        cup-=slot.rotate((0,0,angle))
    cup -= c(24.6,31.9,34.4,upper=22.4) + c(22.4,34.39,40.8)
    cup -= c(3.5,40.7,45.2) + b(-6.18,-5.18,45,12.36,10.36,3.2)
    # Keep the original washer, mounting shoulder and screw seat. A small
    # transition below the rim leaves the silicone washer ID unchanged.
    nose = c(22,22,23.2,upper=24.4) + c(24.4,23.2,30.4)
    nose += c(24.4,30.4,30.8,upper=24) + c(24,30.8,32)
    nose += c(24,32,34.2,upper=22) + c(22,34.2,40.8)
    for z,diameter in BELT_GROOVES:
        nose -= ring(25,diameter,z-BELT_WIDTH/2,z+BELT_WIDTH/2,cylinder=c)
    nose -= c(7,21.9,39) + c(3.5,38.9,41)
    pad = ring(28.8,24.4,31,32,cylinder=c)
    return cup, nose, pad


def samples():
    cup,nose,_=socket()
    outside = cup ^ cylinder(41,19.5,33)
    inside = (nose ^ cylinder(25,21.9,31)) + cylinder(32,31,33)
    return outside, inside


def check_socket():
    cup,nose,pad=socket(seated=True)
    free=socket()[0]
    assert (free^cylinder(29.8,19.5,27)).volume()<.001
    assert (free^cylinder(30,19.5,27)).volume()>0
    assert (free^cylinder(28.6,19.5,32)).volume()<.001
    vial=glass()
    assert (cup^nose).volume()<.001
    assert (cup^pad).volume()<.001 and (nose^pad).volume()<.001
    for z in np.arange(0,22,.5):
        assert (cup^nose.translate((0,0,-z))).volume()<.001
        for part in (cup,nose,pad):
            assert (part^vial.translate((0,0,-z))).volume()<.001
    assert (nose ^ ring(36,25,20,31)).volume()<.001
    for z,d in BELT_GROOVES:
        assert (nose ^ ring(25.5,d,z-.79,z+.79)).volume()<.001
        assert (25-d)/2*BELT_WIDTH>1.2
        assert 25.2 < d+2 <= 25.4
    # Compare the complete test plug to the working end through the rim.
    _,inside=samples()
    assert ((inside-nose)^cylinder(26,21,30.99)).volume()<.001
    assert ((nose-inside)^cylinder(26,21,30.99)).volume()<.001
    assert (cup^block(-6,-5,45,12,10,3)).volume()<.001
    assert (nose^cylinder(5.5,36.2,39)).volume()<.001
    assert (cup^cylinder(3,39,51)).volume()<.001
    assert (cup^cylinder(30,19.5,27)).volume()<.001
    for name,p in [('cup',cup),('plug',nose),('pad',pad),('glass',vial)]:
        print(name,p.bounding_box(),p.volume())
    for z in Z_OUTER:
        assert (cup^ring(34.6,32.6,z-.5,z+.5)).volume()<.001
    print('Rigid insertion and screw clearance OK')


def print_set(folder):
    cup,nose,_=socket()
    outer,inner=samples()
    for name,part in [(V07,cup),(V08,nose),('fit-only/V00-outside-30',outer),
                      ('fit-only/V00-mouth-25',inner)]:
        export_mesh(part.rotate((180,0,0)),folder/(name+'.stl'))


if __name__=='__main__':
    check_socket()
    print_set(RUN)
