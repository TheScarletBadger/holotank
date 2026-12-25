import json
import math
import random
from dataclasses import replace

import pytest

from holotank import tools
from holotank.catalogue import COLORS, SPECS
from holotank.placement import problem
from holotank.poems import POEMS
from holotank.tools import TOOLS
from holotank.world import HALF, HEIGHT, RADIUS, ToolError, World, facing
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
    assert "because it would stick out of the room there" in text and world.items["bookcase_1"].x > 4.5
    text = run(world, 'conjure_object(type="rug", at=[-2, -2], size=[4, 4])')
    assert "Made it 4 x 3.2 m, as close as a rug can get to that size." in text and world.items["rug_1"].d == 3.2
    text = run(world, 'conjure_object(type="picture_frame", at="north wall", facing="east")')
    assert "facing was ignored" in text and world.items["picture_frame_1"].heading == 180
    text = run(world, 'modify_object(object="picture_frame_1", facing="east", color="red")')
    assert "facing was ignored" in text and "red" in text
    refuse(world, 'modify_object(object="picture_frame_1", facing="east")', "always faces into the room")
    assert "Only a spotlight" in run(world, 'conjure_object(type="stool", at=[-4, 4], target=[1, 1])')
    assert "to the floor at [0.0, 1.5]" in run(world, 'conjure_object(type="spotlight", at=[0, 0], facing="north")')
    assert conjure(world, type="table", at=[-3, 2], size=[2, 1]).h == SPECS["table"].h
    text = run(world, 'modify_object(object="table_1", at=[-4.9, 2])')
    assert "Placed it" in text and problem(world, world.items["table_1"], {"table_1"}) is None


def test_refusals_explain_and_suggest(world):
    conjure(world, type="table", at=[2, 2], size=[2.6, 1.6])
    refuse(world, 'conjure_object(type="sofa", at=[2, 2], size="large")', "table_1 is in the way", "nearest spot that works is [")
    refuse(world, 'conjure_object(type="sofa", at="on table_1")', "can't stand on table_1")
    refuse(world, 'conjure_object(type="dragon")', "no ready-made object", "armchair", "create_object")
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


# ---- reading -----------------------------------------------------------------------


def test_every_poem_can_be_read():
    assert len(POEMS) == 96
    for name, poem in POEMS.items():
        assert name == f"{poem['title']} by {poem['author']}" and len(poem["text"]) > 100


def test_a_bookcase_gives_every_poem_before_any_comes_back(world):
    conjure(world, type="bookcase", at="north wall")
    for n in range(len(POEMS)):
        text = run(world, 'use_object(object="bookcase_1")')
        assert text == f"Read {world.reading}." and len(world.read) == len(set(world.read)) == n + 1
    assert world.origin[1] < 4.4 and facing(world.heading) == "south"
    oldest = world.read[0]
    assert run(world, 'use_object(object="bookcase_1")') == f"Read {oldest}." and world.read[-1] == oldest and len(world.read) == len(POEMS)
    assert "READ SO FAR 56 others; " in world.describe()


def test_a_book_keeps_its_poem_and_closes(world):
    conjure(world, type="desk", at=[2, 0])
    book = conjure(world, type="book", at="on desk_1", color="navy")
    other = conjure(world, type="book", at=[-2, -2])
    assert book.on == "desk_1" and book.poem in POEMS and other.poem not in (None, book.poem)
    assert f"- book_1: navy book, containing {book.poem}, on desk_1 at [2.0, 0.0], facing south." in world.describe()
    assert run(world, 'use_object(object="book_1")') == f"Read {book.poem}."
    assert world.gesture["kind"] == "read" and world.gesture["object"] == "book_1" and world.gesture["cover"] == COLORS["navy"]
    assert world.pose()["gesture"] is world.gesture and math.dist(world.pos, book.pos) < 1.2
    run(world, 'move(face="north")')           # the next thing it does closes the book
    assert world.gesture is None and world.reading is None and world.read == [book.poem]
    run(world, 'modify_object(object="book_1", at=[0, 3], color="red")')
    assert run(world, 'use_object(object="book_1")') == f"Read {book.poem}." and world.read == [book.poem]
    world.put_down()
    world.reset()
    assert world.read == [] and "READ SO FAR" not in world.describe()


