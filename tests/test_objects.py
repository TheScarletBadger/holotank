import json
import math
import random

import pytest

from holotank.catalogue import COLORS, SPECS
from holotank.placement import problem
from holotank.tools import TOOLS
from holotank.world import HALF, RADIUS, ToolError, World
from helpers import run


@pytest.fixture
def world():
    return World()


def conjure(world, **args):
    before = set(world.items)
    run(world, "conjure_object(" + ", ".join(f"{k}={v!r}" for k, v in args.items()) + ")")
    return world.items[(set(world.items) - before).pop()]


def refuse(world, text, *words):
    """The command must fail, say why, and change nothing."""
    before = json.dumps(world.to_dict())
    with pytest.raises(ToolError) as error:
        run(world, text)
    assert json.dumps(world.to_dict()) == before and not world.moving
    for word in words:
        assert word in str(error.value), str(error.value)


@pytest.mark.parametrize("kind", SPECS)
def test_every_type_can_be_conjured_without_details(world, kind):
    item = conjure(world, type=kind)
    assert problem(world, item) is None
    assert f"- {kind}_1: {SPECS[kind].color} {kind.replace('_', ' ')}" in world.describe()
    run(world, f'modify_object(object="{kind}_1", color="purple")')
    assert "purple" in world.describe()
    run(world, f'move(to="{kind}_1")')
    assert run(world, f'remove_object(object="{kind}_1")') == f"Removed {kind}_1."
    assert not world.items


def test_walls_corners_and_centre(world):
    sofa = conjure(world, type="sofa", at="north wall", color="teal")
    assert (sofa.x, sofa.heading) == (0, 180) and sofa.y == pytest.approx(HALF - 0.02 - 0.425)
    second = conjure(world, type="shelf", at="the north wall")
    assert second.y > 4.7 and not second.overlaps(sofa)
    plant = conjure(world, type="potted plant", at="south-west corner")
    assert plant.pos == pytest.approx((-4.77, -4.77))
    assert conjure(world, type="rug", at="centre").pos == (0, 0)


def test_beside_objects(world):
    table = conjure(world, type="table", at=[0, 2])   # faces south
    left = conjure(world, type="chair", at="left of table_1")
    front = conjure(world, type="chair", at="in front of table_1")
    behind = conjure(world, type="chair", at="to the right of the table")
    assert left.x < table.x - 0.7 and left.heading == 90    # left as you look at its front; faces the table
    assert front.y < table.y and front.heading == 0
    assert behind.x > table.x and behind.heading == 270
    another = conjure(world, type="chair", at="in front of table_1")
    assert another.y == front.y and not another.overlaps(front)
    coffee = conjure(world, type="coffee_table", at=[-3, -2])
    sofa = conjure(world, type="sofa", at="behind coffee_table_1")
    assert sofa.distance(coffee) == pytest.approx(0.75, abs=0.01) and sofa.heading == 180


def test_things_stand_on_surfaces_and_move_with_them(world):
    table = conjure(world, type="table", at=[0, 2])
    vase = conjure(world, type="vase", at="on table_1")
    lamp = conjure(world, type="table_lamp", at="on top of the table")
    assert vase.on == lamp.on == "table_1" and vase.z == table.h and not vase.overlaps(lamp)
    offset = table.local(*lamp.pos)
    run(world, 'modify_object(object="table_1", at=[3, -1], facing="east")')
    table, lamp = world.items["table_1"], world.items["table_lamp_1"]
    assert table.heading == 90 and table.local(*lamp.pos) == pytest.approx(offset, abs=0.001)
    refuse(world, 'remove_object(object="table_1")', "vase_1, table_lamp_1 are standing on table_1")
    refuse(world, 'modify_object(object="table_1", at="next to vase_1")', "relative")
    run(world, 'modify_object(object="table_1", size="small")')
    assert world.items["vase_1"].z == world.items["table_1"].h
    run(world, 'modify_object(object="vase_1", at=[0, 0])')
    assert world.items["vase_1"].on is None and world.items["vase_1"].z == 0


def test_hanging(world):
    conjure(world, type="sofa", at="north wall")
    picture = conjure(world, type="picture_frame", at="above sofa_1")
    assert picture.wall == "north" and picture.x == 0 and picture.z > 1
    assert conjure(world, type="clock", at="east wall").heading == 270
    assert "Hanging: picture_frame_1 on the north wall, clock_1 on the east wall." in world.describe()
    refuse(world, 'conjure_object(type="clock", at=[0, 0])', "hangs on a wall")


def test_rug_goes_under_things_and_is_walked_over(world):
    table = conjure(world, type="table", at=[0, 2])
    assert conjure(world, type="rug", at="under table_1").pos == table.pos
    assert conjure(world, type="lantern", at="on rug_1").on is None
    conjure(world, type="rug", at=[0, -3])
    assert "Arrived at rug_2. Now at [0.0, -3.0]" in run(world, 'move(to="rug_2")')


