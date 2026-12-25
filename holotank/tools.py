"""The commands the avatar can be given.

Everything goes through start(): the command box, automated tests and, later, the model.
Each tool checks its arguments, queues up what the robot does, and returns a function that writes
the result once it has finished. Nothing changes if a ToolError is raised.
"""
import ast
import inspect
import math
import random
import re
from dataclasses import replace

from .catalogue import (BLOCK, COLORS, CREATION, CREATION_HEIGHTS, MAX_CREATIONS, MAX_ITEMS, MAX_LAMPS, MAX_SPOTLIGHTS, MAX_TEXT, READY_MADE,
                        SIZE_WORDS, SPECS, label)
from .paint import (MAX_LAYERS, PATTERNS, Layer, clean_svg, listed, pattern_name, surface_name, surface_size)
from .placement import (as_kind, as_name, as_point, corner_name, corner_point, find_item, find_layer, heading_to, is_number,
                        nearest_fit, place, problem, wall_name)
from .parts import WIDEST, scale_for
from .poems import pick
from .world import (CELL, COMPASS, HALF, HEIGHT, LIMIT, RADIUS, WALL_GAP, WALLS, Item, ToolError, World, bearing,
                    facing as facing_text, fmt, plain, point, seat_height)

LEAN = 1.5                # metres to the side that a spotlight shines when it faces a direction
NO_TARGET = "Only a spotlight has a target, so that was ignored."
NO_PICTURE = "Only a picture frame has a picture and a title, so those were ignored."
IN_CODE = "The colours of something you created are part of its design. Change them with redesign_object."
PAINT_BY_USING = "A canvas gets its picture when you use it, so picture and title were ignored."
COVERS = ("red", "teal", "mustard", "navy", "terracotta", "green")     # books in a bookcase
FROM_SEAT = 2.0            # metres from its seat that a robot can have a book come to it, without getting up
FLIGHT = 1.8               # seconds that takes
PAINT_TIME = 5.2            # seconds to paint a canvas. PAINTING in web/paint.js is a little shorter
EYES = 1.15                 # height of its eyes when it stands
VIEW = (0.577, 0.433)       # how far it sees to each side and up or down, per metre ahead. ACROSS in web/eyes.js is the same
SNUG = 0.92                 # how much of its view something may fill
MIRROR_GAP = 1.3            # how far from a mirror it stands to look into it
ASLANT = 25                 # degrees to the side of something on a wall that it still sees well from
WRITE_TIME = 3.2            # seconds to write on a sign. WRITING in web/sign.js is a little shorter
GRID = 0.8                  # size of the empty grid a creation starts as, a cube, compared to the height of the finished object
HIGHEST = 2.5               # a creation can grow to this when parts are added
PAINT_REACH = 1.0           # the robot paints from this close to a surface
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


def turn_to(world, items, target, must_stand=False):
    """Phases for facing a target point from where the robot is, or from beside the items if they would land on it."""
    aside = step_aside(world, items)
    phases = walk(world, aside) if aside else stand_up(world) if must_stand else []
    stands = bool(phases) or not world.sitting
    spot = aside[-1] if aside else world.origin if stands else world.pos
    if stands and math.dist(spot, target[:2]) > 0.3:
        phases.append(("turn", bearing(spot, target[:2])))
    return phases


def change_room(world, items, target, action, must_stand=False):
    """Phases for making something appear, change or vanish at a target point."""
    return turn_to(world, items, target, must_stand) + gesture(world, "conjure", target, action, 0.55, 1.5)


def middle(item):
    return (item.x, item.y, HEIGHT if item.kind == "spotlight" else item.z + item.h / 2)


def pick_color(value):
    name = " ".join(str(value).lower().replace("_", " ").split()).replace("gray", "grey")
    if name in COLORS:
        return name
    if re.fullmatch(r"#[0-9a-f]{6}", name):
        return name
    raise ToolError(f'There is no colour called "{value}". Colours: {", ".join(COLORS)}, or a code such as "#ff8800".')


def pick_size(item, size, notes):
    """Apply a size, given as a word or in metres, to an item. `notes` says so when it had to be limited."""
    spec = item.spec
    if item.kind == "creation":
        w, d, h = item.w, item.d, item.h
        k = min(creation_height(size) / h, creation_height(size) * WIDEST / max(w, d)) * (1 if item.designed else GRID)
        return replace(item, w=round(w * k, 3), d=round(d * k, 3), h=round(h * k, 3))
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
    if isinstance(size, (list, tuple)) and len(size) in (2, 3) and all(is_number(s) and s > 0 for s in size) \
            and not (spec.wall and len(size) == 3):
        size = [*size, *usual[len(size):]][:len(usual)]     # a rug needs no height, and a table's can be left out
        fitted = [min(max(float(s), round(u * 0.5, 3)), round(u * 2, 3)) for s, u in zip(size, usual)]
        if any(abs(f - s) > 1e-6 for f, s in zip(fitted, size)):
            notes.append(f"Made it {' x '.join(f'{f:g}' for f in fitted)} m, as close as a {label(item.kind)} can get to that size.")
        given = dict(zip(names, fitted))
        return replace(item, w=given["width"], d=given.get("depth", item.d), h=given.get("height", item.h))
    ranges = ", ".join(f"{n} {u * 0.5:.2f} to {u * 2:.2f}" for n, u in zip(names, usual))
    raise ToolError(f'size for a {label(item.kind)} must be "small", "medium", "large" or [{", ".join(names)}] in metres: {ranges}.')


def creation_height(size):
    """The height meant by a size for something of the robot's own design, in metres."""
    if isinstance(size, str) and size.strip().lower() in CREATION_HEIGHTS:
        return CREATION_HEIGHTS[size.strip().lower()]
    if isinstance(size, (list, tuple)) and size and is_number(size[-1]):
        size = size[-1]         # [width, depth, height]: its shape decides the rest
    if is_number(size) and 0.2 <= size <= HIGHEST:
        return float(size)
    raise ToolError(f'size for something you create must be "small", "medium" or "large", or its height in metres, from 0.2 to {HIGHEST}.')


def short(text, longest):
    """A title or sentence of the model's, on one line, or None."""
    return " ".join(plain(str(text or "")).replace('"', "'").split())[:longest] or None