def test_the_room_says_what_can_be_used(world):
    assert "CAN BE USED" not in world.describe()
    for kind, at in (("vase", [3, 3]), ("sofa", [0, 2]), ("bookcase", "north wall"), ("floor_lamp", [-3, 0]), ("chair", [3, 0])):
        conjure(world, type=kind, at=at)
    assert "CAN BE USED sofa_1, chair_1 (sit); bookcase_1 (read); floor_lamp_1 (switch on or off)." in world.describe()
    refuse(world, 'use_object(object="vase_1")', "bookcases, canvases, signs and mirrors can", "sofa_1, bookcase_1")


def test_books_are_saved_and_old_shelves_become_bookcases(world):
    conjure(world, type="book", at=[1, 1])
    conjure(world, type="bookcase", at="north wall")
    run(world, 'use_object(object="bookcase_1")')
    data = json.loads(json.dumps(world.to_dict()))
    again = World.from_dict(data)
    assert again.items == world.items and again.read == world.read and again.gesture is None
    data["items"][1] |= {"id": "shelf_1", "kind": "shelf"}
    del data["read"], data["items"][1]["poem"]
    data["items"][0]["poem"] = "Gone by Nobody"
    old = World.from_dict(data)
    assert old.items["shelf_1"].kind == "bookcase" and old.items["book_1"].poem in POEMS
    assert run(old, 'use_object(object="shelf_1")').startswith("Read ")


# ---- pictures ------------------------------------------------------------------------

SEA = "<svg viewBox='0 0 200 100'><rect width='200' height='100' fill='sage'/><script>x</script><path d='M0 60 Q50 30 100 60 T200 60' stroke='navy'/></svg>"


def test_the_robot_can_draw_the_picture_in_a_frame(world):
    text = run(world, f'conjure_object(type="picture_frame", at="north wall", picture="{SEA}", title="Mt. Fuji  at \'sea\'")')
    frame = world.items["picture_frame_1"]
    assert text == ("Conjured picture_frame_1 (walnut picture frame showing a drawing called \"Mt. Fuji at 'sea'\") on the north wall at [0.0, 5.0]."
                    " Left out of the drawing: script.")
    assert frame.drawn and "script" not in frame.picture and "#9caf88" in frame.picture
    assert frame.w == pytest.approx(2 * frame.h, abs=0.01) and frame.w * frame.h == pytest.approx(0.48, abs=0.01)
    assert "walnut picture frame showing a drawing called" in world.describe() and "<svg" not in world.describe()
    text = run(world, 'modify_object(object="picture_frame_1", color="gold")')
    assert text.startswith("Changed picture_frame_1: gold picture frame showing a drawing called \"Mt. Fuji at 'sea'\", 1.0 m wide")
    assert world.items["picture_frame_1"].picture == frame.picture
    text = run(world, 'modify_object(object="picture_frame_1", picture="polka dots")')     # the old title goes with the old picture
    assert "gold picture frame showing a polka dots pattern, 1.0 m wide" in text
    assert "called \"Spots\"" in run(world, 'modify_object(object="picture_frame_1", title="Spots")')


def test_frames_without_a_chosen_picture_say_what_they_show(world):
    text = run(world, 'conjure_object(type="picture_frame", at="east wall")')
    assert "a sunburst over hills" in text or "abstract shapes" in text
    text = run(world, 'conjure_object(type="picture_frame", at="west wall", title="Storm")')
    assert "called \"Storm\"" in text and "No picture was given, so it shows " in text
    refuse(world, 'conjure_object(type="picture_frame", at="north wall", picture="a stormy sea")', "complete SVG", "damask", "title")
    refuse(world, 'conjure_object(type="picture_frame", at="north wall", picture="<svg viewBox=\'0 0 1 1\'><circle></svg>")', "mistake")
    refuse(world, 'modify_object(object="picture_frame_1")', "picture or title")
    assert "Only a picture frame" in run(world, 'conjure_object(type="vase", at=[2, 2], picture="damask")')
    assert "Only a picture frame" in run(world, 'modify_object(object="vase_1", title="Vase", color="red")')


