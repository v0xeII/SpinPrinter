"""SpinPrinter roller spindle. mm in local drive coordinates."""
from pathlib import Path
import math,json
import trimesh
import numpy as np
from vial_mount import cylinder,block,ring,polar,cartridge,OUTPUT,placed_beams,ROOT
from drop_in_cartridge import coupling,rounded
from quick_vial_lock import capsule,export_mesh
from f03_m5_print import load_part
W=Path(__file__).resolve().parents[2]/'work/fusion-runs/vial-mount/rollers'
W.mkdir(exist_ok=True)
THRUST=(68,188,308)
ANGLES=(30,150,270)
R=47.1
MAG_LENGTH,MAG_WIDTH,MAG_HEIGHT=10,5,2
MAG_ANGLES=(60,180,300)

def models(c=cylinder,b=block):
    def ann(od,id,z,t):return ring(od,id,z,t,cylinder=c)
    plate=c(105.4,94,102)
    for sx in (-1,1):
        for sy in (-1,1):
            x,y=sx*58,sy*45
            angle=math.degrees(math.atan2(y,x))
            arm=capsule(43,math.hypot(x,y),0,21,94,102,c,b)
            plate+=arm.rotate((0,0,angle))
    for angle in ANGLES:
        plate+=c(17,94,102,*polar(48,angle))
    if c is not cylinder:
        from roller_round import fillet_plate
        plate=fillet_plate(plate)
    plate-=c(79,93,103)
    for x in (-58,58):
        for y in (-45,45):
            plate-=c(5.5,93,103,x,y)+c(11.5,96.8,103,x,y)
    for angle in ANGLES:
        for dia,hi in ((3.5,103),(8.5,98.6)):
            plate-=capsule(46.35,49.35,0,dia,93,hi,c,b).rotate((0,0,angle))
    rotor,pilot=coupling(c,b,fdm=True,detent=False)
    rotor-=c(110,80,100)
    rotor-=ann(78,72.2,102.7,110.7)
    rotor-=ann(81,75,123.9,126.1)
    # Relief for G02 sweeping just above the G01 pitch circle.
    rotor-=ann(102,88.6,131.99,132.8)
    for angle in (45,135,225,315):
        rotor-=c(4.7,131.9,136.9,*polar(41.5,angle))
    _,stem=cartridge(c,b)
    # M3 x 12 from below, through washer, 3.4 mm web and inner ring spacer.
    fixed={'V01':plate,'V03':rotor,'V05':pilot,'V06':stem}
    wheel={'V02':ann(10.6,3.5,102,103.2),
           'V04':(c(7.85,103.5,110.25)+c(10.6,110.2,111.8))-c(3.5,103,112)-c(4.7,105.45,112),
           '608RS':ann(22,8,103.2,110.2),
           'M3x12':c(5.6,95.5,98.1)+c(2.98,98.1,110.1),
           'Washer':ann(7,3.2,98.1,98.6),
           'Insert6':ann(4.7,3,105.8,111.8)}
    parts=dict(fixed)
    # Tangential pockets, sealed under 0.4 mm skins, 0.2 mm below the pause plane.
    for i,angle in enumerate(MAG_ANGLES,1):
        def magnet(length,width,z,height):
            return b(39.5-width/2,-length/2,z,width,length,height).rotate((0,0,angle))
        for label,z,seat in [('V03',137.4-MAG_HEIGHT,137.6-MAG_HEIGHT),('V05',138.4,138.6)]:
            parts[label]-=magnet(MAG_LENGTH+.4,MAG_WIDTH+.4,z,MAG_HEIGHT+.2)
            parts[f'Mag-{label}-{i}']=magnet(MAG_LENGTH,MAG_WIDTH,seat,MAG_HEIGHT)
    # Free thrust washer trapped between G01 and the three lower rollers.
    parts['V10']=ann(88,75.5,124.6,126)
    for i,angle in enumerate(THRUST,1):
        def place(obj):
            return obj.rotate((0,0,angle))
        def sideways(obj):
            return place(obj.rotate((0,-90,0)).translate((150.3,0,113.6)))
        # Map the original stack from Z102..111.8 to R48.3..38.5.
        boss=rounded(0,108.75,12,20.5,2.7,48.3,52.3,c,b).rotate((90,0,90))
        bore=c(3.5,47,54).rotate((0,90,0)).translate((0,0,113.6))
        parts['V01']+=place(boss-bore)
        for key,obj in wheel.items():
            if key=='Washer':continue
            if key=='M3x12':
                obj=c(5.6,95.25,98)+c(2.98,98,110)
            parts[f'Axial-{key}-{i}']=sideways(obj)
    for i,angle in enumerate(ANGLES,1):
        for key,obj in wheel.items():parts[f'{key}-{i}']=obj.translate((*polar(R,angle),0))
    for i,angle in enumerate((45,135,225,315),1):
        parts[f'GearInsert-{i}']=ann(4.7,3,132,136).translate((*polar(41.5,angle),0))
    for i,z in enumerate([45,132.9],1):
        parts[f'StemInsert-{i}']=ann(4.7,3,z,z+6)
    return parts

