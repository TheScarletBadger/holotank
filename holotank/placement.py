"""Working out where an object goes, from descriptions such as "north wall" or "left of table_1"."""
import math
import re
from dataclasses import replace

from .catalogue import ALIASES, SPECS, label
from .world import COMPASS, HALF, HEIGHT, RADIUS, WALLS, ToolError, angle_diff, bearing, modern, point

TOUCH = 0.02       # gap left between furniture and a wall
BESIDE = 0.1       # gap between neighbours
TUCKED = 0.05      # gap between a chair and its table
NUDGE = 1.0        # how far from the chosen spot something may end up when it doesn't quite fit
LEGROOM = 0.75     # gap in front of a sofa, so the robot can get in
CORNERS = {"north-east": ("north", "east"), "north-west": ("north", "west"),
           "south-east": ("south", "east"), "south-west": ("south", "west")}
SIDES = {"left of": (1, 0), "right of": (-1, 0), "in front of": (0, 1), "behind": (0, -1)}  # in the object's own (u, v)
RELATION = re.compile(r"(?:to the |on the |directly |just |right )?(on top of|on|under|underneath|below|beneath|above|over|left of|right of|"
                      r"in front of|behind|next to|beside|near|by|against|at) (?:the )?(.+)")
NEARBY = sorted(((i, j) for i in range(-30, 31) for j in range(-30, 31) if i * i + j * j <= 900),
                key=lambda c: c[0] ** 2 + c[1] ** 2)
SLIDE = [s * k / 10 for k in range(0, 100) for s in ((1, -1) if k else (1,))]


def is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def as_point(value, name):
    if not (isinstance(value, (list, tuple)) and len(value) == 2 and all(map(is_number, value))):
        raise ToolError(f"{name} must be [x, y] in metres, such as [3, -2].")
    if any(abs(v) > HALF for v in value):
        raise ToolError(f"{name} {point(value)} is outside the room. x and y must be between -5 and 5.")
    return float(value[0]), float(value[1])


def as_name(value):
    text = " ".join(value.lower().split())
    return re.sub(r"\b(north|south|east|west)_wall\b", r"\1 wall", text)


def wall_name(value):
    match = re.fullmatch(r"(?:the )?(north|south|east|west) wall", as_name(value))
    return match and match[1]


def corner_name(value):
    match = re.fullmatch(r"(?:the )?(north|south)[- _]?(east|west) corner", as_name(value))
    return match and f"{match[1]}-{match[2]}"


def corner_point(corner, reach):
    (_, ny), (nx, _) = (WALLS[w] for w in CORNERS[corner])
    return nx * reach, ny * reach


def as_kind(value):
    name = re.sub(r"[\s-]+", "_", str(value).strip().lower())
    return ALIASES.get(name, name)


def find_item(world, value, name):
    """An object by id, or by type when there is only one of them."""
    if not isinstance(value, str):
        raise ToolError(f'{name} must be an object id, such as "table_1".')
    text = as_name(value).removeprefix("the ")
    key = re.sub(r"[\s-]+", "_", text)
    key = key if key in world.items else modern(key)
    if key in world.items:
        return world.items[key]
    alike = [i for i in world.items.values() if i.kind == as_kind(text)]
    if len(alike) == 1:
        return alike[0]
    if alike:
        raise ToolError(f'{name}: which one? There are {", ".join(i.id for i in alike)}.')
    raise ToolError(f'{name}: there is nothing called "{value}". Objects in the room: {", ".join(world.items) or "none"}.')


def find_layer(world, value):
    """A layer of paint by id, or by name when there is only one like it. None if there isn't one."""
    key = re.sub(r"[\s-]+", "_", as_name(value).removeprefix("the "))
    alike = [layer for layer in world.paint.values() if re.sub(r"_\d+$", "", layer.id) == key]
    return world.paint.get(key) or (alike[0] if len(alike) == 1 and key not in world.items else None)


