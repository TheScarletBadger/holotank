"""Sculptures: lists of parts, each attached to another in plain words, turned into shapes with positions.

Language models are poor at working out coordinates but good at saying that an ear goes on the top left of a head. So they
say that, and the geometry is done here. web/sculpt.js melts the shapes together and draws them.

Shapes are in centimetres, as you look at the front of the sculpture: x to the right, y up and z towards you.
"""
import json
import math
import re

from .catalogue import COLORS
from .world import ToolError

SHAPES = ("ball", "block", "limb", "flat")
SIZES = ("width", "height", "depth", "length", "thick", "tip")
MAX_PARTS = 40
LARGEST = 400.0         # cm, for one part. The whole sculpture is scaled to fit afterwards
THINNEST = 0.012        # of the longest side. Anything thinner would fall between the browser's sampling points
WIDEST = 1.25           # how wide or deep a sculpture may be, compared to the height that was asked for

ALIASES = {"sphere": "ball", "egg": "ball", "ellipsoid": "ball", "oval": "ball", "round": "ball",
           "box": "block", "cube": "block", "cuboid": "block", "slab": "block",
           "rod": "limb", "cylinder": "limb", "cone": "limb", "tube": "limb", "capsule": "limb", "stick": "limb", "pole": "limb",
           "leaf": "flat", "wing": "flat", "fin": "flat", "plate": "flat", "disc": "flat", "disk": "flat", "petal": "flat"}
DIRECTIONS = {name: way for way, names in {
    (0, 1, 0): "top up upper upward upwards above over", (0, -1, 0): "bottom down lower downward downwards below under underneath",
    (0, 0, 1): "front forward forwards ahead", (0, 0, -1): "back backward backwards rear behind",
    (-1, 0, 0): "left", (1, 0, 0): "right"}.items() for name in names.split()}
TIP, MIDDLE, START = {"tip", "end"}, {"middle", "halfway", "centre", "center"}, {"start", "base", "root"}
NOWHERE = {"", "none", "null", "nothing", "ground", "floor", "n/a"}
INSET = 0.74            # how far towards the edges of a block "front left" is


# ---- small sums ------------------------------------------------------------------------


def add(a, b, k=1.0):
    return tuple(p + q * k for p, q in zip(a, b))


def dot(a, b):
    return sum(p * q for p, q in zip(a, b))


def times(a, b):
    return tuple(p * q for p, q in zip(a, b))


def unit(v, otherwise=(0.0, 1.0, 0.0)):
    size = math.sqrt(dot(v, v))
    return tuple(p / size for p in v) if size > 1e-6 else otherwise


def number(value):
    """A size above zero, or None. Models put 0 where a size doesn't apply."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return min(max(value, 0.5), LARGEST) if math.isfinite(value) and value > 0 else None


def words(text):
    return re.findall(r"[a-z]+", str(text or "").lower())


def way(text):
    """The direction some words mean, not yet made one long. (0, 0, 0) if they mean none."""
    found = {DIRECTIONS[w] for w in words(text) if w in DIRECTIONS}
    return tuple(float(sum(axis)) for axis in zip(*found)) if found else (0.0, 0.0, 0.0)


def key(name):
    return " ".join(re.findall(r"[a-z0-9]+", str(name or "").lower()))


def shade(value):
    """A colour as #rrggbb, from one of our names, a code, or something close, such as "dark green"."""
    text = " ".join(str(value).lower().replace("_", " ").split()).replace("gray", "grey")
    if text in COLORS:
        return COLORS[text]
    code = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6})", text)
    if code:
        return text if len(text) == 7 else "#" + "".join(c * 2 for c in code[1])
    known = next((name for name in sorted(COLORS, key=len, reverse=True) if text.endswith(name)), None)
    if known is None:
        raise ToolError(f'There is no colour called "{value}". Colours: {", ".join(COLORS)}, or a code such as "#ff8800".')
    parts = [int(COLORS[known][i:i + 2], 16) for i in (1, 3, 5)]
    if re.search("dark|deep|forest", text):
        parts = [round(p * 0.62) for p in parts]
    elif re.search("light|pale|soft", text):
        parts = [round(p + (255 - p) * 0.45) for p in parts]
    return "#" + "".join(f"{p:02x}" for p in parts)