def test_drawings_are_only_sent_when_they_change(world):
    run(world, f'conjure_object(type="picture_frame", at="north wall", picture="{SEA}")')
    frame, version = world.items["picture_frame_1"], world.paint_version
    whole, brief = world.snapshot(), world.snapshot(paint=False)
    key = whole["objects"][0]["picture"]["key"]
    assert whole["pictures"] == {key: frame.picture} and "pictures" not in brief and "<svg" not in json.dumps(brief)
    run(world, 'modify_object(object="picture_frame_1", color="red")')
    assert world.paint_version == version
    run(world, f'modify_object(object="picture_frame_1", picture="{SEA.replace("navy", "red")}")')
    assert world.paint_version == version + 1 and world.snapshot()["objects"][0]["picture"]["key"] != key
    run(world, 'modify_object(object="picture_frame_1", picture="damask")')
    assert world.snapshot()["objects"][0]["picture"] == {"kind": "pattern", "pattern": "damask", "colors": ["#7a2335", "#d8ab44"], "repeat": 0.24}
    data = json.loads(json.dumps(world.to_dict()))
    assert World.from_dict(data).items == world.items
    for name in ("picture", "title"):
        del data["items"][0][name]
    assert World.from_dict(data).items["picture_frame_1"].picture in ("sunburst", "shapes")


# ---- reading in a seat, and bookcases ---------------------------------------------------


@pytest.mark.parametrize("what, at", [("book", "on table_1"), ("book", [2.4, -0.6]), ("bookcase", "north wall")])
def test_a_seated_robot_fetches_its_book_and_reads_in_its_seat(world, what, at):
    conjure(world, type="table", at=[3, -1])
    conjure(world, type="armchair", at=[0, 2])
    conjure(world, type=what, at=at)
    run(world, 'use_object(object="armchair_1")')
    seat, stand, heading = world.pos, world.stand, world.heading
    finish, seen = tools.start(world, "use_object", {"object": f"{what}_1"}), []
    while world.moving:
        world.step(1 / 20)
        kind = world.gesture and world.gesture["kind"]
        if not seen or seen[-1] != (kind, bool(world.sitting)):
            seen.append((kind, bool(world.sitting)))
    assert finish() == f"Read {world.read[-1]}."
    assert [k for k, _ in seen if k] == ["reach", "carry", "carry", "read"] and seen[-1] == ("read", True) and ("carry", False) in seen
    assert (world.sitting, world.pos, world.stand, world.sit) == ("armchair_1", pytest.approx(seat), stand, 1)
    assert world.heading == pytest.approx(heading) and world.gesture["object"] == ("book_1" if what == "book" else None)
    run(world, 'move(to=[0, -3])')
    assert not world.sitting and world.gesture is None


@pytest.mark.parametrize("seat", ["armchair", "sofa", "stool"])
@pytest.mark.parametrize("what", ["book", "bookcase"])
def test_a_book_near_its_seat_floats_over(world, seat, what):
    conjure(world, type=seat, at=[0, 0], facing="south")
    conjure(world, type=what, at=[0, 2], facing="south")
    run(world, f'use_object(object="{seat}_1")')
    before = world.pos, world.stand, world.heading
    finish, seen = tools.start(world, "use_object", {"object": f"{what}_1"}), []
    while world.moving:
        world.step(1 / 20)
        assert (world.sitting, world.sit, world.pos, world.stand, world.heading) == (f"{seat}_1", 1, *before)
        if world.gesture and world.gesture not in seen:
            seen.append(world.gesture)
    assert finish() == f"Read {world.read[-1]}." and world.reading
    assert [g["kind"] for g in seen] == ["reach", "float", "read"]
    assert seen[1]["at"][:2] == ([0, 2] if what == "book" else [0, 1.83]) and seen[1]["facing"] == 180 and seen[1]["seconds"] == tools.FLIGHT
    assert {g.get("object") for g in seen[1:]} == {"book_1" if what == "book" else None}


@pytest.mark.parametrize("gap, floats", [(1.98, True), (2.02, False)])
def test_near_is_measured_between_the_edges(world, gap, floats):
    conjure(world, type="armchair", at=[0, -2], facing="south")
    conjure(world, type="bookcase", at=[0, -2 + 0.85 / 2 + gap + 0.17], facing="south")
    run(world, 'use_object(object="armchair_1")')
    tools.start(world, "use_object", {"object": "bookcase_1"})
    kinds = set()
    while world.moving:
        world.step(1 / 20)
        kinds.add(world.gesture and world.gesture["kind"])
    assert ("float" in kinds) == floats and ("carry" in kinds) != floats and world.sitting == "armchair_1"


