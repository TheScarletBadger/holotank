import json

import pytest

from holotank.paint import PATTERNS, SURFACES, clean_svg
from holotank.world import HALF, ToolError, World
from helpers import run
from test_objects import conjure, refuse

SUN = '<svg viewBox="0 0 100 50"><circle cx="50" cy="25" r="20" fill="mustard"/></svg>'


@pytest.fixture
def world():
    return World()


def paint(world, **args):
    message = run(world, "paint_surface(" + ", ".join(f"{k}={v!r}" for k, v in args.items()) + ")")
    return list(world.paint.values())[-1], message


def gap(world, wall):
    nx, ny = {"north": (0, 1), "east": (1, 0), "south": (0, -1), "west": (-1, 0)}[wall]
    return HALF - world.x * nx - world.y * ny


@pytest.mark.parametrize("surface", SURFACES)
def test_whole_surfaces(world, surface):
    layer, message = paint(world, surface=surface, color="cream")
    assert message == f"Painted color_1: cream paint covering the whole {surface}." and layer.whole
    if surface.endswith("wall"):
        wall = surface.split()[0]
        assert gap(world, wall) <= 1.001 and f"facing {wall}." in world.describe()
    else:
        assert world.pos == (0, 0)
    picture = layer.picture()
    assert (picture["x"], picture["y"], picture["w"]) == (0, 0, 10) and picture["colors"] == ["#f3e6c8"]
    assert f"- color_1: cream paint covering the whole {surface}." in world.describe()


@pytest.mark.parametrize("pattern", PATTERNS)
def test_patterns(world, pattern):
    layer, _ = paint(world, surface="floor", pattern=pattern)
    assert layer.colors == PATTERNS[pattern].colors and layer.repeat == PATTERNS[pattern].repeat


def test_pattern_options(world):
    layer, message = paint(world, surface="north wall", pattern="polka dots", colors=["navy"], repeat=0.25)
    assert layer.colors == ("navy", "white") and layer.repeat == 0.25 and "navy and white polka dots" in message
    refuse(world, 'paint_surface(surface="floor", pattern="brick", colors=["red","red","red"])', "up to 2 colours")
    refuse(world, 'paint_surface(surface="floor", pattern="paisley")', "no pattern", "damask")


@pytest.mark.parametrize("surface,at,corner", [
    ("north wall", [-4, 3], (0.5, 0.75)), ("south wall", [4, 3], (0.5, 0.75)), ("east wall", [4, 3], (0.5, 0.75)),
    ("west wall", [-4, 3], (0.5, 0.75)), ("floor", [-4, 4], (0.5, 0.75)), ("ceiling", [-4, -4], (0.5, 0.75))])
def test_art_lands_where_it_should(world, surface, at, corner):
    """The left and top of each picture are as seen by someone in the room looking at it."""
    layer, _ = paint(world, surface=surface, art=SUN, at=at, size=1)
    picture = layer.picture()
    assert (picture["x"], picture["y"]) == corner and (layer.w, layer.h) == (1, 0.5)


def test_named_art_and_walking_to_it(world):
    layer, message = paint(world, surface="east wall", art=SUN, at=[2, 1.8], size=[1.5, 1.2], name="Window")
    assert layer.id == "window_1" and "on the east wall at [2.0, 1.8], 1.5 x 1.2 m" in message
    assert gap(world, "east") <= 1.001 and abs(world.y - 2) < 1.1
    run(world, "move(to=[0, 0])")
    assert run(world, 'move(to="window_1")') == "Arrived at window_1. Now at [4.4, 2.0], facing east."
    assert paint(world, surface="east wall", art=SUN, name="window")[0].id == "window_2"


def test_floor_painting_from_nearby(world):
    paint(world, surface="floor", color="red", at=[4, 4], size=[1, 1])
    assert max(abs(world.x - 4), abs(world.y - 4)) <= 1.51


def test_layers_and_removal(world):
    paint(world, surface="north wall", color="cream")
    paint(world, surface="north wall", art=SUN, at=[0, 2])
    paint(world, surface="north wall", pattern="stripes")
    paint(world, surface="floor", pattern="floorboards")
    text = world.describe()
    assert "color_1: cream paint covering the whole north wall, hidden under stripes_1." in text
    assert "art_1: drawing on the north wall at [0.0, 2.0], 1.0 x 0.5 m, hidden under stripes_1." in text
    assert run(world, 'remove_paint(layer="stripes")') == "Removed stripes_1 from the north wall. Still there: color_1 and art_1."
    assert run(world, 'remove_paint(surface="north wall")') == "Removed art_1 and color_1 from the north wall. It is back to the grid."
    assert list(world.paint) == ["floorboards_1"]
    refuse(world, 'remove_paint(surface="north wall")', "no paint on the north wall", "floorboards_1")
    refuse(world, 'remove_paint(layer="window_7")', "no layer of paint")
    refuse(world, "remove_paint()", "which layer")
    run(world, "reset()")
    assert not world.paint and "All bare" in world.describe()


def test_painting_past_furniture(world):
    conjure(world, type="sofa", at="north wall")
    paint(world, surface="north wall", art=SUN, at=[0, 2], size=1)
    assert gap(world, "north") <= 1.001          # beside the sofa, on the nearest clear stretch
    assert 0.9 < abs(world.x) < 1.6


def test_unreachable_wall(world):
    run(world, "test_block(at=[0, 4], size=[10, 0.5, 2])")
    refuse(world, 'paint_surface(surface="north wall", color="red")', "within 1 m of the north wall", "block_1")


