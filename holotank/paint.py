"""Paint: layers of colour, patterns and vector drawings on the walls, floor and ceiling.

Each surface is a flat picture seen from inside the room. On walls a position is [distance along the
wall as in the room's coordinates, height]; on the floor and ceiling it is [x, y].
"""
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from .catalogue import COLORS
from .world import HALF, HEIGHT, ToolError

WALL_NAMES = ("north", "east", "south", "west")
SURFACES = tuple(f"{w} wall" for w in WALL_NAMES) + ("floor", "ceiling")
MAX_LAYERS = 60
MAX_ART = 60_000        # characters in one drawing
MAX_SHAPES = 20_000     # after following <use> references, so a tiny file can't expand without end


@dataclass(frozen=True)
class Pattern:
    colors: tuple           # usual colours, background first
    repeat: float           # metres before it repeats, side to side


# The drawings themselves are in web/patterns.js, under the same names.
PATTERNS = {
    "stripes": Pattern(("cream", "sage"), 0.4),
    "checks": Pattern(("cream", "red"), 0.4),
    "polka_dots": Pattern(("mint", "white"), 0.5),
    "damask": Pattern(("burgundy", "gold"), 0.6),
    "floral": Pattern(("cream", "coral", "green"), 0.8),
    "wood_panelling": Pattern(("walnut",), 1.2),
    "brick": Pattern(("terracotta", "cream"), 0.92),
    "tiles": Pattern(("white", "grey"), 0.4),
    "floorboards": Pattern(("oak",), 2.4),
    "herringbone": Pattern(("oak",), 0.9),
}
PATTERN_ALIASES = {
    "stripe": "stripes", "striped": "stripes", "check": "checks", "checked": "checks", "checkerboard": "checks",
    "gingham": "checks", "dots": "polka_dots", "polka_dot": "polka_dots", "flowers": "floral", "flower": "floral",
    "wood": "wood_panelling", "wood_paneling": "wood_panelling", "panelling": "wood_panelling", "paneling": "wood_panelling",
    "bricks": "brick", "tile": "tiles", "tiled": "tiles", "boards": "floorboards", "planks": "floorboards",
    "wood_floor": "floorboards", "wooden_floor": "floorboards", "parquet": "herringbone",
}


@dataclass(frozen=True)
class Layer:
    id: str
    surface: str
    kind: str                # "color", "pattern" or "art"
    u: float                 # centre: along the wall and height, or x and y
    v: float
    w: float
    h: float
    whole: bool              # covers the surface from edge to edge
    colors: tuple = ()
    pattern: str = ""
    repeat: float = 0.0      # metres, 0 = drawn once
    art: str = ""
    title: str | None = None    # of a drawing, with what it shows
    about: str | None = None

    def covers(self, other):
        """Does this hide everything under it in the other layer's area?"""
        if self.kind == "art" or self.surface != other.surface:
            return False
        return (abs(self.u - other.u) + other.w / 2 <= self.w / 2 + 1e-6
                and abs(self.v - other.v) + other.h / 2 <= self.h / 2 + 1e-6)

    def picture(self):
        """What the browser needs: the area measured from the top left, as seen from inside the room."""
        x = {"north wall": HALF + self.u, "east wall": HALF - self.u, "south wall": HALF - self.u, "west wall": HALF + self.u,
             "floor": HALF + self.u, "ceiling": HALF + self.u}[self.surface]
        y = {"floor": HALF - self.v, "ceiling": HALF + self.v}.get(self.surface, HEIGHT - self.v)
        return {"id": self.id, "surface": self.surface, "kind": self.kind, "x": round(x - self.w / 2, 4),
                "y": round(y - self.h / 2, 4), "w": self.w, "h": self.h, "whole": self.whole, "pattern": self.pattern,
                "colors": [COLORS.get(c, c) for c in self.colors], "repeat": self.repeat, "art": self.art}

    def looks(self):
        """What is painted, in a few words."""
        if self.kind == "color":
            return f"{self.colors[0]} paint"
        if self.kind == "pattern":
            return f"{listed(self.colors)} {self.pattern.replace('_', ' ')}"
        return ("drawing" + (f' "{self.title}"' if self.title else "") + (f" ({self.about})" if self.about else "")
                + (f" repeated every {self.repeat:g} m" if self.repeat else ""))

    def describe(self):
        what = self.looks()
        if self.whole:
            return f"{what} covering the whole {self.surface}"
        return f"{what} on the {self.surface} at [{self.u:.1f}, {self.v:.1f}], {self.w:.1f} x {self.h:.1f} m".replace("-0.0", "0.0")