def test(p):
    for i,(n,m) in enumerate(p.items()):
        assert len(m.decompose())==(4 if n in ("V03","V05") else 1),n
        for k,t in list(p.items())[:i]:
            hit=(m^t).volume()
            assert hit<.001,(k,n,hit)
    for k in ('V01','V03'):
        for t in placed_beams(ROOT/'motor-foundation'):
            assert (p[k]^t).volume()<.001
    for angle in ANGLES:
        for r in [R,49.15]:
            x,y=polar(r,angle)
            roller=cylinder(22,103.2,110.2,x,y)
            assert (p['V03']^roller).volume()<.001
            if r>R:assert (roller^cylinder(75,92,125)).volume()<.001
            tool=cylinder(5,70,97,x,y)
            assert all((tool^t).volume()<.001 for t in placed_beams(ROOT/'motor-foundation'))
    for z in range(0,22):
        assert (p['V03']^p['V05'].translate((0,0,z))).volume()<.001
    assert (p['V03']^ring(95,75.35,98,132)).volume()<.001
    for k,obj in p.items():
        if k.startswith('Axial-'):
            assert (obj^cylinder(75,90,126)).volume()<.001,k
    gear=load_part(OUTPUT/'G01.stl').translate((-46.9998512,-46.9998512,126))
    for k,obj in p.items():
        assert (obj^gear).volume()<.005,(k,(obj^gear).volume())
    for angle in THRUST:
        tool=cylinder(5.8,55.2,90).rotate((0,90,0)).translate((0,0,113.6)).rotate((0,0,angle))
        assert all((tool^t).volume()<.001 for t in p.values())
    print('nominal and removal checks OK')

def sealed_export(obj,path):
    x,y,z,*_=obj.bounding_box()
    t=obj.translate((-x,-y,-z)).to_mesh()
    mesh=trimesh.Trimesh(t.vert_properties[:,:3],t.tri_verts,process=False)
    assert mesh.is_volume and np.isclose(mesh.volume,obj.volume(),rtol=.0001)
    mesh.export(path)
    saved=trimesh.load(path)
    assert saved.is_volume and sum(t.volume>0 for t in saved.split())==1
    assert np.isclose(saved.volume,obj.volume(),rtol=.0001)

def print_parts(p):
    coupon=rounded(0,0,MAG_LENGTH+6,MAG_WIDTH+6,2,0,MAG_HEIGHT+2,cylinder,block)
    coupon-=block(-MAG_LENGTH/2-.2,-MAG_WIDTH/2-.2,1.4,MAG_LENGTH+.4,MAG_WIDTH+.4,MAG_HEIGHT+.2)
    sealed_export(coupon,W/'Magnet-fit.stl')
    export_mesh(p['V10'],W/'V10.stl')
    for n,rot in [('V01',0),('V03',180),('V05',180),('V06',90),('V02-1',0),('V04-1',180)]:
        sealed_export(p[n].rotate((rot,0,0)),W/(n[:3]+'.stl'))
    def plate(name,items):
        bodies=[]
        for key,x,y in items:
            a=trimesh.load(W/(key+'.stl'))
            a.apply_translation([x,y,0]-a.bounds[0])
            assert all(np.any((a.bounds[0][:2]-t.bounds[1][:2]>3)|(t.bounds[0][:2]-a.bounds[1][:2]>3)) for t in bodies)
            bodies.append(a)
        a=trimesh.util.concatenate(bodies)
        assert a.is_volume and sum(t.volume>0 for t in a.split())==len(items)
        print(name,a.extents)
        a.export(W/(name+'.stl'))
    plate('01-Fit',[('V02',0,0),('V04',16,0)])
    plate('02-Rollers',[('V01',0,0),('V03',143,0),('V10',0,120)]+[(s,105+i*16,j) for s,j in [('V02',120),('V04',136)] for i in range(6)])
    plate('03-Cartridge',[('V05',0,0),('V06',95,0)])

if __name__=='__main__':
    W=W/'magbase'
    W.mkdir(exist_ok=True)
    import vial_leaf as vl
    import vial_mount_step as occ
    exact=models(occ.cylinder,occ.block)
    vl.RUN=W
    p=models()
    p['V01']=vl.mesh(exact['V01'],'base')
    test(p)
    print_parts(p)
    names=['V01','V03','V05']+[k for k in exact if k.startswith('Mag-')]
    vl.compound([exact[k] for k in names],W/'kit.step')
    (W/'names.json').write_text(json.dumps(names))