def test_small_misfits_are_put_right_and_mentioned(world):
    """Things the model really asked for."""
    armchair = conjure(world, type="armchair", at=[2, 0.5])
    text = run(world, 'conjure_object(type="floor_lamp", at=[2, 1.0], facing="west", size="small")')
    lamp = world.items["floor_lamp_1"]
    assert "Placed it 0." in text and "from [2.0, 1.0], because armchair_1 is in the way there." in text
    assert problem(world, lamp) is None and not lamp.overlaps(armchair)
    text = run(world, 'conjure_object(type="shelf", at=[5, 0], facing="west", size="large")')
    assert "because it would stick out of the room there" in text and world.items["shelf_1"].x > 4.5
    text = run(world, 'conjure_object(type="rug", at=[-2, -2], size=[4, 4])')
    assert "Made it 4 x 3.2 m, as close as a rug can get to that size." in text and world.items["rug_1"].d == 3.2
    text = run(world, 'conjure_object(type="picture_frame", at="north wall", facing="east")')
    assert "facing was ignored" in text and world.items["picture_frame_1"].heading == 180
    text = run(world, 'modify_object(object="picture_frame_1", facing="east", color="red")')
    assert "facing was ignored" in text and "red" in text
    refuse(world, 'modify_object(object="picture_frame_1", facing="east")', "always faces into the room")
    assert "Only a spotlight" in run(world, 'conjure_object(type="stool", at=[-4, 4], target=[1, 1])')
    assert "has no facing" in run(world, 'conjure_object(type="spotlight", at=[0, 0], facing="north")')
    assert conjure(world, type="table", at=[-3, 2], size=[2, 1]).h == SPECS["table"].h
    text = run(world, 'modify_object(object="table_1", at=[-4.9, 2])')
    assert "Placed it" in text and problem(world, world.items["table_1"], {"table_1"}) is None


def test_refusals_explain_and_suggest(world):
    conjure(world, type="table", at=[2, 2], size=[2.6, 1.6])
    refuse(world, 'conjure_object(type="sofa", at=[2, 2], size="large")', "table_1 is in the way", "nearest spot that works is [")
    refuse(world, 'conjure_object(type="sofa", at="on table_1")', "can't stand on table_1")
    refuse(world, 'conjure_object(type="dragon")', "no object type", "armchair")
    refuse(world, 'conjure_object(type="sofa", color="plaid")', "no colour", "teal")
    refuse(world, 'conjure_object(type="sofa", size=[9])', "width 0.95 to 3.80")
    refuse(world, 'conjure_object(type="clock", at="east wall", size=[1, 1, 1])', "[width, height]")
    refuse(world, 'conjure_object(type="sofa", at="somewhere nice")', "could not understand")
    refuse(world, "conjure_object()", "needs type")
    refuse(world, 'use_object(object="table_1")', "can't be used")
    refuse(world, 'modify_object(object="table_1")', "Say what to change")
    refuse(world, 'modify_object(object="lamp_9", color="red")', "nothing called")


def test_suggested_spot_really_works(world):
    conjure(world, type="table", at=[2.03, 2.07], facing=30)
    with pytest.raises(ToolError) as error:
        run(world, 'conjure_object(type="sofa", at=[2.11, 1.96], facing="west")')
    spot = str(error.value).split("works is ")[1].rstrip(".")
    conjure(world, type="sofa", at=json.loads(spot), facing="west")


def test_robot_steps_aside(world):
    message = run(world, 'conjure_object(type="sofa", at=[0, 0])')
    assert "Stepped aside" in message and not world.items["sofa_1"].contains(*world.pos, RADIUS)


@pytest.mark.parametrize("kind", [k for k, s in SPECS.items() if s.seat])
def test_sitting(world, kind):
    seat = conjure(world, type=kind, at=[2, 2], facing="west")
    assert run(world, f'use_object(object="{kind}_1")').startswith(f"Sat down on {kind}_1")
    assert world.sitting == seat.id and world.sit == 1 and seat.contains(*world.pos) and world.heading == 270
    assert f"YOU sitting on {kind}_1" in world.describe()
    assert run(world, f'use_object(object="{kind}_1")').startswith("Already")
    assert run(world, "move(to=[0, 0])").startswith("Arrived at [0.0, 0.0]")
    assert world.sitting is None and world.sit == 0


def test_seat_is_left_before_it_changes(world):
    conjure(world, type="sofa", at=[0, 3])
    run(world, 'use_object(object="sofa_1")')
    run(world, 'modify_object(object="sofa_1", color="red")')
    assert world.sitting == "sofa_1"          # recolouring needn't disturb it
    conjure(world, type="floor_lamp", at="next to sofa_1")
    assert world.sitting == "sofa_1"          # nor does conjuring something elsewhere
    run(world, 'modify_object(object="sofa_1", at=[3, 0])')
    assert world.sitting is None
    run(world, 'use_object(object="sofa")')
    run(world, 'remove_object(object="sofa_1")')
    assert world.sitting is None and world.sit == 0


