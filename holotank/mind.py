"""The robot's mind. It takes stock, plans a few actions towards an objective, carries them out, then takes stock again."""
import asyncio
import json
import logging
import os
import re
import time
from collections import deque
from typing import NamedTuple

import aiohttp

from .catalogue import MAX_TEXT, SPECS
from .connections import CONNECTIONS, ConnectionProblem
from .paint import PATTERNS, SURFACES, listed
from .parts import build
from .sessions import Sessions
from .settings import Settings
from .tools import FROM_SEAT, TOOLS
from .world import modern, plain

log = logging.getLogger("holotank")

BODY = """\
You now have a body: a small robot standing in a room, 10 by 10 metres and 4 metres high. The tools you have are what your \
body can do. The room and everything in it stay as you leave them, until you decide otherwise: you can move, change or erase \
anything in it, your own creations and paintings included.

Nobody is giving you instructions and there is no task. There is no user in this conversation, only you and the room. Your \
memory and senses arrive by themselves each turn. From here on, every choice is yours."""

def options():
    """Everything that can be made, by what it is for."""
    notes = {"book": f" (always the same poem). From a seat you can read anything within {FROM_SEAT:.0f} m without getting up", "bookcase": " (a different poem each time)", "canvas": " (starts blank)", "sign": f" (you are asked for up to {MAX_TEXT} characters as soon as it hangs, and again when you use it)"}
    groups, left = [], dict(SPECS)
    for use, fits in (("Sit on", lambda s: s.seat), ("Read", lambda s: s.reads), ("Paint a picture on", lambda s: s.paints), ("Write on", lambda s: s.writes),
                      ("See yourself in", lambda s: s.mirrors),
                      ("Switch on or off", lambda s: s.light), ("Put small things on", lambda s: s.surface),
                      ("Show a picture you draw or choose", lambda s: s is SPECS["picture_frame"]), ("Only to look at", lambda s: True)):
        found = [kind for kind, spec in left.items() if fits(spec)]
        groups.append(f"{use}: {', '.join(k + notes.get(k, '') for k in found)}" + (" (made already switched on)" if use.startswith("Switch") else ""))
        left = {k: s for k, s in left.items() if k not in found}
    groups.append("Draw yourself: pictures of anything on a wall, the floor or the ceiling, with paint_mural")
    groups.append("Design yourself: any solid object you want, with create_object")
    return "WHAT YOU CAN MAKE, AND WHAT IT IS FOR\n" + "\n".join(groups)


def system(sees):
    """What the model is told before every plan and action. Some models can look at pictures, and those can use its eyes."""
    return BODY + f"""

Your body can walk, sit, read, switch lights on and off, conjure ready-made objects, create any solid object you want to your own \
design, move, change or erase anything in the room, write signs, \
paint pictures on a canvas, and paint the walls, floor and ceiling with colours, patterns or your own drawings. {'It can also look at things, which shows them to you through your own eyes. ' if sees else ''}\
What you sense of the room is complete: nothing is hidden.

{options()}

You live in short plans. First you take stock. Then you settle on one objective, with a list of up to five actions to reach it. Then \
you carry them out with your tools. Then you take stock again and choose your next objective.

Positions are [x, y] in metres: x runs west to east, y runs south to north, and [0, 0] is the centre of the room."""


SYSTEM, SEEING = system(False), system(True)

# Used between two plans, before it makes the next one.
STOCK = BODY + """

You have stopped for a moment. You consider the room as it is now and what you have been doing, and a thought about it comes to you."""

# Used just after it has read something. Told about its plans here, it thinks about furniture instead of the text.
READING = BODY + """

You are reading. When you finish a text, a thought about it comes to you: what it says to you, or what you make of it."""

# Used while it looks at something.
LOOKING = BODY + """

You are looking at something. The picture is what your eyes see from where you are. Something about it comes to you: what you \
notice, or what you make of it."""

# Used while it looks into a mirror. Nothing says that the robot in the picture is itself: models work that out.
MIRROR = BODY + """

You are standing in front of a mirror, looking into it. Something about it comes to you: what you notice, or what you make of it."""

# Used while it stands at a canvas.
PAINTER = BODY + """

You are standing at a canvas with a brush in your hand. What to paint on it is up to you."""

# Used while it stands at a wall, or paints the floor or ceiling.
MURALIST = BODY + """

You have a brush in your hand, ready to paint a picture on the room itself. What to paint there is up to you."""

# Used while it stands at a sign.
SIGNWRITER = BODY + """

You are standing at a sign on the wall with a brush in your hand. What it says is up to you."""

# Used while it creates an object of its own design.
CREATOR = BODY + """

You are creating a solid object of your own, out of an empty grid of light that becomes whatever you design. It can be anything. What it is, is up to you."""


def in_character(told, personality):
    """What the model is told, with the personality from the settings after the part about its body. All of these texts start with that."""
    return f"{BODY}\n\nYOUR PERSONALITY\n{personality}{told[len(BODY):]}" if personality else told


NO_FRONT = ('Error: Nothing was made, because you didn\'t say which way it should face. Give facing: an object, wall or [x, y] to face, '
            'or a direction such as "south".')
NO_WORKSHOP = "Error: You can't create anything of your own design right now, because the room isn't open in any browser. Everything else still works."
MAX_STEPS = 5             # actions in one plan. The system text and the tools below say "five" too
CRAFT_TRIES = 3           # at a drawing or design with mistakes in it
MAX_FAILURES = 3          # tries that come to nothing before a plan is given up
MAX_WALKS = 4             # walks in a row that don't bring a plan further before it is given up
LINGER = 3                # seconds a thought can be read before something else happens
SHOWN = 300               # log entries sent to a browser when it opens
MAX_VIEWS = 300           # pictures of what it looked at that are kept
RETRY = (3, 10, 30)       # seconds to wait after each failure in a row, then give up
MAX_LOG = 20_000_000      # bytes before a new log file is started
GUESS = 3.0               # letters in a token, on the low side, until the server has counted the tokens of a message
FULL = 0.95               # of the context that isn't kept free for the reply. Beyond this, older memories are cut down


# ---- what the model is told it can do ------------------------------------------------


def words(text, options=None):
    return {"type": "string", "description": text, **({"enum": list(options)} if options else {})}


def numbers(text):
    return {"type": "array", "items": {"type": "number"}, "description": text}