def test_a_book_floats_from_where_it_could_not_walk_to(world):
    conjure(world, type="armchair", at=[0, 0], facing="south")
    conjure(world, type="bookcase", at=[0, 1.5], facing="north")
    world.put(replace(world.items["bookcase_1"], y=1.5, x=0))
    run(world, 'use_object(object="armchair_1")')
    for x, y in ((-1.05, 1.5), (1.05, 1.5), (0, 2.2), (0, 0.85), (-1.1, 2.2), (1.1, 2.2), (-1.1, 0.8), (1.1, 0.8)):
        world.put(replace(world.items["bookcase_1"], id=f"wall{x}{y}", kind="table", x=x, y=y, w=1.0, d=0.7, h=0.7))
    with pytest.raises(ToolError, match="Can't reach"):
        tools.approach(world, world.items["bookcase_1"])
    assert run(world, 'use_object(object="bookcase_1")').startswith("Read ") and world.sitting == "armchair_1"


def test_standing_it_still_walks_to_a_near_bookcase(world):
    conjure(world, type="armchair", at=[0, 2])
    conjure(world, type="bookcase", at=[1.5, 2])
    run(world, 'use_object(object="bookcase_1")')
    assert world.gesture["kind"] == "read" and not world.sitting and math.dist(world.pos, (1.5, 2)) < 1


def test_nothing_goes_on_top_of_a_bookcase(world):
    conjure(world, type="bookcase", at="north wall")
    refuse(world, 'conjure_object(type="vase", at="on bookcase_1")', "can't stand on bookcase_1", "table, coffee table, desk.")
    conjure(world, type="book", at=[0, 0])
    refuse(world, 'modify_object(object="book_1", at="on top of bookcase_1")', "can't stand on bookcase_1")
    text = run(world, 'conjure_object(type="vase", at=[0, 4.8])')
    assert world.items["vase_1"].on is None and world.items["vase_1"].z == 0, text


def test_things_already_on_a_bookcase_stay_until_moved(world):
    conjure(world, type="bookcase", at="north wall")
    conjure(world, type="book", at=[0, 0])
    case = world.items["bookcase_1"]
    world.put(replace(world.items["book_1"], x=case.x, y=case.y, z=case.h, on=case.id))
    old = World.from_dict(json.loads(json.dumps(world.to_dict())))
    assert old.items["book_1"].on == "bookcase_1"
    assert "book_1 moved with it" in run(old, 'modify_object(object="bookcase_1", at="east wall")')
    assert run(old, 'use_object(object="book_1")').startswith("Read ")
    run(old, 'modify_object(object="book_1", at=[1, 1])')
    assert old.items["book_1"].on is None


# ---- canvases ---------------------------------------------------------------------------


def test_a_canvas_starts_blank_and_is_painted_by_using_it(world):
    text = run(world, f'conjure_object(type="easel", at=[0, 2], picture="{SEA}", title="Sea")')
    assert text == ("Conjured canvas_1 (oak canvas, blank) at [0.0, 2.0], facing south. "
                    "A canvas gets its picture when you use it, so picture and title were ignored.")
    assert "- canvas_1: oak canvas, blank, 0.9 x 0.7 m, 1.5 m high, at" in world.describe() and "canvas_1 (paint a picture)" in world.describe()
    refuse(world, 'modify_object(object="canvas_1", title="Sea")', "when you use it")
    assert run(world, 'use_object(object="canvas_1")') == "At canvas_1 with a brush."
    assert world.awaiting() == {"canvas": "canvas_1"} and world.gesture["kind"] == "brush"
    assert world.pos == pytest.approx((0, 1.26), abs=0.01) and world.heading == pytest.approx(0)
    place = world.pos
    refuse(world, 'paint_canvas(object="canvas_1", picture="<svg viewBox=\'0 0 4 3\'><circle></svg>")', "mistake")
    assert world.painting and world.gesture             # still there, for another try
    version, kinds = world.paint_version, []
    finish = tools.start(world, "paint_canvas", {"object": "canvas_1", "picture": SEA, "title": 'The "Sea"', "about": "Waves\nat dusk."})
    while world.moving:
        world.step(1 / 20)
        kinds.append((world.gesture or {}).get("kind"))
    assert finish() == "Painted \"The 'Sea'\" on canvas_1. Left out of the drawing: script."
    assert kinds.count("paint") > 90 and kinds[-1] is None and not world.painting and world.pos == place
    assert "- canvas_1: oak canvas showing your painting \"The 'Sea'\" (Waves at dusk), 0.9 x 0.7 m" in world.describe()
    assert world.paint_version == version + 1 and world.snapshot()["objects"][0]["picture"]["kind"] == "art"
    assert World.from_dict(json.loads(json.dumps(world.to_dict()))).items == world.items
    run(world, f'paint_canvas(object="canvas_1", picture="{SEA.replace("navy", "red")}")')     # over the old one, which takes its title along
    assert "showing your painting, 0.9" in world.describe() and "red" in world.items["canvas_1"].picture


