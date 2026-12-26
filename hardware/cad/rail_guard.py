"""Direct 2020 side rail guard for SpinPrinter. Same datum as roller_spindle."""
from roller_spindle import *
from quick_vial_lock import export_mesh

def cover(c=cylinder,b=block):
    def pad(x,y,dx,dy,r,z,t):
        return rounded(x,y,dx,dy,r,z,t,c,b)
    cap=pad(0,29.5,116,173,28,120,147)
    cap-=pad(0,29.5,111.2,168.2,25.6,119,144.6)
    cap+=c(98,139.8,145)
    cap-=c(92,139,148)
    cap-=c(16,144,145.5,0,64.06)
    for x in (-51,-29,29,51):
        cap-=c(7.5,143.5,148,x,75.5)
    parts={}
    i=0
    for sx in (-1,1):
        for sy,y in ((-1,-32),(1,52)):
            i+=1
            x=sx*71
            cap+=pad(sx*65,y,30,19,6,141,147)
            cap-=c(3.5,140,148,x,y)+c(7.2,143.8,148,x,y)
            # One M5 in the inward slot. Offset shelf leaves screwdriver access.
            def cross(d,l,h):
                return c(d,l,h).rotate((0,90,0)).translate((0,14,138))
            bracket=pad(77,0,31,16,3,128,141)+b(87.5,-5,128,5,26,13)
            bracket+=b(88.5,6.8,128,4,15,18)
            bracket-=cross(5.5,86,94)+cross(11.6,60,88.5)
            bracket-=c(4.7,134.5,142,71,0)
            bolt=cross(4.96,88.5,98.5)+cross(9.5,85.75,88.5)
            # T-nut reference, no thread geometry.
            nut=(b(94.3,7,133.2,1.4,14,9.6)+b(95.6,7,135,2.3,14,6))-cross(5.1,93,99)
            for k,part in [('P07b',bracket),('M5x10',bolt),('Tnut',nut)]:
                if sx<0:part=part.mirror((1,0,0))
                if sy<0:part=part.mirror((0,1,0))
                parts[f'{k}-{i}']=part.translate((0,y,0))
            parts[f'M3x8-{i}']=c(2.98,135.8,143.8,x,y)+c(5.7,143.8,146.8,x,y)
            parts[f'GuardInsert-{i}']=ring(4.7,3,135,141,cylinder=c).translate((x,y,0))
    parts['P07']=cap
    return parts

if __name__=='__main__':
    import vial_mount_step as occ
    from vial_leaf import compound
    p=cover()
    for i,(k,a) in enumerate(p.items()):
        for n,t in list(p.items())[:i]:
            assert (a^t).volume()<.001,(k,n)
    # Left/right diagonals are identical after a half turn.
    export_mesh(p['P07'].rotate((180,0,0)),W/'P07.stl')
    tray=[trimesh.load(W/'P07.stl')]
    for i in range(1,5):
        path=W/f'P07b-{i}.stl'
        export_mesh(p[f'P07b-{i}'],path)
        mesh=trimesh.load(path)
        mesh.apply_translation([168,(i-1)*39,0])
        tray.append(mesh)
    tray=trimesh.util.concatenate(tray)
    print(tray.extents)
    assert tray.is_volume and len(tray.split())==5
    tray.export(W/'04-Guard.stl')
    exact=cover(occ.cylinder,occ.block)
    exact.update({k:v for k,v in models(occ.cylinder,occ.block).items() if k in ('V01','V03')})
    compound(list(exact.values()),W/'cover.step')
    (W/'cover.json').write_text(json.dumps(list(exact)))
