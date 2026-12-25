"""The room and everything in it. This is the only source of truth; the browser just draws it.

Coordinates are metres with [0, 0] at the room centre: x runs west to east, y runs south to north.
Headings are compass degrees: 0 = north, 90 = east. An object's heading is the way its front faces.
"""
import heapq
import json
import math
import re
import zlib
from dataclasses import asdict, dataclass, replace

from .catalogue import COLORS, MADE, READY_MADE, SMALL, SPECS, label, spec_of
from .poems import POEMS, pick

HALF = 5.0
HEIGHT = 4.0
RADIUS = 0.35            # clearance the robot needs around its centre
LIMIT = HALF - RADIUS    # furthest the robot's centre can get from the room centre
WALL_GAP = 0.25          # space left in front of the robot when it walks up to something

MAX_SPEED = 0.9          # m/s
ACCEL = 1.8              # m/s^2
MAX_TURN = 170.0         # deg/s
TURN_ACCEL = 700.0       # deg/s^2

CELL = 0.1
CELLS = int(LIMIT / CELL + 1e-6)
ALL_CELLS = frozenset((i, j) for i in range(-CELLS, CELLS + 1) for j in range(-CELLS, CELLS + 1))
COMPASS = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"]
RELATIVE = ["ahead", "ahead-right", "right", "behind-right", "behind", "behind-left", "left", "ahead-left"]
# What rooms and logs from older versions call things.
OLD_KINDS = {"shelf": "bookcase", "sculpture": "creation"}
NEW_TOOLS = {"create_sculpture": "create_object", "modify_sculpture": "redesign_object", "shape_sculpture": "build_object"}
OLD_WORDS = re.compile(rf"(?:\b|(?<=\\n))(?:sculpture_(\d+)|({'|'.join(NEW_TOOLS)}))\b")      # also after a line break in JSON
WALLS = {"north": (0, 1), "east": (1, 0), "south": (0, -1), "west": (-1, 0)}


class ToolError(Exception):
    """A command that cannot be carried out. The message is written for the model to act on."""


@dataclass(frozen=True)
class Item:
    """Something in the room. Never edited in place: changes make a new Item with the same id."""
    id: str
    kind: str
    x: float
    y: float
    w: float
    d: float
    h: float
    heading: float = 0.0
    z: float = 0.0            # height of its underside
    color: str = "slate"
    on: str | None = None     # id of the thing it stands on
    wall: str | None = None   # the wall it hangs on
    lit: bool = False
    tx: float = 0.0           # spotlights only: where the beam lands
    ty: float = 0.0
    poem: str | None = None   # books only: the poem inside, as "title by author"
    picture: str | None = None    # a drawing as SVG, or in picture frames also a ready-made picture or a pattern's name
    title: str | None = None
    about: str | None = None      # canvases and creations only: what the robot says it shows
    text: str | None = None       # signs only: what is written on it
    code: str | None = None       # creations only: the code that builds it, which a browser page carries out (see web/model.js)
    code_size: list | None = None     # its width, height and depth in the units of that code
    parts: list | None = None     # creations from before they were made in code: see holotank/parts.py

    @property
    def spec(self):
        return spec_of(self.kind)

    @property
    def solid(self):
        """Does the robot have to walk around it?"""
        return not (self.spec.flat or self.on or self.wall or self.kind == "spotlight")

    @property
    def designed(self):
        """Is it a creation that is more than an empty grid?"""
        return bool(self.code or self.parts)

    @property
    def small(self):
        """Can it stand on a table?"""
        return self.spec.small or self.kind == "creation" and self.h <= SMALL + 1e-6

    @property
    def drawn(self):
        """Does it show a drawing of the robot's own?"""
        return bool(self.picture) and self.picture.startswith("<svg")

    @property
    def pos(self):
        return (self.x, self.y)

    @property
    def radius(self):
        return math.hypot(self.w, self.d) / 2

    def local(self, x, y):
        """World to object space: u along its width, v towards its front."""
        a = math.radians(self.heading)
        s, c = math.sin(a), math.cos(a)
        dx, dy = x - self.x, y - self.y
        return dx * c - dy * s, dx * s + dy * c

    def world(self, u, v):
        a = math.radians(self.heading)
        s, c = math.sin(a), math.cos(a)
        return self.x + u * c + v * s, self.y - u * s + v * c

    def corners(self):
        return [self.world(u * self.w / 2, v * self.d / 2) for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1))]

    def extent(self, nx, ny):
        """Half its size measured along a direction."""
        a = math.radians(self.heading)
        return (abs(math.cos(a) * nx - math.sin(a) * ny) * self.w
                + abs(math.sin(a) * nx + math.cos(a) * ny) * self.d) / 2

    def contains(self, x, y, margin=0.0):
        u, v = self.local(x, y)
        return abs(u) < self.w / 2 + margin and abs(v) < self.d / 2 + margin

    def crosses(self, a, b, margin=0.0):
        """Does the segment a-b pass through it, grown by margin?"""
        a, b = self.local(*a), self.local(*b)
        t0, t1 = 0.0, 1.0
        for p, q, half in ((a[0], b[0], self.w / 2 + margin), (a[1], b[1], self.d / 2 + margin)):
            delta = q - p
            if abs(delta) < 1e-9:
                if abs(p) >= half:
                    return False
                continue
            enter, leave = sorted(((-half - p) / delta, (half - p) / delta))
            t0, t1 = max(t0, enter), min(t1, leave)
            if t0 >= t1 - 1e-9:
                return False
        return True

    def overlaps(self, other, slack=0.002):
        """Do two footprints overlap? (Separating axis test on both rectangles' sides.)"""
        dx, dy = other.x - self.x, other.y - self.y
        if math.hypot(dx, dy) >= self.radius + other.radius:
            return False
        for heading in (self.heading, self.heading + 90, other.heading, other.heading + 90):
            nx, ny = math.sin(math.radians(heading)), math.cos(math.radians(heading))
            if abs(dx * nx + dy * ny) >= self.extent(nx, ny) + other.extent(nx, ny) - slack:
                return False
        return True

    def distance(self, other):
        """Gap between two footprints, 0 if they overlap."""
        if self.overlaps(other):
            return 0.0
        return min(_to_edges(p, b.corners()) for a, b in ((self, other), (other, self)) for p in a.corners())


