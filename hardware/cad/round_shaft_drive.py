"""SpinPrinter flat idler support and gears for a smooth motor shaft."""

from math import pi

from spur_profile import (
    IDLER_OFFSET, IDLER_PHASE, IDLER_TEETH, MOTOR_OFFSET,
    PINION_PHASE, PINION_TEETH, outline,
)


IDLER_TOP = 114.8
MOTOR_FACE = 109.5
GEAR_FACE = 126
BRIDGE_FRONT = -8.5
BRIDGE_BACK = 6.5
IDLER_TRAVEL = .45
FLANK_RELIEF = .055
SHAFT_NOMINAL = 5
SHAFT_LENGTH = 18
BORE_ALLOWANCE = .12
CLAMP_X, CLAMP_Z = 5.1, 120.8
PINION_BOTTOM = 116.6


def tooth_path(count, phase, x=0, y=0):
    return [(x+dx,y+dy) for dx,dy in outline(count, phase, FLANK_RELIEF)]


def support_outline(x, y):
    return [(x+dx,y+dy) for dx,dy in (
        (-35,BRIDGE_FRONT+2), (-33,BRIDGE_FRONT), (33,BRIDGE_FRONT),
        (35,BRIDGE_FRONT+2), (35,BRIDGE_BACK-2), (33,BRIDGE_BACK),
        (-33,BRIDGE_BACK), (-35,BRIDGE_BACK-2),
    )]


def idler_shape(extrude, cylinder, join, subtract, x, y):
    teeth = extrude(tooth_path(IDLER_TEETH,IDLER_PHASE,x,y),GEAR_FACE,6)
    body = join(teeth,cylinder(x,y,122,22,14))
    return subtract(body,cylinder(x,y,121,8.25,16),
                    cylinder(x,y,121.9,16.15,5.2),cylinder(x,y,130.95,16.15,5.2))


def pinion_shape(extrude, cylinder, cross_hole, box, join, subtract, x, y, shaft):
    teeth = extrude(tooth_path(PINION_TEETH,PINION_PHASE,x,y),GEAR_FACE,6)
    body = join(teeth,cylinder(x,y,PINION_BOTTOM,21,GEAR_FACE-PINION_BOTTOM+.1))
    return subtract(
        body,
        cylinder(x,y,116,shaft+BORE_ALLOWANCE,17),
        box(x,y-.45,116,12,.9,9.7),
        cross_hole(x+CLAMP_X,y-12,y+12,CLAMP_Z,3.35),
        cross_hole(x+CLAMP_X,y-12,y-6,CLAMP_Z,6),
        box(x+CLAMP_X-2.85,y+2.7,116,5.7,2.7,8.25),
    )


def idler_slot(cylinder, box, join, x, y):
    z, h = MOTOR_FACE-.1, IDLER_TOP-MOTOR_FACE+.2
    r = 2.3
    return join(cylinder(x,y-IDLER_TRAVEL,z,2*r,h),
                cylinder(x,y+IDLER_TRAVEL,z,2*r,h),
                box(x-r,y-IDLER_TRAVEL,z,2*r,2*IDLER_TRAVEL,h))


