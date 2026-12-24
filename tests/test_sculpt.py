import json
import math

import pytest

from holotank import tools
from holotank.sculpt import MAX_PARTS, build, change, complete, dimensions, read_parts, shade
from holotank.world import RADIUS, ToolError, World
from helpers import run

CAT = [{"name": "body", "shape": "ball", "width": 26, "height": 26, "depth": 46, "color": "orange"},
       {"name": "head", "shape": "ball", "width": 20, "on": "body", "where": "top front", "color": "orange"},
       {"name": "ear", "shape": "flat", "length": 10, "width": 8, "on": "head", "where": "top left", "points": "up", "color": "dark orange", "mirror": True},
       {"name": "leg", "shape": "limb", "length": 20, "thick": 8, "tip": 6, "on": "body", "where": "bottom front left", "points": "down", "color": "orange", "mirror": True}]


def shapes(parts):
    form = build(complete(read_parts(parts)))
    return form, {name: [s for s in form["shapes"] if s["part"] == name] for name in {s["part"] for s in form["shapes"]}}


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


@pytest.fixture
def world():
    return World()


# ---- from words to places -------------------------------------------------------------------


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
                form = build(complete(read_parts([{"name": "a", "shape": shape, "width": 30, "length": 40, "thick": 10, "color": "red"},
                                                  {"name": "b", "shape": "limb", "length": 30, "thick": 6, "on": "a", "where": where, "points": points}])))
                a, b = form["shapes"][0], form["shapes"][-1]
                low, high = zip(*(((c - r, c + r) for c, r in zip(a["c"], a["h"])) if "c" in a else
                                  ((min(p, q) - max(a.get("w", 0), *a["r"]), max(p, q) + max(a.get("w", 0), *a["r"])) for p, q in zip(a["a"], a["b"]))))
                assert all(lo - 0.1 <= v <= hi + 0.1 for lo, v, hi in zip(low, b["at"], high)), (shape, where, points)
                assert all(math.isfinite(v) for v in form["box"])


def test_small_gaps_are_filled():
    form, found = shapes([{"name": "trunk", "shape": "cylinder", "height": 60, "width": 12, "length": 0, "tip": 0},       # a length called height, zeros for nothing
                          {"name": "Leaf Ball", "on": "TRUNK", "color": "dark green", "size": 3},
                          {"shape": "sphere", "width": 4, "mirror": "true", "color": "#fff"}, {"name": "trunk", "on": "leaf_ball"}])
    trunk, leaves, berries = found["trunk"][0], found["Leaf Ball"][0], found["part 3"]
    assert trunk["b"][1] == pytest.approx(60) and trunk["r"][0] == 6 and 0 < trunk["r"][1] < 6
    assert leaves["at"][1] == pytest.approx(60) and leaves["color"] == "#276134"       # nothing said, so on the tip
    assert len(berries) == 2 and berries[0]["c"][0] < 0 and berries[0]["color"] == "#ffffff"
    assert found["trunk 2"][0]["color"] == leaves["color"] and "size" not in json.dumps(form)


def test_flat_parts_face_the_way_they_should():
    body = {"name": "body", "shape": "ball", "width": 40, "color": "grey"}

    def size(name, **more):
        _, found = shapes([body, {"name": name, "shape": "flat", "length": 30, "width": 20, "on": "body", **more}])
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
                       *({"name": f"tusk_{side}", "shape": "limb", "length": 20, "thick": 5, "on": "head", "where": "front bottom", "points": "down"}
                         for side in ("left", "right")),
                       {"name": "left eye", "shape": "ball", "width": 6, "on": "head", "where": "front left"},
                       {"name": "left pupil", "shape": "ball", "width": 2, "on": "left eye", "where": "front"}])
    left, right = found["tusk_left"][0], found["tusk_right"][0]
    assert left["a"][0] < -5 and right["a"][0] == -left["a"][0]
    assert found["left pupil"][0]["c"][0] == found["left eye"][0]["c"][0]


def test_the_main_part_can_come_later_and_be_said_to_stand_on_the_floor():
    assert [p["name"] for p in complete(read_parts([{"name": "hat", "on": "head"}, {"name": "head"}]))] == ["head", "hat"]
    assert [p["name"] for p in complete(read_parts([{"name": "a", "on": "pedestal"}, {"name": "b", "on": "a"}]))] == ["a", "b"]
    assert "on" not in complete(read_parts([{"name": "a", "on": "None"}]))[0]


def test_thin_parts_stay_visible():
    _, found = shapes([{"name": "mast", "shape": "limb", "length": 200, "thick": 0.5, "color": "oak"}])
    assert min(found["mast"][0]["r"]) > 2


