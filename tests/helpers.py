from holotank import tools
from holotank.world import LIMIT, RADIUS


def run(world, text):
    """Carry out a command to the end, checking the robot never walks through anything on the way."""
    finish = tools.start(world, *tools.parse(text))
    seconds = 0.0
    while world.moving:
        world.step(1 / 30)
        seconds += 1 / 30
        assert seconds < 90, "never finished"
        if not world.sitting:
            assert max(abs(world.x), abs(world.y)) <= LIMIT + 1e-6
            for item in world.solids:
                assert not item.contains(world.x, world.y, RADIUS - 0.03), f"walked into {item.id}"
    assert world.gesture is None or world.awaiting()      # it holds a book or brush while the model thinks
    return finish()
