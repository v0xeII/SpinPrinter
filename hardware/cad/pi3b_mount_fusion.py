"""Printable carrier for the Raspberry Pi 3 Model B+ on the rear 2020 rail."""

from math import hypot
from zipfile import ZipFile

import adsk.core as core
import adsk.fusion as fusion

from build_fusion import BREP, MATRIX, VECTOR, box, cylinder, join, point, subtract, taper, translated
from finish_opencal_chamber import index, measure_overlap
from gear_trial import extrusion
from refine_opencal_assembly import ACCESS, PI_TRAY
from revise_opencal_panels import PI_COMPONENT


NAME = "P33-Pi3B-plus-mount"
PCB = "Official 85 x 56 mm PCB and 58 x 49 mm mounts"
MOUNTS = tuple((x,y) for x in (223.5,272.5) for y in (51.5,109.5))
RAIL_MOUNTS = (209,280.5)
FLOOR = 90.1
BASE_TOP = 94.9
PCB_BOTTOM = 98.4
PCB_TOP = 100
M2_PILOT = 1.75


def rounded_path(corners, inset):
    profile = []
    for i, vertex in enumerate(corners):
        tangent = []
        for neighbour in (corners[i-1],corners[(i+1)%len(corners)]):
            dx,dy = (a-b for a,b in zip(neighbour,vertex))
            distance = hypot(dx,dy)
            scale = min(inset/distance,.4)
            tangent.append((vertex[0]+dx*scale,vertex[1]+dy*scale))
        for n in range(9):
            t = n/8
            s = 1-t
            profile.append(tuple(s*s*a+2*s*t*b+t*t*c
                                 for a,b,c in zip(tangent[0],vertex,tangent[1])))
    return profile


def shape(component):
    base = BASE_TOP-FLOOR
    outer = [(218.7,46.6),(277.3,46.6),(277.3,87),(284.6,93),(286,101),
             (286,126.5),(276,126.5),(276,114),(216,114),(216,126.5),
             (203,126.5),(203,100),(205,94),(212.5,91),(218.7,85)]
    inner = [(228.1,56.5),(267.9,56.5),(267.9,103.6),(228.1,103.6)]
    tray = extrusion(component,FLOOR,rounded_path(outer,4),base)
    subtract(tray,extrusion(component,FLOOR-.1,rounded_path(inner,6),base+.2))
    for x,left,right in ((209,203,215),(280.5,276.3,284.8)):
        # Round the top corners in the plane of the tab, preserving its flat rail seat.
        tab_path = rounded_path([(left,BASE_TOP-.6),(right,BASE_TOP-.6),(right,144.2),(left,144.2)],2.4)
        tab = extrusion(component,0,tab_path,4.5)
        fit = MATRIX()
        assert fit.setWithCoordinateSystem(point(0,126.5,0),
                                          VECTOR(1,0,0),VECTOR(0,0,1),VECTOR(0,-1,0))
        assert BREP.transform(tab,fit)
        # A smooth slope joins each tab to the side of the base.
        web_path = [(94,BASE_TOP-.8),(124,BASE_TOP-.8),(124,130),(122,130)]
        for n in range(1,25):
            t = n/24
            s = 1-t
            web_path.append(tuple(s**3*a+3*s*s*t*b+3*s*t*t*c+t**3*d
                                  for a,b,c,d in zip((122,130),(118,113),(103,102),(94,BASE_TOP-.8))))
        web = extrusion(component,0,web_path[:-1],7)
        basis = MATRIX()
        assert basis.setWithCoordinateSystem(point(x-3.5,0,0),
                                             VECTOR(0,1,0),VECTOR(0,0,1),VECTOR(1,0,0))
        assert BREP.transform(web,basis)
        join(tray,tab,web)
        subtract(tray,taper((x,121.8,138),(x,126.7,138),2.75))
    for x,y in MOUNTS:
        join(tray,cylinder(x,y,BASE_TOP-.1,7,PCB_BOTTOM-BASE_TOP+.1),
             taper((x,y,BASE_TOP-.10),(x,y,BASE_TOP+1.15),4.4,3.5))
        subtract(tray,cylinder(x,y,FLOOR-.1,M2_PILOT,PCB_BOTTOM-FLOOR+.2),
                 taper((x,y,PCB_BOTTOM-.4),(x,y,PCB_BOTTOM+.01),.78,1.10))
    assert tray.isSolid and tray.lumps.count==1
    return tray


def mounting_hardware():
    for x,y in MOUNTS:
        shank = cylinder(x,y,PCB_TOP-6,1.64,6.01)
        yield "M2 x 6 PCB screw", join(shank,cylinder(x,y,PCB_TOP,3.8,1.5))
    for x in RAIL_MOUNTS:
        # Show the minor diameter where the screw engages the modelled T-nut.
        screw = taper((x,121.99,138),(x,128.31,138),2.5)
        join(screw,taper((x,128.3,138),(x,132,138),2.08),
             taper((x,119.25,138),(x,122,138),4.75))
        yield "M5 x 10 rear upper profile bracket",screw


