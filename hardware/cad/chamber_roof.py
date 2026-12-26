"""Light shield and cartridge cap, drive coordinates in mm."""
from roller_spindle import W, cylinder,block,ring,rounded,export_mesh,trimesh
D=W/'roof'
D.mkdir(exist_ok=True)
TOP=151.175
def roof(c=cylinder,b=block):
    a=b(-92.5,-78,148,195,226.175,3.175)
    a+=b(-92.5,-92,149.6,195,15,1.575)
    for x in (-91.6,89.2):a+=b(x,-78,143.6,2.4,178,4.5)
    strip=b(-92.5,-145,148,195,52.8,TOP-148)
    strip+=b(-92.5,-93,148,195,14.8,1.4)
    # Cover follows the swept gears below the panel.
    def wall(t,z,h):
        return c(114-2*t,z,h)+rounded(0,68,72-2*t,96-2*t,17-t,z,h,c,b)
    a+=wall(0,120,148.1)-wall(2.4,119,148.2)
    a+=c(99,139.8,148.1)
    a-=c(94,139,157)
    cap=c(116,161,164)+ring(116,110.8,TOP,161.5,cylinder=c)
    cap+=ring(93,88.8,145,161.5,cylinder=c)
    parts={}
    i=0
    for x in (-32,32):
        for y in (-135,135):
            hole=c(5.6,147,157,x,y)
            if y>0:a-=hole
            else:strip-=hole
            i+=1
            parts['M5x10-'+str(i)]=c(4.96,142.775,152.775,x,y)+c(9.5,152.775,155.525,x,y)
            for j in range(2):parts[f'Washer-{i}-{j}']=ring(10,5.3,TOP,TOP+.8,cylinder=c).translate((x,y,.8*j))
            parts['Tnut-'+str(i)]=(b(x-7,y-4.8,144.8,14,9.6,1.4)+b(x-7,y-3,142.6,14,6,2.3))-c(5.1,142,147,x,y)
    parts.update({'P07':a,'P07F':strip,'P07C':cap})
    return parts

if __name__=='__main__':
    import vial_mount_step as occ
    from vial_leaf import compound
    p=roof()
    for i,(k,t) in enumerate(p.items()):
        for n,v in list(p.items())[:i]:
            assert (t^v).volume()<.001,(k,n)
    for k in ['P07','P07F','P07C']:
        export_mesh(p[k].rotate((0 if k=='P07F' else 180,0,0)),D/(k+'.stl'))
    assert (cylinder(88,138,180)^p['P07']).volume()<.001
    assert (cylinder(36,142,158)^p['P07C']).volume()<.001
    a=trimesh.load(D/'P07.stl')
    a.export(D/'04-Guard.stl')
    strip=trimesh.load(D/'P07F.stl')
    cap=trimesh.load(D/'P07C.stl')
    cap.apply_translation((39.5,76,0))
    tray=trimesh.util.concatenate([strip,cap])
    print(a.extents,tray.extents)
    tray.export(D/'05-Cap.stl')
    compound(list(roof(occ.cylinder,occ.block).values()),D/'roof.step')
