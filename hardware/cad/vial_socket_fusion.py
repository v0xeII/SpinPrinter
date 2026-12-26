"""Update the existing document via Fusion360MCP. Dry run before saving."""
from math import radians
from zipfile import ZipFile
from build_fusion import BREP, cylinder, annulus, subtract, translated, MATRIX, VECTOR, point
from finish_opencal_chamber import DRIVE, GUARD, X, Y, index, measure_overlap
from motor_foundation_fusion import BOLTS, BEAM_X, LOWER, UPPER
from printed_foundation_fusion import nut_witness, LOWER_HOLES, CROSS_HOLES, ADAPTER_HOLES
from quick_vial_lock_fusion import export_guard_and_layout, shifted
from vial_mount_fusion import CARTRIDGE, load_inputs, m3

OLD = ("Glass vial wall and bottom", "Sealed cap interface to measure","Cap elastomer gasket",
       "V07 | Ø30 side-load saddle","V08 | Ø30 slide-in jaw","M3 x 8 | Lower stem")


def fit_belts(app,doc,run):
    assert doc.name=='SpinPrinter' and doc.dataFile.versionNumber==16
    assert not doc.isModified and doc.dataFile.isComplete
    design=app.activeProduct
    cart=index(design.rootComponent)[CARTRIDGE].component
    old=[cart.bRepBodies.itemByName(s) for s in
         ('V08 | Removable 25 mm pilot','O-ring | 21 x 2 internal installed')]
    assert all(old)
    keep=[b for b in cart.bRepBodies if b not in old]
    glass=cart.bRepBodies.itemByName(OLD[0])
    cup=cart.bRepBodies.itemByName('V07 | One-piece 29-30 socket')
    assert cup and glass and len(keep)==16
    part,low,top=load_inputs(app,doc,run/'belts.step',count=3)
    checks=[]
    for i,b in enumerate((part,low,top)):
        checks.extend(measure_overlap(b,t) for t in keep+[part,low][:i])
    for j in range(45):
        checks.append(measure_overlap(part,shifted(glass,z=-j*.25)))
        checks.append(measure_overlap(shifted(part,z=-j*.5),cup))
    print('Checks',len(checks),'max intersection mm3',max(checks))
    assert max(checks)<.005
    backup=run/'SpinPrinter-before-belts.f3d'
    assert not backup.exists()
    mgr=design.exportManager
    assert mgr.execute(mgr.createFusionArchiveExportOptions(str(backup)))
    with ZipFile(backup) as z:assert z.testzip() is None
    assert not doc.isModified and app.activeDocument==doc
    both=old[1].appearance
    parts=[('V08 | Dual belt pilot 24.4',part,old[0].appearance),
           ('Belt | Lower 1 mm at inner shoulder',low,both),
           ('Belt | Upper 1 mm in 25 mm mouth',top,both)]
    new=[]
    try:
        for n,b,style in parts:
            a=cart.bRepBodies.add(BREP.copy(b))
            new.append(a)
            a.name=n
            a.appearance=style
            assert a.isSolid and a.lumps.count==1
    except Exception:
        for a in reversed(new):
            if a.isValid:a.deleteMe()
        raise
    for b in old:assert b.deleteMe()
    assert doc.save('Fit V08 to two 1 mm belts, retaining the existing V07 socket')
    export_guard_and_layout(app,doc,run/'guard')