def test_the_brush_is_put_down_for_anything_else(world):
    conjure(world, type="canvas", at=[0, 2])
    conjure(world, type="vase", at=[3, 3])
    run(world, 'use_object(object="canvas_1")')
    run(world, 'move(to=[0, 0])')
    assert not world.awaiting() and world.gesture is None
    refuse(world, f'paint_canvas(object="vase_1", picture="{SEA}")', "isn't a canvas")


def test_a_canvas_is_painted_from_the_front(world):
    conjure(world, type="canvas", at=[0, 4], facing="north")
    world.put(replace(world.items["canvas_1"], y=4.6))
    refuse(world, 'use_object(object="canvas_1")', "Can't get to the front of canvas_1")


# ---- signs and looking --------------------------------------------------------------------


def test_a_sign_is_written_on_when_it_hangs_and_again_by_using_it(world):
    text = run(world, 'conjure_object(type="sign", at="north wall", color="teal")')
    assert text == "Conjured sign_1 (teal sign, blank) on the north wall at [0.0, 5.0]."
    assert world.awaiting() == {"sign": "sign_1"} and world.gesture["kind"] == "brush"         # walked up to it by itself
    assert world.pos == pytest.approx((0, 4), abs=0.15) and world.heading == pytest.approx(0)
    refuse(world, f'write_sign(object="sign_1", text="{"x" * 101}")', "101 characters", "at most 100")
    refuse(world, 'write_sign(object="sign_1", text="  ")', "no text")
    assert world.awaiting() and not world.items["sign_1"].text         # still there, for another try
    finish, kinds = tools.start(world, "write_sign", {"object": "sign_1", "text": ' My "quiet"\ncorner '}), []
    while world.moving:
        world.step(1 / 20)
        kinds.append((world.gesture or {}).get("kind"))
    assert finish() == 'Wrote on sign_1, on the north wall at [0.0, 5.0]. It now says: My "quiet" corner'
    assert kinds.count("write") > 50 and kinds[-1] is None and not world.awaiting()
    assert "- sign_1: teal sign reading \"My 'quiet' corner\", 2.0 m wide, 0.8 m high, on the north wall" in world.describe()
    assert "sign_1 (write on)" in world.describe() and world.snapshot()["objects"][0]["text"] == 'My "quiet" corner'
    assert World.from_dict(json.loads(json.dumps(world.to_dict()))).items == world.items
    run(world, 'move(to=[0, 0])')
    assert run(world, 'use_object(object="sign_1")') == "At sign_1 with a brush." and world.awaiting() == {"sign": "sign_1"}
    assert run(world, f'write_sign(object="sign_1", text="{"y" * 100}")').startswith("Reworded sign_1")
    refuse(world, f'write_sign(object="sign_1", text="{"y" * 100}")', "already says that")
    run(world, 'modify_object(object="sign_1", color="red", at="east wall")')
    assert world.items["sign_1"].text == "y" * 100 and world.items["sign_1"].wall == "east"


def test_signs_come_in_sizes_and_older_ones_keep_theirs(world):
    for n, (size, w, h) in enumerate((("small", 1.6, 0.64), ("large", 2.5, 1.0), ([1, 0.4], 1.0, 0.4), ([4, 1.6], 4.0, 1.6)), 1):
        conjure(world, type="sign", at=f"{('north', 'east', 'south', 'west')[n - 1]} wall", size=size)
        sign = world.items[f"sign_{n}"]
        assert (sign.w, sign.h) == (w, h) and sign.z > 0.8 and sign.z + sign.h < HEIGHT
    saved = World.from_dict(json.loads(json.dumps(world.to_dict())))
    assert [(s.w, s.h) for s in saved.items.values()] == [(1.6, 0.64), (2.5, 1.0), (1.0, 0.4), (4.0, 1.6)]


def test_signs_only_hang_on_walls_and_are_asked_for_their_text(world):
    refuse(world, 'conjure_object(type="sign", at=[0, 0])', "hangs on a wall")
    refuse(world, 'conjure_object(type="sign", at="north wall", text="Hello")', "You are asked what to write")
    conjure(world, type="vase", at=[3, 3])
    refuse(world, 'write_sign(object="vase_1", text="Hello")', "isn't a sign")
    run(world, 'conjure_object(type="sign", at="north wall")')
    run(world, "move(to=[0, 0])")
    assert not world.awaiting() and world.gesture is None


