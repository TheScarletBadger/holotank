"""The commands the avatar can be given.

Everything goes through start(): the command box, automated tests and, later, the model.
Each tool checks its arguments, queues up what the robot does, and returns a function that writes
the result once it has finished. Nothing changes if a ToolError is raised.
"""
import ast
import inspect
import math
import re
from dataclasses import replace

from .catalogue import (BLOCK, COLORS, MAX_ITEMS, MAX_LAMPS, MAX_SPOTLIGHTS, SIZE_WORDS, SPECS, label)
from .placement import (as_kind, as_name, as_point, find_item, heading_to, is_number, nearest_fit, place, problem,
                        wall_name)
from .world import (CELL, COMPASS, HALF, HEIGHT, LIMIT, RADIUS, WALL_GAP, WALLS, Item, ToolError, World, bearing,
                    facing as facing_text, fmt, point)

STAND_GAP = RADIUS + 0.02   # from the edge of a seat to where the robot stands before sitting
SIT_BACK = 0.2              # how far behind the seat's front edge it sits


# ---- shared pieces ---------------------------------------------------------------


def path_length(start, path):
    return sum(math.dist(a, b) for a, b in zip([start] + path, path))


def stand_up(world):
    if not world.sitting:
        return []

    def stood():
        world.sitting = None
    return [("slide", world.stand, False, 1.1), ("do", stood)]


def walk(world, path, heading=None):
    """Phases for walking a path, getting up first if need be, then turning."""
    phases = stand_up(world) if path or heading is not None else []
    if path:
        phases.append(("walk", list(path)))
    if heading is not None:
        phases.append(("turn", heading))
    return phases


def gesture(world, kind, at, action, before, after):
    """Phases for raising an arm towards a point, making something happen, and lowering it."""
    def raise_arm():
        world.gesture = {"kind": kind, "at": [round(v, 3) for v in at]}

    def lower_arm():
        world.gesture = None
    return [("do", raise_arm), ("wait", before), ("do", action), ("wait", after), ("do", lower_arm)]


def beside(world, box):
    """The path to the closest side of a solid object, or None if no side can be reached."""
    gap = RADIUS + 0.15
    u, v = box.local(*world.origin)
    u, v = max(-box.w / 2, min(box.w / 2, u)), max(-box.d / 2, min(box.d / 2, v))
    sides = [(-box.w / 2 - gap, v), (box.w / 2 + gap, v), (u, -box.d / 2 - gap), (u, box.d / 2 + gap),
             (-box.w / 2 - gap, 0), (box.w / 2 + gap, 0), (0, -box.d / 2 - gap), (0, box.d / 2 + gap)]
    return shortest(world, [(box.world(*s), 0) for s in sides])


def shortest(world, spots):
    """The shortest path to any of [(spot, penalty)], or None."""
    best = None
    for spot, penalty in spots:
        if not world.is_free(spot):
            continue
        path = world.find_path(spot)
        if math.dist(path[-1] if path else world.origin, spot) > 0.02:
            continue
        length = path_length(world.origin, path) + penalty
        if best is None or length < best[0] - 1e-6:
            best = (length, path)
    return best and best[1]


def blockers(world, spots, besides=()):
    """What stands in the way of a set of spots, for error messages."""
    found = [b.id for b in world.solids if b.id not in besides and any(b.contains(*s, RADIUS) for s in spots)]
    return f"{' and '.join(found[:3])} in the way" if found else "there is no clear way to it"


def step_aside(world, items):
    """If new objects would land on the robot, the path to a spot clear of them. Otherwise None."""
    solid = [i for i in items if i.solid]
    if not any(i.contains(*world.origin, RADIUS) for i in solid):
        return None
    cost, _ = world.reachable()
    spots = [c for c in cost if not any(i.contains(c[0] * CELL, c[1] * CELL, RADIUS + 0.05) for i in solid)]
    if not spots:
        raise ToolError("The robot is standing there and has nowhere to step aside to.")
    best = min(spots, key=cost.get)
    return world.find_path((best[0] * CELL, best[1] * CELL))


def change_room(world, items, target, action, must_stand=False):
    """Phases for making something appear, change or vanish at a target point."""
    aside = step_aside(world, items)
    phases = walk(world, aside) if aside else stand_up(world) if must_stand else []
    stands = bool(phases) or not world.sitting
    spot = aside[-1] if aside else world.origin if stands else world.pos
    if stands and math.dist(spot, target[:2]) > 0.3:
        phases.append(("turn", bearing(spot, target[:2])))
    return phases + gesture(world, "conjure", target, action, 0.55, 1.5)


