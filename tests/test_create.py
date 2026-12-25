import json
import math

import pytest

from holotank import tools
from holotank.parts import build, shade
from holotank.world import RADIUS, ToolError, World, modern
from helpers import run

# A creation from before they were made in code, as it was saved.
CAT = [{"name": "body", "shape": "ball", "width": 26, "height": 26, "depth": 46, "color": "orange"},
       {"name": "head", "shape": "ball", "width": 20, "on": "body", "where": "top front", "color": "orange"},
       {"name": "ear", "shape": "flat", "length": 10, "width": 8, "on": "head", "where": "top left", "points": "up", "color": "dark orange", "mirror": True},
       {"name": "leg", "shape": "limb", "length": 20, "thick": 8, "tip": 6, "on": "body", "where": "bottom front left", "points": "down", "color": "orange", "mirror": True}]
CODE = "return new THREE.Mesh(new THREE.BoxGeometry(40, 100, 60));"


def shapes(parts):
    form = build(parts)
    return form, {name: [s for s in form["shapes"] if s["part"] == name] for name in {s["part"] for s in form["shapes"]}}


def built(w=40, h=100, d=60, pieces=4):
    """What a browser page finds out about the code of an object."""
    return {"size": [w, h, d], "pieces": pieces, "loose": []}


def refused(text, function, *args):
    with pytest.raises(ToolError, match=text):
        function(*args)


def start(world, name, **args):
    finish = tools.start(world, name, args)
    kinds = []
    while world.moving:
        world.step(1 / 20)
        kinds.append((world.gesture or {}).get("kind"))
    return finish(), kinds


def build_it(world, size=built(), code=CODE, **more):
    return start(world, "build_object", object="creation_1", code=code, built=size, **more)


def old_cat(world):
    """The room with a creation made of parts in it."""
    start(world, "create_object", at=[0, 2], size="medium")
    left, low, back, right, high, front = build(CAT)["box"]
    w, h, d = ((right - left) / (high - low), 1.0, (front - back) / (high - low))
    world.put(tools.replace(world.items["creation_1"], w=round(w, 3), h=round(h, 3), d=round(d, 3), parts=CAT, title="Cat", about="A cat"))
    return world.items["creation_1"]


@pytest.fixture
def world():
    return World()


# ---- creations made of parts, from before ----------------------------------------------------


def test_parts_go_where_the_words_say():
    form, found = shapes(CAT)
    body, head, (ear, other), legs = found["body"][0], found["head"][0], found["ear"], found["leg"]
    assert head["c"][1] > body["c"][1] and head["c"][2] > body["c"][2] and head["c"][0] == 0
    assert ear["at"][0] < 0 < other["at"][0] and ear["b"][1] > ear["a"][1] and ear["at"][1] > head["c"][1]
    assert len(legs) == 2 and all(leg["b"][1] < leg["a"][1] and leg["at"][2] > 0 for leg in legs) and legs[0]["b"][0] == -legs[1]["b"][0]
    assert form["box"][1] == pytest.approx(legs[0]["b"][1] - legs[0]["r"][1], abs=0.02)        # it stands on its feet
    assert [s["part"] for s in form["shapes"]][:2] == ["body", "head"]


def test_every_part_touches_the_one_it_is_on():
    for shape in ("ball", "block", "limb", "flat"):
        for where in ("top", "bottom front left", "back", "tip", "middle right", "start", "left side", "", "nonsense"):
            for points in ("", "up", "down back", "out"):
                form = build([{"name": "a", "shape": shape, "width": 30, "length": 40, "thick": 10, "color": "red"},
                              {"name": "b", "shape": "limb", "length": 30, "thick": 6, "on": "a", "where": where, "points": points, "color": "red"}])
                a, b = form["shapes"][0], form["shapes"][-1]
                low, high = zip(*(((c - r, c + r) for c, r in zip(a["c"], a["h"])) if "c" in a else
                                  ((min(p, q) - max(a.get("w", 0), *a["r"]), max(p, q) + max(a.get("w", 0), *a["r"])) for p, q in zip(a["a"], a["b"]))))
                assert all(lo - 0.1 <= v <= hi + 0.1 for lo, v, hi in zip(low, b["at"], high)), (shape, where, points)
                assert all(math.isfinite(v) for v in form["box"])