@pytest.mark.parametrize("target,name,at", [
    ("table_1", "table_1", (0, 3)), ("the table", "table_1", (0, 3)), ("north wall", "the north wall", (0, 5)), ("clock", "clock_1", (4.975, 0)),
    ("color_1", "color_1", (-5, 2)), ("south-west corner", "the south-west corner", (-5, -5)), ("east", "the east side of the room", (3, 0)),
    ([2, 1], "[2.0, 1.0]", (2, 1)), ([2, 1, 3], "[2.0, 1.0, 3.0]", (2, 1))])
def test_looking_at_things(world, target, name, at):
    conjure(world, type="table", at=[0, 3])
    conjure(world, type="clock", at="east wall")
    run(world, 'paint_surface(surface="west wall", color="teal", at=[2, 2], size=[1, 1])')
    run(world, "move(to=[0, 0], face=\"south\")")
    finish = tools.start(world, "look_at", {"target": target})
    while world.moving:
        world.step(1 / 20)
    view = world.awaiting()["view"]
    assert finish() == f"Looked at {name}." and view["name"] == name and view["eye"] == [0, 0, 1.15] and world.pos == (0, 0)
    assert view["heading"] == pytest.approx(math.degrees(math.atan2(*at)) % 360, abs=0.02) == pytest.approx(world.heading, abs=0.02)
    assert world.gesture["kind"] == "look" and world.gesture["at"][:2] == pytest.approx(at, abs=0.001)
    run(world, "wait(seconds=1)")
    assert not world.awaiting() and world.gesture is None


def test_looking_up_down_and_from_a_seat(world):
    assert run(world, 'look_at(target="floor")') and world.looking["pitch"] == pytest.approx(-37.5, abs=0.1)
    assert run(world, 'look_at(target="ceiling")') and world.looking["pitch"] == pytest.approx(62.2, abs=0.1)
    run(world, "look_at(target=[0, 0, 4])")
    assert world.looking["pitch"] == 90 and world.looking["heading"] == world.heading
    conjure(world, type="stool", at=[2, 2], facing="south")
    run(world, 'use_object(object="stool_1")')
    heading = world.heading
    run(world, 'look_at(target="north wall")')
    assert world.sitting == "stool_1" and world.heading == heading and world.looking["heading"] > 270     # only its head turns
    assert world.looking["eye"][2] == pytest.approx(1.15 + world.pose()["seat"] - 0.41, abs=0.002)
    refuse(world, 'look_at(target="banana")', 'nothing called "banana"')
    refuse(world, "look_at(target=[0, 0, 9])", "target must be")


def fit(world, name):
    """How much of its view something fills from where the robot is."""
    return tools.fills(world.pos, tools.sight(world, name)[1], tools.edges(world, name))


@pytest.mark.parametrize("size, back", [("small", 3.4), ("medium", 3.0), ("large", 2.5), ([4, 1.6], 1.1)])
def test_it_steps_back_to_see_all_of_a_sign(world, size, back):
    conjure(world, type="sign", at="north wall", size=size)
    run(world, 'write_sign(object="sign_1", text="Hello")')
    assert world.pos == pytest.approx((0, 4), abs=0.01) and fit(world, "sign_1") > 1
    assert run(world, 'look_at(target="sign_1")') == f"Looked at sign_1, after stepping back to [0.0, {back}] to see more of it."
    assert world.pos == pytest.approx((0, back), abs=0.05) and fit(world, "sign_1") <= tools.SNUG
    assert world.looking["eye"][:2] == pytest.approx(world.pos, abs=0.001) and world.looking["heading"] == world.heading == 0
    spot = world.pos
    assert run(world, 'look_at(target="sign_1")') == "Looked at sign_1." and world.pos == spot        # once is enough


@pytest.mark.parametrize("kind, at", [("sofa", [0, 2.6]), ("bookcase", [0, 2.9])])
def test_it_steps_back_around_what_is_behind_it(world, kind, at):
    conjure(world, type="sign", at="north wall")
    conjure(world, type=kind, at=at, facing="south", size="large")
    run(world, "move(to=[0, 4])")
    assert "after stepping back" in run(world, 'look_at(target="sign_1")')
    behind = world.items[f"{kind}_1"]
    assert fit(world, "sign_1") <= tools.SNUG and not behind.contains(*world.pos, RADIUS - 0.01)
    if kind == "bookcase":          # it could not see over that
        assert not behind.crosses(world.pos, (0, 5))