# ---- the list of parts ---------------------------------------------------------------------


def read_parts(parts):
    """The parts as given, with only what is known about, and nothing that says nothing."""
    if isinstance(parts, str):
        try:
            parts = json.loads(parts)
        except ValueError:
            raise ToolError("parts could not be read. It must be a list of parts.") from None
    if isinstance(parts, dict):
        parts = [parts]
    if parts is None:
        return []
    if not isinstance(parts, (list, tuple)) or not all(isinstance(p, dict) for p in parts):
        raise ToolError('parts must be a list, such as [{"name": "body", "shape": "ball", "width": 40, "height": 30, "depth": 60, "color": "orange"}].')
    result = []
    for n, given in enumerate(parts, 1):
        part = {"name": " ".join(str(given.get("name") or f"part {n}").split())[:40]}
        shape = key(given.get("shape"))
        shape = ALIASES.get(shape, shape)
        if shape and shape not in SHAPES:
            raise ToolError(f'"{part["name"]}" has the shape "{given["shape"]}". Shapes: {", ".join(SHAPES)}.')
        if shape:
            part["shape"] = shape
        part |= {k: size for k in SIZES if (size := number(given.get(k)))}
        if key(given.get("on")) not in NOWHERE:
            part["on"] = " ".join(str(given["on"]).split())
        part |= {k: text for k in ("where", "points", "faces") if (text := " ".join(words(given.get(k)))) not in NOWHERE}
        if given.get("color"):
            shade(given["color"])       # complain now if there is no such colour
            part["color"] = " ".join(str(given["color"]).split())
        if given.get("mirror") is not None:
            part["mirror"] = str(given["mirror"]).lower() == "true"
        result.append(part)
    return result


def complete(parts):
    """Fill in what a list of parts leaves out, so that every part has its own name, a shape, a colour and a place to go."""
    if not parts:
        raise ToolError("There are no parts. List every part the sculpture needs.")
    if len(parts) > MAX_PARTS:
        raise ToolError(f"That is {len(parts)} parts, and the most is {MAX_PARTS}. Use mirror for pairs, or fewer parts.")
    names, result = {}, []
    for part in parts:
        name, n = part["name"], 1
        while key(name) in names:
            n += 1
            name = f"{part['name']} {n}"
        names[key(name)] = name
        result.append({**part, "name": name, "shape": part.get("shape") or ("limb" if part.get("length") else "ball")})
    main = next((p for p in result if "on" not in p), None)
    if main is None and key(result[0]["on"]) not in names:
        main = result[0]
        del main["on"]
    for part in result:
        if part is main:
            continue
        on = part.get("on", main and main["name"])
        if key(on) not in names:
            raise ToolError(f'"{part["name"]}" is attached to "{on}", but no part has that name. Parts: {", ".join(names.values())}.')
        part["on"] = names[key(on)]
    colors = {p["name"]: p.get("color") for p in result}
    ordered = [main] if main else []
    while len(ordered) < len(result):
        there = {p["name"] for p in ordered}
        ready = next((p for p in result if p["name"] not in there and p.get("on") in there), None)
        if ready is None:
            loose = [p["name"] for p in result if p["name"] not in there]
            raise ToolError(f"{' and '.join(loose[:3])} {'is' if len(loose) == 1 else 'are'} only attached to each other, not to the "
                            "rest. Leave out on for the main part, and attach every other part to one that leads back to it.")
        ordered.append(ready)
    for part in ordered:        # a part without a colour takes after the one it is on
        colors[part["name"]] = part["color"] = colors[part["name"]] or colors.get(part.get("on")) or "terracotta"
    return ordered