def test_flat_parts_face_the_way_they_should():
    body = {"name": "body", "shape": "ball", "width": 40, "color": "grey"}

    def size(name, **more):
        _, found = shapes([body, {"name": name, "shape": "flat", "length": 30, "width": 20, "on": "body", "color": "grey", **more}])
        shape = found[name][0]
        return [abs(round(v, 2)) for v in shape["wide"]]
    level, upright, deep = [0, 0, 1], [0, 1, 0], [1, 0, 0]
    assert size("wing", where="left") == level and size("wing", where="left", faces="up") == level
    assert size("ear_left", where="left") == upright and size("big ears", where="right", mirror=True) == upright
    assert size("tail", where="back", faces="side") == upright and size("tail", where="back") == deep
    assert size("sail", where="top", points="up", faces="side") == level and size("beard", where="bottom") == deep
    assert size("odd", where="left", faces="left") == level         # it can't face the way it points


def test_left_and_right_in_a_name_count_when_the_place_leaves_them_out():
    _, found = shapes([{"name": "head", "shape": "block", "width": 40, "color": "grey"},
                       *({"name": f"tusk_{side}", "shape": "limb", "length": 20, "thick": 5, "on": "head", "where": "front bottom", "points": "down", "color": "grey"}
                         for side in ("left", "right")),
                       {"name": "left eye", "shape": "ball", "width": 6, "on": "head", "where": "front left", "color": "white"},
                       {"name": "left pupil", "shape": "ball", "width": 2, "on": "left eye", "where": "front", "color": "black"}])
    left, right = found["tusk_left"][0], found["tusk_right"][0]
    assert left["a"][0] < -5 and right["a"][0] == -left["a"][0]
    assert found["left pupil"][0]["c"][0] == found["left eye"][0]["c"][0]


def test_thin_parts_stay_visible():
    _, found = shapes([{"name": "mast", "shape": "limb", "length": 200, "thick": 0.5, "color": "oak"}])
    assert min(found["mast"][0]["r"]) > 2


def test_colours():
    assert shade("teal") == "#1f938c" and shade("#ABC") == "#aabbcc" and shade("SaddleBrown") == shade("brown") and shade("light grey") != shade("gray")


# ---- in the room ---------------------------------------------------------------------------------


def test_an_object_of_its_own_design_starts_as_an_empty_grid(world):
    text, kinds = start(world, "create_object", at=[0, 2], size="medium", facing="south")
    assert text == "Conjured an empty grid for creation_1 at [0.0, 2.0], facing south."
    grid = world.items["creation_1"]
    assert (grid.w, grid.d, grid.h) == (tools.GRID,) * 3        # a cube
    assert world.awaiting() == {"creation": "creation_1"} and world.gesture == {"kind": "conjure", "at": [0, 2, 0.4], "creating": "creation_1"}
    assert set(kinds) == {"conjure"} and "- creation_1: empty grid, not designed yet, " in world.describe() and "CAN BE USED" not in world.describe()
    refused("Give the code", tools.start, world, "build_object", {"object": "creation_1"})
    assert world.creating and world.gesture        # still at it, for another try
    version = world.paint_version
    text, kinds = build_it(world, title='The "Cat"', about="It waits.")
    assert text == "Created \"The 'Cat'\", creation_1. It is 0.4 x 0.6 m and 1.0 m high, at [0.0, 2.0], facing south."
    assert set(kinds[:-1]) == {"conjure"} and len(kinds) > 60 and kinds[-1] is None and not world.awaiting() and world.paint_version == version + 1
    cat = world.items["creation_1"]
    assert cat.h == pytest.approx(1) and cat.designed and world.pos == (0, 0)
    assert "- creation_1: your own creation \"The 'Cat'\" (It waits), " in world.describe() and "THREE" not in world.describe()
    seen = world.snapshot()
    assert seen["objects"][0]["code"] is None and seen["forms"] == {seen["objects"][0]["form"]: {"code": CODE}}      # long, so only sent when it changes
    assert "forms" not in world.snapshot(paint=False)
    again = World.from_dict(json.loads(json.dumps(world.to_dict())))
    assert again.items == world.items and again.snapshot()["forms"] == seen["forms"]
    for wrong in ({"code": 5}, {"code_size": None}, {"code_size": [1, 2]}, {"code_size": [1, 0, 1]}, {"code_size": [1, float("inf"), 1]}):
        broken = json.loads(json.dumps(world.to_dict()))
        broken["items"][0] |= wrong
        with pytest.raises((ValueError, TypeError)):
            World.from_dict(broken)