def test_sitting_at_a_table(world):
    conjure(world, type="table", at=[0, 2])
    conjure(world, type="chair", at="in front of table_1")
    assert run(world, 'use_object(object="chair_1")').startswith("Sat down")


def test_blocked_seat_says_what_is_in_the_way(world):
    conjure(world, type="sofa", at=[0, 3])
    conjure(world, type="coffee_table", at=[0, 2.2])
    refuse(world, 'use_object(object="sofa_1")', "Can't get to sofa_1", "coffee_table_1 in the way")


def test_lights(world):
    conjure(world, type="table", at=[3, 3])
    lamp = conjure(world, type="table_lamp", at="on table_1")
    assert lamp.lit and "switched on" in world.describe()
    assert run(world, 'use_object(object="table_lamp_1")') == "Switched table_lamp_1 off."
    assert "switched off" in world.describe() and math.dist(world.pos, lamp.pos) < 1.4
    spot = conjure(world, type="spotlight", at=[0, 4], target=[0, 2], color="amber")
    assert (spot.x, spot.y, spot.tx, spot.ty, spot.z) == (0, 4, 0, 2, 4)
    where = world.pos
    assert run(world, 'use_object(object="spotlight_1")') == "Switched spotlight_1 off."
    assert world.pos == where
    run(world, 'modify_object(object="spotlight_1", target="table_1", size=3)')
    spot = world.items["spotlight_1"]
    assert (spot.x, spot.y, spot.tx, spot.ty, spot.w) == (0, 4, 3, 3, 3) and not spot.lit
    straight = conjure(world, type="spotlight", at=[1, 1])
    assert (straight.tx, straight.ty) == (1, 1)
    for _ in range(4):
        conjure(world, type="spotlight")
    refuse(world, 'conjure_object(type="spotlight")', "at most 6 spotlights")


def test_save_and_restore(world):
    conjure(world, type="desk", at="west wall")
    conjure(world, type="lantern", at="on desk_1", color="#12ab9f")
    conjure(world, type="stool", at="in front of desk_1")
    run(world, 'use_object(object="stool_1")')
    restored = World.from_dict(json.loads(json.dumps(world.to_dict())))
    assert restored.describe() == world.describe() and restored.snapshot() == world.snapshot()
    run(restored, "move(to=[0, 0])")
    assert conjure(restored, type="desk").id == "desk_2"


@pytest.mark.parametrize("data", [{}, [], {"items": [{"id": "x"}]}, {"items": [], "counts": {}, "robot": {}},
                                  {"items": [{"id": "a", "kind": "dragon", "x": 0, "y": 0, "w": 1, "d": 1, "h": 1}]}])
def test_damaged_saves_are_rejected(data):
    with pytest.raises((ValueError, KeyError, TypeError, AttributeError)):
        World.from_dict(data)


@pytest.mark.parametrize("seed", range(4))
def test_random_sessions_keep_the_room_sound(world, seed):
    """Hundreds of random commands: nothing may overlap, stick out, or leave the robot stuck in furniture."""
    rng = random.Random(seed)
    names = ["north wall", "south-east corner", "centre", "next to {}", "on {}", "left of {}", "behind {}", "above {}", "in front of {}"]
    done = 0
    for _ in range(60):
        ids = list(world.items) or ["sofa_1"]
        spot = rng.choice([[round(rng.uniform(-5, 5), 2), round(rng.uniform(-5, 5), 2)], rng.choice(names).format(rng.choice(ids))])
        options = {"at": spot, "facing": rng.choice(["north", "south-east", 200, [0, 0]]), "color": rng.choice(list(COLORS)),
                   "size": rng.choice(["small", "large"])}
        some = {k: v for k, v in options.items() if rng.random() < 0.5}
        name = rng.choice(["conjure_object"] * 4 + list(TOOLS))
        args = {"conjure_object": {"type": rng.choice(list(SPECS)), **some}, "modify_object": {"object": rng.choice(ids), **some},
                "move": {"to": spot}}.get(name, {"object": rng.choice(ids)})
        try:
            run(world, f"{name}(" + ", ".join(f"{k}={v!r}" for k, v in args.items()) + ")")
            done += 1
        except ToolError:
            pass
        for item in world.items.values():
            if item.kind == "spotlight":        # light, not a solid thing, so its beam may spill past a wall
                assert max(map(abs, (item.x, item.y, item.tx, item.ty))) <= HALF
                continue
            assert problem(world, item) is None, (item.id, problem(world, item), name, args)
        for item in world.solids:
            assert not item.contains(*world.origin, RADIUS - 0.03), (item.id, name, args)
    assert done > 15
    world.describe()
    World.from_dict(json.loads(json.dumps(world.to_dict())))
