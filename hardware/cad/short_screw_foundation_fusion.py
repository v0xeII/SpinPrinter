"""Integrate the idler bridge and fit the printed beam joints to M5 × 10."""

import json
from math import pi
from zipfile import ZipFile

import adsk.core as core
import adsk.fusion as fusion

from build_fusion import BREP, annulus, box, cylinder, join, subtract, taper, translated
from compact_foundation_fusion import CRADLE, FACE, IDLER_RAIL_Y, TOP, new_cradle, new_hanger
from finish_opencal_chamber import GUARD, index, measure_overlap
from gear_trial import BRIDGE, GEARS, bridge_geometry
from motor_foundation_fusion import BEAM_X, BOLTS, BRACKET, FRONT, REAR, X, Y, fastener, positioned, rotated
from printed_foundation_fusion import ADAPTER_HOLES, LOWER_HOLES, PRINTED, STL_NAMES
from spur_profile import IDLER_OFFSET


IDLER_Y = Y+IDLER_OFFSET
SEAT_BOTTOM, SEAT_TOP = 71.2, 96.8
FRAME_SEAT = 4.2
M5_WASHER = .8
HEAD_POCKET = 11.5
G04_LIP, G04_TOP = 114.8, 119.
M5_LONG = ("M5 x 14 | printed beam and nut", "M5 x 18 | printed beam and nut")
IDLER_OLD = (BRIDGE, "M3 x 14 | G04 idler bracket", "M3 nut | G04 idler bracket",
             "M5 x 30 smooth shoulder axle and washer", "M5 locknut under idler bridge",
             "Ø10 clamp washer for idler axle")
IDLER_NEW = ("M4 x 30 | Idler axle", "Steel sleeve Ø5 x Ø4 | Idler", "M4 locknut | Idler",
             "Ø10 thrust washer | Idler")


def hanger_shape():
    result = new_hanger()
    for x in (-7.5,7.5):
        land = taper((x,3.1,138),(x,FRAME_SEAT,138),5.35)
        subtract(land,taper((x,3,138),(x,FRAME_SEAT+.1,138),2.75))
        join(result,land)
    for y in (16,30):
        subtract(result, cylinder(0,y,67.8,HEAD_POCKET,SEAT_BOTTOM-67.8))
    assert result.isSolid and result.lumps.count == 1
    return result


def cradle_shape():
    result = new_cradle()
    bridge = bridge_geometry()
    for x in (X-29,X+29):
        join(result, cylinder(x,IDLER_RAIL_Y,FACE,4.2,TOP-FACE))
        join(bridge, cylinder(x,IDLER_RAIL_Y,G04_LIP,4.2,G04_TOP-G04_LIP))
    # Fill the original slot, then form a narrow slot and a flat M4 thrust seat.
    join(bridge, cylinder(X,IDLER_Y-.25,G04_LIP,7.6,G04_TOP-G04_LIP))
    for y in (IDLER_Y-.45,IDLER_Y+.45):
        subtract(bridge, cylinder(X,y,G04_LIP-.1,4.6,G04_TOP-G04_LIP+.2))
    subtract(bridge,box(X-2.3,IDLER_Y-.45,G04_LIP-.1,4.6,.9,G04_TOP-G04_LIP+.2))
    join(result,bridge)
    for x in BEAM_X:
        for y in ADAPTER_HOLES:
            subtract(result,cylinder(x,y,SEAT_TOP,HEAD_POCKET,23))
    assert result.isSolid and result.lumps.count == 1
    return result


def idler_hardware(y):
    axle = join(cylinder(X,y,107.5,3.98,30.01),cylinder(X,y,137.5,7.5,3.2))
    yield IDLER_NEW[0],axle
    yield IDLER_NEW[1],annulus(X,y,120.3,4.985,4.012,17.1)
    yield IDLER_NEW[2],annulus(X,y,111.5,7.9,4.01,3.3)
    yield IDLER_NEW[3],annulus(X,y,119,10,4.5,1.2)


def setup(model):
    e = index(model.rootComponent)
    beam_parts = sorted(e[PRINTED].bRepBodies, key=lambda b: b.boundingBox.minPoint.x)
    brackets = e[BRACKET].component
    cradle = e[CRADLE].component
    gears = e[GEARS].component
    bolts = e[BOLTS].component
    replace_m5 = [b for b in bolts.bRepBodies if b.name.startswith(M5_LONG)]
    frame_m5 = [b for b in bolts.bRepBodies if b.name.startswith(BOLTS)]
    replace_gear = [b for b in gears.bRepBodies if b.name.startswith(IDLER_OLD)]
    assert [len(beam_parts),brackets.bRepBodies.count,cradle.bRepBodies.count,
            len(replace_m5),len(frame_m5),len(replace_gear)] == [2,4,1,12,8,8]
    return e, beam_parts, [*brackets.bRepBodies,*cradle.bRepBodies,*replace_m5,*frame_m5,*replace_gear]