def test_older_creations_stay_as_they_are_until_they_are_changed(world):
    cat = old_cat(world)
    seen = world.snapshot()
    assert seen["objects"][0]["parts"] is None and len(seen["forms"][seen["objects"][0]["form"]]["shapes"]) == 6
    assert World.from_dict(json.loads(json.dumps(world.to_dict()))).items == world.items
    broken = json.loads(json.dumps(world.to_dict()))
    broken["items"][0]["parts"][1]["color"] = "blurple"
    with pytest.raises(ValueError):
        World.from_dict(broken)
    assert build_it(world)[0].startswith('Redesigned "Cat", creation_1. It is')
    new = world.items["creation_1"]
    assert new.parts is None and new.code == CODE and new.about == "A cat" and new.h == cat.h


def test_what_stays_keeps_its_size_when_something_is_added(world):
    start(world, "create_object", at=[0, 2], size="medium")
    build_it(world, title="Cat", about="A cat.")
    assert start(world, "redesign_object", object="statue")[0] == "Opened the design of creation_1."
    text, _ = build_it(world, built(40, 130, 60), code="// with a hat\n" + CODE)
    new = world.items["creation_1"]
    assert text.startswith('Redesigned "Cat", creation_1. It is 0.4 x 0.6 m and 1.3 m high') and new.w == 0.4 and new.about == "A cat"
    build_it(world, built(0.4, 1.3, 0.6), code="// in metres this time\n" + CODE)       # another scale altogether, so the size it has counts
    assert world.items["creation_1"].h == pytest.approx(1.3)
    build_it(world, built(0.4, 3.5, 0.6), title="Tall cat")
    assert world.items["creation_1"].h == pytest.approx(tools.HIGHEST) and world.items["creation_1"].about is None


def test_putting_a_mistake_right_keeps_the_height(world):
    start(world, "create_object", at=[0, 2], size="large")
    build_it(world, built(50, 236, 40))
    build_it(world, built(50, 187, 40), code="// without the head that floated above it\n" + CODE, same_height=True)
    figure = world.items["creation_1"]
    assert figure.h == pytest.approx(1.8) and figure.w == pytest.approx(50 / 187 * 1.8, abs=0.002)


def test_wide_and_flat_ones_fit_as_well(world):
    start(world, "create_object", at=[0, 2], size="medium")
    build_it(world, built(500, 100, 0))
    snake = world.items["creation_1"]
    assert snake.w == pytest.approx(tools.WIDEST) and snake.h == pytest.approx(0.25) and snake.d > 0


def test_creations_can_be_moved_turned_and_resized(world):
    start(world, "create_object", at=[0, 2], size="medium")
    build_it(world)
    assert "0.4 m high, at [2.0, 2.0], facing west" in run(world, 'modify_object(object="creation_1", size="small", at=[2, 2], facing="west")')
    assert run(world, 'modify_object(object="creation_1", size=1.5)').count("1.5 m high") == 1 and world.items["creation_1"].code == CODE
    build_it(world, built(40, 100, 60), code="// the same size\n" + CODE)
    assert world.items["creation_1"].h == pytest.approx(1.5)           # it keeps the size it was given since
    refused("size for something you create", tools.start, world, "modify_object", {"object": "creation_1", "size": "huge"})
    refused("part of its design", tools.start, world, "modify_object", {"object": "creation_1", "color": "red"})
    refused("Change its design with redesign_object", tools.start, world, "use_object", {"object": "creation_1"})
    refused("made with create_object", tools.start, world, "conjure_object", {"type": "statue"})
    run(world, 'conjure_object(type="vase", at=[-3, -3])')
    refused("isn't of your own design", tools.start, world, "redesign_object", {"object": "vase_1"})
    assert run(world, 'remove_object(object="creation_1")') == "Removed creation_1."