def middle(item):
    return (item.x, item.y, HEIGHT if item.kind == "spotlight" else item.z + item.h / 2)


def pick_color(value):
    name = " ".join(str(value).lower().replace("_", " ").split()).replace("gray", "grey")
    if name in COLORS:
        return name
    if re.fullmatch(r"#[0-9a-f]{6}", name):
        return name
    raise ToolError(f'There is no colour called "{value}". Colours: {", ".join(COLORS)}, or a code such as "#ff8800".')


def pick_size(item, size):
    """Apply a size, given as a word or in metres, to an item."""
    spec = item.spec
    if isinstance(size, str) and size.strip().lower() in SIZE_WORDS:
        k = SIZE_WORDS[size.strip().lower()]
        return replace(item, w=round(spec.w * k, 3), d=round(spec.d if spec.wall else spec.d * k, 3),
                       h=round(spec.h if spec.flat else spec.h * k, 3))
    if item.kind == "spotlight":
        if isinstance(size, (list, tuple)) and len(size) == 1:
            size = size[0]
        if not is_number(size) or not 0.4 <= size <= 5:
            raise ToolError('The size of a spotlight is the width of its beam at the floor, from 0.4 to 5 metres, or "small" or "large".')
        return replace(item, w=float(size), d=float(size))
    names, usual = ((["width", "height"], [spec.w, spec.h]) if spec.wall else
                    (["width", "depth"], [spec.w, spec.d]) if spec.flat else
                    (["width", "depth", "height"], [spec.w, spec.d, spec.h]))
    if isinstance(size, (list, tuple)) and len(size) == len(usual) and all(map(is_number, size)) \
            and all(u * 0.5 - 1e-6 <= s <= u * 2 + 1e-6 for s, u in zip(size, usual)):
        given = dict(zip(names, map(float, size)))
        return replace(item, w=given["width"], d=given.get("depth", item.d), h=given.get("height", item.h))
    ranges = ", ".join(f"{n} {u * 0.5:.2f} to {u * 2:.2f}" for n, u in zip(names, usual))
    raise ToolError(f'size for a {label(item.kind)} must be "small", "medium", "large" or [{", ".join(names)}] in metres: {ranges}.')


def floor_target(world, value, name):
    """Where a spotlight points: [x, y], the centre, or an object."""
    if isinstance(value, str):
        if as_name(value) in ("centre", "center"):
            return 0.0, 0.0
        return find_item(world, re.sub(r"^(above|over|at|on) ", "", as_name(value)), name).pos
    return as_point(value, name)


def aim(world, item, at, target):
    """Set where a spotlight shines from and to."""
    straight = math.dist(item.pos, (item.tx, item.ty)) < 0.02
    if at is not None:
        x, y = floor_target(world, at, "at")
        item = replace(item, x=x, y=y)
        if target is None and straight:
            item = replace(item, tx=x, ty=y)
    if target is not None:
        x, y = floor_target(world, target, "target")
        item = replace(item, tx=x, ty=y)
    return replace(item, z=HEIGHT)


# ---- the tools -------------------------------------------------------------------