@pytest.mark.parametrize("parts, text", [
    ([], "no parts"),
    ("a cat", "could not be read"),
    ([1, 2], "must be a list"),
    ([{"name": "a"}, {"name": "ear", "on": "hed"}], '"ear" is attached to "hed", but no part has that name. Parts: a, ear'),
    ([{"name": "a", "on": "b"}, {"name": "b", "on": "a"}], "a and b are only attached to each other"),
    ([{"name": "a"}, {"name": "b", "on": "c"}, {"name": "c", "on": "b"}], "b and c are only attached"),
    ([{"name": "a", "shape": "torus"}], '"a" has the shape "torus". Shapes: ball, block, limb, flat'),
    ([{"name": "a", "color": "blurple"}], 'no colour called "blurple"'),
    ([{"name": f"p{i}"} for i in range(MAX_PARTS + 1)], "the most is 40"),
])
def test_mistakes_are_explained(parts, text):
    refused(text, lambda: build(complete(read_parts(parts))))


def test_colours():
    assert shade("teal") == "#1f938c" and shade("#ABC") == "#aabbcc" and shade("SaddleBrown") == shade("brown") and shade("light grey") != shade("gray")


def test_changing_parts():
    old = complete(read_parts(CAT))
    new, added, changed, gone = change(old, [{"name": "Body", "color": "black", "width": 0}, {"name": "hat", "shape": "limb", "length": 9, "on": "head"}], ["ear"])
    assert (added, changed, gone) == (["hat"], ["body"], ["ear"])
    body = next(p for p in new if p["name"] == "body")
    assert body["color"] == "black" and body["width"] == 26 and [p for p in new if p["name"] == "leg"] == [p for p in old if p["name"] == "leg"]
    assert change(old, None, "head")[3] == ["head", "ear"]          # what was attached to it goes too
    assert change(old, [{"name": "head", "shape": "block"}], ["head"])[3] == ["head"]      # a new head keeps the ears
    refused('no part called "tail". Parts: body, head, ear, leg', change, old, [], ["tail"])
    refused("Nothing would change", change, old, [{"name": "body", "color": "orange"}], [])
    refused("every part", change, old, [], ["body"])


# ---- in the room ---------------------------------------------------------------------------------


def test_a_sculpture_is_made_from_a_lump_of_clay(world):
    text, kinds = start(world, "create_sculpture", at=[0, 2], size="medium", facing="south")
    assert text == "Conjured clay for sculpture_1 at [0.0, 2.0], facing south."
    assert world.awaiting() == {"sculpture": "sculpture_1"} and world.gesture["kind"] == "clay" and "conjure" in kinds
    assert "- sculpture_1: lump of clay, not sculpted yet, " in world.describe() and "CAN BE USED" not in world.describe()
    refused("torus", tools.start, world, "shape_sculpture", {"object": "sculpture_1", "parts": [{"name": "a", "shape": "torus"}]})
    assert world.sculpting and world.gesture        # still there, for another try
    version = world.paint_version
    text, kinds = start(world, "shape_sculpture", object="sculpture_1", parts=CAT, title='The "Cat"', about="It waits.")
    assert text.startswith("Sculpted \"The 'Cat'\", sculpture_1. It is ") and "1.0 m high, at [0.0, 2.0], facing south." in text
    assert kinds.count("sculpt") > 60 and kinds[-1] is None and not world.awaiting() and world.paint_version == version + 1
    cat = world.items["sculpture_1"]
    assert cat.h == pytest.approx(1) and not cat.contains(*world.pos, RADIUS)
    assert "- sculpture_1: sculpture \"The 'Cat'\" (It waits), " in world.describe()
    seen = world.snapshot()
    assert seen["objects"][0]["parts"] is None and len(seen["forms"][seen["objects"][0]["form"]]["shapes"]) == 6
    assert "forms" not in world.snapshot(paint=False)
    again = World.from_dict(json.loads(json.dumps(world.to_dict())))
    assert again.items == world.items and again.snapshot()["forms"] == seen["forms"]
    broken = json.loads(json.dumps(world.to_dict()))
    broken["items"][0]["parts"][1]["on"] = "nothing there"
    with pytest.raises(ValueError):
        World.from_dict(broken)