def change(old, sent, remove):
    """Add, change and take away parts. Returns the new list, and the names of those added, changed and removed."""
    if isinstance(remove, str):
        remove = [r for r in re.split(r"\s*,\s*", remove.strip("[] ")) if r]
    sent, there = read_parts(sent), {key(p["name"]): p for p in old}
    gone = []
    for name in remove or []:
        if key(name) not in there:
            raise ToolError(f'remove: there is no part called "{name}". Parts: {", ".join(p["name"] for p in old)}.')
        gone.append(there.pop(key(name))["name"])
    added, changed = [], []
    for part in sent:
        before = there.get(key(part["name"]))
        after = {**before, **part, "name": before["name"]} if before else part
        if after != before:
            (changed if before else added).append(after["name"])
        there[key(part["name"])] = after
    fresh = {key(p["name"]) for p in sent}
    while True:         # whatever was attached to a part that is gone goes with it
        loose = [k for k, p in there.items() if k not in fresh and key(p.get("on")) and key(p["on"]) not in there]
        if not loose:
            break
        gone += [there.pop(k)["name"] for k in loose]
    if not (added or changed or gone):
        raise ToolError("Nothing would change. Send parts to add or change, or names to remove.")
    if not there:
        raise ToolError("That would take away every part. Keep at least one, or use remove_object.")
    return complete(list(there.values())), added, changed, gone


# ---- where everything goes -----------------------------------------------------------------


def sizes(part, typical):
    """The size of a part, whichever words were used for it: (width, height, depth) or (length, thickness, tip)."""
    given = {k: part.get(k) for k in SIZES}
    width, height, depth, length, thick, tip = given.values()
    if part["shape"] in ("ball", "block"):
        if length and not width:
            width, depth = depth, length
        some = width or thick or height or depth or typical
        return width or some, height or some, depth or some
    length = length or max(height or 0, depth or 0) or (width if thick else 0) or typical
    if part["shape"] == "flat":
        return length, width or thick or length * 0.5, 0.0
    thick = thick or min((v for v in (width, depth) if v), default=length * 0.2)
    return length, thick, tip or thick * 0.7


def attach(parent, part):
    """The point on its parent where a part goes, and the way out from there."""
    said, where, points = set(words(part.get("where"))), way(part.get("where")), way(part.get("points"))
    if part.get("mirror") and not where[0] and not points[0]:
        where = add(where, (-0.6, 0, 0))        # a pair needs some space between
    if "side" in said and not where[0]:
        where = add(where, (1.0, 0, 0))
    if any(where) and not where[0] and not points[0] and parent["shape"] in ("ball", "block"):
        # "left tusk" and "right tusk", both put at the front: the names say what the places leave out
        where = add(where, (0.6 * (way(part["name"])[0] - way(parent["part"])[0]), 0, 0))
    placed = any(where) or said & (TIP | MIDDLE | START)
    if parent["shape"] in ("limb", "flat"):
        axis = unit(add(parent["b"], parent["a"], -1))
        along = dot(unit(where), axis) if any(where) else 0.0
        t = 1.0 if said & TIP or not placed else 0.0 if said & START else 0.55 if said & MIDDLE else 1.0 if along > 0.3 else 0.0 if along < -0.3 else 0.55
        spot = add(parent["a"], add(parent["b"], parent["a"], -1), t)
        side = add(where, axis, -dot(where, axis))
        if dot(side, side) > 0.01 and (t < 1 or not said & TIP):
            thick = parent["w"] if parent["shape"] == "flat" else parent["r"][0] + (parent["r"][1] - parent["r"][0]) * t
            spot = add(spot, unit(side), thick * 0.7)
        return spot, unit(where, axis)
    if not placed:
        where = points if any(points) else (0.0, 1.0, 0.0)
    elif not any(where):
        return parent["c"], unit(points)        # "middle"
    out = unit(where)
    if parent["shape"] == "ball":
        return add(parent["c"], times(out, parent["h"])), out
    several = sum(1 for v in where if v) > 1
    reach = tuple(v * (0.95 if i == 1 and several else INSET if several else 1.0) for i, v in enumerate(where))
    return add(parent["c"], times(reach, parent["h"])), out