def move(world, to=None, face=None):
    """Walk to a point, wall or object, and optionally turn to face something."""
    if to is None and face is None:
        raise ToolError('move needs "to", "face" or both, such as move(to=[3, -2], face="north").')
    path, goal, name, heading, blocked, near = [], world.origin, None, None, False, ()
    if isinstance(to, str) and wall_name(to):
        wall = wall_name(to)
        nx, ny = WALLS[wall]
        reach = LIMIT - WALL_GAP
        goal = (nx * reach if nx else world.origin[0], ny * reach if ny else world.origin[1])
        path, name, heading = world.find_path(goal), f"the {wall} wall", COMPASS.index(wall) * 45.0
    elif isinstance(to, str):
        item = find_item(world, to, "to")
        name = item.id
        if item.solid or item.on:
            base = world.items[item.on] if item.on else item
            goal, near = item.pos, (base.id,)
            path = beside(world, base)
            if path is None:
                blocked, path = True, world.find_path(goal)
            end = path[-1] if path else world.origin
            heading = bearing(end, goal) if math.dist(end, goal) > 0.02 else None
        elif item.wall:
            nx, ny = WALLS[item.wall]
            goal = (item.x - nx * (RADIUS + WALL_GAP), item.y - ny * (RADIUS + WALL_GAP))
            path, heading = world.find_path(goal), COMPASS.index(item.wall) * 45.0
        else:
            goal = (item.tx, item.ty) if item.kind == "spotlight" else item.pos
            path = world.find_path(goal)
    elif to is not None:
        goal = as_point(to, "to")
        path, name = world.find_path(goal), point(goal)
    end = path[-1] if path else world.origin
    if not near:
        blocked = math.dist(end, goal) > 0.02
    if face is not None:
        heading = heading_to(world, face, end)
    was_there = to is not None and not path and not blocked and not world.sitting
    reason = ""
    if blocked:
        inside = [b.id for b in world.solids if b.contains(*goal, RADIUS) and b.id not in near]
        between = [b.id for b in world.solids if b.crosses(end, goal, RADIUS) and b.id not in near]
        reason = f"{' and '.join((inside or between)[:3])} in the way" if inside or between else "too close to the wall"
    phases = walk(world, path, heading)
    if not phases and world.sitting:
        phases = stand_up(world)
    world.begin(phases)

    def result():
        at = f"{point(world.pos)}, facing {facing_text(world.heading)}"
        if to is None:
            return f"Turned at {at}."
        if blocked:
            return f"Stopped at {at}. Could not reach {name}: {reason}. {fmt(math.dist(world.pos, goal))} m short."
        if was_there:
            return f"Already at {at}."
        return f"Arrived at {name}. Now at {at}." if isinstance(to, str) else f"Arrived at {at}."
    return result


def conjure_object(world, type, at=None, facing=None, color=None, size=None, target=None):
    """Make a new object appear."""
    kind = as_kind(type)
    if kind not in SPECS:
        raise ToolError(f'There is no object type called "{type}". Types: {", ".join(SPECS)}.')
    if len(world.items) >= MAX_ITEMS:
        raise ToolError(f"The room is full ({MAX_ITEMS} objects). Remove something first.")
    spec = SPECS[kind]
    same = [i for i in world.items.values() if i.spec.light and (i.kind == "spotlight") == (kind == "spotlight")]
    limit = MAX_SPOTLIGHTS if kind == "spotlight" else MAX_LAMPS
    if spec.light and len(same) >= limit:
        raise ToolError(f"There can be at most {limit} {'spotlights' if kind == 'spotlight' else 'lamps and lanterns'}. "
                        f"Remove one first: {', '.join(i.id for i in same)}.")
    item = Item("", kind, 0.0, 0.0, spec.w, spec.d, spec.h, heading=180.0, color=spec.color, lit=spec.light)
    if color is not None:
        item = replace(item, color=pick_color(color))
    if size is not None:
        item = pick_size(item, size)
    if kind == "spotlight":
        if facing is not None:
            raise ToolError("A spotlight has no facing. Aim it with target, such as target=[0, 2].")
        item = aim(world, item, at if at is not None else target if target is not None else list(world.pos), target)
    else:
        if target is not None:
            raise ToolError("Only a spotlight has a target.")
        item = place(world, item, at, facing)
    phases_for = replace(item, id=world.new_id(kind))
    aside = step_aside(world, [item]) is not None
    world.begin(change_room(world, [phases_for], middle(item), lambda: world.put(phases_for)))
    return lambda: (f"Conjured {phases_for.id} ({world.name(item)}) {world.where(item)}."
                    + (f" Stepped aside to {point(world.pos)} to make room." if aside else ""))