@pytest.mark.parametrize("wall, close", [("north", (-3.5, 4)), ("north", (3.5, 4)), ("east", (4, 3.5)), ("south", (3.5, -4)), ("west", (-4, -3.5))])
def test_it_steps_back_to_the_front_of_something_on_a_wall(world, wall, close):
    run(world, f'paint_surface(surface="{wall} wall", color="teal", at=[0, 1.8], size=[6, 3])')
    run(world, f"move(to={list(close)})")
    assert "after stepping back" in run(world, 'look_at(target="color_1")') and fit(world, "color_1") <= tools.SNUG
    (along, ahead), before = (world.pos, close[0]) if wall in ("north", "south") else (world.pos[::-1], close[1])
    away = 5 - ahead if wall in ("north", "east") else 5 + ahead
    assert along * before > 0 and math.degrees(math.atan2(abs(along), away)) <= 26        # the same side, but no longer at 74 degrees


def test_it_goes_as_far_back_as_it_can(world):
    run(world, "move(to=[0, 4])")
    for at, size in (([0, 2.6], [4, 0.5, 2]), ([-1.9, 3.9], [0.4, 2, 2]), ([1.9, 3.9], [0.4, 2, 2])):
        run(world, f"test_block(at={at}, size={size})")         # shut in, close to the wall
    run(world, 'conjure_object(type="sign", at="north wall", size=[3, 1.2])')
    run(world, "move(to=[0, 4])")
    before = fit(world, "sign_1")
    assert "after stepping back" in run(world, 'look_at(target="sign_1")')
    assert tools.SNUG < fit(world, "sign_1") < before and 2.8 < world.y < 4


def test_it_steps_back_from_paint_and_furniture_but_not_for_the_room_or_from_a_seat(world):
    run(world, 'paint_surface(surface="north wall", color="teal")')
    run(world, 'paint_surface(surface="floor", color="navy", at=[0, 0], size=[2, 2])')
    run(world, 'paint_surface(surface="ceiling", color="navy")')
    wall, floor, ceiling = world.paint
    run(world, "move(to=[0, 4])")
    assert "after stepping back" in run(world, f'look_at(target="{wall}")') and world.y < -4       # it is 10 m wide
    run(world, "move(to=[0, 0])")
    assert "after stepping back" in run(world, f'look_at(target="{floor}")') and fit(world, floor) <= tools.SNUG
    conjure(world, type="sofa", at=[3, 3], facing="south")
    run(world, 'move(to="sofa_1")')
    assert "after stepping back" in run(world, 'look_at(target="sofa_1")') and fit(world, "sofa_1") <= tools.SNUG
    run(world, "move(to=[0, 4])")
    for target in ("north wall", "floor", "room", "ceiling", ceiling):
        assert "stepping" not in run(world, f'look_at(target="{target}")') and world.pos == pytest.approx((0, 4), abs=0.01)
    run(world, 'use_object(object="sofa_1")')
    seat = world.pos
    assert run(world, f'look_at(target="{wall}")') == f"Looked at {wall}." and world.sitting == "sofa_1" and world.pos == seat


@pytest.mark.parametrize("wall, ahead, stands, eye, faces", [
    ("north", 0, (0, 3.7), (0, 6.3), 180), ("east", 90, (3.7, 0), (6.3, 0), 270), ("south", 180, (0, -3.7), (0, -6.3), 0), ("west", 270, (-3.7, 0), (-6.3, 0), 90)])
def test_a_mirror_shows_the_robot_from_behind_the_glass(world, wall, ahead, stands, eye, faces):
    assert run(world, f'conjure_object(type="mirror", at="{wall} wall", color="teal")').startswith(f"Conjured mirror_1 (teal mirror) on the {wall} wall")
    mirror = world.items["mirror_1"]
    assert (mirror.w, mirror.h, mirror.z) == (0.8, 1.2, pytest.approx(0.8)) and "mirror_1 (see yourself in)" in world.describe()
    assert run(world, 'use_object(object="mirror_1")') == "Looked into mirror_1."
    assert world.pos == pytest.approx(stands, abs=0.01) and world.heading == pytest.approx(ahead)
    view = world.looking
    assert view["mirror"] and view["eye"] == pytest.approx([*eye, 1.15], abs=0.01) and (view["heading"], view["pitch"]) == (faces, 0)
    assert view["near"] == pytest.approx(1.31, abs=0.01) and view["far"] == pytest.approx(2.6, abs=0.01) and view["hide"] == ["mirror_1"]
    assert world.awaiting() == {"view": view} and world.gesture["at"] == pytest.approx([math.copysign(5, stands[0]) if stands[0] else 0,
                                                                                         math.copysign(5, stands[1]) if stands[1] else 0, 1.15], abs=0.01)
    spot = world.pos
    run(world, 'use_object(object="mirror_1")')
    assert world.pos == spot                    # it was in the right place already
    run(world, 'look_at(target="mirror_1")')
    assert "mirror" not in world.looking        # that only shows the thing on the wall


