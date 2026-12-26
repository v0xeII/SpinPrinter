"""Set up a bench, pegboard and practical lighting in a render-only copy."""

from pathlib import Path
from random import Random

import adsk
import adsk.core as core
import adsk.fusion as fusion

from build_fusion import Assembly, VECTOR, XY, XZ, box, cylinder, plate, point, taper
from finish_opencal_chamber import index
from refine_opencal_assembly import PANELS


SCENE = "Render scene | electronics workshop"


def scene(a, reverse):
    a.group(SCENE)
    wood = ((139, 94, 60), (150, 104, 70), (159, 112, 78), (144, 98, 68))
    for name, color in (("wall",(41,63,68)), ("pegboard",(65,89,91)), ("hole",(27,42,46)),
                        ("steel",(72,78,91)), ("teal",(70,135,128)), ("yellow",(227,161,82)),
                        ("paper",(203,216,220)), ("soft black",(50,54,60)),
                        *((f"plank{i}", color) for i, color in enumerate(wood))):
        key=f"Workshop | {name}"
        app=a.design.appearances.itemByName(key) or a.design.appearances.add(key)
        app.color=core.Color.create(*color,255)
        a.materials[name]=app
    direction = -1 if reverse else 1
    back = 322*direction
    a.add(SCENE,"Workbench slab",box(-545,-405,-176,1090,805,22),"plank0")
    for row in range(8):
        a.add(SCENE,"Oiled beech board",box(-545,-405+row*100,-154,1090,99.75,3),f"plank{row%4}")
    a.add(SCENE,"Back wall",box(-1350,back-10,-175,2700,20,1150),"wall")
    by=back-14*direction
    a.add(SCENE,"Steel tool board",plate((-65,by,131), 1010,408,6,XZ,16),"pegboard")
    # Recessed holes are represented by dark metal inserts in the render scene.
    for x in range(-500,420,49):
        for z in range(-18,330,49):
            a.add(SCENE,"Pegboard hole",taper((x,by-4*direction,z),(x,by-3*direction,z),2.7),"hole")
    for x,color,length in ((-468,"teal",115),(-435,"yellow",88),(-401,"steel",130),
                           (432,"yellow",124),(468,"teal",90)):
        a.add(SCENE,"Insulated screwdriver handle",cylinder(x,by-25*direction,129,17,55),color)
        a.add(SCENE,"Screwdriver shank",cylinder(x,by-25*direction,180,5,length-50),"steel")
    # Small bench props leave the machine as the main subject.
    for x,y in ((390,-98*direction),(-435,102*direction)):
        a.add(SCENE,"Parts tray",plate((x,y,-146),95,69,9,XY,6),"teal")
        for i in range(3):
            a.add(SCENE,"Socket wrench head",cylinder(x-25+25*i,y,-142,13,9),"steel")
    for i in range(2):
        a.add(SCENE,"Folded build notes",plate((-429,-151*direction+i*0.8,-150+i*0.45),123,91,1,XY,2),"paper")
    a.add(SCENE,"Black cutting mat",plate((428,128*direction,-150.6),175,105,1,XY,7),"soft black")
    for k in range(6):
        pos=345+30*k
        a.add(SCENE,"Cutting mat grid line",box(pos,128*direction-51,-150.1,0.45,102,0.04),"pegboard")


def render(app, folder, reverse):
    folder=Path(folder)
    original=app.activeDocument
    assert original.name=="SpinPrinter" and original.dataFile
    importer=app.importManager
    doc=importer.importToNewDocument(importer.createFusionArchiveImportOptions(str(folder/"SpinPrinter-OpenCAL-panels.f3d")))
    assert doc
    doc.name=f"SpinPrinter | temporary workshop {'rear' if reverse else 'front'}"
    design=fusion.Design.cast(app.activeProduct)
    a=Assembly(design)
    entries=index(a.root)
    entries[PANELS].isLightBulbOn=True
    scene(a,reverse)
    graphite=design.appearances.itemByName("Concept | matte graphite #141217")
    graphite.color=core.Color.create(65,69,75,255)
    for name in ("Door Panel","Dry roof and ventilation slots"):
        for body in entries[name].component.bRepBodies:
            body.appearance=graphite
    manager=design.renderManager
    setting=manager.sceneSettings
    setting.backgroundSolidColor=core.Color.create(63,79,88,255)
    setting.brightness=1650
    setting.cameraExposure=10.2
    setting.lightAngle=0.25 if not reverse else 2.70
    viewport=app.activeViewport
    cam=viewport.camera
    cam.isSmoothTransition=False
    cam.cameraType=core.CameraTypes.OrthographicCameraType
    cam.eye=point(*( (530,1140,495) if reverse else (565,-1100,520)))
    cam.target=point(0,0,10)
    cam.upVector=VECTOR(0,0,1)
    cam.isFitView=False
    assert cam.setExtents(64,40)
    viewport.camera=cam
    viewport.refresh()
    adsk.doEvents()
    local=manager.rendering
    local.aspectRatio=fusion.RenderAspectRatios.CustomRenderAspectRatio
    local.resolutionWidth=1760
    local.resolutionHeight=1100
    local.renderQuality=55
    filename=folder/("SpinPrinter-workshop-rear.png" if reverse else "SpinPrinter-workshop-front.png")
    job=local.startLocalRender(str(filename),viewport.camera)
    assert job
    return doc,original,job,filename
