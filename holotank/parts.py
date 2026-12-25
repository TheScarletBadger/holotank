"""What the robot created before it could write code: lists of parts, each attached to another in plain words, turned into shapes
with positions. web/creation.js melts the shapes together and draws them. Newer creations are code, see web/model.js.

Shapes are in centimetres, as you look at the front of the creation: x to the right, y up and z towards you.
"""
import math
import re

from .catalogue import COLORS
from .world import ToolError

SIZES = ("width", "height", "depth", "length", "thick", "tip")
THINNEST = 0.012        # of the longest side. Anything thinner would fall between the browser's sampling points
WIDEST = 1.25           # how wide or deep a creation may be, compared to the height that was asked for

DIRECTIONS = {name: way for way, names in {
    (0, 1, 0): "top up upper upward upwards above over", (0, -1, 0): "bottom down lower downward downwards below under underneath",
    (0, 0, 1): "front forward forwards ahead", (0, 0, -1): "back backward backwards rear behind",
    (-1, 0, 0): "left", (1, 0, 0): "right"}.items() for name in names.split()}
TIP, MIDDLE, START = {"tip", "end"}, {"middle", "halfway", "centre", "center"}, {"start", "base", "root"}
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


def words(text):
    return re.findall(r"[a-z]+", str(text or "").lower())


def way(text):
    """The direction some words mean, not yet made one long. (0, 0, 0) if they mean none."""
    found = {DIRECTIONS[w] for w in words(text) if w in DIRECTIONS}
    return tuple(float(sum(axis)) for axis in zip(*found)) if found else (0.0, 0.0, 0.0)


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
    """Every shape of a creation, those that others are attached to first, and the box around them all."""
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


def scale_for(size, height):
    """What to multiply a size by to make something about this high, or a little lower if it is wide."""
    w, h, d = size
    return min(height / h, height * WIDEST / max(w, d))