def modify_object(world, object, at=None, facing=None, color=None, size=None, target=None):
    """Move, turn, recolour, resize or re-aim an object."""
    old = find_item(world, object, "object")
    if all(v is None for v in (at, facing, color, size, target)):
        raise ToolError("Say what to change: at, facing, color, size" + (" or target." if old.kind == "spotlight" else "."))
    item = old
    if color is not None:
        if old.kind == "block":
            raise ToolError("Test blocks can't be recoloured.")
        item = replace(item, color=pick_color(color))
    if size is not None:
        item = pick_size(item, size)
    kids = world.children(old.id)
    skip = {old.id, *(k.id for k in kids)}
    if old.kind == "spotlight":
        if facing is not None:
            raise ToolError("A spotlight has no facing. Aim it with target, such as target=[0, 2].")
        item = aim(world, item, at, target)
    elif target is not None:
        raise ToolError("Only a spotlight has a target.")
    elif at is not None:
        item = place(world, item, at, facing, skip)
    elif facing is not None or size is not None:
        if facing is not None:
            if item.wall:
                raise ToolError(f"A {label(item.kind)} always faces into the room. Leave out facing.")
            turned = heading_to(world, facing, item.pos, "facing")
            item = item if turned is None else replace(item, heading=turned)
        reason = problem(world, item, skip)
        if reason:  # nudge it if a small shift is enough
            better = nearest_fit(world, item, skip, reach=1.0)
            if better is None:
                raise ToolError(f"It doesn't fit: {reason}.")
            item = better
    moved_kids = []
    for kid in kids:  # things standing on it come along
        x, y = item.world(*old.local(*kid.pos))
        kid = replace(kid, x=round(x, 4), y=round(y, 4), z=item.z + item.h, heading=(kid.heading + item.heading - old.heading) % 360)
        reason = problem(world, kid, skip, parent=item)
        if reason:
            raise ToolError(f"{kid.id} stands on {old.id} and would no longer fit: {reason}. Move or remove it first.")
        moved_kids.append(kid)
    if item == old:
        raise ToolError(f"{old.id} is already like that.")
    reshaped = replace(item, color=old.color) != old
    aside = step_aside(world, [item]) is not None
    world.begin(change_room(world, [item], middle(item), lambda: world.put(item, *moved_kids),
                            must_stand=reshaped and world.sitting == old.id))

    def result():
        text = f"Changed {item.id}: {world.describe_item(item).split(': ', 1)[1].split('. ')[0].rstrip('.')}."
        if kids:
            text += f" {', '.join(k.id for k in kids)} moved with it."
        return text + (f" Stepped aside to {point(world.pos)} to make room." if aside else "")
    return result


def remove_object(world, object):
    """Make an object disappear."""
    item = find_item(world, object, "object")
    kids = world.children(item.id)
    if kids:
        raise ToolError(f"{', '.join(k.id for k in kids)} {'is' if len(kids) == 1 else 'are'} standing on {item.id}. "
                        "Move or remove that first.")
    world.begin(change_room(world, [], middle(item), lambda: world.drop(item.id), must_stand=world.sitting == item.id))
    return lambda: f"Removed {item.id}."


def use_object(world, object):
    """Sit on a seat, or switch a light on or off."""
    item = find_item(world, object, "object")
    if item.spec.seat:
        return sit_on(world, item)
    if not item.spec.light:
        usable = [i.id for i in world.items.values() if i.spec.seat or i.spec.light]
        raise ToolError(f"{item.id} can't be used. Seats and lights can. In the room: {', '.join(usable) or 'none'}.")

    def switch():
        now = world.items[item.id]
        world.put(replace(now, lit=not now.lit))
    if item.kind == "spotlight":
        phases = [] if world.sitting or math.dist(world.pos, item.pos) < 0.3 else [("turn", bearing(world.pos, item.pos))]
        phases += gesture(world, "point", middle(item), switch, 0.6, 0.5)
    else:
        base = world.items[item.on] if item.on else item
        path = beside(world, base)
        if path is None:
            gap = RADIUS + 0.15
            sides = [base.world(u * (base.w / 2 + gap), v * (base.d / 2 + gap)) for u, v in ((1, 0), (-1, 0), (0, 1), (0, -1))]
            raise ToolError(f"Can't reach {item.id}: {blockers(world, sides, (base.id,))}.")
        end = path[-1] if path else world.origin
        phases = walk(world, path, bearing(end, item.pos))
        phases += gesture(world, "reach", (item.x, item.y, item.z + item.h * 0.6), switch, 0.5, 0.45)
    world.begin(phases)
    return lambda: f"Switched {item.id} {'on' if not item.lit else 'off'}."