def pick_picture(item, picture, title, notes):
    """Put a picture in a frame. Returns the frame, and the height / width of a drawing."""
    ratio = None
    if picture is not None:
        name = str(picture).strip()
        if "<svg" in name:
            name, ratio, left_out = clean_svg(name)
            if left_out:
                notes.append(f"Left out of the drawing: {', '.join(left_out)}.")
        elif name.lower() not in READY_MADE:
            try:
                name = pattern_name(name)
            except ToolError:
                raise ToolError("picture must be your own drawing as a complete SVG, such as <svg viewBox='0 0 100 75'><circle cx='50' "
                                f"cy='40' r='20' fill='gold'/></svg>, or a pattern: {', '.join(PATTERNS)}. Say what it is called with title.") from None
        else:
            name = name.lower()
        # A title belongs to its picture, so a new picture doesn't keep the old one.
        item = replace(item, picture=name, title=None)
    if title is not None:
        item = replace(item, title=short(title, 80))
    return item, ratio


def floor_target(world, value, name):
    """Where a spotlight points: [x, y], the centre, or an object."""
    if isinstance(value, str):
        if as_name(value) in ("centre", "center"):
            return 0.0, 0.0
        return find_item(world, re.sub(r"^(above|over|at|on) ", "", as_name(value)), name).pos
    return as_point(value, name)


def aim(world, item, at, target, facing=None):
    """Set where a spotlight shines from and to. Without a target it shines at what it faces, or leans in that direction."""
    straight = math.dist(item.pos, (item.tx, item.ty)) < 0.02
    if at is not None:
        x, y = floor_target(world, at, "at")
        item = replace(item, x=x, y=y)
        if target is None and straight:
            item = replace(item, tx=x, ty=y)
    if target is None and facing is not None and not (isinstance(facing, str) and as_name(facing) in ("down", "floor", "the floor")):
        try:
            target = floor_target(world, facing, "facing")
        except ToolError:
            a = math.radians(heading_to(world, facing, item.pos, "facing") or 0)
            target = [max(-HALF, min(HALF, v)) for v in (item.x + math.sin(a) * LEAN, item.y + math.cos(a) * LEAN)]
    if target is not None:
        x, y = floor_target(world, target, "target")
        item = replace(item, tx=x, ty=y)
    return replace(item, z=HEIGHT)


# ---- the tools -------------------------------------------------------------------


def move(world, to=None, face=None):
    """Walk to a point, wall or object, and optionally turn to face something."""
    if to is None and face is None:
        raise ToolError('move needs "to", "face" or both, such as move(to=[3, -2], face="north").')
    path, goal, name, heading, blocked, near, taken = [], world.origin, None, None, False, (), None
    layer = find_layer(world, to) if isinstance(to, str) else None
    if layer:
        name = layer.id
        if layer.surface.endswith("wall"):
            wall = layer.surface.split()[0]
            nx, ny = WALLS[wall]
            reach, along = LIMIT - WALL_GAP, max(-LIMIT, min(LIMIT, layer.u))
            goal, heading = (nx * reach + abs(ny) * along, ny * reach + abs(nx) * along), COMPASS.index(wall) * 45.0
        else:
            goal = tuple(max(-LIMIT, min(LIMIT, c)) for c in (layer.u, layer.v))
        path = world.find_path(goal)
    elif isinstance(to, str) and wall_name(to):
        wall = wall_name(to)
        nx, ny = WALLS[wall]
        reach = LIMIT - WALL_GAP
        goal = (nx * reach if nx else world.origin[0], ny * reach if ny else world.origin[1])
        path, name, heading = world.find_path(goal), f"the {wall} wall", COMPASS.index(wall) * 45.0
    elif isinstance(to, str) and corner_name(to):
        corner = corner_name(to)
        goal = corner_point(corner, LIMIT - WALL_GAP)
        path, name, heading = world.find_path(goal), f"the {corner} corner", COMPASS.index(corner) * 45.0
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
    if blocked and to is not None and not isinstance(to, str):
        # Something stands on that spot, or too close to it. Next to that is where the robot meant to go.
        there = [b for b in world.solids if b.contains(*goal, RADIUS) and b.contains(*end, RADIUS + 0.45)]
        if there:
            taken = min(there, key=lambda b: (not b.contains(*goal), math.dist(goal, b.pos)))
            blocked, heading = False, bearing(end, taken.pos)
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
        if taken:
            why = (f"which stands at {point(taken.pos)}" if taken.contains(*goal) else f"as close to {point(goal)} as there is room for you")
            return f"{'Already' if was_there else 'Arrived'} beside {taken.id}, {why}. {'You are' if was_there else 'Now'} at {at}."
        if was_there:
            return f"Already at {at}."
        return f"Arrived at {name}. Now at {at}." if isinstance(to, str) else f"Arrived at {at}."
    return result


def conjure_object(world, type, at=None, facing=None, color=None, size=None, target=None, picture=None, title=None):
    """Make a new object appear."""
    kind = as_kind(type)
    if kind == "creation":
        raise ToolError("Anything of your own design is made with create_object.")
    if kind not in SPECS:
        raise ToolError(f'There is no ready-made object called "{type}". Types: {", ".join(SPECS)}. You can design anything else yourself, with create_object.')
    if len(world.items) >= MAX_ITEMS:
        raise ToolError(f"The room is full ({MAX_ITEMS} objects). Remove something first.")
    spec = SPECS[kind]
    same = [i for i in world.items.values() if i.spec.light and (i.kind == "spotlight") == (kind == "spotlight")]
    limit = MAX_SPOTLIGHTS if kind == "spotlight" else MAX_LAMPS
    if spec.light and len(same) >= limit:
        raise ToolError(f"There can be at most {limit} {'spotlights' if kind == 'spotlight' else 'lamps and lanterns'}. "
                        f"Remove one first: {', '.join(i.id for i in same)}.")
    notes = []
    item = Item("", kind, 0.0, 0.0, spec.w, spec.d, spec.h, heading=180.0, color=spec.color, lit=spec.light)
    if kind == "book":
        item = replace(item, poem=pick(world.read, [i.poem for i in world.items.values()]))
    if color is not None:
        item = replace(item, color=pick_color(color))
    if kind == "picture_frame":
        item, ratio = pick_picture(item, picture or random.choice(list(READY_MADE)), title, notes)
        if picture is None and title is not None:
            notes.append(f"No picture was given, so it shows {READY_MADE[item.picture]}.")
        if ratio and size is None:      # the frame takes the shape of the drawing
            w = math.sqrt(spec.w * spec.h / ratio)
            w, h = (min(max(v, u / 2), u * 2) for v, u in ((w, spec.w), (w * ratio, spec.h)))
            item = replace(item, w=round(w, 3), h=round(h, 3))
    elif picture is not None or title is not None:
        notes.append(PAINT_BY_USING if item.spec.paints else NO_PICTURE)
    if size is not None:
        item = pick_size(item, size, notes)
    if kind == "spotlight":
        item = aim(world, item, at if at is not None else target if target is not None else list(world.pos), target, facing)
    else:
        if target is not None:
            notes.append(NO_TARGET)
        item = place(world, item, at, facing, (), notes)
    phases_for = replace(item, id=world.new_id(kind))
    aside = step_aside(world, [item]) is not None
    phases = change_room(world, [phases_for], middle(item), lambda: world.put(phases_for))
    if spec.writes:         # and straight on to writing on it
        phases += at_the_sign(world, phases_for)[0] + [("wait", 0.5)]
    world.begin(phases)
    return lambda: (f"Conjured {phases_for.id} ({world.name(item)}{world.contents(item)}) {world.where(item)}."
                    + (f" Stepped aside to {point(world.pos)} to make room." if aside else "") + "".join(f" {n}" for n in notes))