def _to_edges(p, corners):
    best = math.inf
    for a, b in zip(corners, corners[1:] + corners[:1]):
        ex, ey = b[0] - a[0], b[1] - a[1]
        t = max(0, min(1, ((p[0] - a[0]) * ex + (p[1] - a[1]) * ey) / (ex * ex + ey * ey or 1)))
        best = min(best, math.dist(p, (a[0] + t * ex, a[1] + t * ey)))
    return best


def bearing(a, b):
    return math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) % 360


def angle_diff(target, current):
    """Signed shortest turn in degrees, positive clockwise."""
    return (target - current + 180) % 360 - 180


def eight_way(names, degrees):
    return names[round(degrees / 45) % 8]


def fmt(value):
    return f"{value:.1f}" if abs(value) >= 0.05 else "0.0"


def point(p):
    return f"[{fmt(p[0])}, {fmt(p[1])}]"


def facing(heading):
    name = eight_way(COMPASS, heading)
    off = abs(angle_diff(heading, COMPASS.index(name) * 45))
    return name if off < 3 else f"{name} ({round(heading) % 360} degrees)"


def plain(text):
    """Text without the bits of HTML that models sometimes leave in it."""
    return re.sub(r"</?[a-z][a-z0-9]*(?:\s[^<>]*)?/?>", "", text, flags=re.I).strip()


