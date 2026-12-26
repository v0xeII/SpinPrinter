"""Single dry fit trial for the 25 mm glass lip. Coordinates in mm, rim Z31."""
from pathlib import Path
import numpy as np
from vial_mount import cylinder, block, ring
from quick_vial_lock import export_mesh
from vial_socket import glass, socket

RUN = Path(__file__).resolve().parents[2]/'work/fusion-runs/vial-mount/snap-fit'
# Outer and inner radii of the six independent leaves, bottom to root.
OD = [(24.8,11.9),(26.2,12.95),(26.35,13.0),(26.55,13.0),
      (27.25,12.54),(30.15,12.64),(31,12),(32,12),(34.4,10.94),(38.4,10.94)]
ID = [(24.6,11.34),(30.15,11.34),(31.1,10.7),(32,10.7),(34.4,9.64),
      (37.5,9.64),(38.2,8.94),(38.6,8.94)]


def profile(points,c):
    out=None
    for (a,r),(b,s) in zip(points,points[1:]):
        piece=c(2*r,a,b,upper=2*s)
        out=piece if out is None else out+piece
    return out


def fingers(c=cylinder,b=block):
    leaf=(profile(OD,c)-profile(ID,c)) ^ b(8,-2.5,24,7,5,15)
    out=leaf
    for angle in range(60,360,60):
        out+=leaf.rotate((0,0,angle))
    return out


def mount(c=cylinder,b=block,trial=True):
    hub=c(22,38.2,40.8)-c(7,38,39)-c(3.5,38.9,41)
    if trial:
        # A standalone stop takes the place of the V07/washer stack.
        hub+=ring(33,18,38.2,40.8,cylinder=c)
        hub+=ring(33,26.6,31,38.3,cylinder=c)
        for k in range(12):
            hub-=c(4,30.9,41,17.8).rotate((0,0,15+30*k))
    return hub


def part(c=cylinder,b=block,trial=True):
    return mount(c,b,trial)+fingers(c,b)


def verify():
    from math import cos,asin
    cup,_,pad=socket()
    arm=fingers()
    test=part()
    future=part(trial=False)
    assert len(arm.decompose())==6
    assert len(test.decompose())==len(future.decompose())==1
    assert (cup^future).volume()<.001 and (pad^future).volume()<.001
    assert (test^glass()).volume()>.01  # deliberate free-state spring preload
    assert (mount()^glass()).volume()<.001
    assert ((future-test).volume())<.001
    assert (test ^ cylinder(5.5,36.6,39)).volume()<.001
    # Geometric estimate, not FEA: cantilever deflection scaled by tip load.
    # Account for the radial component at the sides of each 5 mm leaf.
    z=np.linspace(24.8,31,621)
    radius=np.interp(z,*zip(*OD))
    a=(38.2-z)/(38.2-26.35)
    scale=np.where(a<=1,a*a*(3-a)/2,1.5*a-.5)
    def stroke(lift,bore):
        room=np.where(z>31-lift,99,np.where(z>=27-lift,12.5,bore/2))
        return max(0,((radius-room)/(scale*cos(asin(2.5/11.9)))).max())
    for diameter in (25,25.4,25.6,26):
        travel=[stroke(i,diameter) for i in np.linspace(0,7,141)]
        print('bore',diameter,'peak and seated deflection mm',round(max(travel),3),round(travel[0],3))
        assert max(travel)<.57
    print('nominal stop overlap, mm2',np.pi*(14.5**2-13.3**2))
    print('one solid, six leaves, fits V07 and pad')


if __name__=='__main__':
    from vial_mount_step import cylinder as oc,block as ob,export,check
    RUN.mkdir(exist_ok=True,parents=True)
    verify()
    export_mesh(part().rotate((180,0,0)),RUN/'V00-mouth-25.stl')
    shape=part(oc,ob).shape
    check(shape)
    export(shape,RUN/'probe.step')