def test_what_stays_keeps_its_size_when_parts_are_added(world):
    start(world, "create_sculpture", at=[0, 2], size="medium")
    start(world, "shape_sculpture", object="sculpture_1", parts=CAT, title="Cat", about="A cat.")
    old = world.items["sculpture_1"]
    assert start(world, "modify_sculpture", object="statue")[0] == "At sculpture_1 with both hands on it."
    hat = {"name": "hat", "shape": "limb", "length": 20, "thick": 12, "tip": 1, "on": "head", "where": "top", "color": "red"}
    text, _ = start(world, "shape_sculpture", object="sculpture_1", parts=[hat], remove=["ear"])
    assert 'Reworked "Cat", sculpture_1: added hat; removed ear. It is' in text
    new = world.items["sculpture_1"]
    assert new.h > old.h and new.about == "A cat"
    assert new.h / dimensions(build(new.parts))[2] == pytest.approx(old.h / dimensions(build(old.parts))[2], rel=0.01)
    start(world, "shape_sculpture", object="sculpture_1", parts=[{**hat, "length": 400}], title="Tall cat")
    assert world.items["sculpture_1"].h == pytest.approx(tools.HIGHEST) and world.items["sculpture_1"].about is None


def test_sculptures_can_be_moved_turned_and_resized(world):
    start(world, "create_sculpture", at=[0, 2], size="medium")
    start(world, "shape_sculpture", object="sculpture_1", parts=CAT)
    parts = world.items["sculpture_1"].parts
    assert "0.4 m high, at [2.0, 2.0], facing west" in run(world, 'modify_object(object="sculpture_1", size="small", at=[2, 2], facing="west")')
    assert run(world, 'modify_object(object="sculpture_1", size=1.5)').count("1.5 m high") == 1 and world.items["sculpture_1"].parts == parts
    refused("size for a sculpture", tools.start, world, "modify_object", {"object": "sculpture_1", "size": "huge"})
    refused("colours of a sculpture are in its parts", tools.start, world, "modify_object", {"object": "sculpture_1", "color": "red"})
    refused("Change it with modify_sculpture", tools.start, world, "use_object", {"object": "sculpture_1"})
    refused("made with create_sculpture", tools.start, world, "conjure_object", {"type": "statue"})
    run(world, 'conjure_object(type="vase", at=[-3, -3])')
    refused("isn't a sculpture", tools.start, world, "modify_sculpture", {"object": "vase_1"})
    assert run(world, 'remove_object(object="sculpture_1")') == "Removed sculpture_1."


def test_small_sculptures_can_stand_on_tables(world):
    run(world, 'conjure_object(type="table", at=[0, 2])')
    start(world, "create_sculpture", at="on table_1")
    text, _ = start(world, "shape_sculpture", object="sculpture_1", parts=CAT, title="Cat")
    cat = world.items["sculpture_1"]
    assert cat.on == "table_1" and cat.z == world.items["table_1"].h and cat.h <= 0.4 and "on table_1" in text
    start(world, "shape_sculpture", object="sculpture_1", parts=[{"name": "pole", "shape": "limb", "length": 300, "on": "head", "color": "red"}])
    assert world.items["sculpture_1"].h <= 0.5
    refused("too tall to stand on table_1", tools.start, world, "modify_object", {"object": "sculpture_1", "size": "medium"})
    refused("small sculpture", tools.start, world, "create_sculpture", {"at": "on table_1", "size": "large"})


def test_a_sculpture_makes_do_with_the_room_there_is(world):
    start(world, "create_sculpture", at=[0, 2], size="medium")
    for x in (-0.95, 0.95):
        world.put(tools.Item(f"block_{x}", "block", x, 2, 1, 4, 1))
    wide = [{"name": "wall", "shape": "block", "width": 300, "height": 240, "depth": 20, "color": "slate"}]
    text, _ = start(world, "shape_sculpture", object="sculpture_1", parts=wide)
    wall = world.items["sculpture_1"]
    assert "Made it smaller" in text and wall.w <= 0.9 and not any(wall.overlaps(b) for b in world.solids if b.id != wall.id)


def test_the_robot_steps_back_from_something_that_grows(world):
    start(world, "create_sculpture", at=[0, 0], size="large")
    deep = [{"name": "snake", "shape": "block", "width": 20, "height": 100, "depth": 120, "color": "green"}]
    start(world, "shape_sculpture", object="sculpture_1", parts=deep)
    assert world.items["sculpture_1"].d > 2 and not world.items["sculpture_1"].contains(*world.pos, RADIUS - 0.01)


def test_there_is_a_limit_to_sculptures_and_clay_is_let_go(world, monkeypatch):
    monkeypatch.setattr(tools, "MAX_SCULPTURES", 1)
    start(world, "create_sculpture", at=[0, 2])
    run(world, 'move(to=[-2, -2])')
    assert not world.awaiting() and world.gesture is None and "lump of clay" in world.describe()
    refused("at most 1 sculptures. Remove one first: sculpture_1", tools.start, world, "create_sculpture", {"at": [2, 2]})