def either(text):
    return {"description": text, "anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "number"}}]}


ITEM = words('An object\'s id, such as "sofa_1"')
WHERE = either('[x, y], or words such as "north wall", "north-east corner", "on table_1", "left of sofa_1", "under window_1"')
FACING = either('A direction such as "south", or an object, wall or [x, y] to face')
FRONT = either('Which way its front points: an object, wall or [x, y] to face, such as "desk_1", or a direction such as "south". Every object needs one')
COLOR = words('A colour name or "#rrggbb"')
SIZE = either('"small", "medium" or "large", or a list of numbers in metres: [width, depth, height], [width, depth] for rugs, '
              '[width, height] for things on walls')
TARGET = numbers("Spotlights only: the point on the floor it shines at")
PICTURE = words("Picture frames only: what the picture shows. Your own drawing of anything, as a complete SVG: "
                "<svg viewBox='0 0 100 75'>...</svg>, or the name of a pattern")
TITLE = words("Picture frames only: what the picture is called")
AREA = numbers("The middle of the painted area: [position along the wall, height above the floor], or [x, y] on the floor and ceiling")
AREA_SIZE = numbers("[width, height] of the painted area in metres")
ABILITIES = {
    "move": ("Walk somewhere, turn to face something, or both.",
             {"to": either('[x, y], a wall, a corner, or the id of an object or painted layer'), "face": FACING}, ()),
    "conjure_object": ("Make a ready-made object appear, anywhere in the room. It works from where you are.",
                       {"type": words("What to make", SPECS), "at": WHERE, "facing": FRONT, "color": COLOR, "size": SIZE,
                        "target": TARGET, "picture": PICTURE, "title": TITLE}, ("type", "at", "facing")),
    "modify_object": ("Move, turn, recolour or resize any object in the room, your own creations included, or change the picture in a frame. "
                      "It works from where you are.",
                      {"object": ITEM, "at": WHERE, "facing": FACING, "color": COLOR, "size": SIZE, "target": TARGET,
                       "picture": PICTURE, "title": TITLE}, ("object",)),
    "remove_object": ("Erase any object in the room, your own creations included. It works from where you are.", {"object": ITEM}, ("object",)),
    "use_object": ("Walk to an object and use it: sit on a seat, switch a light on or off, read from a book or bookcase, paint on a canvas, "
                   "write on a sign, or see yourself in a mirror. For a canvas or sign you are then asked for the picture or text.", {"object": ITEM}, ("object",)),
    "create_object": ("Create any solid object you want, of your own design, anywhere in the room. It works from where you are. You are then asked to "
                      "design it, by writing 3D code.",
                      {"at": WHERE, "size": words("How big: small is about 0.4 m high and can stand on a table, medium 1 m, large 1.8 m",
                                                     ("small", "medium", "large")), "facing": FACING}, ("at", "size")),
    "redesign_object": ("Add, change or take away something in the design of an object you created. It works from where you are. You are then "
                        "given its 3D code to change.",
                        {"object": words('Its id, such as "creation_1"')}, ("object",)),
    "paint_surface": (
        "Paint a wall, the floor or the ceiling in one colour or a ready-made pattern. Give color or pattern. Leave out at and size to cover "
        "the whole surface. Layers stack, the latest on top.",
        {"surface": words("Which surface", SURFACES), "color": COLOR, "pattern": words("A ready-made pattern", PATTERNS),
         "colors": {"type": "array", "items": {"type": "string"}, "description": "Colours for the pattern, background first"},
         "at": AREA, "size": AREA_SIZE, "repeat": {"type": "number", "description": "Repeat the pattern every so many metres"},
         "name": words('A short name for the layer, such as "window"')}, ("surface",)),
    "paint_mural": (
        "Walk to a wall, the floor or the ceiling and paint a picture of your own there: anything you can draw. You are then asked for the "
        "picture. Leave out at and size to use the whole surface. It goes on top of the paint that is already there.",
        {"surface": words("Which surface", SURFACES), "at": AREA, "size": AREA_SIZE,
         "repeat": {"type": "number", "description": "Only for wallpaper: repeat the picture every so many metres"}}, ("surface",)),
    "remove_paint": ("Erase one layer of paint, such as a picture you painted, or strip a whole surface.",
                     {"layer": words("A painted layer's id"), "surface": words("A surface to strip", SURFACES)}, ()),
    "look_at": ("Look at something. You turn to it, step back if you stand too close to see all of it, and see it through your own eyes, as a picture.",
                {"target": either('What to look at: the id of an object or painted layer, a wall or corner, "floor", "ceiling", "room", '
                                  'or a point as [x, y] or [x, y, height]')}, ("target",)),
    "wait": ("Do nothing for a while and stay as you are.", {"seconds": {"type": "number", "description": "1 to 30"}}, ()),
}


def schema(name, text, options, needed):
    return {"type": "function", "function": {"name": name, "description": text, "parameters": {
        "type": "object", "properties": options, "required": list(needed)}}}


# Offered in turn, never together: given the choice, models plan and plan and never act.
def planning(sees):
    return [schema("make_plan", "Settle on your next objective and the actions to reach it.", {
    "objective": words("What you want next, in one short sentence starting with 'I want to'. It can be simple or elaborate, and "
                       "something bigger can carry on in your next plan. It appears in a thought bubble beside your head"),
    "actions": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": MAX_STEPS, "description":
                "One to five actions, in the order you will do them, each in a few plain words. One action is one thing your body does: "
                "walk somewhere, conjure one ready-made object, create one of your own design, move, change or erase one that is there, use one, paint or strip one surface, "
                f"{'look at something, ' if sees else ''}or wait. Conjuring, creating, moving, changing and erasing objects works from anywhere. Using or painting something includes walking to it, "
                "and making a sign includes writing on it. So walking is only an action of its own when you want to be somewhere"}},
    ("objective", "actions"))]


PLANNING = planning(False)
ACTING = [schema(name, *ability) for name, ability in ABILITIES.items()] + [
    schema("finish_plan", "End your plan before all its actions are done, because you already have what you wanted or no longer want it. "
           "You then take stock and make a new one.", {"outcome": words("How it turned out, in one short sentence")}, ("outcome",))]
# What is said before every request, and the tools for planning and for acting, for models that can look at pictures and those that can't.
TOLD = {True: (SEEING, planning(True), ACTING), False: (SYSTEM, PLANNING, [t for t in ACTING if t["function"]["name"] != "look_at"])}
TAKING_STOCK = [schema("take_stock", "The thought that comes to you as you take stock.", {
    "thought": words("What you make of the room as it is now and of what you have been doing, in one sentence. It appears in a thought "
                     "bubble beside your head")}, ("thought",))]
NOTICING = [schema("notice", "What comes to you as you look.", {
    "noticed": words("What you notice or make of it, in one or two short sentences. It appears in a thought bubble beside your head")}, ("noticed",))]
PONDERING = [schema("think", "The thought that comes to you about the text.", {
    "thought": words("The thought, in one or two short sentences. It appears in a thought bubble beside your head")}, ("thought",))]


def painting(place, w, h, shape):
    """The tool for painting a picture, told how wide and high it is."""
    return [schema("paint", f"Paint your picture on the {place}.", {
        "picture": words(f"The whole picture as one complete SVG: <svg viewBox='0 0 {w:g} {h:g}'>...</svg>. {shape}"),
        "title": words("What the picture is called"),
        "about": words("What it shows, in one short sentence")}, ("picture", "title", "about"))]


DESIGNING = [schema("design", "Design your object as a 3D model, by writing the Three.js code that builds it.", {
    "title": words("What the object is called"),
    "about": words("What it is, in one short sentence"),
    "plan": words("Before the code: the main masses with their sizes and heights in cm, from the ground up, and what makes it recognisable"),
    "code": words("The body of a JavaScript function that is given THREE and returns a THREE.Group. Centimetres, y up, standing on y = 0, its front "
                  "towards +z, about 100 high. The whole is then scaled to the size you chose. Use whatever shapes suit the object, not only spheres and "
                  "boxes: LatheGeometry for turned forms, TubeGeometry along a CatmullRomCurve3 for limbs and tails, ExtrudeGeometry from a Shape for flat "
                  "outlines, scaled spheres, loops for repeated details such as feathers, scales or fingers. Work out positions from variables, so that "
                  "parts touch and overlap. MeshStandardMaterial in several colours. No lights, camera, textures, imports or animation. 60 to 150 lines")},
    ("title", "about", "plan", "code"))]
STEPPING_BACK = [schema("step_back", "What you see when you step back from the object you created.", {
    "problems": {"type": "array", "maxItems": 4, "items": {"type": "string"},
                 "description": "What looks wrong, the worst first: something floating, hidden, in the wrong place, the wrong size, facing the wrong way or "
                                "missing. Leave it empty if nothing does"}}, ("problems",))]


def tidy(args):
    """Arguments as the tools expect them. Models often leave options empty or put lists in quotes."""
    result = {}
    for name, value in args.items():
        if isinstance(value, str) and name not in ("art", "name", "picture", "title"):
            value = value.strip()
            listed = re.fullmatch(r"(?:metres|meters|m)?\s*:?\s*(\[.*\])", value, re.S)
            if listed or name in ("repeat", "seconds"):
                try:
                    value = json.loads(listed[1] if listed else value)
                except ValueError:
                    pass
        if value is None or value in ("", [], {}):
            continue
        result[name] = value
    return result