def smooth(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


class World:
    def __init__(self):
        self.version = 0
        self.reset()

    def reset(self):
        self.x = self.y = self.heading = 0.0
        self.speed = self.turn_rate = 0.0
        self.sitting = None        # id of the seat the robot is on
        self.stand = (0.0, 0.0)    # where it will stand up to
        self.sit = 0.0             # 0 standing, 1 seated
        self.gesture = None        # {"kind", "at": [x, y, z]} while the arm is raised or it holds a book or a brush
        self.reading = None        # the poem in its hands
        self.painting = None       # id of the canvas it stands at, brush in hand
        self.mural = None          # the area of a wall, floor or ceiling it is about to draw on, as a Layer without a drawing
        self.signing = None        # id of the sign it is about to write on
        self.looking = None        # what it is looking at: {"name", "eye", "heading", "pitch", "far"}, and for a mirror {"mirror", "near", "hide"}
        self.creating = None       # id of the object it is designing
        self.read = []             # every poem read so far, the latest last
        self.queue = []            # phases of the current action, see step()
        self.items = {}
        self.counts = {}
        self.paint = {}            # layers of paint by id, the bottom one first
        self.paint_version = getattr(self, "paint_version", 0) + 1
        self.last_action = "none"
        self.changed()

    def changed(self):
        self.version += 1
        self._reach = None

    @property
    def pos(self):
        return (self.x, self.y)

    @property
    def origin(self):
        """Where the next walk starts: its feet, or the spot it stands up to."""
        return self.stand if self.sitting else self.pos

    def open_book(self, poem, gesture):
        self.reading, self.gesture = poem, gesture
        self.read = [p for p in self.read if p != poem] + [poem]

    def put_down(self):
        """Let go of a book or brush, lower the arm, or look away."""
        if self.reading or self.awaiting():
            self.reading = self.painting = self.mural = self.signing = self.looking = self.creating = self.gesture = None

    def awaiting(self):
        """What the model has to see to before the robot is done: thinking about a poem or a view, or something to paint, write or design."""
        if self.reading:
            return {"poem": POEMS[self.reading]}
        return next(({name: what} for name, what in (("canvas", self.painting), ("mural", self.mural), ("sign", self.signing),
                                                     ("creation", self.creating), ("view", self.looking)) if what), {})

    # ---- objects -----------------------------------------------------------

    def new_id(self, kind):
        self.counts[kind] = self.counts.get(kind, 0) + 1
        return f"{kind}_{self.counts[kind]}"

    def put(self, *items):
        for item in items:
            old = self.items.get(item.id)
            if item.drawn and (not old or old.picture != item.picture) or item.designed and (not old or form_key(old) != form_key(item)):
                self.paint_version += 1     # so the drawing or the shapes are sent out
            self.items[item.id] = item
        self.changed()

    def drop(self, item_id):
        self.items.pop(item_id, None)
        self.changed()

    def set_paint(self, layers):
        self.paint = {layer.id: layer for layer in layers}
        self.paint_version += 1
        self.version += 1

    def children(self, item_id):
        return [i for i in self.items.values() if i.on == item_id]

    # ---- pathfinding -------------------------------------------------------

    @property
    def solids(self):
        return [i for i in self.items.values() if i.solid]

    def is_free(self, p, margin=RADIUS):
        return (abs(p[0]) <= LIMIT + 1e-6 and abs(p[1]) <= LIMIT + 1e-6
                and not any(b.contains(*p, margin) for b in self.solids))

    def is_clear(self, a, b):
        return not any(box.crosses(a, b, RADIUS - 0.005) for box in self.solids)

    def reachable(self):
        """Every grid cell the robot can walk to, as (cost, previous cell). Cached until something changes."""
        if self._reach and self._reach[0] == self.origin:
            return self._reach[1:]
        free = set(ALL_CELLS)
        margin = RADIUS + 0.02
        for b in self.solids:
            r = b.radius + margin * 1.5
            for i in range(math.floor((b.x - r) / CELL), math.ceil((b.x + r) / CELL) + 1):
                for j in range(math.floor((b.y - r) / CELL), math.ceil((b.y + r) / CELL) + 1):
                    if (i, j) in free and b.contains(i * CELL, j * CELL, margin):
                        free.discard((i, j))
        origin = self.origin
        near = heapq.nsmallest(60, free, key=lambda c: math.dist((c[0] * CELL, c[1] * CELL), origin))
        start = next((c for c in near if self.is_clear(origin, (c[0] * CELL, c[1] * CELL))), None)
        cost, came = {}, {}
        if start is not None:
            cost[start] = 0.0
            queue = [(0.0, start)]
            while queue:
                g, cell = heapq.heappop(queue)
                if g > cost[cell]:
                    continue
                i, j = cell
                for di in (-1, 0, 1):
                    for dj in (-1, 0, 1):
                        nxt = (i + di, j + dj)
                        if nxt == cell or nxt not in free:
                            continue
                        if di and dj and not ((i + di, j) in free and (i, j + dj) in free):
                            continue
                        ng = g + (1.41421356 if di and dj else 1.0)
                        if ng < cost.get(nxt, math.inf) - 1e-9:
                            cost[nxt], came[nxt] = ng, cell
                            heapq.heappush(queue, (ng, nxt))
        self._reach = (origin, cost, came)
        return cost, came

    def find_path(self, goal):
        """Way points to goal, or to the nearest place the robot can reach. Empty if it can't get closer."""
        origin = self.origin
        if math.dist(origin, goal) < 0.01:
            return []
        if self.is_free(goal) and self.is_clear(origin, goal):
            return [goal]
        cost, came = self.reachable()

        def at(cell):
            return (cell[0] * CELL, cell[1] * CELL)

        if not cost:
            return []
        end = min(cost, key=lambda c: (round(math.dist(at(c), goal), 6), cost[c]))
        if math.dist(at(end), goal) >= math.dist(origin, goal) - 1e-6:
            return []
        cells = [end]
        while cells[-1] in came:
            cells.append(came[cells[-1]])
        points = [origin] + [at(c) for c in reversed(cells)]
        if self.is_free(goal) and self.is_clear(points[-1], goal):
            points.append(goal)
        # Pull the path tight so the robot walks in straight lines.
        path, i = [], 0
        while i < len(points) - 1:
            j = next(k for k in range(len(points) - 1, i, -1)
                     if k == i + 1 or self.is_clear(points[i], points[k]))
            path.append(points[j])
            i = j
        return [p for p in path if math.dist(p, origin) > 0.01]

    # ---- carrying out an action ----------------------------------------------
    #
    # An action is a queue of phases: ("walk", path), ("turn", heading), ("wait", seconds),
    # ("slide", end, seated, seconds) for sitting down and standing up, and ("do", function).

    def begin(self, phases):
        self.queue = list(phases)
        self._phase = None

    @property
    def moving(self):
        return bool(self.queue)

    def step(self, dt):
        self._run_instant()
        if not self.queue:
            return
        kind, *args = self.queue[0]
        if getattr(self, f"_{kind}")(dt, *args):
            self.queue.pop(0)
            self._phase = None
            self.speed = self.turn_rate = 0.0
        self._run_instant()

    def _run_instant(self):
        while self.queue and self.queue[0][0] == "do":
            self.queue.pop(0)[1]()

    def _wait(self, dt, seconds):
        self._phase = (self._phase or 0.0) + dt
        return self._phase >= seconds

    def _slide(self, dt, end, seated, seconds):
        if self._phase is None:
            self._phase = [0.0, self.x, self.y]
        self._phase[0] += dt
        k = self._phase[0] / seconds
        s = smooth(k)
        self.x = self._phase[1] + (end[0] - self._phase[1]) * s
        self.y = self._phase[2] + (end[1] - self._phase[2]) * s
        self.sit = smooth((k - 0.35) / 0.65) if seated else 1 - smooth(k / 0.65)
        return k >= 1

    def _turn(self, dt, target):
        err = angle_diff(target, self.heading)
        # Fastest rate from which we can still stop on target.
        wanted = math.copysign(min(MAX_TURN, math.sqrt(2 * TURN_ACCEL * 0.6 * abs(err))), err)
        change = max(-TURN_ACCEL * dt, min(TURN_ACCEL * dt, wanted - self.turn_rate))
        self.turn_rate += change
        step = self.turn_rate * dt
        if abs(err) < 0.5 or (step * err > 0 and abs(step) >= abs(err)):
            self.heading, self.turn_rate = target % 360, 0.0
            return True
        self.heading = (self.heading + step) % 360
        return False

    def _walk(self, dt, path):
        if not path:
            return True
        target = path[0]
        ahead = bearing(self.pos, target)
        self._turn(dt, ahead)
        err = angle_diff(ahead, self.heading)
        remaining = math.dist(self.pos, target)
        total = remaining + sum(math.dist(a, b) for a, b in zip(path, path[1:]))
        align = max(0.0, math.cos(math.radians(err))) ** 3 if abs(err) < 60 else 0.0
        wanted = min(MAX_SPEED * align, math.sqrt(2 * ACCEL * total) + 0.02)
        if len(path) > 1:  # slow into corners
            corner = abs(angle_diff(bearing(target, path[1]), ahead))
            corner_speed = MAX_SPEED * max(0.1, 1 - corner / 60)
            wanted = min(wanted, math.sqrt(corner_speed ** 2 + 2 * ACCEL * remaining))
        limit = ACCEL * dt
        self.speed += max(-2 * limit, min(limit, wanted - self.speed))
        travel = max(0.0, self.speed) * dt
        if travel >= remaining - 1e-4:
            self.x, self.y = target
            path.pop(0)
        else:
            self.x += (target[0] - self.x) / remaining * travel
            self.y += (target[1] - self.y) / remaining * travel
        return not path

    # ---- what the model reads ----------------------------------------------

    def largest_clear_area(self):
        """Largest empty rectangle on a half-metre grid, as (width, depth, centre)."""
        n, size = 20, 0.5
        heights, best = [0] * n, (0, 0, 0, 0, 0)
        solids = self.solids
        for row in range(n):
            y = -HALF + (row + 0.5) * size
            for col in range(n):
                x = -HALF + (col + 0.5) * size
                used = any(b.contains(x, y, size / 2 - 1e-6) for b in solids)
                heights[col] = 0 if used else heights[col] + 1
            for left in range(n):
                low = n
                for right in range(left, n):
                    low = min(low, heights[right])
                    if low == 0:
                        break
                    area = low * (right - left + 1)
                    if area > best[0]:
                        best = (area, left, right + 1, row + 1 - low, row + 1)
        _, left, right, bottom, top = best
        centre = ((left + right) / 2 * size - HALF, (bottom + top) / 2 * size - HALF)
        return (right - left) * size, (top - bottom) * size, centre

    def name(self, item):
        if item.kind == "creation":
            if not item.designed:
                return "empty grid, not designed yet"
            return "your own creation" + (f' "{item.title}"' if item.title else "") + (f" ({item.about})" if item.about else "")
        return "test block" if item.kind == "block" else f"{item.color} {label(item.kind)}"

    def contents(self, item):
        """What a book, picture frame, canvas or sign has in it, ready to follow its name, or nothing."""
        if item.poem:
            return f" containing {item.poem}"
        if item.spec.paints:
            title = f' "{item.title}"' if item.title else ""
            return f" showing your painting{title}{f' ({item.about})' if item.about else ''}" if item.picture else ", blank"
        if item.spec.writes:
            return ' reading "{}"'.format(item.text.replace('"', "'")) if item.text else ", blank"
        if not item.picture:
            return ""
        what = "a drawing" if item.drawn else READY_MADE.get(item.picture) or f"a {item.picture.replace('_', ' ')} pattern"
        return f" showing {what}" + (f' called "{item.title}"' if item.title else "")

    def where(self, item):
        """Short description of where something is."""
        if item.kind == "spotlight":
            return f"shining from the ceiling at {point(item.pos)} to the floor at {point((item.tx, item.ty))}"
        if item.wall:
            return f"on the {item.wall} wall at {point(item.pos)}"
        text = f"on {item.on} at {point(item.pos)}" if item.on else f"at {point(item.pos)}"
        return text + (f", facing {facing(item.heading)}" if item.spec.front else "")

    def outline(self, item):
        """What something is, its size and where it is."""
        spec = item.spec
        if item.kind == "spotlight":
            text = f"{self.name(item)}, {self.where(item)}, {fmt(item.w)} m wide"
        elif item.wall:
            text = f"{self.name(item)}{self.contents(item)}, {fmt(item.w)} m wide, {fmt(item.h)} m high, {self.where(item)}"
        elif spec.flat:
            text = f"{self.name(item)}, {fmt(item.w)} x {fmt(item.d)} m, flat on the floor {self.where(item)}"
        elif item.poem:
            text = f"{self.name(item)}, containing {item.poem}, {self.where(item)}"
        elif item.on:
            text = f"{self.name(item)}, {fmt(item.h)} m high, {self.where(item)}"
        else:
            text = f"{self.name(item)}{self.contents(item)}, {fmt(item.w)} x {fmt(item.d)} m, {fmt(item.h)} m high, {self.where(item)}"
        return text + (f", switched {'on' if item.lit else 'off'}" if spec.light else "")

    def describe_item(self, item):
        text = self.outline(item) + "."
        if item.solid:
            if self.sitting != item.id:
                side = eight_way(RELATIVE, angle_diff(bearing(self.pos, item.pos), self.heading) % 360)
                text += f" {fmt(math.dist(self.pos, item.pos))} m away, {side}."
            gaps = sorted((HALF - (item.x * nx + item.y * ny) - item.extent(nx, ny), f"{name} wall")
                          for name, (nx, ny) in WALLS.items())[:2]
            others = [(item.distance(o), o.id) for o in self.solids if o.id != item.id]
            if others and min(others)[0] < 1.5:
                gaps.append(min(others))
            text += " Gaps: " + ", ".join(f"{name} {fmt(max(0, gap))} m" for gap, name in gaps) + "."
        return f"- {item.id}: {text}"

    def describe(self):
        walls = []
        for name, (nx, ny) in WALLS.items():
            distance = HALF - (self.x * nx + self.y * ny)
            side = eight_way(RELATIVE, angle_diff(bearing((0, 0), (nx, ny)), self.heading) % 360)
            walls.append(f"{name} {fmt(distance)} m {side}")
        hung = [f"{i.id} on the {i.wall} wall" for i in self.items.values() if i.wall]
        seat = f"sitting on {self.sitting} " if self.sitting else ""
        lines = [
            "ROOM 10 x 10 m, 4 m high. x: west -5 to east 5. y: south -5 to north 5.",
            f"YOU {seat}at {point(self.pos)}, facing {facing(self.heading)}.",
            f"WALLS {', '.join(walls)}. "
            f"{'Hanging: ' + ', '.join(hung) if hung else 'Nothing hanging' if self.paint else 'All bare'}.",
        ]
        if self.paint:
            lines.append("PAINT, bottom layer first. Unpainted surfaces show the holodeck grid.")
            layers = list(self.paint.values())
            for i, layer in enumerate(layers):
                over = next((other.id for other in layers[i + 1:] if other.covers(layer)), None)
                lines.append(f"- {layer.id}: {layer.describe()}{f', hidden under {over}' if over else ''}.")
        if not self.items:
            lines.append("OBJECTS none.")
        else:
            lines.append("OBJECTS")
            lines += [self.describe_item(i) for i in self.items.values()]
            uses = {}
            for item in self.items.values():
                uses.setdefault(item.spec.use, []).append(item.id)
            uses.pop(None, None)
            if uses:
                lines.append("CAN BE USED " + "; ".join(f"{', '.join(ids)} ({use})" for use, ids in uses.items()) + ".")
            w, d, centre = self.largest_clear_area()
            lines.append(f"FREE SPACE largest clear area: {fmt(w)} x {fmt(d)} m, centred at {point(centre)}.")
        if self.read:
            older = len(self.read) - 40
            lines.append(f"READ SO FAR {f'{older} others; ' if older > 0 else ''}{'; '.join(self.read[-40:])}.")
        lines.append(f"LAST ACTION {self.last_action}")
        if not lines[-1].endswith("."):
            lines[-1] += "."
        return "\n".join(lines)

    # ---- what the browser draws ----------------------------------------------

    def pose(self):
        seat = self.items.get(self.sitting)
        return {"x": round(self.x, 4), "y": round(self.y, 4), "heading": round(self.heading, 2),
                "sit": round(self.sit, 3), "seat": round(seat_height(seat), 3) if seat else 0.38, "gesture": self.gesture}

    def snapshot(self, paint=True):
        """Everything the browser shows. Drawings can be long, so paint is left out when it hasn't changed."""
        objects = [asdict(replace(i, parts=None, code=None)) | {"rgb": COLORS.get(i.color, i.color), "seat": seat_height(i), "light": i.spec.light,
                                                     "picture": shown(i), "form": form_key(i)} for i in self.items.values()]
        state = {"type": "state", "robot": self.pose(), "map": self.describe(), "objects": objects}
        if paint:
            state["paint"] = [layer.picture() for layer in self.paint.values()]
            state["pictures"] = {shown(i)["key"]: i.picture for i in self.items.values() if i.drawn}
            from .parts import build
            state["forms"] = {form_key(i): {"code": i.code} if i.code else build(i.parts) for i in self.items.values() if i.designed}
        return state

    # ---- saving --------------------------------------------------------------

    def to_dict(self):
        return {"version": 1, "items": [asdict(i) for i in self.items.values()], "counts": self.counts,
                "paint": [asdict(layer) for layer in self.paint.values()],
                "robot": {"x": self.x, "y": self.y, "heading": self.heading, "sitting": self.sitting,
                          "stand": list(self.stand)},
                "read": self.read, "last_action": self.last_action}

    @classmethod
    def from_dict(cls, data):
        """Rebuild a saved room. Raises ValueError, KeyError or TypeError if the data makes no sense."""
        from .parts import build
        world = cls()
        for fields in data["items"]:
            item = Item(**{**fields, "kind": OLD_KINDS.get(fields["kind"], fields["kind"]), "id": modern(fields["id"])})
            if item.kind == "book" and item.poem not in POEMS:
                item = replace(item, poem=pick([]))
            if item.kind == "picture_frame" and not item.picture:
                item = replace(item, picture=first_picture(item.id))
            if item.kind not in SPECS and item.kind not in MADE:
                raise ValueError(f"unknown object {item.kind}")
            if item.code and not (isinstance(item.code, str) and len(item.code_size) == 3 and all(math.isfinite(v) and v > 0 for v in item.code_size)):
                raise ValueError(f"bad code in {item.id}")
            if item.parts:
                try:
                    build(item.parts)
                except ToolError as error:
                    raise ValueError(f"bad parts in {item.id}: {error}") from None
            if not all(math.isfinite(v) for v in (item.x, item.y, item.z, item.w, item.d, item.h, item.heading, item.tx, item.ty)):
                raise ValueError(f"bad numbers in {item.id}")
            world.items[item.id] = replace(item, title=item.title and plain(item.title))
        for item in world.items.values():
            if item.on and item.on not in world.items:
                raise ValueError(f"{item.id} stands on something missing")
        from .paint import SURFACES, Layer
        layers = [Layer(**{**fields, "colors": tuple(fields["colors"]), "title": plain(fields.get("title") or "") or None})
                  for fields in data.get("paint", [])]
        if any(layer.surface not in SURFACES or not all(map(math.isfinite, (layer.u, layer.v, layer.w, layer.h, layer.repeat)))
               for layer in layers):
            raise ValueError("bad paint")
        world.set_paint(layers)
        world.counts = {"creation" if k == "sculpture" else str(k): int(v) for k, v in data["counts"].items()}
        robot = data["robot"]
        world.x, world.y, world.heading = float(robot["x"]), float(robot["y"]), float(robot["heading"])
        world.stand = tuple(map(float, robot["stand"]))
        if robot["sitting"] in world.items:
            world.sitting, world.sit = robot["sitting"], 1.0
        world.read = [p for p in data.get("read", []) if p in POEMS]
        world.last_action = modern(str(data["last_action"]))
        world.changed()
        return world


def modern(text):
    """Text from when creations were called sculptures, with the ids and tools in it as they are called now."""
    return OLD_WORDS.sub(lambda found: f"creation_{found[1]}" if found[1] else NEW_TOOLS[found[2]], text)


def shown(item):
    """How to draw what is in a picture frame. Drawings are only named here, because they can be long."""
    if not item.picture:
        return None
    if item.drawn:
        return {"kind": "art", "key": f"{zlib.crc32(item.picture.encode()):08x}"}
    if item.picture in READY_MADE:
        return {"kind": item.picture}
    from .paint import PATTERNS
    pattern = PATTERNS[item.picture]
    return {"kind": "pattern", "pattern": item.picture, "colors": [COLORS[c] for c in pattern.colors], "repeat": round(pattern.repeat * 0.4, 3)}


def form_key(item):
    """A name for the shape of a creation, so the shape itself is only sent out when it changes."""
    return f"{zlib.crc32((item.code or json.dumps(item.parts)).encode()):08x}" if item.designed else None


def first_picture(item_id):
    """What a frame from before pictures could be chosen has always shown (see randomFor in web/objects.js)."""
    seed = 7
    for letter in item_id:
        seed = (seed * 31 + ord(letter)) % 2 ** 32
    return "sunburst" if (seed * 1664525 + 1013904223) % 2 ** 32 < 2 ** 31 else "shapes"


def seat_height(item):
    return item.spec.seat * item.h / item.spec.h if item.spec.seat else 0.0