def modify_object(world, object, at=None, facing=None, color=None, size=None, target=None, picture=None, title=None):
    """Move, turn, recolour, resize or re-aim an object, or change what a picture frame shows."""
    old = find_item(world, object, "object")
    if all(v is None for v in (at, facing, color, size, target, picture, title)):
        raise ToolError("Say what to change: at, facing, color, size"
                        + (" or target." if old.kind == "spotlight" else ", picture or title." if old.kind == "picture_frame" else "."))
    item, notes = old, []
    if color is not None:
        if old.kind == "block":
            raise ToolError("Test blocks can't be recoloured.")
        if old.kind == "creation":
            notes.append(IN_CODE)
        else:
            item = replace(item, color=pick_color(color))
    if size is not None:
        item = pick_size(item, size, notes)
    if picture is not None or title is not None:
        if old.kind == "picture_frame":
            item, _ = pick_picture(item, picture, title, notes)
        else:
            notes.append(PAINT_BY_USING if item.spec.paints else NO_PICTURE)
    if target is not None and old.kind != "spotlight":
        notes.append(NO_TARGET)
    kids = world.children(old.id)
    skip = {old.id, *(k.id for k in kids)}
    if old.kind == "spotlight":
        item = aim(world, item, at, target, facing)
    elif at is not None:
        item = place(world, item, at, facing, skip, notes)
    elif facing is not None or size is not None:
        if facing is not None and item.wall:
            notes.append(f"A {label(item.kind)} always faces into the room, so facing was ignored.")
        elif facing is not None:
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
        raise ToolError(" ".join(notes) or f"{old.id} is already like that.")
    reshaped = replace(item, color=old.color) != old
    aside = step_aside(world, [item]) is not None
    world.begin(change_room(world, [item], middle(item), lambda: world.put(item, *moved_kids),
                            must_stand=reshaped and world.sitting == old.id))

    def result():
        text = f"Changed {item.id}: {world.outline(item)}."
        if kids:
            text += f" {', '.join(k.id for k in kids)} moved with it."
        return text + (f" Stepped aside to {point(world.pos)} to make room." if aside else "") + "".join(f" {n}" for n in notes)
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


def approach(world, item):
    """The path to within reach of something, and the spot where it ends."""
    base = world.items[item.on] if item.on else item
    path = None
    if item.kind in ("bookcase", "creation") or item.spec.paints:     # from the front if possible
        front = item.world(0, item.d / 2 + RADIUS + (0.15 if item.kind == "bookcase" else 0.04))
        path = shortest(world, [(front, 0)])
        if path is None and item.spec.paints:
            raise ToolError(f"Can't get to the front of {item.id}: {blockers(world, [front], (item.id,))}.")
    if path is None:
        path = beside(world, base)
    if path is None:
        gap = RADIUS + 0.15
        sides = [base.world(u * (base.w / 2 + gap), v * (base.d / 2 + gap)) for u, v in ((1, 0), (-1, 0), (0, 1), (0, -1))]
        raise ToolError(f"Can't reach {item.id}: {blockers(world, sides, (base.id,))}.")
    return path, path[-1] if path else world.origin


def use_object(world, object):
    """Sit on a seat, switch a light on or off, read a book or something from a bookcase, paint on a canvas, write on a sign, or look into a mirror."""
    item = find_item(world, object, "object")
    if item.spec.seat:
        return sit_on(world, item)
    if item.spec.reads:
        return read_from(world, item)
    if item.spec.paints:
        return stand_at(world, item)
    if item.spec.writes:
        world.begin(at_the_sign(world, item)[0] + [("wait", 0.5)])
        return lambda: f"At {item.id} with a brush."
    if item.spec.mirrors:
        return look_into(world, item)
    if item.kind == "creation":
        raise ToolError(f"{item.id} is there to look at. Change its design with redesign_object.")
    if not item.spec.light:
        usable = [i.id for i in world.items.values() if i.spec.use]
        raise ToolError(f"{item.id} can't be used. Seats, lights, books, bookcases, canvases, signs and mirrors can. In the room: {', '.join(usable) or 'none'}.")

    def switch():
        now = world.items[item.id]
        world.put(replace(now, lit=not now.lit))
    if item.kind == "spotlight":
        phases = [] if world.sitting or math.dist(world.pos, item.pos) < 0.3 else [("turn", bearing(world.pos, item.pos))]
        phases += gesture(world, "point", middle(item), switch, 0.6, 0.5)
    else:
        path, end = approach(world, item)
        phases = walk(world, path, bearing(end, item.pos))
        phases += gesture(world, "reach", (item.x, item.y, item.z + item.h * 0.6), switch, 0.5, 0.45)
    world.begin(phases)
    return lambda: f"Switched {item.id} {'on' if not item.lit else 'off'}."


