"""P07 split roof for P2S. Removable 4-pair magnetic hatch, no hinge."""
from chamber_roof import TOP,D,cylinder,block,rounded,ring,trimesh,export_mesh,roof
from pathlib import Path
import numpy as np
W=D/'magnetic'
W.mkdir(exist_ok=True)
Z=TOP+.2
def parts(c=cylinder,b=block):
    fixed=ring(118,94,0,3.6,cylinder=c)+ring(99.2,94,3.5,7.2,cylinder=c)
    lid=c(118,3.6,13.8)+c(118,13.8,15,upper=115.6)
    for sign in (-1,1):
        lid+=rounded(0,sign*58,32,16,6,11.4,15,c,b)
    lid-=c(100.4,3.5,12.2)
    p={}
    for i,angle in enumerate([45,135,225,315]):
        def pocket(w,h,z,t):return b(-w/2,54.4-h/2,z,w,h,t).rotate((0,0,angle))
        fixed-=pocket(10.5,5.5,1.4,2.4)
        lid-=pocket(10.5,5.5,3.4,2.4)
        p[f'fixed {i}']=pocket(10,5,1.5,2)
        p[f'lid {i}']=pocket(10,5,3.7,2)
    return dict(P07D=fixed,P07C=lid,**p)
def mesh(obj):
    m=obj.simplify(.0001).to_mesh()
    out=trimesh.Trimesh(m.vert_properties,m.tri_verts)
    assert out.is_volume and len(out.split(only_watertight=False))==1
    return out
if __name__=='__main__':
    p=parts()
    panel=roof()
    for i,(k,t) in enumerate(p.items()):
        for n,v in list(p.items())[:i]:
            assert (t^v).volume()<.001,(k,n,(t^v).volume())
    for lift in [0,.5,1,2,3,4,10,40,90]:
        t=p['P07C'].translate((0,0,Z+lift))
        assert (t^p['P07D'].translate((0,0,Z))).volume()<.001
        assert (t^cylinder(58,142,160)).volume()<.001
    for part in [p['P07D'].translate((0,0,Z)),panel['P07'],panel['P07F']]:
        assert (part^cylinder(88,0,379)).volume()<.001
    print('handle clearance',Z+12.2-160)
    tray=[]
    for k,ang,xx in [('P07D',0,0),('P07C',180,124)]:
        m=mesh(p[k].rotate((ang,0,0)))
        m.apply_translation(-m.bounds[0])
        m.export(W/(k+'.stl'))
        m.apply_translation([xx,0,0])
        tray.append(m)
    for i,(name,obj) in enumerate(panel.items()):
        for label,other in list(panel.items())[:i]:
            assert (obj^other).volume()<.001,(name,label)
    for key,angle,fn in [('P07',180,'04-Guard'),('P07F',0,'P07F')]:
        m=mesh(panel[key].rotate((angle,0,0)))
        m.apply_translation(-m.bounds[0])
        m.export(W/(fn+'.stl'))
    strip=trimesh.load(W/'P07F.stl')
    strip.apply_translation([23,141,0]-strip.bounds[0])
    for name,lst in [('Hatch',tray),('05-Cap',tray+[strip])]:
        allparts=trimesh.util.concatenate(lst)
        assert allparts.is_volume and np.all(allparts.extents[:2]<245)
        print(name,allparts.extents)
        allparts.export(W/(name+'.stl'))