def export(app,source,out,tray):
    temp = app.documents.add(core.DocumentTypes.FusionDesignDocumentType)
    try:
        design = fusion.Design.cast(app.activeProduct)
        design.designType = fusion.DesignTypes.DirectDesignType
        copy = BREP.copy(tray)
        corner = copy.boundingBox.minPoint
        assert BREP.transform(copy,translated(*(-10*v for v in corner.asArray())))
        printable = design.rootComponent.bRepBodies.add(copy)
        printable.name = NAME
        factory = design.exportManager
        options = factory.createSTLExportOptions(printable,str(out/f"{NAME}.stl"))
        options.meshRefinement = fusion.MeshRefinementSettings.MeshRefinementHigh
        options.isBinaryFormat = True
        assert factory.execute(options)
        assert factory.execute(factory.createSTEPExportOptions(str(out/f"{NAME}.step")))
    finally:
        temp.close(False)
        source.activate()


def prepare(app,out,install=False):
    doc = app.activeDocument
    assert doc.name=="SpinPrinter" and doc.dataFile.isComplete
    design = fusion.Design.cast(app.activeProduct)
    root = design.rootComponent
    entries = index(root)
    shelf = entries[PI_TRAY].component
    old = shelf.bRepBodies.itemByName(NAME)
    removed = [old,*[b for b in shelf.bRepBodies if b.name.startswith((
        "M2.5 x 8 PCB screw","M2.5 nut, under carrier","M5 x 8 rear upper profile bracket",
    ))]]
    assert len(removed) in (1,11) and all(removed)
    tray = shape(shelf)
    hardware = list(mounting_hardware()) if len(removed)>1 else []
    keep = {b.entityToken for b in shelf.bRepBodies if b not in removed}
    if not hardware:
        assert .90<tray.volume/old.volume<1.17,(tray.volume,old.volume)
        for x,w in ((211,9),(275,.5)):
            tie = box(x,96,FLOOR+.1,w,7,4.6)
            assert abs(measure_overlap(tray,tie)-tie.volume*1000)<.01
        for x,y in MOUNTS:
            support = cylinder(x,y,BASE_TOP,6.8,PCB_BOTTOM-BASE_TOP)
            pilot = cylinder(x,y,BASE_TOP-.1,2.3,PCB_BOTTOM-BASE_TOP+.2)
            subtract(support,pilot)
            assert abs(measure_overlap(tray,support)-support.volume*1000)<.01
    skip = {b.entityToken for b in removed}
    probes = [(NAME,tray), *hardware]
    for occ in root.allOccurrences:
        if not occ.isVisible and occ.component.name not in (
                "Dry roof and ventilation slots","One-piece rear enclosure and Pi aperture",ACCESS):
            continue
        for b in occ.bRepBodies:
            if not b.isLightBulbOn or (b.nativeObject or b).entityToken in skip:
                continue
            for name,part in probes:
                overlap = measure_overlap(part,b)
                assert overlap<.08,(name,occ.fullPathName,b.name,round(overlap,3))
    for label,part in hardware:
        overlap=measure_overlap(tray,part)
        assert overlap<.08,(label,overlap)
    # Reserve plug approach through the fitted bezel, plus internal cable access.
    rear = [b for b in entries["One-piece rear enclosure and Pi aperture"].bRepBodies if "service cutout" in b.name]
    rear += [b for b in entries[ACCESS].bRepBodies if "Removable rear bezel" in b.name]
    assert len(rear)==2
    for label,plug in (
            ("Rear USB and LAN access",box(219,133.01,99,59,25,19)),
            ("HDMI cable",box(276.01,72,98.8,28,17,10)),
            ("Micro USB cable",box(276.01,53,98.8,20,12,8)),
            ("MicroSD removal",box(234,29,95.2,28,23,3.15))):
        for b in [tray,*rear]:
            overlap=measure_overlap(plug,b)
            assert overlap<.08,(label,b.name,round(overlap,3))
    export(app,doc,out,tray)
    if not install:
        print("Verified mounting, two rear panel openings and connector clearances")
        return
    backup=out/"SpinPrinter-before-rounded-P33.f3d"
    if not backup.exists():
        mgr=design.exportManager
        assert mgr.execute(mgr.createFusionArchiveExportOptions(str(backup)))
        with ZipFile(backup) as z:
            assert z.testzip() is None
    appearance=old.appearance
    steel=design.appearances.itemByName("SpinPrinter | steel")
    for b in removed:
        assert b.deleteMe()
    b=shelf.bRepBodies.add(tray)
    b.name,b.appearance=NAME,appearance
    for label,part in hardware:
        b=shelf.bRepBodies.add(part)
        b.name,b.appearance=label,steel
    assert keep<={b.entityToken for b in shelf.bRepBodies}
    assert doc.save("Blend the P33 shelf outline, gussets and mounting tabs")
    print("Saved the rounded P33 shelf in SpinPrinter.")