def read_from(world, item):
    """Take a book and open it, back in the seat if the robot was sitting. It stays open until put_down() or the next command.
    Close to its seat it doesn't get up: the book floats over."""
    poem = item.poem or pick(world.read)
    at = (item.x, item.y, item.z + item.h * 0.6)
    cover = COLORS.get(item.color, item.color) if item.kind == "book" else COLORS[random.choice(COVERS)]

    seat, spot, stand = world.items.get(world.sitting), world.pos, world.stand
    near = seat and seat.distance(item) <= FROM_SEAT + 1e-6
    path, end = ([], spot) if near else approach(world, item)

    def holding(kind):
        return {"kind": kind, "at": [round(v, 3) for v in at], "cover": cover, "object": item.id if item.kind == "book" else None}

    def reach():
        world.gesture = {"kind": "reach", "at": [round(v, 3) for v in at]}

    def take():
        world.gesture = holding("carry")

    def float_over():
        front = item.world(0, item.d / 2) if item.kind == "bookcase" else item.pos
        world.gesture = {**holding("float"), "at": [round(v, 3) for v in (*front, at[2])], "facing": item.heading, "seconds": FLIGHT}

    def look_inside():
        world.open_book(poem, holding("read"))
    if near:
        world.begin([("do", reach), ("wait", 0.7), ("do", float_over), ("wait", FLIGHT), ("do", look_inside), ("wait", 0.6)])
        return lambda: f"Read {poem}."
    phases = walk(world, path, bearing(end, item.pos)) + [("do", reach), ("wait", 0.7)]
    if seat:
        back = [*reversed(path[:-1]), stand] if path else []
        phases += ([("do", take), ("wait", 0.4)] + ([("walk", back)] if back else []) + [("turn", seat.heading)] + sit_down(world, seat, stand, spot)
                   + [("do", look_inside)])
    else:
        phases += [("do", look_inside), ("wait", 0.4)]
    if item.kind == "bookcase" and not seat:     # turn round, or its nose is in the shelves
        phases.append(("turn", bearing(item.pos, end)))
    world.begin(phases + [("wait", 0.6)])
    return lambda: f"Read {poem}."


def brush(item, kind):
    """The gesture of holding a brush up to a canvas, ready ("brush") or painting ("paint")."""
    wide = min(item.w * 0.92, item.h * 2 / 3)       # as in web/objects.js
    at = (*item.world(0, 0.1), item.h * 0.37 + wide * 0.375)
    return {"kind": kind, "at": [round(v, 3) for v in at], "wide": round(wide, 3)}


def stand_at(world, item):
    """Go to a canvas and pick up the brush. The model is then asked for a picture, which paint_canvas() puts on it."""
    path, end = approach(world, item)

    def pick_up():
        world.painting, world.gesture = item.id, brush(item, "brush")
    world.begin(walk(world, path, bearing(end, item.pos)) + [("do", pick_up), ("wait", 0.5)])
    return lambda: f"At {item.id} with a brush."


def paint_canvas(world, object, picture, title=None, about=None):
    """Paint a drawing on a canvas, over whatever was there."""
    item = find_item(world, object, "object")
    if not item.spec.paints:
        raise ToolError(f"{item.id} isn't a canvas.")
    drawing, _, left_out = clean_svg(picture)
    path, end = approach(world, item)
    painted = replace(item, picture=drawing, title=short(title, 80), about=(short(about, 200) or "").rstrip(".") or None)

    def pick_up():
        world.painting, world.gesture = item.id, brush(item, "brush")

    def paint():
        world.gesture = brush(item, "paint")
        world.put(painted)
    world.begin(walk(world, path, bearing(end, item.pos)) + [("do", pick_up), ("wait", 0.4), ("do", paint), ("wait", PAINT_TIME),
                                                             ("do", world.put_down)])
    name = f'"{painted.title}"' if painted.title else "a picture"
    return lambda: (f"Painted {name} on {item.id}."
                    + (f" Left out of the drawing: {', '.join(left_out)}." if left_out else ""))


def at_the_sign(world, item):
    """Phases for going to a sign and getting ready to write on it, and the gesture of writing."""
    along = item.x if item.wall in ("north", "south") else item.y
    path, heading, _ = reach_surface(world, f"{item.wall} wall", (along, item.z + item.h / 2, item.w, item.h))
    ready = {"kind": "brush", "at": [round(v, 3) for v in middle(item)], "wide": item.w, "high": item.h}

    def pick_up():
        world.signing, world.gesture = item.id, ready
    return walk(world, path, heading) + [("do", pick_up)], ready | {"kind": "write"}


def write_sign(world, object, text):
    """Write on a sign, in place of what was there."""
    item = find_item(world, object, "object")
    if not item.spec.writes:
        raise ToolError(f"{item.id} isn't a sign.")
    text = " ".join("".join(c if c.isprintable() else " " for c in str(text)).split())
    if not text:
        raise ToolError("There was no text to write.")
    if len(text) > MAX_TEXT:
        raise ToolError(f"That is {len(text)} characters, and a sign holds at most {MAX_TEXT}. Say it in fewer.")
    if text == item.text:
        raise ToolError(f"{item.id} already says that.")
    phases, writing = at_the_sign(world, item)
    written = replace(item, text=text)

    def write():
        world.gesture = writing | {"text": text}
        world.put(written)
    world.begin(phases + [("wait", 0.4), ("do", write), ("wait", WRITE_TIME), ("do", world.put_down)])
    return lambda: f"{'Reworded' if item.text else 'Wrote on'} {item.id}, {world.where(item)}. It now says: {text}"


def hold(world, item, **more):
    """Keep the arm raised towards an object, as in conjuring, while it is designed and built."""
    world.creating = item.id
    world.gesture = {"kind": "conjure", "at": [round(v, 3) for v in middle(item)], "creating": item.id, **more}


def create_object(world, at=None, size=None, facing=None):
    """Make an empty grid appear, for an object of the robot's own design. The model is then asked for the code that builds it, for build_object()."""
    if len(world.items) >= MAX_ITEMS:
        raise ToolError(f"The room is full ({MAX_ITEMS} objects). Remove something first.")
    mine = [i.id for i in world.items.values() if i.kind == "creation"]
    if len(mine) >= MAX_CREATIONS:
        raise ToolError(f"There can be at most {MAX_CREATIONS} creations of your own. Remove one first: {', '.join(mine)}.")
    on_top = isinstance(at, str) and re.match(r"on (top of )?(?!the floor|the ground)", as_name(at)) and not wall_name(as_name(at).removeprefix("on "))
    height, notes = creation_height(size if size is not None else "small" if on_top else "medium"), []
    # Find a place with room for the finished object, which is taller than the cube it starts as.
    side = round(height * GRID, 3)
    whole = place(world, Item("that spot", "creation", 0.0, 0.0, side, side, height, heading=180.0, color=CREATION.color), at, facing, (), notes)
    grid = replace(whole, id=world.new_id("creation"), h=side)
    world.begin(change_room(world, [whole], middle(grid), lambda: world.put(grid)) + [("do", lambda: hold(world, grid))])
    return lambda: f"Conjured an empty grid for {grid.id} {world.where(grid)}." + "".join(f" {n}" for n in notes)


def find_creation(world, value):
    item = find_item(world, value, "object")
    if item.kind != "creation":
        raise ToolError(f"{item.id} isn't of your own design. Use modify_object to change it.")
    return item