def verify(model):
    e, beams, deleted = setup(model)
    hanger, cradle = hanger_shape(),cradle_shape()
    installed = [(BRACKET,positioned(hanger,(x,y,0),y==REAR))
                 for x in BEAM_X for y in (FRONT,REAR)]
    installed.append((CRADLE,cradle))
    bolts = []
    for x,beam in zip(BEAM_X,beams):
        for holes,face,sense in ((LOWER_HOLES,SEAT_BOTTOM,1),(ADAPTER_HOLES,SEAT_TOP,-1)):
            for y in holes:
                body = fastener((x,y,face),(0,0,sense),10,M5_WASHER)
                assert measure_overlap(body,beam) < .02
                entry = 74 if sense==1 else 94
                penetration = 10-M5_WASHER-abs(entry-face)-2.6
                assert penetration >= 3.75
                bolts.append(("M5 x 10 | Captive beam nut",body))
        for end,sense in ((FRONT,1),(REAR,-1)):
            for dx in (-7.5,7.5):
                body = fastener((x+dx,end+FRAME_SEAT*sense,138),(0,-sense,0),10,0)
                bolts.append(("M5 x 10 | Upper frame slot",body))

    gears = list(idler_hardware(IDLER_Y))
    skip = {b.entityToken for b in deleted}
    for occurrence in model.rootComponent.allOccurrences:
        if not occurrence.isVisible and occurrence.component.name not in (
                GUARD,"Wet roof and loading hinge","Black chamber lid with serviceable hinges"):
            continue
        for b in occurrence.bRepBodies:
            native = b.nativeObject or b
            if not b.isLightBulbOn or native.entityToken in skip:
                continue
            for label,new in installed+bolts+gears:
                hit = measure_overlap(new,b)
                assert hit < .08,(label,b.name,round(hit,3))
    additions = installed+bolts+gears
    for i,(label,b) in enumerate(additions):
        for label2,c in additions[:i]:
            assert measure_overlap(b,c) < .08,(label,label2,measure_overlap(b,c))
    for delta in (-.45,.45):
        for label,b in idler_hardware(IDLER_Y+delta):
            assert measure_overlap(cradle,b) < .05,(label,delta)
    print("M5x10 count",len(bolts),"beam thread engagement",round(penetration,1),
          "idler adjustment",.9)
    return e,deleted,installed,bolts,gears,(hanger,cradle)


def exports(app,folder,shapes):
    hanger,cradle = shapes
    items = (("F01-frame-bracket",rotated(hanger,pi/2,(1,0,0))),
             ("F02-motor-idler-mount",rotated(cradle,pi,(1,0,0))))
    temp = app.documents.add(core.DocumentTypes.FusionDesignDocumentType)
    try:
        model = fusion.Design.cast(app.activeProduct)
        model.designType = fusion.DesignTypes.DirectDesignType
        factory = model.exportManager
        for name,shape in items:
            lo = shape.boundingBox.minPoint
            assert BREP.transform(shape,translated(*(-v*10 for v in lo.asArray())))
            b = model.rootComponent.bRepBodies.add(shape)
            b.name = name
            options = factory.createSTLExportOptions(b,str(folder/f"{name}.stl"))
            options.meshRefinement = fusion.MeshRefinementSettings.MeshRefinementHigh
            options.isBinaryFormat = True
            assert factory.execute(options)
            assert factory.execute(factory.createSTEPExportOptions(str(folder/f"{name}.step")))
            assert b.deleteMe()
    finally:
        temp.close(False)


def install(app,run):
    doc = app.activeDocument
    assert doc.name == "SpinPrinter" and doc.dataFile.versionNumber == 24
    model = fusion.Design.cast(app.activeProduct)
    e,deleted,parts,bolts,gears,shapes = verify(model)
    was_modified = doc.isModified
    exports(app,run,shapes)
    doc.activate()
    backup = run/"SpinPrinter-v24-before-integrated-idler.f3d"
    assert not backup.exists()
    exporter = model.exportManager
    assert exporter.execute(exporter.createFusionArchiveExportOptions(str(backup)))
    with ZipFile(backup) as z:
        assert z.testzip() is None

    keep = {b.entityToken for b in e[PRINTED].component.bRepBodies}
    graphite = model.appearances.itemByName("Concept | matte graphite #141217")
    steel = model.appearances.itemByName("SpinPrinter | steel")
    for b in deleted:
        assert (b.nativeObject or b).deleteMe()
    for label,b in parts:
        solid = e[label].component.bRepBodies.add(b)
        solid.name,solid.appearance = label,graphite
    for group, items in ((e[BOLTS].component,bolts),(e[GEARS].component,gears)):
        for label,b in items:
            solid = group.bRepBodies.add(b)
            solid.name,solid.appearance = label,steel
    assert {b.entityToken for b in e[PRINTED].component.bRepBodies} == keep
    assert {b.name for b in e[PRINTED].component.bRepBodies} == set(STL_NAMES)
    assert doc.save("Integrate idler mount and use M5 x 10 in foundation")
    (run/"saved.json").write_text(json.dumps({"previous_version":24,"previously_modified":was_modified,
                                             "M5x10":len(bolts),"idler_travel_mm":.9}),encoding="utf-8")