def heading_to(world, face, origin, name="face"):
    """The heading meant by a direction, wall, object, point or number of degrees. None if it is right here."""
    if is_number(face):
        return float(face) % 360
    if isinstance(face, str):
        direction = re.sub(r"^(north|south)[ _-]?(east|west)$", r"\1-\2", as_name(face))
        if direction in COMPASS:
            return COMPASS.index(direction) * 45.0
        wall = wall_name(face)
        if wall:
            return COMPASS.index(wall) * 45.0
        corner = corner_name(face)
        if corner:
            return bearing(origin, corner_point(corner, HALF))
        target = find_item(world, face, name).pos
    else:
        target = as_point(face, name)
    return None if math.dist(origin, target) < 0.02 else bearing(origin, target)


# ---- does it fit? --------------------------------------------------------------


def problem(world, item, skip=(), parent=None):
    """Why an item can't be where it is, or None if it can."""
    if any(abs(c) > HALF + 1e-6 for corner in item.corners() for c in corner):
        return "it would stick out of the room"
    if item.z + item.h > HEIGHT + 1e-6 or item.z < -1e-6:
        return "it would go through the ceiling" if item.z > 0 else "it would go through the floor"
    if item.on:
        parent = parent or world.items[item.on]
        if any(abs(u) > parent.w / 2 + 0.01 or abs(v) > parent.d / 2 + 0.01
               for u, v in (parent.local(*c) for c in item.corners())):
            return f"it is too big to stand on {parent.id}"
        if not item.small:
            return f"it is too tall to stand on {parent.id}"
    if item.kind == "spotlight":
        return None
    clashes = [o.id for o in world.items.values()
               if o.id != item.id and o.id not in skip and o.id != item.on and o.on != item.id
               and o.kind != "spotlight" and o.spec.flat == item.spec.flat
               and item.z < o.z + o.h - 0.002 and o.z < item.z + item.h - 0.002 and item.overlaps(o)]
    if clashes:
        return f"{' and '.join(clashes[:2])} {'is' if len(clashes) == 1 else 'are'} in the way"
    return None


def nearest_fit(world, item, skip=(), reach=3.0):
    """The closest position to where the item is now that works, or None."""
    if item.on:
        return None
    if item.wall:
        nx, ny = WALLS[item.wall]
        options = (replace(item, x=item.x + abs(ny) * s, y=item.y + abs(nx) * s) for s in SLIDE)
    else:
        x, y = round(item.x, 1), round(item.y, 1)
        options = (replace(item, x=x + i / 10, y=y + j / 10) for i, j in NEARBY if math.hypot(i, j) / 10 <= reach)
    return next((o for o in options if problem(world, o, skip) is None), None)


# ---- where should it go? ---------------------------------------------------------


def against_wall(item, wall, along=None):
    """Options for an item with its back to a wall, best first."""
    nx, ny = WALLS[wall]
    heading = (COMPASS.index(wall) * 45.0 + 180) % 360
    hung = item.spec.wall
    extra = {"wall": wall if hung else None, "on": None, "z": item.spec.hang - item.h / 2 if hung else 0.0}
    start = along or 0.0

    def option(shift):
        def place(h):
            out = HALF - replace(item, heading=h).extent(nx, ny) - (0 if hung else TOUCH)
            return (nx * out + abs(ny) * (start + shift), ny * out + abs(nx) * (start + shift))
        return place, heading, extra
    return [option(s) for s in SLIDE]


def nearest_wall(pos):
    return min(WALLS, key=lambda w: HALF - pos[0] * WALLS[w][0] - pos[1] * WALLS[w][1])


def on_surface(item, parent):
    """Options on top of a table or similar (or a rug, which just means the floor there)."""
    flat = parent.spec.flat
    extra = {"on": None if flat else parent.id, "z": 0.0 if flat else parent.z + parent.h, "wall": None}
    nu, nv = int(parent.w * 5), int(parent.d * 5)
    grid = sorted(((i / 10, j / 10) for i in range(-nu, nu + 1) for j in range(-nv, nv + 1)), key=lambda c: math.hypot(*c))
    return [((lambda h, c=c: parent.world(*c)), parent.heading, extra) for c in grid]