def redesign_object(world, object):
    """Turn to something the robot created. The model is then asked for its code again, with what it changes, for build_object()."""
    item = find_creation(world, object)
    world.begin(turn_to(world, [], middle(item)) + [("do", lambda: hold(world, item)), ("wait", 0.6)])
    return lambda: f"Opened the design of {item.id}."


def make_room(world, item, old):
    """Fit a creation in where it was, moved a little or made smaller if need be."""
    trouble = None
    for k in (1, 0.8, 0.6, 0.4):
        draft = replace(item, w=round(item.w * k, 3), d=round(item.d * k, 3), h=round(item.h * k, 3))
        reason = problem(world, draft, (old.id,))
        draft = nearest_fit(world, draft, (old.id,), reach=0.6) if reason else draft
        if draft:
            return draft
        trouble = trouble or reason
    raise ToolError(f"There isn't room for that: {trouble}. Make some room around {old.id}, or move it.")


def build_object(world, object, code=None, title=None, about=None, built=None, same_height=False):
    """Build an object of the robot's own design, in place of its empty grid or its last version. `built` is what the browser page
    that carried out the code found: {"size": [width, height, depth], "pieces": how many}. With `same_height` it ends up as high
    as it was, which is for putting mistakes right: a piece that floated above it should not have counted."""
    old, notes = find_creation(world, object), []
    if not built:
        raise ToolError("Give the code of the object: the body of a JavaScript function that is given THREE and returns a THREE.Group.")
    size = [max(v, built["size"][1] / 100) for v in built["size"]]
    w, h, d = size
    k = scale_for(size, old.h if old.designed else old.h / GRID)
    if old.code and not same_height:        # what stays keeps its size, unless it all gets too big or was made anew on another scale
        before = old.code_size[1]
        if before / 3 < h < before * 3:
            k = min(old.h / before, HIGHEST / h, HIGHEST * WIDEST / max(w, d), 0.5 / h if old.on else math.inf)
    item = replace(old, w=round(w * k, 3), d=round(d * k, 3), h=round(h * k, 3), code=code, code_size=size, parts=None, title=short(title, 80) or old.title,
                   about=(short(about, 200) or "").rstrip(".") or (None if title else old.about))
    fitted = make_room(world, item, old)
    if fitted.h < item.h - 1e-6:
        notes.append("Made it smaller, because there wasn't room for more.")
    seconds = round(min(3 + 0.12 * built.get("pieces", 1), 9), 1)

    def build():
        hold(world, fitted, seconds=seconds)
        world.put(fitted)
    world.begin(turn_to(world, [fitted], middle(fitted)) + [("do", lambda: hold(world, old)), ("wait", 0.5), ("do", build), ("wait", seconds + 0.4),
                                                            ("do", world.put_down)])
    name = f'"{fitted.title}"' if fitted.title else "an object"
    text = (f"{'Redesigned' if old.designed else 'Created'} {name}, {old.id}. It is {fmt(fitted.w)} x {fmt(fitted.d)} m and {fmt(fitted.h)} m high, "
            f"{world.where(fitted)}.")
    return lambda: text + "".join(f" {n}" for n in notes)


def sit_down(world, seat, stand, spot):
    """Phases for sitting down from where the robot stands."""
    def settle():
        world.sitting, world.stand = seat.id, stand
    return [("do", settle), ("slide", spot, True, 1.4)]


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
    world.begin(walk(world, path, seat.heading) + sit_down(world, seat, stand, spot))
    return lambda: f"Sat down on {seat.id} at {point(world.pos)}, facing {facing_text(world.heading)}."


def reach_surface(world, surface, area):
    """How to get within reach of an area (u, v, w, h) of a surface: the path, the way to face, and the point to raise an arm to."""
    u, v, w, h = area
    wall = surface.split()[0] if surface.endswith("wall") else None
    nx, ny = WALLS[wall] if wall else (0, 0)

    def along(p):
        return p[0] if ny else p[1]

    def rate(p):
        """How far off to the side a spot is, or None if the surface is out of reach from there."""
        if wall:
            if HALF - p[0] * nx - p[1] * ny > PAINT_REACH + 1e-6:
                return None
            return round(max(0.0, abs(along(p) - u) - max(0.3, w / 2)), 1)
        off = math.hypot(max(0, abs(p[0] - u) - w / 2), max(0, abs(p[1] - v) - h / 2))
        return 0.0 if off <= PAINT_REACH + 1e-6 else None

    path = []
    if rate(world.origin) != 0.0:
        cost, _ = world.reachable()
        spots = [(off, steps, (i * CELL, j * CELL)) for (i, j), steps in cost.items()
                 if (off := rate((i * CELL, j * CELL))) is not None]
        if not spots:
            near = [b.id for b in world.solids if not wall or HALF - b.x * nx - b.y * ny < 2]
            raise ToolError(f"Can't get within 1 m of the {surface}: " + (f"{', '.join(near[:4])} in the way." if near else "there is no way through."))
        path = world.find_path(min(spots)[2])
    end = path[-1] if path else world.origin
    if wall:
        spot = min(max(along(end), u - w / 4), u + w / 4)
        target = (nx * HALF + abs(ny) * spot, ny * HALF + abs(nx) * spot, min(max(v, 0.3), 3.2))
        return path, bearing(end, target[:2]), target
    spot = (min(max(end[0], u - w / 4), u + w / 4), min(max(end[1], v - h / 4), v + h / 4))
    close = math.dist(end, spot) < 0.5
    a = math.radians(world.heading)
    target = (end[0] + math.sin(a) * 0.8, end[1] + math.cos(a) * 0.8) if close else spot
    return path, None if close else bearing(end, spot), (*target, 0.0 if surface == "floor" else HEIGHT)


def go_and_paint(world, surface, area, action):
    """Phases for walking within reach of an area of a surface, facing it, and painting."""
    path, heading, target = reach_surface(world, surface, area)
    return walk(world, path, heading) + gesture(world, "conjure", target, action, 0.55, 1.9)