def update_fusion(app, run, install=False):
    """Verify and export the revision from the current SpinPrinter; optionally save it."""
    from zipfile import ZipFile

    import adsk.core as core
    import adsk.fusion as fusion

    from build_fusion import BREP, annulus, box, cylinder, join, plate, subtract, taper, translated
    from finish_opencal_chamber import DRIVE, GUARD, index, measure_overlap
    from gear_trial import GEARS, IDLER, PINION, extrusion
    from motor_foundation_fusion import X, Y, rotated
    from short_screw_foundation_fusion import CRADLE, IDLER_NEW

    doc = app.activeDocument
    assert doc.name == "SpinPrinter" and doc.dataFile.isComplete
    model = fusion.Design.cast(app.activeProduct)
    entries = index(model.rootComponent)
    gears = entries[GEARS].component
    cradle = entries[CRADLE].component.bRepBodies.itemByName(CRADLE)
    old_gear = gears.bRepBodies.itemByName(IDLER)
    old_pinion = gears.bRepBodies.itemByName(PINION)
    assert abs(cradle.boundingBox.maxPoint.z*10-119)<.02
    drive = entries[DRIVE].component
    shaft = next(b for b in drive.bRepBodies if b.name.startswith("NEMA17 5 mm shaft"))
    old_hardware = [b for b in gears.bRepBodies if b.name.startswith((
        IDLER_NEW[0],IDLER_NEW[2],IDLER_NEW[3],"M3 x 6 grub screw | motor shaft flat",
        "Captured M3 hex-nut envelope",
    ))]
    lower_spacer = next(b for b in gears.bRepBodies
                        if b.name.startswith("Ø8 inner-race spacer") and abs(b.boundingBox.minPoint.z*10-120.2)<.01)
    assert len(old_hardware) == 5
    assert abs(shaft.boundingBox.minPoint.z*10-MOTOR_FACE) < .02
    ix, iy, my = X, Y+IDLER_OFFSET, Y+MOTOR_OFFSET

    def extrude(path, z, h):
        return extrusion(gears,z,path,h)

    def cross_hole(x, y0, y1, z, diameter):
        return taper((x,y0,z),(x,y1,z),diameter/2)

    flat = subtract(BREP.copy(cradle),box(X-70,iy-21,IDLER_TOP,140,80,7))
    bridge = extrude(support_outline(X,iy),MOTOR_FACE,IDLER_TOP-MOTOR_FACE)
    subtract(bridge,idler_slot(cylinder,box,join,X,iy))
    join(flat,bridge)
    middle = idler_shape(extrude,cylinder,join,subtract,ix,iy)
    pinion = pinion_shape(extrude,cylinder,cross_hole,box,join,subtract,X,my,SHAFT_NOMINAL)
    short_shaft = cylinder(X,my,MOTOR_FACE,SHAFT_NOMINAL,SHAFT_LENGTH)
    sleeve = gears.bRepBodies.itemByName(IDLER_NEW[1])
    axle = join(cylinder(X,iy,102.5,3.98,35.01),cylinder(X,iy,137.5,7.5,3.2))
    nut = annulus(X,iy,106.2,7.9,4.01,3.3)
    washer = annulus(X,iy,IDLER_TOP,10,4.5,1.2)
    spacer = annulus(X,iy,116,8,5.1,6)
    clamp_x = X+CLAMP_X
    bolt = join(cross_hole(clamp_x,my-6.01,my+6,CLAMP_Z,2.98),
                cross_hole(clamp_x,my-9,my-6,CLAMP_Z,5.5))
    clamp_nut = plate((clamp_x,my+3.95,CLAMP_Z),5.5,6.35,2.4,((1,0,0),(0,0,1)))
    subtract(clamp_nut,cross_hole(clamp_x,my+2.6,my+5.3,CLAMP_Z,3.02))

    replacements = [(cradle,flat),(old_gear,middle),(old_pinion,pinion),(shaft,short_shaft)]
    fastening = [
        ("M4 x 35 | Idler axle",axle), (IDLER_NEW[2],nut), (IDLER_NEW[3],washer),
        ("Ø8 x 6 lower idler spacer | Ø5.1 bore",spacer),
        ("M3 x 12 | Round shaft clamp",bolt), ("M3 captive nut | Round shaft clamp",clamp_nut),
    ]
    additions = [(b.name,shape) for b,shape in replacements]+fastening
    deletes = [b for b,_ in replacements]+old_hardware+[lower_spacer]
    skip = {b.entityToken for b in deletes}
    for label, shape in additions:
        assert shape.isSolid and shape.lumps.count == 1, label
    for occurrence in model.rootComponent.allOccurrences:
        if not occurrence.isVisible and occurrence.component.name not in (
                GUARD,"Wet roof and loading hinge","Black chamber lid with serviceable hinges"):
            continue
        for b in occurrence.bRepBodies:
            if not b.isLightBulbOn or (b.nativeObject or b).entityToken in skip:
                continue
            for label,shape in additions:
                hit = measure_overlap(shape,b)
                assert hit < .08,(label,b.name,round(hit,3))
    for i,(label,shape) in enumerate(additions):
        for other,other_shape in additions[:i]:
            hit = measure_overlap(shape,other_shape)
            assert hit < .08,(label,other,round(hit,3))
    for dy in (-IDLER_TRAVEL,IDLER_TRAVEL):
        for item in (axle,nut,washer,spacer,BREP.copy(sleeve)):
            moving = BREP.copy(item)
            assert BREP.transform(moving,translated(0,dy,0))
            assert measure_overlap(flat,moving)<.08,dy

    backup = run/"SpinPrinter-before-round-shaft.f3d"
    if install and not backup.exists():
        exporter = model.exportManager
        assert exporter.execute(exporter.createFusionArchiveExportOptions(str(backup)))
        with ZipFile(backup) as z:
            assert z.testzip() is None

    temp = app.documents.add(core.DocumentTypes.FusionDesignDocumentType)
    try:
        d = fusion.Design.cast(app.activeProduct)
        d.designType = fusion.DesignTypes.DirectDesignType
        factory = d.exportManager
        for name,shape in (("F02-motor-idler-mount",rotated(flat,pi,(1,0,0))),
                           ("G02",BREP.copy(middle)),("G03",rotated(pinion,pi,(1,0,0)))):
            bbox = shape.boundingBox.minPoint
            assert BREP.transform(shape,translated(*(-v*10 for v in bbox.asArray())))
            body = d.rootComponent.bRepBodies.add(shape)
            body.name = name
            options = factory.createSTLExportOptions(body,str(run/f"{name}.stl"))
            options.meshRefinement = fusion.MeshRefinementSettings.MeshRefinementHigh
            options.isBinaryFormat = True
            assert factory.execute(options)
            assert factory.execute(factory.createSTEPExportOptions(str(run/f"{name}.step")))
            assert body.deleteMe()
    finally:
        temp.close(False)
        doc.activate()

    if not install:
        print("Verified and exported flat F02, low-backlash gears and shaft clamp")
        return
    for b,shape in replacements:
        comp, name, appearance = b.parentComponent, b.name, b.appearance
        assert b.deleteMe()
        body = comp.bRepBodies.add(shape)
        body.name,body.appearance = name,appearance
    for b in (*old_hardware,lower_spacer):
        assert b.deleteMe()
    steel = model.appearances.itemByName("SpinPrinter | steel")
    for name,shape in fastening:
        body = gears.bRepBodies.add(shape)
        body.name,body.appearance = name,steel
    assert doc.save("Flatten idler support and clamp pinion to round 5 x 18 mm shaft")
    print("Saved flat F02, low-backlash G02/G03 and round 5 x 18 mm shaft")