def beside(item, ref, side):
    """Options along one side of another object. Seats turn to face tables; other things match its direction."""
    u, v = SIDES[side]
    ax, ay = ref.world(u, v)[0] - ref.x, ref.world(u, v)[1] - ref.y
    seat_at_table = item.spec.seat and ref.spec.surface
    heading = bearing((ax, ay), (0, 0)) if seat_at_table else ref.heading
    if seat_at_table:
        gap = TUCKED if item.spec.side_entry else LEGROOM
    elif side == "in front of" and ref.spec.seat and not item.spec.flat:
        gap = LEGROOM
    else:
        gap = BESIDE
    span = (ref.d if u else ref.w) / 2

    def option(shift):
        def place(h):
            out = ref.extent(ax, ay) + gap + replace(item, heading=h).extent(ax, ay)
            return ref.x + ax * out - ay * shift, ref.y + ay * out + ax * shift
        return place, heading, {"on": None, "z": 0.0, "wall": None}
    return [option(s) for s in SLIDE if abs(s) <= span]


def near_paint(item, layer, relation):
    """Options for standing under, or hanging or standing next to, something painted on a wall."""
    if not layer.surface.endswith("wall"):
        raise ToolError(f"{layer.id} is on the {layer.surface}. Use [x, y] instead.")
    wall = layer.surface.split()[0]
    if relation in ("next to", "beside", "left of", "right of"):
        aside = layer.w / 2 + item.w / 2 + BESIDE
        left = -1 if wall in ("north", "west") else 1   # which way is left, looking at the wall
        sides = {"left of": [left], "right of": [-left]}.get(relation, [left, -left])
        return [against_wall(item, wall, layer.u + side * aside)[0] for side in sides]
    if item.spec.wall:
        raise ToolError(f'Hang it next to {layer.id} instead, with at="next to {layer.id}".')
    return against_wall(item, wall, layer.u)


def options_for(world, item, at):
    """Turn `at` into a list of (position given heading, usual heading, other fields), best first."""
    spec = item.spec
    floor = {"on": None, "z": 0.0, "wall": None}
    if at is None:
        if spec.wall:
            return against_wall(item, nearest_wall(world.pos))
        a = math.radians(world.heading)
        ahead = RADIUS + 0.3 + max(item.w, item.d) / 2
        spot = (world.x + math.sin(a) * ahead, world.y + math.cos(a) * ahead)
        start = replace(item, x=max(-4, min(4, spot[0])), y=max(-4, min(4, spot[1])), heading=(world.heading + 180) % 360)
        found = nearest_fit(world, start) or start
        return [(lambda h: found.pos, start.heading, floor)]
    if not isinstance(at, str):
        spot = as_point(at, "at")
        if not spec.wall:
            return [(lambda h: spot, item.heading, floor)]
        wall = nearest_wall(spot)
        nx, ny = WALLS[wall]
        if HALF - spot[0] * nx - spot[1] * ny > 1:
            raise ToolError(f'A {label(item.kind)} hangs on a wall. Use at="north wall", at="above sofa_1", or a point beside a wall.')
        return against_wall(item, wall, spot[0] if ny else spot[1])[:1]

    text, relation = as_name(at), ""
    match = RELATION.fullmatch(text)
    if match:
        relation, text = match[1], match[2]
    wall, corner = wall_name(text), corner_name(text)
    if wall and relation in ("", "on", "at", "by", "near", "against", "next to", "beside"):
        return against_wall(item, wall)
    if corner:
        if spec.wall:
            raise ToolError(f'A {label(item.kind)} hangs on a wall. Use a wall name, such as at="{corner.split("-")[0]} wall".')
        first, second = CORNERS[corner]

        def place(h):
            turned = replace(item, heading=h)
            sx, sy = WALLS[second][0], WALLS[first][1]
            return sx * (HALF - TOUCH - turned.extent(1, 0)), sy * (HALF - TOUCH - turned.extent(0, 1))
        return [(place, (COMPASS.index(first) * 45.0 + 180) % 360, floor)]
    if text in ("centre", "center", "middle", "centre of the room", "center of the room", "middle of the room", "room centre", "room center"):
        if spec.wall:
            raise ToolError(f'A {label(item.kind)} hangs on a wall. Use at="north wall" or similar.')
        return [(lambda h: (0.0, 0.0), item.heading, floor)]
    if not relation:
        raise ToolError(f'at: could not understand "{at}". Use [x, y], "north wall", "north-east corner", "centre", '
                        '"on table_1", "under table_1", "above sofa_1", or "left of", "right of", "in front of", '
                        '"behind" or "next to" an object.')

    if relation in ("underneath", "below", "beneath"):
        relation = "under"
    layer = find_layer(world, text)
    if layer:
        return near_paint(item, layer, relation)
    ref = find_item(world, text, "at")
    if ref.id == item.id or ref.on == item.id:
        raise ToolError(f"at: {item.id} can't be placed relative to itself or to something standing on it.")
    if spec.wall:
        if relation not in ("above", "over", "behind"):
            raise ToolError(f'A {label(item.kind)} hangs on a wall. Use at="north wall" or at="above {ref.id}".')
        wall = ref.wall or nearest_wall(ref.pos)
        return [o for o in against_wall(item, wall, ref.x if WALLS[wall][1] else ref.y)][:21]
    if relation in ("on", "on top of"):
        if spec.flat:
            raise ToolError(f'A {label(item.kind)} lies on the floor. Use [x, y] or "under {ref.id}".')
        if ref.spec.flat:
            return on_surface(item, ref)
        if not (ref.spec.surface and item.small):
            small = ", ".join([*(label(k) for k, s in SPECS.items() if s.small), "small creations"])
            tops = ", ".join(label(k) for k, s in SPECS.items() if s.surface)
            raise ToolError(f"A {label(item.kind)} can't stand on {ref.id}. Things that can stand on others: {small}. "
                            f"Things they can stand on: {tops}.")
        return on_surface(item, ref)
    if relation == "under":
        if not spec.flat:
            raise ToolError("Only a rug can go under something.")
        return [(lambda h: ref.pos, ref.heading, floor)]
    if relation in ("above", "over"):
        raise ToolError(f'Only things that hang on walls can go above {ref.id}. Did you mean "on {ref.id}"?')
    base = world.items[ref.on] if ref.on else ref
    if base.id == item.id:
        raise ToolError(f"at: {item.id} can't be placed relative to something standing on it.")
    if relation in SIDES:
        return beside(item, base, relation)
    rows = [beside(item, base, side) for side in SIDES]
    return [o for group in zip(*(r + [None] * (max(map(len, rows)) - len(r)) for r in rows)) for o in group if o]