def paintable(world, surface, at, size, repeat, ratio=None):
    """The area of a surface that is meant: its name, (u, v, w, h), whether that is all of it, the repeat in metres, and a note.
    ratio is the height of a drawing compared to its width, once there is one."""
    surface = surface_name(surface)
    full_w, full_h = surface_size(surface)
    is_wall = surface.endswith("wall")
    if len(world.paint) >= MAX_LAYERS:
        raise ToolError(f"There are already {MAX_LAYERS} layers of paint. Remove some first.")
    if repeat is not None and (not is_number(repeat) or not 0.05 <= repeat <= full_w):
        raise ToolError("repeat is the width of one repeat in metres, from 0.05 to 10.")
    step = float(repeat or 0)
    if at is None and size is None:
        return surface, (0.0, HEIGHT / 2 if is_wall else 0.0, full_w, full_h), True, step, ""
    if step:
        ratio = None
    if size is None:
        if ratio is None:
            raise ToolError("Give a size too, as [width, height] in metres, or leave out at to cover the whole surface.")
        size = min(1.0, full_h / ratio)
    if is_number(size) and ratio:
        size = [size, size * ratio]
    if not (isinstance(size, (list, tuple)) and len(size) == 2 and all(map(is_number, size))):
        raise ToolError("size must be [width, height] in metres" + (", or just the width." if ratio else "."))
    w, h = map(float, size)
    if not (0.02 <= w <= full_w + 1e-6 and 0.02 <= h <= full_h + 1e-6):
        raise ToolError(f"size [{w:g}, {h:g}] doesn't fit the {surface}, which is {full_w:g} x {full_h:g} m.")
    if at is None or isinstance(at, str) and as_name(at) in ("centre", "center", "middle"):
        at = [0, HEIGHT / 2] if is_wall else [0, 0]
    if is_wall:
        if not (isinstance(at, (list, tuple)) and len(at) == 2 and all(map(is_number, at)) and abs(at[0]) <= HALF and 0 <= at[1] <= HEIGHT):
            raise ToolError("On a wall, at is [position along the wall from -5 to 5, height from 0 to 4], for the middle of the painted area.")
        u, v = map(float, at)
    else:
        u, v = as_point(at, "at")
    whole = w >= full_w - 0.01 and h >= full_h - 0.01 and abs(u) < 0.01 and abs(v - (HEIGHT / 2 if is_wall else 0)) < 0.01
    low, high = (0, HEIGHT) if is_wall else (-HALF, HALF)
    over = abs(u) + w / 2 > HALF + 0.005 or v - h / 2 < low - 0.005 or v + h / 2 > high + 0.005
    return surface, (u, v, w, h), whole, step, " Part of it goes past the edge and is cut off." if over else ""


def paint_surface(world, surface, color=None, pattern=None, colors=None, at=None, size=None, repeat=None, name=None):
    """Add a layer of colour or a pattern to a wall, the floor or the ceiling."""
    if pattern is None and color is None:
        raise ToolError('Say what to paint: color="cream" or pattern="stripes". To draw something of your own, use paint_mural.')
    if pattern is not None:
        kind = base = "pattern"
        pattern = base = pattern_name(pattern)
        given = [colors] if isinstance(colors, str) else colors if colors is not None else [color] if color is not None else []
        usual = PATTERNS[pattern].colors
        if not isinstance(given, (list, tuple)) or len(given) > len(usual):
            raise ToolError(f"{pattern} takes {'one colour' if len(usual) == 1 else f'up to {len(usual)} colours'}, "
                            f"such as colors={list(usual)}. The first is the background.")
        chosen = tuple(pick_color(c) for c in given) + usual[len(given):]
        repeat = PATTERNS[pattern].repeat if repeat is None else repeat
    else:
        kind = base = "color"
        if colors is not None:
            raise ToolError('colors goes with a pattern. For plain paint use color="cream".')
        if repeat is not None:
            raise ToolError("Plain paint doesn't repeat. Use repeat with a pattern.")
        chosen = (pick_color(color),)
    if name is not None:
        base = layer_name(name)
        if not base:
            raise ToolError('name must be a word or two, such as "window".')
    surface, area, whole, step, note = paintable(world, surface, at, size, repeat)
    draft = Layer("", surface, kind, *area, whole, chosen, pattern or "", step)
    phases = go_and_paint(world, surface, area, lambda: world.set_paint([*world.paint.values(), layer]))
    layer = replace(draft, id=world.new_id(base))
    world.begin(phases)
    return lambda: f"Painted {layer.id}: {layer.describe()}.{note}"