def across(part, heading):
    """Which way the width of a flat part runs, from the way its broad side faces."""
    faces = way(part.get("faces"))
    if not any(faces) and "side" in words(part.get("faces")):
        faces = (1.0, 0.0, 0.0)
    if not any(faces) and {"ear", "ears"} & set(words(part["name"])):
        faces = (0.0, 0.0, 1.0)
    wide = (faces[1] * heading[2] - faces[2] * heading[1], faces[2] * heading[0] - faces[0] * heading[2],
            faces[0] * heading[1] - faces[1] * heading[0])
    if dot(wide, wide) < 0.05:      # nothing said, or it can't face the way it points: level if it points sideways, like a wing
        wide = (0.0, 0.0, 1.0) if abs(heading[0]) > 0.3 else (1.0, 0.0, 0.0)
        wide = add(wide, heading, -dot(wide, heading))
    return unit(wide)


def build(parts):
    """Every shape of a sculpture, those that others are attached to first, and the box around them all."""
    placed, shapes = {}, []
    for part in parts:
        parent = placed.get(part.get("on"))
        typical = 30.0 if parent is None else parent["size"] * 0.4
        at, out = ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0)) if parent is None else attach(parent, part)
        a, b, c = sizes(part, typical)
        shape = {"part": part["name"], "on": part.get("on"), "shape": part["shape"], "color": shade(part["color"]), "at": at, "size": max(a, b, c)}
        if part["shape"] in ("ball", "block"):
            half = (a / 2, b / 2, c / 2)
            middle = at if parent is None else add(at, out, dot(tuple(map(abs, out)), half) * 0.6)
            shape |= {"c": middle, "h": half}
        else:
            points = way(part.get("points"))
            heading = unit(points, out)
            start = add(at, heading, -min(b / 2, a * 0.15))
            shape |= {"a": start, "b": add(at, heading, a)}
            if part["shape"] == "limb":
                shape["r"] = (b / 2, c / 2)
            else:
                shape |= {"w": b / 2, "r": (b * 0.09, b * 0.09), "wide": across(part, heading)}
        twin = part.get("mirror") or parent is not None and parent["twin"]
        placed[part["name"]] = shape | {"twin": twin}
        shapes.append(shape)
        if twin:
            other = mirrored(shape)
            if other != shape:
                shapes.append(other)
    low, high = zip(*map(reach, shapes))
    low, high = [min(v) for v in zip(*low)], [max(v) for v in zip(*high)]
    thin = max(h - l for l, h in zip(low, high)) * THINNEST
    for shape in shapes:
        del shape["size"]
        for name in ("h", "r"):
            if name in shape:
                shape[name] = tuple(max(v, thin) for v in shape[name])
    return {"box": [round(v, 2) for v in (*low, *high)],
            "shapes": [{k: [round(x, 3) for x in v] if isinstance(v, tuple) else round(v, 3) if isinstance(v, float) else v
                        for k, v in shape.items()} for shape in shapes]}


def mirrored(shape):
    return shape | {k: (-shape[k][0], *shape[k][1:]) for k in ("at", "a", "b", "c", "wide") if k in shape}


def reach(shape):
    """The lowest and highest corner of the box around one shape."""
    if "c" in shape:
        return add(shape["c"], shape["h"], -1), add(shape["c"], shape["h"])
    a, b = shape["a"], shape["b"]
    if shape["shape"] == "limb":
        (r, s) = shape["r"]
        return tuple(min(p - r, q - s) for p, q in zip(a, b)), tuple(max(p + r, q + s) for p, q in zip(a, b))
    along, wide = add(b, a, -1), shape["wide"]
    n = unit((along[1] * wide[2] - along[2] * wide[1], along[2] * wide[0] - along[0] * wide[2], along[0] * wide[1] - along[1] * wide[0]))
    half = tuple(math.sqrt((l / 2) ** 2 + (w * shape["w"]) ** 2 + (t * shape["r"][0]) ** 2) for l, w, t in zip(along, wide, n))
    middle = add(a, along, 0.5)
    return add(middle, half, -1), add(middle, half)


def dimensions(form):
    """Width, depth and height in centimetres."""
    x, y, z, right, top, front = form["box"]
    return right - x, front - z, top - y


def scale_for(form, height):
    """Metres per centimetre for a sculpture about this high, or a little lower if it is wide."""
    w, d, h = dimensions(form)
    return min(height / h, height * WIDEST / max(w, d))