def update(app,doc,run,save=False):
    assert doc.name=="SpinPrinter" and not doc.isModified and doc.dataFile.isComplete
    design=app.activeProduct
    entries=index(design.rootComponent)
    cart,drive,bolts,guard=(entries[k].component for k in (CARTRIDGE,DRIVE,BOLTS,GUARD))
    old=[cart.bRepBodies.itemByName(n) for n in OLD]
    assert all(old)
    glass,cup,nose,pad,low,high,inside=load_inputs(app,doc,run/'socket.step',count=7)
    parts=[
        (cart,OLD[0],glass,'glass'),
        (cart,'V07 | One-piece 29-30 socket',cup,'light'),
        (cart,'V08 | Removable 25 mm pilot',nose,'accent'),
        (cart,'V08a | Soft rim washer 24.4 x 28.8 x 1',pad,'dark'),
        (cart,'O-ring | 30 x 2 lower installed',low,'dark'),
        (cart,'O-ring | 30 x 2 upper installed',high,'dark'),
        (cart,'O-ring | 21 x 2 internal installed',inside,'dark'),
        (cart,'M3 x 12 | Lower stem and V08',m3((X,Y,39),(0,1),12,2.4),'steel')]
    # Installed dimensions show the embedded insert body, excluding melted knurls.
    for dx in (-12,12):
        parts.append((cart,'M3 x 4 | P08 insert',annulus(X+dx,Y,142,4.7,3,4),'steel'))
    for body in drive.bRepBodies:
        if body.name.startswith('M3 x 8 | Outer bearing keeper'):
            p=body.boundingBox
            x,y=[5*(getattr(p.minPoint,k)+getattr(p.maxPoint,k)) for k in ('x','y')]
            parts.append((drive,'M3 x 6 | V01 insert',annulus(x,y,118.2,4.7,3,6),'steel'))
    for x,side in zip(BEAM_X,(-1,1)):
        for y in (*LOWER_HOLES,*CROSS_HOLES,*ADAPTER_HOLES):
            z=LOWER+2.6 if y in LOWER_HOLES else UPPER-6.6
            nut=nut_witness(y,z,side,8,4)
            subtract(nut,cylinder(0,y,z-.1,5.05,4.2))
            assert BREP.transform(nut,translated(x,0,0))
            parts.append((bolts,'M5 | F04 captive nut AF8 x 4',nut,'steel'))
    # Existing standoffs have female top threads but no attachment at the foot.
    for dx in (-54,54):
        for dy in (-51,52):
            parts.append((guard,'M3 | Lower stud on guard spacer',
                          cylinder(X+dx,Y+dy,99.2,2.5,5.6),'steel'))
    assert len(parts)==34
    skip={b.entityToken for b in old}
    refs=[b for o in design.rootComponent.allOccurrences
          if o.isVisible or o.component.name in (GUARD,'Wet roof and loading hinge','Black chamber lid with serviceable hinges')
          for b in o.bRepBodies if b.isLightBulbOn and (b.nativeObject or b).entityToken not in skip]
    hits=[]
    for i,(_,n,b,_) in enumerate(parts):
        assert b.isSolid and b.lumps.count==1
        for other_name,obj in [*((x.name,x) for x in refs),*((k,v) for _,k,v,_ in parts[:i])]:
            if n.startswith('M3 x 12 | Lower') and other_name.startswith('V06 |'): continue
            vol=measure_overlap(b,obj)
            if vol>.015:hits.append((n,other_name,round(vol,4)))
    # Full rotational sweep and vertical withdrawal. Only the cartridge moves.
    env=cylinder(X,Y,19.6,40,28.4+160)
    glass_env=cylinder(X,Y,-31,30,62+160)
    static=[b for o in design.rootComponent.allOccurrences if o.component.name!=CARTRIDGE and
            (o.isVisible or o.component.name in (GUARD,'Wet roof and loading hinge','Black chamber lid with serviceable hinges'))
            for b in o.bRepBodies if b.isLightBulbOn and not b.name.startswith('HARZ immersion liquid')]
    cover=next(b for b in static if b.name.startswith('Black PLA shell | integral'))
    static.remove(cover)
    for angle in range(0,91,5):
        opened=BREP.copy(cover)
        pose=MATRIX()
        pose.setToRotation(-radians(angle),VECTOR(1,0,0),point(X,66.5,156.3))
        assert BREP.transform(opened,pose)
        for obstacle in (cylinder(X,Y,142,36,16),cylinder(X,Y,138,88,4)):
            if measure_overlap(opened,obstacle)>.02:hits.append(('opening',angle))
    static.append(opened)
    for test in (env,glass_env):
        for obj in static:
            v=measure_overlap(test,obj)
            if v>.02:hits.append(('sweep','open hatch' if obj==opened else obj.name,round(v,4)))
    assert not measure_overlap(opened,cylinder(X,Y,138,88,180))
    print('Parts',len(parts),'against',len(refs),'sweep checks',len(static)*2,'interference',hits[:25])
    if not save:return
    assert not hits
    backup=run/'SpinPrinter-before-neck.f3d'
    mgr=design.exportManager
    assert not backup.exists()
    assert mgr.execute(mgr.createFusionArchiveExportOptions(str(backup)))
    with ZipFile(backup) as z:assert z.testzip() is None
    assert not doc.isModified and app.activeDocument==doc
    new=[]
    try:
        for comp,n,b,style in parts:
            a=comp.bRepBodies.add(BREP.copy(b))
            new.append(a)
            if n!=OLD[0]:a.name=n
            a.appearance=design.appearances.itemByName('SpinPrinter | '+style)
            assert a.isSolid and a.lumps.count==1
    except Exception:
        for a in reversed(new):
            if a.isValid:a.deleteMe()
        raise
    for b in old:assert b.deleteMe()
    new[0].name=OLD[0]
    assert doc.save('Replace loose jaws with one-piece socket, inner pilot and rings. Add missing mount hardware.')
    print('Saved',doc.name,doc.dataFile.versionNumber)
    export_guard_and_layout(app,doc,run/'guard')
