import math
import random

import pytest

from holotank.world import HALF, RADIUS, ToolError, World
from helpers import run


@pytest.fixture
def world():
    return World()


def test_empty_room_map(world):
    assert world.describe() == (
        "ROOM 10 x 10 m, 4 m high. x: west -5 to east 5. y: south -5 to north 5.\n"
        "YOU at [0.0, 0.0], facing north.\n"
        "WALLS north 5.0 m ahead, east 5.0 m right, south 5.0 m behind, west 5.0 m left. All bare.\n"
        "OBJECTS none.\nLAST ACTION none.")


def test_move_to_point(world):
    assert run(world, "move(to=[3, -2])").startswith("Arrived at [3.0, -2.0]")
    assert world.pos == (3, -2)
    assert run(world, "move(to=[3, -2])").startswith("Already at")


@pytest.mark.parametrize("wall,pos", [("north", (0, 4.4)), ("east", (4.4, 0)), ("south", (0, -4.4)), ("west", (-4.4, 0))])
def test_move_to_wall(world, wall, pos):
    message = run(world, f'move(to="{wall} wall")')
    assert f"facing {wall}." in message and world.pos == pytest.approx(pos)


def test_face_only_and_after_walking(world):
    assert run(world, 'move(face="south-west")') == "Turned at [0.0, 0.0], facing south-west."
    assert run(world, 'move(to=[1, 1], face="west")') == "Arrived at [1.0, 1.0], facing west."
    assert run(world, "move(face=[1, 4])") == "Turned at [1.0, 1.0], facing north."


def test_walks_around_block_and_up_to_it(world):
    run(world, "test_block(at=[0, 2], size=[3, 1, 1])")
    assert run(world, "move(to=[0, 4])").startswith("Arrived at [0.0, 4.0]")
    assert run(world, 'move(to="block_1")') == "Arrived at block_1. Now at [0.0, 3.0], facing south."


def test_unreachable_goals_say_why(world):
    run(world, "test_block(at=[2, 2])")
    assert "too close to the wall" in run(world, "move(to=[-5, -5])")
    run(world, "reset()")
    run(world, "test_block(at=[0, 2], size=[10, 0.5, 2])")
    message = run(world, "move(to=[0, 4])")
    assert "block_1 in the way" in message and world.y < 2


def test_a_spot_with_something_on_it_means_going_up_to_that(world):
    run(world, "test_block(at=[2, 2])")
    assert run(world, "move(to=[2, 2])") == "Arrived beside block_1, which stands at [2.0, 2.0]. Now at [1.1, 2.0], facing east."
    assert run(world, "move(to=[2, 2.7])") == ("Arrived beside block_1, as close to [2.0, 2.7] as there is room for you. "
                                               "Now at [2.0, 2.9], facing south.")
    assert run(world, "move(to=[2, 2.7])").startswith("Already beside block_1") and run(world, 'move(to=[2, 2], face="north")').endswith("facing north.")
    run(world, "reset()")
    run(world, "test_block(at=[0, 2], size=[10, 0.5, 2])")
    run(world, "test_block(at=[0, 4])")
    assert run(world, "move(to=[0, 4])").startswith("Stopped at")       # can't even get near that one


def test_objects_in_map(world):
    run(world, "test_block(at=[2, 3], size=[1.2, 0.8, 0.7])")
    text = world.describe()
    assert ("- block_1: test block, 1.2 x 0.8 m, 0.7 m high, at [2.0, 3.0]. 3.6 m away, ahead-right. "
            "Gaps: north wall 1.6 m, east wall 2.4 m.") in text
    assert "FREE SPACE largest clear area: 10.0 x 7.5 m, centred at [0.0, -1.2]." in text


@pytest.mark.parametrize("text", [
    "move()", "move(to=[9, 0])", "move(to=[1])", 'move(to="sofa_1")', "move(to=[1, 'a'])", "move(to=True)",
    "move(speed=3)", "move([1, 2])", "fly(to=[1, 2])", "rubbish", "__import__('os')", "move(to=print(1))",
    "move(to=[1e999, 0])", "test_block()", "test_block(at=[0, 0])", "move(to=[1, 1], face='sofa')", "move(**{'to': 1})", ""])
def test_bad_commands_change_nothing(world, text):
    with pytest.raises(ToolError):
        run(world, text)
    assert world.pos == (0, 0) and not world.items and not world.moving


def test_random_rooms(world):
    rng = random.Random(4)
    for _ in range(12):
        world.reset()
        for _ in range(7):
            size = [round(rng.uniform(0.3, 2.5), 2) for _ in range(3)]
            at = [round(rng.uniform(-3.7, 3.7), 2) for _ in range(2)]
            try:
                run(world, f"test_block(at={at}, size={size})")
            except ToolError:
                pass
        for _ in range(5):
            goal = [round(rng.uniform(-HALF, HALF), 2) for _ in range(2)]
            message = run(world, f"move(to={goal})")
            assert message.startswith(("Arrived", "Stopped", "Already"))
            if " beside " in message:       # something is in that spot, and the robot is within reach of it
                block = world.items[message.split(" beside ")[1].split(",")[0]]
                assert block.contains(*goal, RADIUS) and block.contains(*world.pos, RADIUS + 0.45) and not block.contains(*world.pos, RADIUS - 0.01)
            elif message.startswith("Arrived"):
                assert math.dist(world.pos, goal) < 0.03
