"""Render SpinPrinter with a photographed HDR environment in Autodesk Fusion."""

from pathlib import Path

import adsk
import adsk.core as core
import adsk.fusion as fusion

from build_fusion import Assembly, VECTOR, XY, box, plate, point
from finish_opencal_chamber import index
from refine_opencal_assembly import PANELS
from revise_opencal_panels import MATTE_GRAPHITE


SHOTS = {
    "front": ((530, -1060, 390), (3, -4, -3), 61, "front", 0.7),
    "rear": ((470, 1115, 385), (2, 0, -3), 61, "rear", -2.45),
    "door": ((-600, -1080, 330), (-10, -4, 1), 61, "front", -0.2),
    "overhead": ((310, -705, 890), (4, -5, 55), 63, "front", 0.7),
    "controls": ((360, -1040, 495), (65, -113, 106), 30, "front", 0.7),
}


def prepare(app, archive, hdr):
    source = Path(archive)
    assert source.is_file()
    original = app.activeDocument
    importer = app.importManager
    doc = importer.importToNewDocument(importer.createFusionArchiveImportOptions(str(source)))
    assert doc
    model = fusion.Design.cast(app.activeProduct)
    dress(model, hdr)
    doc.name = "SpinPrinter | architectural studio"
    return original, doc, model


def dress(model, hdr):
    environment_file = Path(hdr)
    assert environment_file.is_file()
    entries = index(model.rootComponent)
    assert "05 | Reversible module 1 spur-gear trial" in entries
    assert "Rear DC switch | interchangeable Ø20 carrier" in entries
    entries[PANELS].isLightBulbOn = True

    assembly = Assembly(model)
    table = "Photography | work surface"
    assembly.group(table)
    for label, rgb in {"stone": (141, 134, 124), "edge": (116, 102, 88),
                       "plaster": (136, 132, 123), "oak": (108, 78, 58),
                       "oak highlight": (119, 87, 63)}.items():
        appearance = model.appearances.add(f"Photography | {label}")
        appearance.color = core.Color.create(*rgb, 255)
        assembly.materials[label] = appearance
    assembly.add(table, "Honed stone display counter", plate((80, 0, -168), 2700, 1170, 34, XY, 18), "stone")
    assembly.add(table, "Recessed edge", box(-1260, -567, -228, 2670, 1134, 44), "edge")
    backdrop = "Photography | architectural backdrop"
    for direction, shot in ((1, "front"), (-1, "rear")):
        group = f"{backdrop} {shot}"
        assembly.group(group)
        back = direction * 505
        assembly.add(group, "Mineral plaster wall", box(-2300, back, -480, 4200, 35, 2800), "plaster")
        for i in range(30):
            x = -1450 + i * 27
            assembly.add(group, "Oak screen", box(x, back - 20 * direction, -228, 18, 24, 2000),
                         "oak highlight" if i % 5 == 2 else "oak")
        assembly.groups[group].isLightBulbOn = False

    graphite = model.appearances.itemByName(MATTE_GRAPHITE)
    assert graphite
    graphite.color = core.Color.create(31, 29, 34, 255)
    for name in ("Door Panel", "Dry roof and ventilation slots"):
        for body in entries[name].component.bRepBodies:
            if body.isLightBulbOn:
                body.appearance = graphite

    manager = model.renderManager
    env = fusion.RenderEnvironment.loadCustomEnvironment(str(environment_file))
    assert env and env.isValid
    settings = manager.sceneSettings
    settings.backgroundEnvironment = env
    settings.brightness = 1450
    settings.cameraExposure = 9.65
    assert settings.backgroundEnvironment.isCustomEnvironment


def start(app, model, output, shot, draft=False):
    eye, target, framing, backdrop, rotation = SHOTS[shot]
    manager = model.renderManager
    for name, occurrence in index(model.rootComponent).items():
        if name.startswith("Photography | architectural backdrop "):
            occurrence.isLightBulbOn = name.endswith(backdrop)
    manager.sceneSettings.lightAngle = rotation
    local = manager.rendering
    local.aspectRatio = fusion.RenderAspectRatios.CustomRenderAspectRatio
    if draft:
        width, height, quality = 960, 640, 35
    elif shot in ("front", "rear"):
        width, height, quality = 2160, 1440, 55
    else:
        width, height, quality = 1920, 1280, 52
    local.resolutionWidth = width
    local.resolutionHeight = height
    local.renderQuality = quality

    viewport = app.activeViewport
    view = viewport.camera
    view.isSmoothTransition = False
    view.cameraType = core.CameraTypes.OrthographicCameraType
    view.isFitView = False
    view.target = point(*target)
    view.eye = point(*eye)
    view.upVector = VECTOR(0, 0, 1)
    viewport.camera = view
    viewport.refresh()
    adsk.doEvents()
    view = viewport.camera
    view.viewExtents = framing
    viewport.camera = view
    viewport.refresh()
    adsk.doEvents()
    destination = Path(output)
    job = local.startLocalRender(str(destination), viewport.camera)
    assert job
    return job
