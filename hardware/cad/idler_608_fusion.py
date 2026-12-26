"""Fit the SpinPrinter G02 idler to two 608 bearings."""

from zipfile import ZipFile

import adsk.core as core
import adsk.fusion as fusion

from build_fusion import BREP, annulus, cylinder, join, subtract, taper, translated
from finish_opencal_chamber import GUARD, index, measure_overlap
from gear_trial import GEARS, IDLER, extrusion
from motor_foundation_fusion import X, Y
from round_shaft_drive import GEAR_FACE, IDLER_TRAVEL, tooth_path
from short_screw_foundation_fusion import CRADLE, IDLER_NEW
from spur_profile import IDLER_OFFSET, IDLER_PHASE, IDLER_TEETH


Y_IDLER = Y+IDLER_OFFSET
BEARING_Z = (126.25,134.25)
OLD_AXLE = "M4 x 35 | Idler axle"
AXLE = "M4 x 40 | Idler axle"
PARTS = ("G02", "G02-608-axle-adapter", "G02-608-middle-spacer", "G02-608-top-washer")
BEARING = "608RS bearing | 8 x 22 x 7"
ADAPTER = "G02 | 608 axle adapter with lower spacer"
SPACERS = ("G02 | 608 middle spacer 1 mm", "G02 | 608 upper washer 1 mm")


def geometry(component):
    outline = tooth_path(IDLER_TEETH,IDLER_PHASE,X,Y_IDLER)
    gear = extrusion(component,GEAR_FACE,outline,6)
    bottom,upper_start = BEARING_Z
    top = upper_start+7
    join(gear,cylinder(X,Y_IDLER,bottom,28,top-bottom))
    through = GEAR_FACE-.1
    subtract(gear,cylinder(X,Y_IDLER,through,19.8,top-through+.1),
             cylinder(X,Y_IDLER,through,22.15,bottom+7.03-through),
             cylinder(X,Y_IDLER,upper_start-.03,22.15,7.13),
             taper((X,Y_IDLER,bottom-.05),(X,Y_IDLER,bottom+.4),11.35,11.075),
             taper((X,Y_IDLER,top-.4),(X,Y_IDLER,top+.05),11.075,11.35))

    adapter = join(cylinder(X,Y_IDLER,116,10.15,bottom-116),
                   cylinder(X,Y_IDLER,bottom-.1,7.94,top-bottom-.3),
                   taper((X,Y_IDLER,top-.41),(X,Y_IDLER,top-.1),7.94/2,3.68))
    subtract(adapter,cylinder(X,Y_IDLER,115.9,4.2,top-115.7))
    middle = annulus(X,Y_IDLER,bottom+7,10.15,8.18,1)
    upper = annulus(X,Y_IDLER,top,10.15,4.2,1)
    bearings = [annulus(X,Y_IDLER,z,22,8,7) for z in BEARING_Z]
    return (gear,adapter,middle,upper),bearings


def export(app,source,out,parts):
    temp = app.documents.add(core.DocumentTypes.FusionDesignDocumentType)
    try:
        design = fusion.Design.cast(app.activeProduct)
        design.designType = fusion.DesignTypes.DirectDesignType
        factory = design.exportManager
        for name,part in zip(PARTS,parts):
            solid = BREP.copy(part)
            corner = solid.boundingBox.minPoint
            assert BREP.transform(solid,translated(*(-10*v for v in corner.asArray())))
            body = design.rootComponent.bRepBodies.add(solid)
            body.name = name
            options = factory.createSTLExportOptions(body,str(out/f"{name}.stl"))
            options.meshRefinement = fusion.MeshRefinementSettings.MeshRefinementHigh
            assert factory.execute(options)
            assert body.deleteMe()
    finally:
        temp.close(False)
        source.activate()


def prepare(app,out,install=False):
    doc = app.activeDocument
    assert doc.name=="SpinPrinter" and doc.dataFile.isComplete
    model = fusion.Design.cast(app.activeProduct)
    root = model.rootComponent
    entries = index(root)
    group = entries[GEARS].component
    old = group.bRepBodies.itemByName(IDLER)
    old_hardware = [b for b in group.bRepBodies if b.name.startswith((
        "625 bearing",IDLER_NEW[1],"Ø8 inner-race spacer","Ø8 x 6 lower idler spacer",
        BEARING,ADAPTER,*SPACERS,
    ))]
    old_axle=group.bRepBodies.itemByName(OLD_AXLE) or group.bRepBodies.itemByName(AXLE)
    assert old and old_axle and len(old_hardware) in (5,6)
    parts,bearings=geometry(group)
    additions=list(zip((IDLER,ADAPTER,*SPACERS),parts))
    additions.extend((BEARING,b) for b in bearings)
    seat=BEARING_Z[1]+8
    tip=seat-40
    axle=join(cylinder(X,Y_IDLER,tip,3.98,40.01),
              cylinder(X,Y_IDLER,seat,7.6,2.2))
    nut=group.bRepBodies.itemByName(IDLER_NEW[2])
    assert nut.boundingBox.minPoint.z-axle.boundingBox.minPoint.z>=.05
    additions.append((AXLE,axle))
    removed=(old,old_axle,*old_hardware)
    skip={b.entityToken for b in removed}
    protected={"Wet roof and loading hinge","Black chamber lid with serviceable hinges",GUARD}
    for occ in root.allOccurrences:
        if not occ.isVisible and occ.component.name not in protected:
            continue
        for body in occ.bRepBodies:
            if not body.isLightBulbOn or (body.nativeObject or body).entityToken in skip:
                continue
            for name,solid in additions:
                hit=measure_overlap(solid,body)
                assert hit<.08,(name,body.name,round(hit,3))
    for i,(name,solid) in enumerate(additions):
        assert solid.isSolid and solid.lumps.count==1,name
        for label,other in additions[:i]:
            hit=measure_overlap(solid,other)
            assert hit<.08,(name,label,round(hit,3))
    fixed=[b for name in (CRADLE,GUARD) for b in entries[name].bRepBodies if b.isLightBulbOn]
    for dy in (-IDLER_TRAVEL,IDLER_TRAVEL):
        for name,solid in additions:
            test=BREP.copy(solid)
            assert BREP.transform(test,translated(0,dy,0))
            for body in fixed:
                assert measure_overlap(test,body)<.08,(name,body.name,dy)
    export(app,doc,out,parts)
    if not install:
        print("Verified two 608RS bearings, both seats, and the original F02 adjustment range.")
        return
    backup=out/"SpinPrinter-before-G02-608.f3d"
    if not backup.exists():
        mgr=model.exportManager
        assert mgr.execute(mgr.createFusionArchiveExportOptions(str(backup)))
        with ZipFile(backup) as z:
            assert z.testzip() is None
    keep={b.entityToken for b in group.bRepBodies if b.entityToken not in skip}
    gear_color=old.appearance
    steel=model.appearances.itemByName("SpinPrinter | steel")
    for b in removed:
        assert b.deleteMe()
    for name,solid in additions:
        b=group.bRepBodies.add(solid)
        b.name=name
        b.appearance=steel if name in (BEARING,AXLE) else gear_color
    assert keep<={b.entityToken for b in group.bRepBodies}
    assert doc.save("Fit the G02 idler to two 608RS bearings")
    print("Saved the G02 idler with two 608RS bearings in SpinPrinter.")