def on_the_wall(world, item, facing, notes):
    """Something on a wall always faces into the room. Say so if it was meant to face another way."""
    if facing is not None:
        try:
            wanted = heading_to(world, facing, item.pos, "facing")
        except ToolError:
            wanted = None
        if wanted is None or abs(angle_diff(wanted, item.heading)) > 60:
            notes.append(f"A {label(item.kind)} always faces into the room, so facing was ignored.")
    return item


def place(world, item, at, facing, skip, notes):
    """Settle where an item goes. Returns the placed Item, or raises ToolError saying why it won't fit.
    A spot that nearly works is swapped for the nearest one that does, and `notes` says so."""
    first = meant = None
    if item.spec.wall:
        facing, meant = None, facing
    for position, usual, extra in options_for(world, item, at):
        heading = usual
        if facing is not None:
            turned = heading_to(world, facing, position(usual), "facing")
            heading = usual if turned is None else turned
        x, y = position(heading)
        placed = replace(item, x=round(x, 4), y=round(y, 4), heading=round(heading, 2) % 360, **extra)
        reason = problem(world, placed, skip)
        if reason is None:
            return on_the_wall(world, placed, meant, notes)
        first = first or (placed, reason)
    placed, reason = first
    better = nearest_fit(world, placed, skip)
    if better and math.dist(better.pos, placed.pos) <= NUDGE + 1e-6:
        notes.append(f"Placed it {math.dist(better.pos, placed.pos):.1f} m from {point(placed.pos)}, because {reason} there.")
        return on_the_wall(world, better, meant, notes)
    hint = f" The nearest spot that works is {point(better.pos)}." if better else " There is no free spot near there."
    raise ToolError(f"It doesn't fit: {reason}." + (hint if not placed.on else ""))