def layer_name(text):
    """A name or title as the start of an id, or "" if nothing is left of it."""
    base = re.sub(r"_\d+$", "", re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")[:30].strip("_"))
    return "" if base.isdigit() else base


def at_the_wall(world, draft):
    """Phases for going to where a drawing will be and getting ready to paint it, and the gesture of painting."""
    path, heading, target = reach_surface(world, draft.surface, (draft.u, draft.v, draft.w, draft.h))
    ready = {"kind": "brush", "at": [round(v, 3) for v in target], "wide": round(min(draft.w, 1.2), 3)}

    def pick_up():
        world.mural, world.gesture = draft, ready
    return walk(world, path, heading) + [("do", pick_up)], ready | {"kind": "paint"}


def paint_mural(world, surface, at=None, size=None, repeat=None):
    """Go to a wall, the floor or the ceiling with a brush. The model is then asked for a picture, which paint_drawing() puts there."""
    surface, area, whole, step, _ = paintable(world, surface, at, size, repeat)
    phases, _ = at_the_wall(world, Layer("", surface, "art", *area, whole, repeat=step))
    world.begin(phases + [("wait", 0.5)])
    return lambda: f"At the {surface} with a brush."


def paint_drawing(world, surface, picture, at=None, size=None, repeat=None, title=None, about=None):
    """Paint a drawing on a wall, the floor or the ceiling, on top of what is there."""
    drawing, ratio, left_out = clean_svg(picture)
    surface, (u, v, w, h), whole, step, note = paintable(world, surface, at, size, repeat, ratio)
    shape = ratio * w / h
    if not step and not 0.8 <= shape <= 1.25:       # show all of it, not cut off or stretched
        w, h, whole = (h / ratio, h, False) if shape > 1 else (w, w * ratio, False)
        note += " The drawing has a different shape from that area, so it fills only the middle of it."
    title, about = short(title, 80), (short(about, 200) or "").rstrip(".") or None
    draft = Layer("", surface, "art", u, v, w, h, whole, repeat=step, art=drawing, title=title, about=about)
    phases, painting = at_the_wall(world, draft)
    layer = replace(draft, id=world.new_id(layer_name(title or "") or "mural"))

    def paint():
        world.gesture = painting
    world.begin(phases + [("wait", 0.4), ("do", paint), ("wait", 0.8), ("do", lambda: world.set_paint([*world.paint.values(), layer])),
                          ("wait", 2.4), ("do", world.put_down)])
    name = f'"{title}"' if title else "a picture"
    where = f"the whole {surface}" if whole else f"the {surface} at [{u:.1f}, {v:.1f}], {w:.1f} x {h:.1f} m".replace("-0.0", "0.0")
    if left_out:
        note += f" Left out of the drawing: {', '.join(left_out)}."
    return lambda: f"Painted {name} on {where}, as {layer.id}.{note}"


def remove_paint(world, layer=None, surface=None):
    """Take off one layer of paint, or strip a whole surface back to the grid."""
    if (layer is None) == (surface is None):
        raise ToolError('Say which layer, such as layer="stripes_1", or which surface to strip, such as surface="north wall".')
    known = f"Layers: {', '.join(world.paint) or 'none'}."
    if layer is not None:
        found = find_layer(world, layer) if isinstance(layer, str) else None
        if found is None:
            raise ToolError(f'There is no layer of paint called "{layer}". {known}')
        gone, surface, area = [found], found.surface, (found.u, found.v, found.w, found.h)
    else:
        surface = surface_name(surface)
        gone = [p for p in world.paint.values() if p.surface == surface]
        if not gone:
            raise ToolError(f"There is no paint on the {surface}. {known}")
        area = (0.0, HEIGHT / 2 if surface.endswith("wall") else 0.0, *surface_size(surface))
    ids = {p.id for p in gone}
    world.begin(go_and_paint(world, surface, area, lambda: world.set_paint([p for p in world.paint.values() if p.id not in ids])))

    def result():
        left = [p.id for p in world.paint.values() if p.surface == surface]
        return f"Removed {listed(sorted(ids))} from the {surface}. " + (f"Still there: {listed(left)}." if left else "It is back to the grid.")
    return result


def sight(world, target):
    """What the robot is asked to look at: what to call it, and the point [x, y, height] to look towards."""
    ahead = math.radians(world.heading)
    if not isinstance(target, str):
        if isinstance(target, (list, tuple)) and len(target) == 3 and is_number(target[2]) and 0 <= target[2] <= HEIGHT:
            return f"[{', '.join(fmt(v) for v in target)}]", (*as_point(list(target[:2]), "target"), float(target[2]))
        spot = as_point(target, "target")
        return point(spot), (*spot, 0.8)
    text = as_name(target).removeprefix("the ")
    if text in ("floor", "ground", "ceiling", "room", "whole room", "around", "surroundings"):
        name = {"ground": "floor", "floor": "floor", "ceiling": "ceiling"}.get(text, "room")
        middle_of_room = (0.0, 0.0) if math.hypot(*world.pos) > 1.5 else (world.x + math.sin(ahead) * 1.5, world.y + math.cos(ahead) * 1.5)
        return f"the {name}", (*middle_of_room, {"floor": 0.0, "ceiling": HEIGHT, "room": 1.0}[name])
    layer = find_layer(world, target)
    if layer:
        if layer.surface.endswith("wall"):
            nx, ny = WALLS[layer.surface.split()[0]]
            return layer.id, (nx * HALF + abs(ny) * layer.u, ny * HALF + abs(nx) * layer.u, layer.v)
        return layer.id, (layer.u, layer.v, 0.0 if layer.surface == "floor" else HEIGHT)
    wall, corner = wall_name(target), corner_name(target)
    if wall:
        return f"the {wall} wall", (WALLS[wall][0] * HALF, WALLS[wall][1] * HALF, 1.7)
    if corner:
        return f"the {corner} corner", (*corner_point(corner, HALF), 1.2)
    direction = re.sub(r"^(north|south)[ _-]?(east|west)$", r"\1-\2", text)
    if direction in COMPASS:
        turned = math.radians(COMPASS.index(direction) * 45)
        return f"the {direction} side of the room", (world.x + math.sin(turned) * 3, world.y + math.cos(turned) * 3, EYES)
    item = find_item(world, target, "target")
    return item.id, middle(item)


def edges(world, name):
    """The outermost points [x, y, height] of an object or painted layer. None for anything else, such as a whole wall."""
    item, layer = world.items.get(name), world.paint.get(name)
    if item and item.kind != "spotlight":
        return [(*corner, z) for corner in item.corners() for z in (item.z, item.z + item.h)]
    if not layer or (layer.whole and not layer.surface.endswith("wall")):
        return None         # there is nowhere to see a whole floor or ceiling from
    corners = [(layer.u + i * layer.w / 2, layer.v + j * layer.h / 2) for i in (-1, 1) for j in (-1, 1)]
    if not layer.surface.endswith("wall"):
        return [(u, v, 0.0 if layer.surface == "floor" else HEIGHT) for u, v in corners]
    nx, ny = WALLS[layer.surface.split()[0]]
    return [(nx * HALF + abs(ny) * u, ny * HALF + abs(nx) * u, v) for u, v in corners]


def fills(spot, at, points):
    """How much of its view these points take up when it stands at a spot and looks at `at`. More than 1 doesn't fit."""
    dx, dy, dz = at[0] - spot[0], at[1] - spot[1], at[2] - EYES
    away = math.hypot(dx, dy)
    if away < 0.25:
        return math.inf
    far, most = math.hypot(away, dz), 0.0
    for x, y, z in points:
        x, y, z = x - spot[0], y - spot[1], z - EYES
        level = (x * dx + y * dy) / away
        ahead = (level * away + z * dz) / far
        if ahead < 0.05:
            return math.inf
        most = max(most, abs(x * dy - y * dx) / away / ahead / VIEW[0], abs(z * away - level * dz) / far / ahead / VIEW[1])
    return most


def step_back(world, name, at):
    """The way to where all of something fits in the robot's view, or as much as can be. Empty if it is fine where it is."""
    points = edges(world, name)
    now = fills(world.origin, at, points) if points else 0
    if now <= SNUG:
        return []
    tall = [b for b in world.solids if b.id != name and b.z + b.h > EYES]

    def in_sight(spot):
        return not any(b.crosses(spot, at[:2]) for b in tall)

    # Straight back is best. If that is out of the question, then as near to there as it can get.
    away = math.dist(world.origin, at[:2])
    ahead = math.radians(world.heading)
    ux, uy = (((world.x - at[0]) / away, (world.y - at[1]) / away) if away > 0.25 else (-math.sin(ahead), -math.cos(ahead)))
    item, layer = world.items.get(name), world.paint.get(name)
    wall = (item.wall if item else layer.surface.endswith("wall") and layer.surface.split()[0]) or None
    if wall:            # not from far to the side
        nx, ny = WALLS[wall]
        side = math.atan2(ny * ux - nx * uy, -nx * ux - ny * uy)
        side = max(-math.radians(ASLANT), min(math.radians(ASLANT), side))
        ux, uy = -nx * math.cos(side) + ny * math.sin(side), -ny * math.cos(side) - nx * math.sin(side)
    line = [(at[0] + ux * d / 10, at[1] + uy * d / 10) for d in range(3 if wall else math.ceil(away * 10), 150)]
    best = next((spot for spot in line if fills(spot, at, points) <= SNUG), line[-1])
    if world.is_free(best) and world.is_clear(world.origin, best) and in_sight(best):
        return [best]
    spots = [(i * CELL, j * CELL) for i, j in world.reachable()[0]]
    spots.sort(key=lambda spot: math.dist(spot, best))
    spot = next((s for s in spots if fills(s, at, points) <= SNUG and in_sight(s)), None)
    if spot is None:
        spot = next((s for s in sorted(spots, key=lambda s: fills(s, at, points)) if in_sight(s)), None)
        if spot is None or fills(spot, at, points) > now * 0.9:
            return []           # hardly worth the walk
    return world.find_path(spot)


def look_at(world, target):
    """Turn to something and look at it. Standing too close to see all of it, the robot steps back first. In a seat it stays there."""
    name, (x, y, z) = sight(world, target)
    seat = world.items.get(world.sitting)
    path = [] if seat else step_back(world, name, (x, y, z))
    spot = path[-1] if path else world.pos
    eyes = (round(spot[0], 3), round(spot[1], 3), round(EYES + (seat_height(seat) - 0.41 if seat else 0), 3))
    away = math.dist(eyes[:2], (x, y))
    heading = bearing(eyes[:2], (x, y)) if away > 0.25 else world.heading       # or it is right above or below
    view = {"name": name, "eye": [round(v, 3) for v in eyes], "heading": round(heading, 2),
            "pitch": round(math.degrees(math.atan2(z - eyes[2], away)), 2), "far": round(math.dist(eyes, (x, y, z)), 2),
            "result": f"Looked at {name}" + (f", after stepping back to {point(spot)} to see more of it." if path else ".")}

    def look():
        world.looking, world.gesture = view, {"kind": "look", "at": [round(v, 3) for v in (x, y, z)]}
    # In a seat only its head turns.
    world.begin(([] if seat else walk(world, path, heading)) + [("do", look), ("wait", 0.8)])
    return lambda: view["result"]


def look_into(world, item):
    """Stand in front of a mirror and look into it. What it shows is what someone just as far behind the glass would see, the other way round."""
    nx, ny = WALLS[item.wall]

    def gap(spot):
        return HALF - spot[0] * nx - spot[1] * ny

    def glass(spot):
        """The point of the wall straight ahead."""
        return spot[0] + nx * gap(spot), spot[1] + ny * gap(spot)

    def rate(spot):
        """How far this is from the best spot, or None if it can't see itself from there."""
        aside, away = math.dist(glass(spot), item.pos), gap(spot)
        if aside > max(0.15, item.w * 0.4) or not 0.7 <= away <= 3 or any(b.crosses(spot, glass(spot)) for b in tall):
            return None
        return round(aside + abs(away - MIRROR_GAP), 2)

    tall = [b for b in world.solids if not b.wall and b.z + b.h > EYES]
    here = rate(world.origin)
    path = []
    if here is None or here > 0.3:
        spots = [(off, steps, (i * CELL, j * CELL)) for (i, j), steps in world.reachable()[0].items() if (off := rate((i * CELL, j * CELL))) is not None]
        if spots:
            path = world.find_path(min(spots)[2])
        elif here is None:
            best = (item.x - nx * MIRROR_GAP, item.y - ny * MIRROR_GAP)
            raise ToolError(f"Can't get to the front of {item.id}: {blockers(world, [best], (item.id,))}.")
    spot = path[-1] if path else world.origin
    away, ahead = gap(spot), glass(spot)

    def unseen(other):
        """Is it on the same wall, or right against it? A mirror doesn't show that, and here its back would be in the way."""
        return other.wall == item.wall or (min(map(gap, other.corners())) < 0.05 and not other.spec.light and not other.spec.flat
                                           and not world.children(other.id))
    view = {"name": item.id, "mirror": True, "eye": [round(v, 3) for v in (spot[0] + 2 * nx * away, spot[1] + 2 * ny * away, EYES)],
            "heading": item.heading, "pitch": 0, "far": round(2 * away, 2), "near": round(away + 0.01, 3),
            "hide": [i.id for i in world.items.values() if unseen(i)],
            "result": f"Looked into {item.id}."}

    def look():
        world.looking, world.gesture = view, {"kind": "look", "at": [round(v, 3) for v in (*ahead, EYES)]}
    world.begin(walk(world, path, bearing(spot, ahead)) + [("do", look), ("wait", 0.8)])
    return lambda: view["result"]


def wait(world, seconds=3):
    """Stay as it is for a while."""
    if not is_number(seconds):
        raise ToolError("seconds must be a number from 1 to 30.")
    seconds = max(1.0, min(30.0, float(seconds)))
    world.begin([("wait", seconds)])
    return lambda: f"Waited {seconds:g} seconds."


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


TOOLS = {f.__name__: f for f in (move, conjure_object, modify_object, remove_object, use_object, create_object, redesign_object,
                                    paint_surface, paint_mural, remove_paint, look_at, wait)}
# Not offered to the model as they are.
TEST_COMMANDS = {f.__name__: f for f in (test_block, clear_test_blocks, reset, paint_canvas, paint_drawing, write_sign, build_object)}
# The end of something begun, and what the model knows it as.
FOLLOW_UPS = {"paint_canvas": "use_object", "paint_drawing": "paint_mural", "write_sign": "use_object", "build_object": "design"}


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
    if name == "paint_surface" and "art" in unknown:
        raise ToolError("paint_surface only does colours and patterns. To draw something of your own, use paint_mural. "
                        "You are asked for the drawing once you are there.")
    if "text" in unknown and name in ("conjure_object", "modify_object", "use_object"):
        raise ToolError("Leave out text. You are asked what to write once you stand at the sign, and use_object lets you reword it later.")
    if unknown:
        raise ToolError(f"{name} has no argument {', '.join(map(repr, unknown))}. It takes: {', '.join(allowed) or 'nothing'}.")
    missing = [k for k, p in allowed.items() if p.default is p.empty and args.get(k) is None]
    if missing:
        raise ToolError(f"{name} needs {' and '.join(missing)}.")
    if name not in FOLLOW_UPS:      # the brush is already in its hand, or its arm raised
        world.put_down()
    return func(world, **args)