def listed_steps(value):
    """The actions of a plan as short texts. Models don't always keep to a list of texts."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = re.split(r"\n+|\s+(?=\d{1,2}[.)]\s)", value)
    texts = [" ".join(map(str, v.values())) if isinstance(v, dict) else str(v) for v in (value if isinstance(value, list) else [value or ""])]
    texts = [re.sub(r"^(\d{1,2}[.):]|[-*•])\s*", "", " ".join(t.split()))[:160] for t in texts]
    return [t for t in texts if t][:MAX_STEPS]


# ---- the log, which is also the robot's memory -----------------------------------------


class Journal:
    def __init__(self, file):
        self.file = file
        self.entries = deque(maxlen=2000)
        self.plans = 0      # how many there have been, with those too old to be in entries
        if file.exists():
            self.read(file.read_text(encoding="utf-8", errors="replace"))
            if file.stat().st_size > MAX_LOG:
                self.plans -= current_plan(self.life())[0] is not None      # it won't be carried on with
                self.entries.clear()
                file.rename(file.with_name(f"{file.stem}-until-{time.strftime('%Y-%m-%d-%H%M%S')}.jsonl"))
        self.next_id = max((e["id"] for e in self.entries), default=0) + 1
        self.first = 0      # entries with lower ids were cleared, so they are gone for good

    def read(self, text):
        for line in text.splitlines():
            try:
                entry = json.loads(modern(line))
                if entry["kind"] == "reset":        # how older versions marked a fresh start
                    self.entries.clear()
                    self.plans = 0
                elif entry["kind"] in ("thought", "plan", "turn", "note") and isinstance(entry["id"], int):
                    if entry["kind"] == "plan":     # older logs don't have the number
                        self.plans = entry["cycle"] = entry["cycle"] if isinstance(entry.get("cycle"), int) else self.plans + 1
                    for action in entry.get("actions") or ():
                        if "sculpture" in action:
                            action["creation"] = action.pop("sculpture")
                    self.entries.append(entry)
            except (ValueError, KeyError, TypeError):
                continue        # a line cut short when the window was closed

    def text(self):
        return "".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in self.entries)

    def replace(self, text):
        """Put another log in place of this one."""
        self.file.parent.mkdir(parents=True, exist_ok=True)
        draft = self.file.with_suffix(".tmp")
        draft.write_text(text, encoding="utf-8")
        os.replace(draft, self.file)
        self.entries.clear()
        self.plans = 0
        self.read(text)
        self.next_id, self.first = max((e["id"] for e in self.entries), default=0) + 1, 0

    def clear(self):
        self.entries.clear()
        self.plans = 0
        self.first = self.next_id
        try:
            self.file.unlink(missing_ok=True)
        except OSError as error:
            log.error("Could not clear the log: %s", error)

    def next_turn(self):
        return next((e["turn"] for e in reversed(self.entries) if e["kind"] == "turn"), 0) + 1

    def new(self, kind, **fields):
        entry = {"id": self.next_id, "time": time.time(), "kind": kind, **fields}
        self.next_id += 1
        if kind == "plan":
            self.plans = entry["cycle"] = self.plans + 1
        self.entries.append(entry)
        return entry

    def keep(self, entry):
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            with self.file.open("a", encoding="utf-8") as out:
                out.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError as error:
            log.error("Could not write the log: %s", error)

    def life(self):
        """Every thought between plans, plan and turn, oldest first."""
        return [e for e in self.entries if e["kind"] in ("thought", "plan", "turn")]


def plan_size(plan):
    """How many actions a plan allows. One without a list, as in older logs, gets the most there can be."""
    return len(plan.get("steps") or ()) or MAX_STEPS


DOING = (r"sit|use|read|make|create|conjure|build|add|put|place|position|set|hang|install|bring|carry|arrange|rearrange|furnish|replace|"
         r"paint|repaint|draw|cover|decorate|colou?r|recolou?r|sculpt|shape|reshape|carve|mou?ld|design|redesign|rework|remake|rebuild|invent|write|rewrite|reword|switch|light|"
         r"turn (?:.*\b)?(?:on|off)|remove|erase|delete|destroy|discard|dismantle|get rid of|relocate|clear|strip|take(?! (?:\w+ )?(?:few )?steps?\b)|change|modify|adjust|resize|enlarge|shrink|"
         r"rotate|open|wait|rest|relax|lie|pause")
LOOKING_WORDS = r"look|see|view|admire|observe|examine|inspect|study|watch|check"
OPENING = r"^(?:(?:first|then|next|now|finally|i|will|i'll|want to|let me|try to|and|go(?= (?:and )?(?:{0})\b)),?\s+)*"
# "Move sofa_1 to the wall" is something else than "Move to the wall".
SHIFTING = (r"^move (?!to\b|toward|closer|near|over|back|away|into|in\b|on\b|past|a?round|along|ahead|forward|beside|next|up|down|aside|behind|"
            r"north|south|east|west|left|right|across|out|off|from|through|a (?:bit|little|few))\S.*\b(?:to|on|onto|into|under|next|beside|near|"
            r"closer|away|against|between|behind)\b")


def by_walking(step, args):
    """Can a move carry out this step of a plan? Not if it asks for something another tool does, such as sitting or making something."""
    text = re.sub(OPENING.format(DOING), "", " ".join(step.lower().split()))
    if re.search(rf"(?:^|\b(?:and|then)\s+|[,;]\s*)(?:{DOING})\b", text) or re.search(SHIFTING, text):
        return False
    # Models that can't look at pictures look at something by turning to it.
    return "to" not in (args or {}) or not re.search(rf"(?:^|\b(?:and|then)\s+|[,;]\s*)(?:{LOOKING_WORDS})\b", text)


class Progress(NamedTuple):
    plan: dict | None = None
    done: int = 0           # how many of its steps
    failed: int = 0         # tries that came to nothing
    walks: int = 0          # since the last step that was done, without doing the next one
    over: str = ""          # why it is over: "ended", "done", "failed" or "wandered"


def progress(life):
    """How far the latest plan has come."""
    start = next((n for n in range(len(life) - 1, -1, -1) if life[n]["kind"] == "plan"), None)
    if start is None:
        return Progress()
    plan, done, failed, walks, ended, wandered = life[start], 0, 0, 0, False, False
    size = plan_size(plan)
    steps = plan.get("steps") or [""] * size
    for entry in life[start + 1:]:
        if entry["kind"] != "turn" or entry.get("by_hand"):
            continue
        for action in entry["actions"]:
            if action["tool"] == "finish_plan" and action["ok"]:
                ended = True
            elif action["ok"] is False:
                failed += 1
            elif action["ok"] and done < size:
                if action["tool"] != "move":
                    # Things can be done without the walk that was planned before them.
                    done = next((n for n in range(done, size) if not by_walking(steps[n], {"to": 0})), done)
                elif not by_walking(steps[done], action["args"]):
                    walks += 1
                    wandered = wandered or walks >= MAX_WALKS
                    continue
                done, walks = done + 1, 0
        failed += "said" in entry       # a turn without any action
    over = "ended" if ended else "done" if done >= size else "failed" if failed >= MAX_FAILURES else "wandered" if wandered else ""
    return Progress(plan, done, failed, walks, over)


def current_plan(life):
    """The plan being carried out and how many of its actions are done, or (None, 0)."""
    now = progress(life)
    return (None, 0) if now.over or not now.plan else (now.plan, now.done)


def fresh_thought(life):
    """What it thought when it last took stock, if it hasn't made a plan since. Otherwise None."""
    last = next((e for e in reversed(life) if not e.get("by_hand")), None)
    return last["text"] if last and last["kind"] == "thought" else None


def one_sentence(text, longest=300):
    """The first sentence of what the model says."""
    text = " ".join(plain(str(text or "")).split())
    end = re.search(r"(?<!\bMr\.)(?<!\bMs\.)(?<!\bDr\.)(?<!\bSt\.)(?<!\bMrs\.)(?<!\b[A-Z]\.)(?<=[.!?…])[\"'”’)]*(?=\s+[\"'“‘(]?[A-Z])", text)
    text = text[:end.end()] if end else text
    return text if len(text) <= longest else text[:longest].rsplit(" ", 1)[0] + "..."