def sit_on(world, seat):
    if world.sitting == seat.id:
        world.begin([])
        return lambda: f"Already sitting on {seat.id}."
    v = seat.d / 2 - SIT_BACK if seat.d > 0.42 else 0.0
    choices = []
    for slot in seat.spec.slots:
        u = slot * seat.w
        fee = 0.3 if slot else 0.0
        choices.append(((u, v), (u, seat.d / 2 + STAND_GAP), fee))
        if seat.spec.side_entry:
            # Level with the back of the seat, which keeps clear of a table it is tucked up to.
            choices += [((u, v), (side * (seat.w / 2 + STAND_GAP), seat.d / 2 - RADIUS), 0.6) for side in (1, -1)]
    best = None
    for place_at, stand_at, fee in choices:
        stand = seat.world(*stand_at)
        path = shortest(world, [(stand, 0)])
        if path is not None:
            length = path_length(world.origin, path) + fee
            if best is None or length < best[0] - 1e-6:
                best = (length, path, stand, seat.world(*place_at))
    if best is None:
        spots = [seat.world(*c[1]) for c in choices]
        raise ToolError(f"Can't get to {seat.id}: {blockers(world, spots, (seat.id,))}. "
                        "It needs 0.75 m of clear floor in front" + (" or to one side." if seat.spec.side_entry else "."))
    _, path, stand, spot = best

    def settle():
        world.sitting, world.stand = seat.id, stand
    world.begin(walk(world, path, seat.heading) + [("do", settle), ("slide", spot, True, 1.4)])
    return lambda: f"Sat down on {seat.id} at {point(world.pos)}, facing {facing_text(world.heading)}."


# ---- for testing by hand only -------------------------------------------------------


def test_block(world, at, size=(1, 1, 1)):
    """Testing only: drop a temporary obstacle."""
    x, y = as_point(at, "at")
    if not (isinstance(size, (list, tuple)) and len(size) == 3 and all(map(is_number, size))
            and all(0.1 <= s for s in size) and size[0] <= 2 * HALF and size[1] <= 2 * HALF and size[2] <= HEIGHT):
        raise ToolError("size must be [width, depth, height] in metres, from 0.1 up to the size of the room.")
    box = Item("", "block", x, y, *map(float, size), color=BLOCK.color)
    reason = problem(world, box)
    if reason:
        raise ToolError(f"The block doesn't fit: {reason}.")
    if box.contains(*world.origin, RADIUS):
        raise ToolError("The block would land on the robot.")
    box = replace(box, id=world.new_id("block"))
    world.put(box)
    return lambda: f"Placed {box.id} at {point((x, y))}."


def clear_test_blocks(world):
    """Testing only: remove every temporary obstacle."""
    world.items = {k: b for k, b in world.items.items() if b.kind != "block"}
    world.changed()
    return lambda: "Removed the test blocks."


def reset(world):
    """Empty the room and put the robot back at the centre."""
    world.reset()
    return lambda: "Room reset."


TOOLS = {f.__name__: f for f in (move, conjure_object, modify_object, remove_object, use_object)}
TEST_COMMANDS = {f.__name__: f for f in (test_block, clear_test_blocks, reset)}


def parse(text):
    """Turn 'move(to=[3, -2])' into ('move', {'to': [3, -2]}) without running any code."""
    try:
        call = ast.parse(text.strip(), mode="eval").body
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)) or call.args:
            raise ValueError
        if any(k.arg is None for k in call.keywords):
            raise ValueError
        return call.func.id, {k.arg: ast.literal_eval(k.value) for k in call.keywords}
    except (SyntaxError, ValueError, TypeError, RecursionError, MemoryError):
        raise ToolError('Could not read that. Write commands like move(to=[3, -2], face="north").') from None


def start(world: World, name, args):
    """Begin a command. Returns a function giving its result text once world.moving is False."""
    commands = TOOLS | TEST_COMMANDS
    if name not in commands:
        raise ToolError(f'There is no tool called "{name}". Tools: {", ".join(TOOLS)}.')
    func = commands[name]
    if not isinstance(args, dict):
        raise ToolError("Arguments must be given by name.")
    allowed = dict(list(inspect.signature(func).parameters.items())[1:])
    unknown = [k for k in args if k not in allowed]
    if unknown:
        raise ToolError(f"{name} has no argument {', '.join(map(repr, unknown))}. It takes: {', '.join(allowed) or 'nothing'}.")
    missing = [k for k, p in allowed.items() if p.default is p.empty and args.get(k) is None]
    if missing:
        raise ToolError(f"{name} needs {' and '.join(missing)}.")
    return func(world, **args)
