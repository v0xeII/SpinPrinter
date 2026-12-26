"""Replace the ribbed chamber block with a flat, non-load-bearing floor."""

import adsk.fusion as fusion

from build_fusion import BREP, box, join
from finish_opencal_chamber import index, measure_overlap
from simplify_opencal_floor import PART


DECK = "Chamber floor | flat plate and five screw pads"
RIBBED_DECK = "Chamber floor | flat skin and local mounting pads"
TOP = -112.2
SKIN = 3.2
MOUNTS = ((-315, -58.5), (-315, 1.5), (-315, 61.5), (-110, -83.89), (-110, 86.89))


def intersection(body, volume):
    result = BREP.copy(body)
    assert BREP.booleanOperation(result, volume, fusion.BooleanTypes.IntersectionBooleanType)
    assert result.faces.count
    return result


def planar_top(body):
    return max((face for face in body.faces if abs(face.boundingBox.minPoint.z * 10 - TOP) < .001
                and abs(face.boundingBox.maxPoint.z * 10 - TOP) < .001), key=lambda face: face.area)


def remove_unused_notch(model):
    root = model.rootComponent
    occurrence = next(o for o in root.allOccurrences if o.component.bRepBodies.itemByName(DECK))
    group = occurrence.component
    old = group.bRepBodies.itemByName(DECK)
    fill = box(-138, 57, TOP - SKIN, 38, 18, SKIN)
    candidate = join(BREP.copy(old), BREP.copy(fill))
    extra = (candidate.volume - old.volume) * 1000
    assert candidate.isSolid and candidate.lumps.count == 1 and 300 < extra < 1600, extra
    for other in root.allOccurrences:
        if other.component == group:
            continue
        for body in other.bRepBodies:
            assert measure_overlap(fill, BREP.copy(body)) < .12, (other.fullPathName, body.name)
    optic = index(root)["Col Lens Bottom Mount"].bRepBodies.item(0)
    assert measure_overlap(candidate, BREP.copy(optic)) < .12
    assert planar_top(candidate).loops.count == planar_top(old).loops.count == 6
    new = group.bRepBodies.add(candidate)
    new.appearance = old.appearance
    assert old.deleteMe()
    new.name = DECK
    return new, extra


def make_floor(root):
    entries = index(root)
    group = entries[PART].component
    old = group.bRepBodies.item(0)
    assert group.bRepBodies.count == 1 and old.isSolid
    assert old.name != DECK, "The flat floor is already installed"
    source = BREP.copy(old)
    result = intersection(source, box(-326, -96, TOP - SKIN, 227, 195, SKIN + 1))

    for x, y in MOUNTS:
        # Preserve the exact counterbore and shank from the installed design.
        block = intersection(source, box(x - 8.5, y - 8, -122.0, 17, 16, 6.9))
        join(result, block)

    assert result.isSolid and result.lumps.count == 1
    before, after = planar_top(source), planar_top(result)
    assert abs(before.area - after.area) < .00001 and before.loops.count == after.loops.count
    assert abs(result.boundingBox.minPoint.z + 12.2) < .00001
    assert result.volume < source.volume
    for occurrence in root.allOccurrences:
        if not occurrence.isVisible or occurrence.component == group:
            continue
        for body in occurrence.bRepBodies:
            if body.isVisible:
                bb = body.boundingBox
                other = result.boundingBox
                if any(hi <= lo + .00001 or lo2 >= hi2 - .00001
                       for hi, lo, lo2, hi2 in zip(bb.maxPoint.asArray(), other.minPoint.asArray(),
                                                  bb.minPoint.asArray(), other.maxPoint.asArray())):
                    continue
                assert measure_overlap(result, BREP.copy(body)) < .12, (occurrence.component.name, body.name)
    return group, old, result


def apply(model):
    group, source, result = make_floor(model.rootComponent)
    old_mm3 = source.volume * 1000
    floor = group.bRepBodies.add(result)
    floor.name, floor.appearance = DECK, source.appearance
    assert source.deleteMe()
    return floor, round(old_mm3), round(floor.volume * 1000)