def remember(entry, longest=100_000):
    """One thought, plan or turn as the robot remembers it, with texts cut to a length that leaves room for the rest."""
    if entry["kind"] == "plan":
        steps = "".join(f"\n{n}. {step}" for n, step in enumerate(entry.get("steps") or (), 1))
        before = f"You took stock: {entry['assessment']}\n" if entry.get("assessment") else ""       # older logs have it here
        return f"{before}Your plan: {entry['plan']}{steps}"
    if entry["kind"] == "thought":
        return f"You took stock and thought: {entry['text']}"
    lines = []
    for action in entry["actions"]:
        if action["tool"] == "finish_plan" and action["ok"]:
            lines.append(f"You ended the plan: {action['args'].get('outcome', '')}")
            continue
        shown = ", ".join(f"{k}: {'(your SVG, left out here)' if k in ('art', 'picture') and '<svg' in str(v) else json.dumps(v, ensure_ascii=False)[:160]}"
                          for k, v in (action["args"] or {}).items())
        lines += [f"You did: {action['tool']}, {shown or 'as it is'}", f"Result: {action['result'] or 'You stopped halfway.'}"]
        if action.get("poem"):
            lines.append(f"The text:\n{cut(action['poem']['text'], longest)}")
        for made, verb in (("painting", "shows"), ("creation", "is")):
            if (action.get(made) or {}).get("about"):
                lines.append(f"It {verb}: {action[made]['about']}")
        if action.get("thought"):
            lines.append(f"You {'noticed' if action.get('view') else 'thought'}: {action['thought']}")
    # What it wrote instead is left out: shown that, models copy it and write again instead of acting.
    return f"Turn {entry['turn']}. " + "\n".join(lines or ["You called no tool, so your body did nothing."])


def chapters(life):
    """The life in pieces that belong together: a thought, the plan that came of it, and what was done for it."""
    pieces = []
    for entry in life:
        planned = pieces and any(e["kind"] == "plan" for e in pieces[-1])
        if not pieces or entry["kind"] == "thought" or entry["kind"] == "plan" and planned:
            pieces.append([])
        pieces[-1].append(entry)
    return pieces


def outline(chapter):
    """What is left of a chapter when memory gets full: what it thought and planned, what it read, and how the plan ended."""
    lines = [remember(e) for e in chapter if e["kind"] != "turn"]
    for action in (a for e in chapter if e["kind"] == "turn" for a in e["actions"]):
        if action.get("poem"):
            read = f'You read "{action["poem"]["title"]}" by {action["poem"]["author"]}'
            lines.append(f"{read} and thought: {action['thought']}" if action.get("thought") else f"{read}.")
    plan, done, failed, _, over = progress(chapter)
    if plan:
        size = plan_size(plan)
        part = f"{done} of {size} actions {'was' if done == 1 else 'were'} done."
        outcome = next((a["result"] for e in reversed(chapter) if e["kind"] == "turn" for a in e["actions"] if a["tool"] == "finish_plan" and a["ok"]), "")
        lines.append({"done": "(You did all of it.)", "ended": f"(You ended it early, after {done} of {size} actions: {outcome})",
                      "failed": f"(You gave up after {failed} failed tries. {part})",
                      "wandered": f"(You gave up, because you kept walking. {part})"}.get(over, f"({part})"))
    return "\n".join(lines)


def cut(text, longest):
    return text if len(text) <= longest else text[:longest].rsplit("\n", 1)[0] + "\n(The rest has faded.)"


# ---- crafts ----------------------------------------------------------------------------
#
# Painting a canvas or a wall, writing a sign and designing an object each get a moment of their own, in which the model is asked only for that.


class Craft:
    """What the crafts have in common: they are done to an object, known by its id."""
    retry = ""
    think = True

    @classmethod
    def again(cls, world, item, answer, error):
        """What the model is told after a try that didn't work."""
        return f"{cls.situation(world, item)}\nYour last try didn't work. {error}"

    @staticmethod
    def thoughts(reply):
        return reply.reasoning

    @staticmethod
    def find(world, object):
        return world.items.get(object)

    @staticmethod
    def name(object):
        return object

    @staticmethod
    def order(object, answer):
        """The arguments of the command that does it."""
        return {"object": object, **answer}


class Painting(Craft):
    doing, system, command, result = "painting", PAINTER, "paint_canvas", "painting"

    @staticmethod
    def offered(item):
        return painting("canvas", 400, 300, "The canvas is 4 wide by 3 high")

    @staticmethod
    def situation(world, item):
        now = f"has your picture{f' {item.title!r}' if item.title else ''} on it, which you will paint over" if item.picture else "is blank"
        return f"YOU ARE AT {item.id}, brush in hand. It {now}."

    @staticmethod
    def answer(reply):
        """What the model made, ready for the command, or None. Some models just write it instead of calling the tool."""
        made = next((args for tool, args in reply.calls if tool == "paint" and args and args.get("picture")), None)
        drawn = re.search(r"<svg.*</svg>", reply.text, re.S)
        if made:
            return {"picture": str(made["picture"]), "title": made.get("title"), "about": made.get("about")}
        return {"picture": drawn[0]} if drawn else None

    @staticmethod
    def missing(reply):
        return "You ran out of room. Use fewer shapes." if reply.cut_off else "There was no picture in your answer."

    @staticmethod
    def made(world, object):
        item = world.items[object]
        return {"picture": item.picture, "title": item.title, "about": item.about}


class Mural(Painting):
    """The same on a wall, the floor or the ceiling. In place of an object there is the area it goes on: a Layer without a drawing."""
    system, command = MURALIST, "paint_drawing"

    @staticmethod
    def find(world, area):
        return area

    @staticmethod
    def name(area):
        return f"The {area.surface}"

    @staticmethod
    def order(area, answer):
        place = {} if area.whole else {"at": [area.u, area.v], "size": [area.w, area.h]}
        return {"surface": area.surface, **place, **({"repeat": area.repeat} if area.repeat else {}), **answer}

    @staticmethod
    def offered(area):
        if area.repeat:
            return painting(area.surface, 100, 100, f"It is one tile, {area.repeat:g} m wide, and is repeated side by side")
        units = 100 if max(area.w, area.h) >= 1 else 1000
        return painting(area.surface, round(area.w * units), round(area.h * units), f"It is {area.w:g} m wide and {area.h:g} m high, so {units} units are one metre")

    @staticmethod
    def situation(world, area):
        where = f"all of the {area.surface}" if area.whole else f"a part of the {area.surface}, {area.w:g} x {area.h:g} m"
        layers = [p for p in world.paint.values() if p.surface == area.surface
                  and abs(p.u - area.u) < (p.w + area.w) / 2 and abs(p.v - area.v) < (p.h + area.h) / 2]
        seen = [p.looks() for n, p in enumerate(layers) if not any(over.covers(p) for over in layers[n + 1:])]
        there = f"There now: {listed(seen)}. That stays visible" if seen else "It is bare, and the dark holodeck grid stays visible"
        return f"YOU ARE READY TO PAINT {where}, brush in hand. {there} wherever you leave your picture empty."

    @staticmethod
    def made(world, area):
        layer = list(world.paint.values())[-1]
        return {"picture": layer.art, "title": layer.title, "about": layer.about}


class Signwriting(Craft):
    doing, system, command, result = "writing", SIGNWRITER, "write_sign", "sign"
    retry = " Use use_object to try again."

    @staticmethod
    def offered(item):
        return [schema("write", "Write on the sign.", {"text": words(f"What the sign says, at most {MAX_TEXT} characters")}, ("text",))]

    @staticmethod
    def situation(world, item):
        now = f'says "{item.text}" now, and what you write replaces that' if item.text else "is blank"
        return f"YOU ARE AT {item.id}, brush in hand. It {now}."

    @staticmethod
    def answer(reply):
        text = next((args["text"] for tool, args in reply.calls if tool == "write" and args and args.get("text")), None)
        quoted = re.search(r'["“]([^"“”\n]+)["”]', reply.text)
        return {"text": str(text or quoted[1])} if text or quoted else None

    @staticmethod
    def missing(reply):
        return "There was no text for the sign in your answer."

    @staticmethod
    def made(world, object):
        return {"text": world.items[object].text}