def test_painting_while_seated(world):
    conjure(world, type="sofa", at=[0, 0])
    run(world, 'use_object(object="sofa_1")')
    paint(world, surface="ceiling", color="navy")
    assert world.sitting
    paint(world, surface="west wall", color="navy")
    assert not world.sitting


@pytest.mark.parametrize("args,word", [
    ('surface="roof", color="red"', "no surface"), ('surface="floor"', "Say what to paint"), ('surface="floor", color="plaid"', "no colour"),
    ('surface="floor", color="red", at=[1, 1]', "size too"), ('surface="floor", color="red", repeat=1', "doesn't repeat"),
    ('surface="north wall", color="red", at=[0, 6], size=[1, 1]', "height from 0 to 4"),
    ('surface="north wall", color="red", at=[0, 2], size=[1, 5]', "doesn't fit"),
    ('surface="floor", pattern="tiles", repeat=0', "repeat"), ('surface="floor", art="a cat"', "must be an SVG"),
    ('surface="floor", art="<svg viewBox=\'0 0 1 1\'><rect></svg>"', "mistake near"),
    ('surface="floor", art="<svg><rect width=\'1\' height=\'1\'/></svg>"', "viewBox"),
    ('surface="floor", art="<svg viewBox=\'0 0 9 9\'/>"', "nothing to draw"),
    ('surface="floor", art="<svg viewBox=\'0 0 0 9\'><rect/></svg>"', "above 0"),
    ('surface="floor", color="red", name="!!"', "name must be"),
])
def test_bad_painting_changes_nothing(world, args, word):
    refuse(world, f"paint_surface({args})", word)


def test_drawings_are_stripped_to_shapes():
    svg, ratio, left_out = clean_svg('''```svg
      <svg width="200" height="100" onload="alert(1)" xmlns="http://www.w3.org/2000/svg">
        <script>alert(1)</script><image href="http://x/y.png"/><foreignObject><b>hi</b></foreignObject>
        <style>.a { fill: red }</style><style>@import url(http://x)</style>
        <a href="javascript:alert(1)"><rect width="9" height="9"/></a>
        <defs><linearGradient id="g"><stop offset="0" stop-color="sage"/></linearGradient></defs>
        <rect class="a" width="50" height="50" fill="url(#g)" onclick="x()" style="fill:url(http://x)"/>
        <use xlink:href="#g"/><use href="other.svg#a"/>
      </svg>```''')
    assert ratio == 0.5 and 'viewBox="0 0 200 100"' in svg
    assert left_out == ["a", "foreignObject", "href", "image", "onclick", "onload", "script", "style"]
    for bad in ("http://x", "alert", "onclick", "javascript", "other.svg", "import"):
        assert bad not in svg
    for good in ("url(#g)", ".a { fill: red }", 'href="#g"', "#9caf88"):
        assert good in svg


def test_drawings_that_would_never_finish_are_refused():
    levels = "".join(f'<g id="g{i}">' + f'<use href="#g{i - 1}"/>' * 10 + "</g>" for i in range(1, 9))
    for body in (f'<defs><rect id="g0"/>{levels}</defs><use href="#g8"/>', '<g id="a"><use href="#a"/></g>',
                 "<g>" * 80 + "<rect/>" + "</g>" * 80,
                 "".join(f'<g id="a{i}"><use href="#a{i + 1}"/></g>' for i in range(1500)) + '<rect id="a1500"/>'):
        with pytest.raises(ToolError):
            clean_svg(f'<svg viewBox="0 0 9 9">{body}</svg>')
    with pytest.raises(ToolError):
        clean_svg('<!DOCTYPE x [<!ENTITY a "b">]><svg viewBox="0 0 9 9"><!DOCTYPE x><rect/></svg>')


def test_save_and_restore(world):
    paint(world, surface="west wall", pattern="damask")
    paint(world, surface="west wall", art=SUN, repeat=0.5, name="wallpaper")
    saved = json.loads(json.dumps(world.to_dict()))
    restored = World.from_dict(saved)
    assert restored.describe() == world.describe() and restored.snapshot() == world.snapshot()
    del saved["paint"]                           # rooms saved before there was any paint
    assert not World.from_dict(saved).paint
    assert "paint" not in world.snapshot(paint=False)


def test_furniture_beside_painted_things(world):
    paint(world, surface="east wall", art=SUN, at=[1, 2], size=[1.5, 1.2], name="window")
    sofa = conjure(world, type="sofa", at="under the window")
    assert sofa.heading == 270 and sofa.y == 1 and sofa.x > 4.5
    clock = conjure(world, type="clock", at="left of window_1")
    assert clock.wall == "east" and clock.y == pytest.approx(1 + 0.75 + 0.2 + 0.1)   # left, facing east, is north
    assert conjure(world, type="picture_frame", at="next to window_1").y < 0          # the left side is taken
    refuse(world, 'conjure_object(type="clock", at="below window_1")', "next to window_1")
    paint(world, surface="floor", art=SUN, name="mosaic")
    refuse(world, 'conjure_object(type="sofa", at="under mosaic_1")', "on the floor")


def test_a_rectangle_without_a_width_reaches_across():
    svg, _, _ = clean_svg('<svg viewBox="0 0 400 300"><rect y="150" height="150" fill="blue"/><rect width="9" height="8"/></svg>')
    assert 'height="150" fill="blue" width="100%"' in svg and '<rect width="9" height="8" />' in svg