def listed(names):
    return " and ".join(filter(None, [", ".join(names[:-1]), names[-1]]))


def surface_size(surface):
    return (2 * HALF, HEIGHT if surface.endswith("wall") else 2 * HALF)


def surface_name(value):
    text = " ".join(str(value).lower().replace("_", " ").removeprefix("the ").split())
    if text in WALL_NAMES:
        text += " wall"
    if text == "ground":
        text = "floor"
    if text not in SURFACES:
        raise ToolError(f'There is no surface called "{value}". Surfaces: {", ".join(SURFACES)}.')
    return text


def pattern_name(value):
    name = re.sub(r"[\s-]+", "_", str(value).strip().lower())
    name = PATTERN_ALIASES.get(name, name)
    if name not in PATTERNS:
        raise ToolError(f'There is no pattern called "{value}". Patterns: {", ".join(PATTERNS)}. For anything else use paint_mural, and draw it yourself.')
    return name


# ---- checking drawings -------------------------------------------------------------

SHAPES = {"path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "use"}
ALLOWED = SHAPES | {"svg", "g", "defs", "linearGradient", "radialGradient", "stop", "clipPath", "mask", "pattern", "symbol",
                    "tspan", "style", "title", "desc"}
# Colours of ours whose names browsers don't know, so that fill="sage" works in a drawing.
OWN_COLORS = {k: v for k, v in COLORS.items() if k not in {
    "white", "grey", "black", "red", "coral", "orange", "yellow", "lime", "green", "teal", "turquoise", "blue", "navy",
    "purple", "pink", "magenta", "brown", "gold", "beige", "lavender"}}
MEASURES = {"r", "rx", "ry", "cx", "cy", "x1", "x2", "y1", "y2", "x", "y", "width", "height"}
MEASURE = re.compile(r"\s*([-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?\s*(px|pt|pc|mm|cm|in|em|ex|rem|%)?|auto|inherit)\s*", re.I)
OUTSIDE = re.compile(r"url\(\s*['\"]?\s*(?!['\"]?\s*#)|javascript:|expression\(|@|\\", re.I)


def clean_svg(text):
    """Check a drawing and strip it to plain shapes. Returns (svg, height / width, names of what was left out)."""
    if not isinstance(text, str) or "<svg" not in text:
        raise ToolError('The drawing must be an SVG, such as <svg viewBox="0 0 100 100"><circle cx="50" cy="50" r="40" fill="red"/></svg>.')
    if len(text) > MAX_ART:
        raise ToolError(f"The drawing is too long: {len(text)} characters, and the most is {MAX_ART}. Use fewer shapes.")
    text = text[text.index("<svg"):]
    if "</svg>" in text:
        text = text[:text.rindex("</svg>") + 6]
    if re.search(r"<!(DOCTYPE|ENTITY)", text, re.I):
        raise ToolError("The drawing can't contain DOCTYPE or ENTITY declarations.")
    if "xlink:" in text and "xmlns:xlink" not in text:
        text = text.replace("<svg", '<svg xmlns:xlink="http://www.w3.org/1999/xlink"', 1)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as error:
        line, column = error.position
        near = text.splitlines()[line - 1][max(0, column - 20):column + 20] if text.splitlines() else ""
        raise ToolError(f'The SVG has a mistake near "{near.strip()}" ({str(error).split(":")[0]}). '
                        "Check that every tag is closed and every attribute is in quotes.") from None
    left_out = set()
    root = _clean(root, left_out)
    if root is None or root.tag != "svg":
        raise ToolError("The drawing must start with <svg>.")
    if not any(e.tag in SHAPES for e in root.iter()):
        raise ToolError("There is nothing to draw in that SVG. Use path, rect, circle, ellipse, line, polygon or text.")
    _check_size(root)

    numbers = re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?", root.get("viewBox", ""), re.I)
    if len(numbers) != 4:
        size = [re.match(r"\s*([\d.]+)", root.get(k, "")) for k in ("width", "height")]
        if not all(size):
            raise ToolError('The svg needs a viewBox, such as <svg viewBox="0 0 100 100">.')
        numbers = ["0", "0", size[0][1], size[1][1]]
    try:
        box = [float(n) for n in numbers]
    except ValueError:
        box = [0, 0, 0, 0]
    if not (all(map(math.isfinite, box)) and box[2] > 0 and box[3] > 0):
        raise ToolError("The viewBox needs a width and height above 0.")
    for name in ("width", "height", "preserveAspectRatio", "x", "y", "viewBox"):
        root.attrib.pop(name, None)
    keep = dict(root.attrib)
    root.attrib.clear()
    root.attrib.update({"xmlns": "http://www.w3.org/2000/svg", "viewBox": " ".join(f"{n:g}" for n in box), **keep})
    return ET.tostring(root, encoding="unicode"), box[3] / box[2], sorted(left_out)


def _clean(element, left_out, depth=0):
    if not isinstance(element.tag, str):
        return None
    tag = element.tag.rsplit("}", 1)[-1]
    if tag not in ALLOWED:
        left_out.add(tag)
        return None
    if depth > 60:
        raise ToolError("The drawing has too many groups inside each other.")
    if tag == "style" and OUTSIDE.search(element.text or ""):
        left_out.add("style")
        return None
    clean = ET.Element(tag)
    clean.text, clean.tail = element.text, element.tail
    for name, value in element.attrib.items():
        plain = name.rsplit("}", 1)[-1]
        if name.startswith("{") and plain != "href":
            continue
        if plain.lower().startswith("on") or OUTSIDE.search(value) or (plain == "href" and not value.startswith("#")):
            left_out.add(plain)
            continue
        if tag in ("circle", "ellipse", "rect", "line") and plain in MEASURES and not MEASURE.fullmatch(value):
            # A browser would leave the shape out without a word.
            raise ToolError(f'A {tag} in the SVG has {plain}="{value[:40]}", which isn\'t a number. Check the quotes around it.')
        if plain in ("fill", "stroke", "stop-color", "color"):
            value = OWN_COLORS.get(value.strip().lower().replace("_", " "), value)
        clean.set(plain, value)
    if tag == "rect":       # without these it would be invisible, and models forget them
        for side in ("width", "height"):
            clean.set(side, clean.get(side, "100%"))
    for child in element:
        child = _clean(child, left_out, depth + 1)
        if child is not None:
            clean.append(child)
    return clean


def _check_size(root):
    """Count shapes with every <use> followed, refusing loops and endless expansion."""
    by_id = {e.get("id"): e for e in root.iter() if e.get("id")}
    known, busy = {}, set()

    def count(e):
        if e in known:
            return known[e]
        if e in busy:
            raise ToolError("The drawing has a <use> that refers back to itself.")
        if len(busy) > 200:
            raise ToolError("The drawing has too many <use> references leading on to each other.")
        busy.add(e)
        total = 1 + sum(count(c) for c in e)
        if e.tag == "use" and e.get("href", "#")[1:] in by_id:
            total += count(by_id[e.get("href")[1:]])
        busy.discard(e)
        known[e] = total
        return total
    if count(root) > MAX_SHAPES:
        raise ToolError("The drawing has too many shapes. Simplify it.")