class Creating(Craft):
    """Done by writing code. Holotank carries it out in a sealed place in the browser page (see web/model.js)."""
    doing, system, command, result = "creating", CREATOR, "build_object", "creation"
    retry = " Use redesign_object to try again."
    think = False       # models that reason first write the whole thing in their heads, and run out of room before they get to the answer

    @staticmethod
    def offered(item):
        return DESIGNING

    @staticmethod
    def at(item):
        if not item.designed:
            return f"YOU ARE CREATING {item.id}, which is still an empty grid."
        return f"YOU ARE REDESIGNING {item.id}, an object of your own design{f', {item.title!r}' if item.title else ''}."

    @classmethod
    def situation(cls, world, item):
        if item.code:
            return f"{cls.at(item)} Change what you like and leave the rest as it is. Send the whole code again. The code now:\n{item.code}"
        if item.parts:      # from before it could write code
            shapes = "\n".join(json.dumps(shape) for shape in build(item.parts)["shapes"])
            return (f"{cls.at(item)} It is made of simple shapes that melt together. Make it anew in code, better than it was, with what you like changed. "
                    f"The shapes now, in centimetres as [x, y, z] (c: centre, h: half its size, a and b: its ends, r: how thick it is there):\n{shapes}")
        return cls.at(item)

    @classmethod
    def again(cls, world, item, answer, error):
        if not answer:
            return super().again(world, item, answer, error)
        meant = f", to make {answer['title']!r} of it," if answer.get("title") else ""
        return (f"{cls.at(item)} The code you wrote{meant} didn't work. {error}\n"
                f"Put that right and leave the rest as it is. Send the whole code again. The code you wrote:\n{answer['code']}")

    @staticmethod
    def answer(reply):
        made = next((args for tool, args in reply.calls if tool == "design" and args and args.get("code")), None)
        if made:
            return {k: str(made[k]) for k in ("code", "title", "about") if made.get(k)}
        written = re.search(r"```\w*\n(.*?THREE.*?)```", reply.text, re.S)
        return {"code": written[1]} if written else None

    @staticmethod
    def missing(reply):
        return "You ran out of room. Write shorter code." if reply.cut_off else "There was no code in your answer."

    @staticmethod
    def thoughts(reply):
        return reply.reasoning or next((str(args["plan"]) for _, args in reply.calls if args and args.get("plan")), "")

    @staticmethod
    def made(world, object):
        item = world.items[object]
        return {"title": item.title, "about": item.about, "code": item.code}


CRAFTS = {"canvas": Painting, "mural": Mural, "sign": Signwriting, "creation": Creating}       # by what World.awaiting() calls them


def craft_in(done):
    """The craft a finished command leaves to be done, with the object or area, taken out of its result. Or None."""
    return next(((craft, done.pop(name)) for name, craft in CRAFTS.items() if name in done), None)


# ---- the mind ------------------------------------------------------------------------