def test_a_mirror_leaves_out_what_is_against_its_wall(world):
    for text in ('type="sofa", at="north wall"', 'type="mirror", at="north wall"', 'type="clock", at=[2, 5]', 'type="floor_lamp", at=[-2, 4.75]', 'type="desk", at=[3.5, 4.6]',
                 'type="vase", at="on desk_1"', 'type="bookcase", at=[-3.4, 4.8]', 'type="chair", at=[1.5, 2]', 'type="sign", at="south wall"'):
        run(world, f"conjure_object({text})")
    world.put_down()
    assert world.items["sofa_1"].h < world.items["mirror_1"].z          # it fits underneath
    run(world, 'use_object(object="mirror_1")')
    against = {"sofa_1", "mirror_1", "clock_1", "bookcase_1"}
    assert set(world.looking["hide"]) == against, world.describe()      # not lights, or something with things on it
    assert world.y == pytest.approx(3.7, abs=0.31)


def test_a_mirror_needs_room_in_front_of_it(world):
    conjure(world, type="mirror", at="north wall")
    conjure(world, type="sofa", at=[0, 3.2], facing="north")
    run(world, 'use_object(object="sofa_1")')
    assert run(world, 'use_object(object="mirror_1")') == "Looked into mirror_1." and not world.sitting
    assert 0.7 <= 5 - world.y <= 3 and abs(world.x) <= 0.33 and not world.items["sofa_1"].contains(*world.pos, RADIUS - 0.01)
    run(world, 'remove_object(object="sofa_1")')
    run(world, "move(to=[0, 0])")
    run(world, "test_block(at=[0, 3.6], size=[3, 2.6, 2])")
    refuse(world, 'use_object(object="mirror_1")', "Can't get to the front of mirror_1", "block_1 in the way")
    run(world, "clear_test_blocks()")
    run(world, "test_block(at=[0, 4.4], size=[3, 0.2, 2])")           # it could stand behind this, but would only see its back
    refuse(world, 'use_object(object="mirror_1")', "Can't get to the front of mirror_1")


def test_even_the_tallest_mirror_hangs_above_the_floor(world):
    mirror = conjure(world, type="looking glass", at="west wall", size=[1, 9])
    assert mirror.kind == "mirror" and mirror.h == pytest.approx(2.4) and mirror.z == pytest.approx(0.2)


@pytest.mark.parametrize("kind", SPECS)
def test_everything_can_be_given_a_direction(world, kind):
    conjure(world, type="stool", at=[-2, 2])
    if SPECS[kind].wall:            # these can only face into the room
        assert "ignored" not in run(world, f'conjure_object(type="{kind}", at="north wall", facing="stool_1")')
        assert "always faces into the room" in run(world, f'conjure_object(type="{kind}", at="east wall", facing="east")')
        return
    text = run(world, f'conjure_object(type="{kind}", at=[2, 2], facing="stool_1")')
    item = list(world.items.values())[-1]
    if kind == "spotlight":         # shines at it
        assert (item.tx, item.ty) == (-2, 2) and "to the floor at [-2.0, 2.0]" in text
    else:
        assert item.heading == 270 and "facing west" in text and "facing west" in world.describe_item(item)


@pytest.mark.parametrize("facing, shines", [('"down"', (1, 1)), ('"east"', (2.5, 1)), ("[3, -2]", (3, -2)), ('"south wall"', (1, -0.5)), ('"centre"', (0, 0))])
def test_a_spotlight_shines_the_way_it_faces(world, facing, shines):
    run(world, f'conjure_object(type="spotlight", at=[1, 1], facing={facing})')
    light = world.items["spotlight_1"]
    assert (light.tx, light.ty) == pytest.approx(shines)
    run(world, 'modify_object(object="spotlight_1", facing="west", target=[4, 4])')       # a target goes first
    assert (world.items["spotlight_1"].tx, world.items["spotlight_1"].ty) == (4, 4)
    run(world, 'conjure_object(type="spotlight", at=[4.5, 0], facing="east")')
    assert world.items["spotlight_2"].tx == HALF