def test_small_creations_can_stand_on_tables(world):
    run(world, 'conjure_object(type="table", at=[0, 2])')
    start(world, "create_object", at="on table_1")
    text, _ = build_it(world, title="Cat")
    cat = world.items["creation_1"]
    assert cat.on == "table_1" and cat.z == world.items["table_1"].h and cat.h <= 0.4 and "on table_1" in text
    build_it(world, built(40, 290, 60))
    assert world.items["creation_1"].h <= 0.5
    refused("too tall to stand on table_1", tools.start, world, "modify_object", {"object": "creation_1", "size": "medium"})
    refused("small creations", tools.start, world, "create_object", {"at": "on table_1", "size": "large"})


def test_a_creation_makes_do_with_the_room_there_is(world):
    start(world, "create_object", at=[0, 2], size="medium")
    for x in (-0.95, 0.95):
        world.put(tools.Item(f"block_{x}", "block", x, 2, 1, 4, 1))
    text, _ = build_it(world, built(300, 240, 20))
    wall = world.items["creation_1"]
    assert "Made it smaller" in text and wall.w <= 0.9 and not any(wall.overlaps(b) for b in world.solids if b.id != wall.id)


def test_the_robot_steps_back_from_something_that_grows(world):
    start(world, "create_object", at=[0, 0], size="large")
    build_it(world, built(20, 100, 120))
    assert world.items["creation_1"].d > 2 and not world.items["creation_1"].contains(*world.pos, RADIUS - 0.01)


def test_there_is_a_limit_and_an_empty_grid_can_be_left(world, monkeypatch):
    monkeypatch.setattr(tools, "MAX_CREATIONS", 1)
    start(world, "create_object", at=[0, 2])
    run(world, 'move(to=[-2, -2])')
    assert not world.awaiting() and world.gesture is None and "empty grid" in world.describe()
    refused("at most 1 creations of your own. Remove one first: creation_1", tools.start, world, "create_object", {"at": [2, 2]})


def test_it_creates_from_where_it_is(world):
    run(world, 'conjure_object(type="chair", at=[2, -2], facing="north")')
    run(world, 'use_object(object="chair_1")')
    spot = world.pos
    start(world, "create_object", at=[-2, 3])
    assert build_it(world, title="Cat")[0].startswith('Created "Cat"')
    start(world, "redesign_object", object="creation_1")
    build_it(world, code="// again\n" + CODE)
    assert world.sitting == "chair_1" and world.pos == spot and world.gesture is None
    run(world, "move(to=[0, 0])")
    start(world, "create_object", at=[3, 0])
    assert world.pos == pytest.approx((0, 0), abs=0.01) and world.heading == pytest.approx(90, abs=1)       # it only turns to it


def test_rooms_with_sculptures_in_them_still_open(world):
    """What they were called before."""
    old_cat(world)
    data = json.dumps(world.to_dict()).replace("creation", "sculpture")
    again = World.from_dict(json.loads(data) | {"last_action": "modify_sculpture: Reworked sculpture_1."})
    assert again.items == world.items and again.counts == {"creation": 1} and again.last_action == "redesign_object: Reworked creation_1."
    assert start(again, "redesign_object", object="sculpture_1")[0] == "Opened the design of creation_1."       # as its memories call it
    assert modern('{"result": "One\\nsculpture_12 and my_sculpture_1, create_sculpture"}') == '{"result": "One\\ncreation_12 and my_sculpture_1, create_object"}'