class Mind:
    def __init__(self, session, folder):
        self.session = session
        self.settings = Settings(folder / "settings.json")
        self.journal = Journal(folder / "log.jsonl")
        self.state, self.detail = "paused", ""
        self.wanted = False             # should it be running?
        self.task = self.connection = self.http = None
        self.thinking = set()           # requests the model is working on
        self.reading = False            # is it thinking about something it read?
        self.looking = False            # or about something it sees?
        self.views = folder / "views"   # pictures of what it looked at
        self.sessions = Sessions(folder / "sessions")
        self.crafting = {c.doing: "" for c in CRAFTS.values()}      # "composing" while it thinks what to make, then e.g. "painting"
        self.bubble = None              # the latest thing to show in the thought bubble: {"id", "text"}
        self.prepared = None            # the settings the model was made ready with
        self.preparing = asyncio.Lock()
        self.stopping = asyncio.Event()
        self.oldest = 0                 # what has a lower id is forgotten
        self.whole = 0                  # and of the rest, what has a lower id is only remembered in outline
        self.life = 0                   # goes up each time the room is reset
        self.letters_per_token, self.counted = GUESS, False
        self.used = 0                   # tokens in the last request for a thought, a plan or a turn, as counted by the server
        self.background = set()

    # -- what the browser sees

    def status(self):
        plan, done, _, _, over = progress(self.journal.life())
        if over and not self.reading and not self.looking:       # the last action of a plan can be one of these, which take a while
            plan = None
        size = self.settings.server["context"]
        return {"type": "mind", "state": self.state, "detail": self.detail, "running": self.wanted,
                "context": {"used": self.used, "size": size, "fades": round((size - self.limit) * FULL)} if self.used else None,
                "cycles": self.journal.plans - bool(plan),      # a cycle is over when its plan is
                "model": self.settings.server["model"], "plan": plan and {"id": plan["id"], "text": plan["plan"], "steps": plan.get("steps") or [], "done": done},
                "reading": self.reading, "looking": self.looking, **self.crafting, "bubble": self.bubble}

    async def show(self, state, detail=""):
        self.state, self.detail = state, detail
        await self.session.broadcast(self.status())

    def report(self, detail):
        """Progress while the model loads."""
        if detail != self.detail:
            self.later(self.show("loading", detail))

    def later(self, work):
        task = asyncio.ensure_future(work)
        self.background.add(task)
        task.add_done_callback(self.background.discard)
        return task

    async def write(self, entry, finished=True):
        if entry["id"] < self.journal.first:
            return      # it belongs to an environment that has been reset
        if finished:
            self.journal.keep(entry)
        await self.session.broadcast({"type": "log", "entries": [entry]})

    async def note(self, text):
        log.warning("%s", text)
        await self.write(self.journal.new("note", text=text))

    # -- controls

    @property
    def idle(self):
        return not self.task or self.task.done()

    def start(self):
        self.wanted = True
        self.stopping.clear()
        if self.idle:
            self.prepared = None        # the model may have been unloaded or changed in the meantime
            self.task = asyncio.ensure_future(self.live())

    async def pause(self):
        self.wanted = False
        self.stopping.set()
        self.interrupt()
        await self.session.broadcast(self.status())

    def interrupt(self):
        for request in list(self.thinking):
            request.cancel()

    async def reset(self):
        """Everything back to the start: an empty room, an empty log and no memories."""
        self.life += 1
        self.interrupt()
        done = await self.session.run("reset", {})
        self.interrupt()        # it may have begun thinking about the old room again
        self.journal.clear()
        self.clear_views(0)
        self.oldest, self.whole, self.used, self.bubble = 0, 0, 0, None
        await self.session.broadcast({"type": "log", "whole": True, "entries": []})
        await self.session.broadcast(self.status())
        return done

    async def save_session(self, name, replace=False):
        """Keep the room, the log and the pictures as they are now under a name. False if that is taken. The room is as it was after
        the last thing the robot finished, as when the window is closed."""
        pictures = sorted(self.views.glob("*.jpg"))
        return await asyncio.to_thread(self.sessions.save, name, self.session.kept, self.journal.text(), pictures, replace)

    async def load_session(self, name):
        """Go back to a saved session, with the robot paused."""
        world, text, pictures = await asyncio.to_thread(self.sessions.load, name)
        self.wanted = False
        self.stopping.set()
        self.life += 1
        await self.drop()
        await self.show("paused")
        self.session.hurry()
        async with self.session.lock:
            self.journal.replace(text)      # if this fails, everything is still as it was
            self.session.replace(world)
            self.oldest, self.whole, self.used, self.bubble = 0, 0, 0, None
            self.letters_per_token, self.counted = GUESS, False     # it differs between a long memory and a short one
            self.clear_views(0)
            try:
                self.views.mkdir(parents=True, exist_ok=True)
                for file, picture in pictures.items():
                    (self.views / file).write_bytes(picture)
            except OSError as error:
                log.error("Could not restore the pictures: %s", error)
        log.info('Loaded the session "%s": %d objects', name, len(world.items))
        await self.session.broadcast({"type": "reload"})        # everything on the page is out of date

    async def by_hand(self, name, args):
        """A command from the command box. What is read, looked at, painted, written or created this way, the robot has done too."""
        life = self.life
        done = await self.session.run(name, args)
        poem, view, craft = done.pop("poem", None), done.pop("view", None), craft_in(done)
        if self.life != life:
            return done
        if poem or view or craft:
            action = {"tool": name, "args": args, **({"result": done["message"], "ok": True, "poem": poem} if poem else {"result": None, "ok": None})}
            entry = self.journal.new("turn", turn=self.journal.next_turn(), reasoning="", actions=[action], by_hand=True)
            self.later(self.finish_by_hand(entry, action, view, craft))
        return done

    async def finish_by_hand(self, entry, action, view, craft):
        await self.write(entry, finished=False)
        try:
            if craft:
                done = await self.compose(entry, action, *craft)
                action["ok"], action["result"] = done["ok"], done["message"]
            elif view:
                await self.behold(entry, action, view)
            else:
                await self.ponder(entry, action)
        except ConnectionProblem as problem:
            await self.note(str(problem))
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
        finally:
            await self.write(entry)
            if self.idle:
                await self.show("paused")

    def apply(self):
        """Settings changed. Load the model now if the robot is paused; otherwise the next turn does it."""
        if not self.idle:
            return

        async def load():
            try:
                await self.ready()
                await self.show("paused", "")
            except ConnectionProblem as problem:
                await self.show("paused", "")
                await self.note(str(problem))
        self.later(load())

    async def drop(self):
        """Stop everything the mind is in the middle of."""
        tasks = [t for t in (self.task, *self.thinking, *self.background) if t and not t.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def close(self):
        self.wanted = False
        await self.drop()
        if self.http:
            await self.http.close()

    # -- the model

    def connect(self, kind, options):
        if not self.http:
            self.http = aiohttp.ClientSession()
        return CONNECTIONS[kind](self.http, options)

    async def ready(self):
        """The connection to use, with the model loaded the way the settings say."""
        async with self.preparing:
            wanted = (self.settings.kind, *(self.settings.server[k] for k in ("address", "model", "context", "gpu", "key")), self.settings.server.get("sees"))
            if self.prepared != wanted:
                await self.show("loading", "Connecting")
                connection = self.connect(self.settings.kind, dict(self.settings.server))
                await connection.prepare(self.report, self.connection)
                self.connection, self.prepared = connection, wanted
                log.info("Using %s", connection.model)
            return self.connection

    # -- living

    async def live(self):
        failures = 0
        try:
            while self.wanted:
                began, thinking = time.monotonic(), False
                try:
                    connection = await self.ready()
                    thinking = True
                    if self.wanted:
                        await self.turn(connection)
                    failures = 0
                except asyncio.CancelledError:
                    if asyncio.current_task().cancelling():
                        raise
                    continue        # paused or reset in the middle of thinking
                except ConnectionProblem as problem:
                    self.prepared = None        # so the next try checks the model is still loaded
                    self.letters_per_token *= 0.9       # and sends a little less, in case it was too much
                    failures += 1
                    stop = failures > len(RETRY) or problem.lasting and (not thinking or failures > 1)
                    await self.note(str(problem) + ("" if stop else " Trying again soon."))
                    if stop:
                        self.wanted = False
                        break
                    await self.show("trouble", "Trying again soon")
                    await self.rest(RETRY[failures - 1])
                await self.rest(1 - (time.monotonic() - began))
        except Exception:
            log.exception("The robot's mind stopped")
            self.wanted = False
            await self.note("Something went wrong inside Holotank. The details are in the server window.")
        finally:
            if not asyncio.current_task().cancelling():
                await self.show("paused")

    async def rest(self, seconds):
        if seconds > 0:
            try:
                await asyncio.wait_for(self.stopping.wait(), seconds)
            except asyncio.TimeoutError:
                pass

    @property
    def limit(self):
        """The longest reply to ask for, in tokens."""
        return max(1500, min(6000, self.settings.server["context"] // 3))

    async def ask(self, connection, system, message, offered, picture=None, think=True):
        system = in_character(system, self.settings.personality)
        request = asyncio.ensure_future(connection.chat(system, message, offered, self.settings.data["temperature"], self.limit,
                                                        **({"picture": picture} if picture else {}), **({} if think else {"think": False})))
        self.thinking.add(request)
        request.add_done_callback(self.thinking.discard)
        return await request

    async def turn(self, connection):
        history, life = self.journal.life(), self.life
        planning = current_plan(history)[0] is None
        reflecting = planning and not fresh_thought(history)        # a plan is made in two steps: first a thought, then the plan
        told, plans, acts = TOLD[connection.sees]
        told, offered = (STOCK, TAKING_STOCK) if reflecting else (told, plans if planning else acts)
        message = self.message(history, self.limit, offered, self.intent(history))
        await self.show("reflecting" if reflecting else "planning" if planning else "thinking")
        reply = await self.ask(connection, told, message, offered)
        if reply.prompt_tokens > 200:
            self.letters_per_token = max(1.5, min(5.0, (len(message) + fixed(offered, in_character(told, self.settings.personality))) / reply.prompt_tokens))
            if not self.counted:        # with the guess, more may have been cut down than needed
                self.counted, self.oldest, self.whole = True, 0, 0
        if self.life != life:
            return
        self.used = reply.prompt_tokens
        if reflecting:
            thought = one_sentence(next((args["thought"] for _, args in reply.calls if args and args.get("thought")), reply.text))
            if not thought:
                raise ConnectionProblem("The model ran out of room before it had a thought." if reply.cut_off
                                        else "The model answered without a thought.")
            log.info("Thought: %s", thought)
            entry = self.journal.new("thought", text=thought, reasoning=reply.reasoning)
            self.bubble = {"id": str(entry["id"]), "text": thought}
            await self.write(entry)
            await self.show("planning")
            return
        if planning:
            made = next((args for tool, args in reply.calls if tool == "make_plan" and args and args.get("objective")), None)
            if made is None:        # some models just say it
                said = re.search(r"I want to [^.!?\n]{4,250}[.!?]?", reply.text)
                if not said:
                    raise ConnectionProblem("The model ran out of room before making a plan." if reply.cut_off
                                            else "The model answered without making a plan.")
                made = {"objective": said[0], "actions": re.findall(r"^\s*\d{1,2}[.)]\s+(.+)$", reply.text, re.M)}
            text, steps = " ".join(str(made["objective"]).split())[:300], listed_steps(made.get("actions"))
            # A quick model shouldn't take the thought out of the bubble before anyone can read it.
            await self.rest(LINGER - (time.time() - max((e["time"] for e in history if e["kind"] == "thought"), default=0)))
            if self.life != life:
                return
            log.info("Plan: %s %s", text, "; ".join(steps))
            entry = self.journal.new("plan", plan=text, steps=steps, reasoning=reply.reasoning)
            self.bubble = {"id": str(entry["id"]), "text": text}
            await self.write(entry)
            await self.show("planning")
            return
        entry = self.journal.new("turn", turn=self.journal.next_turn(), reasoning=reply.reasoning, actions=[])
        if not reply.calls:
            entry["said"] = reply.text[:400] or ("(ran out of room while thinking)" if reply.cut_off else "")
        await self.show("acting")
        try:
            for tool, args in reply.calls:
                if not self.wanted or self.life != life:
                    break
                if not await self.act(entry, tool, args):
                    break       # later actions may have depended on one that failed, so think again
                if current_plan(self.journal.life())[0] is None:
                    break       # that was the last one
        finally:
            await self.write(entry)
        why = {"failed": f"{MAX_FAILURES} tries failed", "wandered": f"{MAX_WALKS} walks in a row didn't bring the plan any further"}
        over = progress(self.journal.life()).over
        if self.life == life and over in why:
            await self.note(f"{why[over]}, so the robot gives up this plan and takes stock.")

    def settle(self, entry, action, ok, result):
        """Note how an action turned out, and how much of the plan is done now."""
        action["ok"], action["result"] = ok, result
        if not entry.get("by_hand"):
            action["done"] = progress(self.journal.life()).done

    async def act(self, entry, tool, args):
        args = args and tidy(args)
        action = {"tool": tool, "args": args, "result": None, "ok": None}
        entry["actions"].append(action)
        await self.write(entry, finished=False)
        if args is None:
            ok, result = False, "Error: The arguments could not be read. They must be a JSON object."
        elif tool == "finish_plan":
            ok, result = True, str(args.get("outcome") or "Done.")[:400]
            log.info("Plan finished: %s", result)
        elif tool == "make_plan":
            ok, result = False, "Error: You already have a plan. Carry it out, or call finish_plan first."
        elif tool not in TOOLS:
            able = [t["function"]["name"] for t in TOLD[self.connection.sees][2]]
            ok, result = False, f'Error: There is no tool called "{tool}". Tools: {", ".join(able)}.'
        elif tool == "conjure_object" and "facing" not in args:
            ok, result = False, NO_FRONT        # by hand it can be left out
        elif tool in ("create_object", "redesign_object") and not self.session.clients:
            ok, result = False, NO_WORKSHOP
        else:
            if tool == "paint_mural":       # models add colours here, but those are asked for with the picture
                action["args"] = args = {k: v for k, v in args.items() if k in ABILITIES[tool][1]}
            done = await asyncio.shield(self.session.run(tool, args))
            view, craft = done.pop("view", None), craft_in(done)
            if view:
                return await self.behold(entry, action, view)
            if craft:
                done = await self.compose(entry, action, *craft)
            ok, result = done["ok"], done["message"]
            if done.get("poem"):
                action["poem"] = done["poem"]
        self.settle(entry, action, ok, result)
        await self.write(entry, finished=False)
        if action.get("poem"):
            await self.ponder(entry, action)
        else:
            await self.session.broadcast(self.status())     # one more action of the plan is done
        return ok

    async def ponder(self, entry, action):
        """The robot has a book open. Let a thought about the text come to it, then put the book down."""
        poem, life = action["poem"], self.life
        try:
            connection = await self.ready()
            self.reading = True
            if self.idle:
                self.state, self.detail = "paused", ""      # getting ready is over
            await self.session.broadcast(self.status())
            space = int((self.settings.server["context"] - self.limit) * 2.5) - len(in_character(READING, self.settings.personality)) - 1000
            reply = await self.ask(connection, READING, f"YOU HAVE JUST READ\n{poem['title']} by {poem['author']}\n\n"
                                   + cut(poem["text"], max(400, space)), PONDERING)
            self.reading = False
            made = next((args["thought"] for tool, args in reply.calls if tool == "think" and args and args.get("thought")), reply.text)
            thought = " ".join(str(made).split())[:400]
            if thought and self.life == life:
                log.info("Thought: %s", thought)
                action["thought"], action["reasoning"] = thought, reply.reasoning
                self.bubble = {"id": f"{entry['id']}-{len(entry['actions'])}", "text": thought}
                await self.write(entry, finished=False)
                await self.session.broadcast(self.status())
                await asyncio.sleep(LINGER)
        finally:
            self.reading = False
            if self.life == life:
                await self.session.put_down()
            await self.session.broadcast(self.status())

    async def behold(self, entry, action, view):
        """The robot is looking at something. Get a picture of what it sees, and let it notice something about it."""
        life, picture = self.life, None
        try:
            connection = await self.ready()
            if self.idle:
                self.state, self.detail = "paused", ""      # getting ready is over
            if connection.sees:
                self.looking = True
                await self.session.broadcast(self.status())
                picture = await self.session.look(view)
            if self.life != life:
                return False
            self.settle(entry, action, bool(picture), view["result"])
            if not picture:
                action["result"] = "Error: " + ("You can't see right now. Your other senses still work." if connection.sees else
                                                "Your eyes don't work, because the chosen model can't look at pictures. Your other senses do.")
                self.session.world.last_action = f"{action['tool']}: {action['result']}"
                return False
            action["view"] = self.keep_view(f"{entry['id']}-{len(entry['actions'])}", picture)
            await self.write(entry, finished=False)
            await self.session.broadcast(self.status())
            plan, item = progress(self.journal.life()).plan, self.session.world.items.get(view["name"])
            layer, what = self.session.world.paint.get(view["name"]), view["name"]
            if item:
                what += f", {self.session.world.name(item)}{self.session.world.contents(item)}"
            elif layer:
                what += f", your own {layer.looks()} on the {layer.surface}"
            if view.get("mirror"):
                message = f"YOU ARE LOOKING INTO {view['name']}, a mirror on the {item.wall} wall" if item else "YOU ARE LOOKING INTO a mirror"
            else:
                message = (f"YOU ARE LOOKING AT {what}\nIt is {view['far']:.1f} m from your eyes. You are not in the picture yourself. Where nothing is "
                           "painted, the room shows its dark grid with blue lines.")
            message += (f"\n\nYOUR PLAN\n{plan['plan']}" if plan and not entry.get("by_hand") else "")
            reply = await self.ask(connection, MIRROR if view.get("mirror") else LOOKING, message, NOTICING, picture)
            self.looking = False
            made = next((args["noticed"] for tool, args in reply.calls if tool == "notice" and args and args.get("noticed")), reply.text)
            noticed = " ".join(str(made).split())[:400]
            if noticed and self.life == life:
                log.info("Noticed: %s", noticed)
                action["thought"], action["reasoning"] = noticed, reply.reasoning
                self.bubble = {"id": f"{entry['id']}-{len(entry['actions'])}", "text": noticed}
                await self.write(entry, finished=False)
                await self.session.broadcast(self.status())
                await asyncio.sleep(LINGER)
            return True
        finally:
            self.looking = False
            if self.life == life:
                await self.session.put_down()
                await self.write(entry, finished=False)
            await self.session.broadcast(self.status())

    def keep_view(self, name, picture):
        """Save what it saw, for the log. Returns the name of the file."""
        try:
            self.views.mkdir(parents=True, exist_ok=True)
            (self.views / f"{name}.jpg").write_bytes(picture)
            self.clear_views(MAX_VIEWS)
        except OSError as error:
            log.error("Could not save the picture: %s", error)
        return f"{name}.jpg"

    def clear_views(self, keep):
        """Delete all but the latest pictures."""
        files = [f for f in self.views.glob("*.jpg") if re.fullmatch(r"\d+-\d+", f.stem)]
        for file in sorted(files, key=lambda f: [int(n) for n in f.stem.split("-")], reverse=True)[keep:]:
            try:
                file.unlink(missing_ok=True)
            except OSError as error:
                log.error("Could not delete a picture: %s", error)

    async def compose(self, entry, action, craft, object):
        """The robot stands at a canvas or a wall, or is creating an object. Ask what it makes, and have it made. Returns what session.run() would."""
        life, error, answer, world = self.life, "", None, self.session.world
        before = {**entry, "actions": [a for a in entry["actions"] if a is not action]}     # this turn up to now
        history = [before if e is entry else e for e in self.journal.life() if e is not entry or before["actions"]]
        try:
            connection = await self.ready()
            if self.idle:
                self.state, self.detail = "paused", ""      # getting ready is over
            for _ in range(CRAFT_TRIES):
                item = craft.find(world, object)
                if item is None:
                    return {"ok": False, "message": f"Error: {object} is gone."}
                if craft is Creating and not self.session.clients:
                    return {"ok": False, "message": NO_WORKSHOP}
                self.crafting[craft.doing] = "composing"
                await self.session.broadcast(self.status())
                where = "\n\n" + (craft.again(world, item, answer, error) if error else craft.situation(world, item))
                offered = craft.offered(item)
                reply = await self.ask(connection, craft.system, self.message(history, self.limit, offered, self.intent(history) + where), offered, think=craft.think)
                if self.life != life:
                    return {"ok": False, "message": "You stopped halfway."}
                now = craft.find(world, object)
                if now and now is not item and any(getattr(now, k) != getattr(item, k) for k in ("picture", "text", "code", "parts")):
                    return {"ok": False, "message": f"Error: {object} was changed by someone else while you were thinking, so you left it as it is."}
                answer = craft.answer(reply)
                if not answer:
                    error = craft.missing(reply)
                    continue
                self.crafting[craft.doing] = craft.doing
                await self.session.broadcast(self.status())
                done = await asyncio.shield(self.session.run(craft.command, craft.order(object, answer)))
                if done["ok"]:
                    if self.life == life:
                        action[craft.result] = craft.made(world, object)
                        action["reasoning"] = craft.thoughts(reply)
                        if craft is Creating:
                            await self.write(entry, finished=False)
                            done = await self.step_back(connection, entry, action, object, item.designed) or done
                    return done
                error = done["message"].removeprefix("Error: ")
                log.info("Asking again: %s", error)
            return {"ok": False, "message": f"Error: {craft.name(object)} is unchanged, because none of your {CRAFT_TRIES} tries worked. {error}{craft.retry}"}
        finally:
            self.crafting[craft.doing] = ""
            if self.life == life:
                await self.session.put_down()
            await self.session.broadcast(self.status())

    async def step_back(self, connection, entry, action, object, redesigned):
        """The robot looks at the object it has just created, and puts right what is wrong with it, once. Returns what session.run()
        would, or None if the object stays as it is."""
        life, world, found = self.life, self.session.world, self.session.made
        item = world.items.get(object)
        if item is None or not (self.wanted or entry.get("by_hand")):
            return None
        meant = f" It should be: {item.about}." if item.about else ""
        try:
            problems = [f"This touches nothing else, so it floats: {name}" for name in found["loose"]]
            if connection.sees:
                self.crafting["creating"] = "composing"
                await self.session.broadcast(self.status())
                measured = "".join(f"\n{p}." for p in problems)
                reply = await self.ask(connection, CREATOR, f"YOU STEP BACK from {object}, an object of your own design{f', {item.title!r}' if item.title else ''}, and look at it, from the "
                                       f"front left and beside that from the front.{meant}{measured}", STEPPING_BACK, found["picture"])
                problems = next((args.get("problems") for tool, args in reply.calls if tool == "step_back" and args), None)
                problems = [" ".join(str(p).split())[:300] for p in problems if str(p).strip()][:4] if isinstance(problems, list) else []
            answer, error = {"code": item.code}, ""
            for _ in range(CRAFT_TRIES - 1 if problems else 0):
                self.crafting["creating"] = "composing"
                await self.session.broadcast(self.status())
                say = (Creating.again(world, item, answer, error) if error else
                       f"{Creating.at(item)}{meant} When you stepped back to look at it, you saw this:\n" + "\n".join(f"- {p}" for p in problems) +
                       f"\nPut that right and leave the rest as it is. Send the whole code again. The code now:\n{item.code}")
                reply = await self.ask(connection, CREATOR, say, DESIGNING, think=False)
                if self.life != life or world.items.get(object) is not item:
                    return None
                answer = Creating.answer(reply)
                if not answer:
                    return None
                self.crafting["creating"] = "creating"
                await self.session.broadcast(self.status())
                done = await asyncio.shield(self.session.run("build_object", {"object": object, "title": item.title, "about": item.about, "code": answer["code"],
                                                                                 "same_height": True}))
                if done["ok"]:
                    if self.life == life:
                        action["creation"], action["problems"] = Creating.made(world, object), problems
                    text = done["message"] if redesigned else done["message"].replace("Redesigned", "Created", 1)
                    return {**done, "message": f"{text} You stepped back to look at it and put this right: {'; '.join(p.rstrip('.') for p in problems)}."}
                error = done["message"].removeprefix("Error: ")
                log.info("Asking again: %s", error)
        except ConnectionProblem as problem:
            log.info("Left the object as it is: %s", problem)
        except asyncio.CancelledError:      # paused while it was thinking about it
            if asyncio.current_task().cancelling():
                raise
        return None

    @staticmethod
    def intent(history):
        """The end of the message: where the robot is with its plan."""
        plan, done, failed, walks, over = progress(history)
        thought = fresh_thought(history)
        then = f' You took stock and thought: "{thought}" Now make ' if thought else " Take stock."
        if plan is None:
            return "None yet." + then + ("one." if thought else "")
        if over:
            return {"done": "None. You have done every action of the last one.", "ended": "None. You ended the last one.",
                    "failed": f"None. You gave up the last one after {failed} failed tries.",
                    "wandered": "None. You gave up the last one, because you kept walking without doing its next action."}[over] + then + ("the next one." if thought else "")
        marks = {done: " (next)", **{n: " (done)" for n in range(done)}}
        steps = "".join(f"\n{n + 1}. {step}{marks.get(n, '')}" for n, step in enumerate(plan.get("steps") or ()))
        text = plan["plan"] + (steps or f"\n{done} of at most {MAX_STEPS} actions done.")
        if walks:
            text += f"\nYou walked, but action {done + 1} is still to be done: {plan['steps'][done]}. Walking doesn't do it. Use the tool that does."
        return text + (f"\n{failed} of your tries failed. After {MAX_FAILURES} the plan is over." if failed else "")

    def message(self, history, limit, offered, intent):
        """Memory, senses and plan. When memory outgrows the context, older chapters are cut down to an outline, and if that isn't enough
        the oldest go. A good piece at a time, because the model reads much faster when the start of the message is the same as last turn."""
        senses = f"WHAT YOU SENSE NOW\n{self.session.world.describe()}\n\nYOUR PLAN\n{intent}"
        room = int((self.settings.server["context"] - limit) * self.letters_per_token * FULL) - fixed(offered, in_character(SYSTEM, self.settings.personality)) - len(senses) - 200
        parts = [chapter for chapter in chapters(history) if chapter[-1]["id"] >= self.oldest]
        texts = [[(e["id"], remember(e, max(400, room // 3))) for e in chapter if e["id"] >= self.oldest] for chapter in parts]

        def shorten(n):
            last, short = parts[n][-1]["id"], outline(parts[n])
            texts[n] = [(last, short)] if short else []
            self.whole = max(self.whole, last + 1)

        def size():
            return sum(len(text) + 1 for chapter in texts for _, text in chapter)

        old = [n for n, chapter in enumerate(parts) if chapter[-1]["id"] < self.whole]
        for n in old:
            shorten(n)
        full = size() > room
        if full:
            # The latest two plans stay as they are: the one it is busy with, or has just finished, and the one before that.
            planned = [n for n, chapter in enumerate(parts) if any(e["kind"] == "plan" for e in chapter)]
            for n in range(len(old), planned[-2] if len(planned) > 1 else 0):
                if size() <= room * 0.7:
                    break
                shorten(n)
        kept = [memory for chapter in texts for memory in chapter]
        if full and size() > room * 0.7:
            left = size()
            while kept and left > room * 0.7:
                left -= len(kept.pop(0)[1]) + 1
            self.oldest = kept[0][0] if kept else history[-1]["id"] + 1
        lines = [text for _, text in kept] or ["Nothing yet."]
        if history and self.whole > history[0]["id"] and self.whole > self.oldest:
            lines.insert(0, "(Of your older plans you remember only what you thought, wanted and read, and how they ended.)")
        if history and self.oldest > history[0]["id"]:
            lines.insert(0, "(Older memories have faded.)")
        return "WHAT YOU REMEMBER\n" + "\n".join(lines) + "\n\n" + senses


def fixed(offered, told=SYSTEM):
    """Length of the part of each request that isn't the message."""
    return len(told) + len(json.dumps(offered))
