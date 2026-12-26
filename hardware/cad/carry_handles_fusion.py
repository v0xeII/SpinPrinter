"""One-piece printable carry handles on the existing SpinPrinter frame."""

from math import cos, pi, sin, sqrt
from zipfile import ZipFile

import adsk.core as core
import adsk.fusion as fusion

from build_fusion import BREP, MATRIX, VECTOR, cylinder, join, point, subtract, translated
from finish_opencal_chamber import index, measure_overlap
from gear_trial import extrusion


GROUP = "Frame-mounted carry handles"
HEIGHT, THICKNESS = 51, 18
Y_CENTER, BASE = 1.5, 151.175
PITCH = 150
SEAT = BASE+2.825
WASHER = .8
MOUNT_Y = (Y_CENTER-PITCH/2,Y_CENTER+PITCH/2)
NUT_TOP = 146.2
HANDLE = "P31-carry-handle"


def arc(center, radius, start, stop, steps=10):
    return [(center[0]+radius*cos(start+(stop-start)*i/steps),
             center[1]+radius*sin(start+(stop-start)*i/steps))
            for i in range(steps+1)]


def side_outline():
    left = [(-87,0),(-87,9),(-84,16),(-75,42),(-72,47),(-66,50),(-61,HEIGHT)]
    right = [(-y,z) for y,z in reversed(left)]
    opening = arc((50,23),12,0,pi/2)+arc((-50,23),12,pi/2,pi)
    return left+right+[(62,0),*opening,(-62,0)]


def screw_cut(component, x, y, z, diameter, height, face):
    radius = diameter/2
    step = radius/sqrt(2)
    # Round clearance with a 45-degree roof along the printed layer direction.
    points = [(x+face*(step-.08),y-step-.08),(x+face*(sqrt(2)*radius+.02),y),
              (x+face*(step-.08),y+step+.08)]
    return join(cylinder(x,y,z,diameter,height),extrusion(component,z,points,height))


def make_handle(component, x, face):
    solid = extrusion(component,0,side_outline(),THICKNESS)
    transform = MATRIX()
    assert transform.setWithCoordinateSystem(
        point(x-THICKNESS/2,Y_CENTER,BASE),VECTOR(0,1,0),VECTOR(0,0,1),VECTOR(1,0,0))
    assert BREP.transform(solid,transform)
    for y in MOUNT_Y:
        subtract(solid,screw_cut(component,x,y,BASE-.2,5.55,3.2,face),
                 screw_cut(component,x,y,SEAT,11.2,HEIGHT,face))
        access = cylinder(x,y,SEAT,10.5,HEIGHT)
        assert measure_overlap(solid,access)<.01,(x,y)
    assert solid.isSolid and solid.lumps.count==1
    return solid


def print_orientation(handle):
    basis = MATRIX()
    assert basis.setWithCoordinateSystem(point(306,Y_CENTER,BASE),
                                        VECTOR(0,1,0),VECTOR(0,0,1),VECTOR(1,0,0))
    assert basis.invert()
    result = BREP.copy(handle)
    assert BREP.transform(result,basis)
    return result


def export(app, doc, output, handle):
    temp = app.documents.add(core.DocumentTypes.FusionDesignDocumentType)
    try:
        design = fusion.Design.cast(app.activeProduct)
        design.designType = fusion.DesignTypes.DirectDesignType
        factory = design.exportManager
        solid = print_orientation(handle)
        corner = solid.boundingBox.minPoint
        assert BREP.transform(solid,translated(*(-10*v for v in corner.asArray())))
        body = design.rootComponent.bRepBodies.add(solid)
        body.name = HANDLE
        opt = factory.createSTLExportOptions(body,str(output/f"{HANDLE}.stl"))
        opt.meshRefinement = fusion.MeshRefinementSettings.MeshRefinementHigh
        opt.isBinaryFormat = True
        assert factory.execute(opt)
        assert factory.execute(factory.createSTEPExportOptions(str(output/f"{HANDLE}.step")))
    finally:
        temp.close(False)
        doc.activate()


def prepare(app, output, install=False):
    doc = app.activeDocument
    assert doc.name=="SpinPrinter" and doc.dataFile.isComplete
    design = fusion.Design.cast(app.activeProduct)
    entries = index(design.rootComponent)
    group = entries[GROUP].component
    previous = [b for b in group.bRepBodies if b.name.endswith((HANDLE,"P32-carry-handle-accent"))]
    fasteners = {b.entityToken for b in group.bRepBodies
                 if b.name.startswith("Steel compression sleeve") or "M5 x 12 carry handle screw" in b.name
                 or "Ø10 carry handle washer" in b.name or "M5 2020 slide-in T-nut" in b.name}
    assert len(previous) in (2,4) and len(fasteners)==16
    additions = [(f"{label} | {HANDLE}",make_handle(group,x,1 if x>0 else -1))
                 for x,label in ((-315,"Left"),(315,"Right"))]
    skip = {b.entityToken for b in previous}
    for occurrence in design.rootComponent.allOccurrences:
        if not occurrence.isVisible:
            continue
        for b in occurrence.bRepBodies:
            if not b.isLightBulbOn or (b.nativeObject or b).entityToken in skip:
                continue
            for label,solid in additions:
                hit = measure_overlap(solid,b)
                assert hit<.08,(label,b.name,round(hit,3))
    for roof_name in ("Wet roof and loading hinge","Dry roof and ventilation slots"):
        roof = max(entries[roof_name].bRepBodies,key=lambda b:b.volume)
        for label,solid in additions:
            rb,sb = roof.boundingBox,solid.boundingBox
            separation = 10*max(sb.minPoint.x-rb.maxPoint.x,rb.minPoint.x-sb.maxPoint.x)
            assert separation>=.99,(roof_name,label,separation)
    nut_tip = SEAT+WASHER-12
    assert nut_tip<=143 and round(NUT_TOP-nut_tip,1)==3.4
    export(app,doc,output,additions[1][1])
    if not install:
        print("Verified 150 mm pitch, 1 mm roof clearance, and 3.4 mm nominal M5 nut engagement.")
        return
    backup = output/"SpinPrinter-before-carry-handle-update.f3d"
    if not backup.exists():
        mgr = design.exportManager
        assert mgr.execute(mgr.createFusionArchiveExportOptions(str(backup)))
        with ZipFile(backup) as z:
            assert z.testzip() is None
    appearance = design.appearances.itemByName("SpinPrinter | accent")
    for b in previous:
        assert b.deleteMe()
    for label,solid in additions:
        body = group.bRepBodies.add(solid)
        body.name = label
        body.appearance = appearance
    assert fasteners <= {b.entityToken for b in group.bRepBodies}
    assert doc.save("Restore the 174 mm carry handle profile without decorative inserts")
    print("Saved both one-piece carry handles in SpinPrinter.")
