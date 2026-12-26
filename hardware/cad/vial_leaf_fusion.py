"""Replace only the three leaves in the existing v19 cartridge."""
from math import radians
from zipfile import ZipFile
from build_fusion import BREP,MATRIX,VECTOR,point
from finish_opencal_chamber import X,Y,index,measure_overlap
from quick_vial_lock_fusion import export_guard_and_layout,shifted
from vial_mount_fusion import CARTRIDGE,load_inputs


def turn(body,angle):
    result=BREP.copy(body)
    pose=MATRIX()
    pose.setToRotation(radians(angle),VECTOR(0,0,1),point(X,Y,0))
    assert BREP.transform(result,pose)
    return result


def update(app,doc,run,save=False):
    assert doc.name=='SpinPrinter' and doc.dataFile.versionNumber==19
    assert not doc.isModified and doc.dataFile.isComplete
    design=app.activeProduct
    cart=index(design.rootComponent)[CARTRIDGE].component
    old=[b for b in cart.bRepBodies if b.name.startswith('V08b | 6 mm spring')]
    assert len(old)==3,[b.name for b in old]
    keep=[b for b in cart.bRepBodies if b not in old]
    glass=cart.bRepBodies.itemByName('Glass vial wall and bottom')
    cup=cart.bRepBodies.itemByName('V07 | One-piece 29-30 socket')
    assert cup and glass and len(keep)==14
    _,loaded,free,compressed=load_inputs(app,doc,run/'clamp.step',count=4)
    hub=cart.bRepBodies.itemByName('V08 | Three-slot carrier and rim stop')
    print('Imported mm3',[round(b.volume*1000,3) for b in (hub,loaded,free,compressed)])
    checks=[]
    parts=[]
    for i,angle in enumerate((0,120,240)):
        parts.append((f'V08b | 8 mm spring {i+1} seated',turn(loaded,angle),'accent'))
        loose=turn(free,angle)
        flex=turn(compressed,angle)
        for j in range(17):
            checks.append(measure_overlap(shifted(loose,z=j),hub))
            checks.append(measure_overlap(shifted(loose,z=-j),cup))
        for j in range(18):
            checks.append(measure_overlap(flex,shifted(glass,z=-j*.5)))
        checks.append(measure_overlap(flex,hub))
        checks.append(measure_overlap(flex,cup))
    for j in range(17):checks.append(measure_overlap(shifted(hub,z=-j),cup))
    for i,(name,model,style) in enumerate(parts):
        checks.extend(measure_overlap(model,other) for other in keep+[b for _,b,_ in parts[:i]])
    print('Checks',len(checks),'max intersection mm3',max(checks))
    assert max(checks)<.002
    if not save:return
    backup=run/'SpinPrinter-before-leaves.f3d'
    mgr=design.exportManager
    assert not backup.exists()
    assert mgr.execute(mgr.createFusionArchiveExportOptions(str(backup)))
    with ZipFile(backup) as z:assert z.testzip() is None
    assert not doc.isModified and app.activeDocument==doc
    new=[]
    try:
        for name,b,style in parts:
            a=cart.bRepBodies.add(BREP.copy(b))
            new.append(a)
            a.name=name
            a.appearance=design.appearances.itemByName('SpinPrinter | '+style)
            assert a.isSolid and a.lumps.count==1
    except Exception:
        for a in reversed(new):
            if a.isValid:a.deleteMe()
        raise
    for b in old:assert b.deleteMe()
    assert doc.save('V08b: 8 mm reach with deeper catches, increase free diameter by 1 mm')
    export_guard_and_layout(app,doc,run/'guard')
