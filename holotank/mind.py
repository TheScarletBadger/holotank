"""The robot's mind. It takes stock and makes a plan in broad strokes, carries it out turn by turn, then takes stock again."""
import asyncio
import json
import logging
import re
import time
from collections import deque

import aiohttp

from .catalogue import SPECS
from .connections import CONNECTIONS, ConnectionProblem
from .paint import PATTERNS, SURFACES
from .settings import Settings
from .tools import TOOLS

log = logging.getLogger("holotank")

SYSTEM = """\
You now have a body: a small robot standing in a room, 10 by 10 metres and 4 metres high. The tools you have are what your \
body can do. The room and everything in it stay as you leave them.

Nobody is giving you instructions and there is no task. There is no user in this conversation, only you and the room. Your \
memory and senses arrive by themselves each turn. From here on, every choice is yours.

Your body can walk, sit, switch lights on and off, make, change and remove furniture, lights, plants and other objects, and \
paint the walls, floor and ceiling with colours, patterns or your own drawings. What you sense of the room is complete: nothing \
is hidden.

You live in plans. First you take stock and settle on something you want, in broad strokes. Then you carry it out with your \
tools, one or several in a turn, over as many turns as it takes. Then you take stock again.

Positions are [x, y] in metres: x runs west to east, y runs south to north, and [0, 0] is the centre of the room."""

PLAN_TURNS = 8            # turns spent on a plan before the robot takes stock again
MAX_ACTIONS = 8           # in one turn
SHOWN = 300               # log entries sent to a browser when it opens
RETRY = (3, 10, 30)       # seconds to wait after each failure in a row, then give up
MAX_LOG = 20_000_000      # bytes before a new log file is started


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
COLOR = words('A colour name or "#rrggbb"')
SIZE = either('"small", "medium" or "large", or a list of numbers in metres: [width, depth, height], [width, depth] for rugs, '
              '[width, height] for things on walls')
TARGET = numbers("Spotlights only: the point on the floor it shines at")
ABILITIES = {
    "move": ("Walk somewhere, turn to face something, or both.",
             {"to": either('[x, y], a wall, a corner, or the id of an object or painted layer'), "face": FACING}, ()),
    "conjure_object": ("Make an object appear.",
                       {"type": words("What to make", SPECS), "at": WHERE, "facing": FACING, "color": COLOR, "size": SIZE,
                        "target": TARGET}, ("type", "at")),
    "modify_object": ("Move, turn, recolour or resize an object that is in the room.",
                      {"object": ITEM, "at": WHERE, "facing": FACING, "color": COLOR, "size": SIZE, "target": TARGET}, ("object",)),
    "remove_object": ("Make an object disappear.", {"object": ITEM}, ("object",)),
    "use_object": ("Sit on a seat, or switch a light on or off.", {"object": ITEM}, ("object",)),
    "paint_surface": (
        "Paint a wall, the floor or the ceiling. Give one of color, pattern or art. Leave out at and size to cover the whole surface. "
        "Layers stack, so a drawing can go on top of a background.",
        {"surface": words("Which surface", SURFACES), "color": COLOR, "pattern": words("A ready-made pattern", PATTERNS),
         "colors": {"type": "array", "items": {"type": "string"}, "description": "Colours for the pattern, background first"},
         "art": words("Your own drawing of anything, as a complete SVG: <svg viewBox='0 0 100 100'>...</svg>"),
         "at": numbers("The middle of the painted area: [position along the wall, height above the floor], or [x, y] on the floor and ceiling"),
         "size": numbers("[width, height] of the painted area in metres"),
         "repeat": {"type": "number", "description": "Repeat a pattern or drawing every so many metres, like wallpaper"},
         "name": words('A short name for the layer, such as "window"')}, ("surface",)),
    "remove_paint": ("Take off one layer of paint, or strip a whole surface.",
                     {"layer": words("A painted layer's id"), "surface": words("A surface to strip", SURFACES)}, ()),
    "wait": ("Do nothing for a while and stay as you are.", {"seconds": {"type": "number", "description": "1 to 30"}}, ()),
}


def schema(name, text, options, needed):
    return {"type": "function", "function": {"name": name, "description": text, "parameters": {
        "type": "object", "properties": options, "required": list(needed)}}}


# Offered in turn, never together: given the choice, models plan and plan and never act.
PLANNING = [schema("make_plan", "Take stock of your situation and the room, then settle on what you want to do for the next while.", {
    "assessment": words("How things stand: what you notice about the room and yourself, and what you make of it"),
    "plan": words("What you want, in broad strokes: one short sentence starting with 'I want to'. An aim that takes several "
                  "actions, not the next action. It appears in a thought bubble beside your head")}, ("assessment", "plan"))]
ACTING = [schema(name, *ability) for name, ability in ABILITIES.items()] + [
    schema("finish_plan", "Say that your plan is done, or that you no longer want it. You then take stock and make a new one.",
           {"outcome": words("How it turned out, in one short sentence")}, ("outcome",))]


def tidy(args):
    """Arguments as the tools expect them. Models often leave options empty or put lists in quotes."""
    result = {}
    for name, value in args.items():
        if isinstance(value, str) and name not in ("art", "name"):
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


# ---- the log, which is also the robot's memory -----------------------------------------


class Journal:
    def __init__(self, file):
        self.file = file
        self.entries = deque(maxlen=2000)
        if file.exists():
            if file.stat().st_size > MAX_LOG:
                file.rename(file.with_name(f"{file.stem}-until-{time.strftime('%Y-%m-%d-%H%M%S')}.jsonl"))
            else:
                for line in file.read_text(encoding="utf-8", errors="replace").splitlines():
                    try:
                        entry = json.loads(line)
                        if entry["kind"] in ("plan", "turn", "note", "reset") and isinstance(entry["id"], int):
                            self.entries.append(entry)
                    except (ValueError, KeyError, TypeError):
                        continue        # a line cut short when the window was closed
        self.next_id = max((e["id"] for e in self.entries), default=0) + 1

    def new(self, kind, **fields):
        entry = {"id": self.next_id, "time": time.time(), "kind": kind, **fields}
        self.next_id += 1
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
        """Plans and turns since the room was last reset, oldest first."""
        found = []
        for entry in reversed(self.entries):
            if entry["kind"] == "reset":
                break
            if entry["kind"] in ("plan", "turn"):
                found.append(entry)
        return found[::-1]


def current_plan(life):
    """The plan being carried out and the turns spent on it so far, or (None, 0)."""
    worked = 0
    for entry in reversed(life):
        if entry["kind"] == "plan":
            return entry, worked
        if any(a["tool"] == "finish_plan" and a["ok"] for a in entry["actions"]):
            break
        worked += 1
    return None, 0


def remember(entry):
    """One plan or turn as the robot remembers it."""
    if entry["kind"] == "plan":
        return f"You took stock: {entry['assessment']}\nYour plan: {entry['plan']}"
    lines = []
    for action in entry["actions"]:
        if action["tool"] == "finish_plan" and action["ok"]:
            lines.append(f"You finished the plan: {action['args'].get('outcome', '')}")
            continue
        shown = ", ".join(f"{k}: {'(your drawing)' if k == 'art' else json.dumps(v, ensure_ascii=False)[:160]}"
                          for k, v in (action["args"] or {}).items())
        lines += [f"You did: {action['tool']}, {shown or 'as it is'}", f"Result: {action['result'] or 'You stopped halfway.'}"]
    return f"Turn {entry['turn']}. " + "\n".join(lines or ["You called no tool, so your body did nothing."])


# ---- the mind ------------------------------------------------------------------------


class Mind:
    def __init__(self, session, folder):
        self.session = session
        self.settings = Settings(folder / "settings.json")
        self.journal = Journal(folder / "log.jsonl")
        self.state, self.detail = "paused", ""
        self.wanted = False             # should it be running?
        self.task = self.thinking = self.connection = self.http = None
        self.prepared = None            # the settings the model was made ready with
        self.preparing = asyncio.Lock()
        self.stopping = asyncio.Event()
        self.oldest = 0                 # id of the oldest turn still remembered
        self.life = 0                   # goes up each time the room is reset
        self.letters_per_token = 3.0
        self.background = set()

    # -- what the browser sees

    def status(self):
        plan, _ = current_plan(self.journal.life())
        return {"type": "mind", "state": self.state, "detail": self.detail, "running": self.wanted,
                "model": self.settings.server["model"], "plan": plan and {"id": plan["id"], "text": plan["plan"]}}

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
        if finished:
            self.journal.keep(entry)
        await self.session.broadcast({"type": "log", "entries": [entry]})

    async def note(self, text):
        log.warning("%s", text)
        await self.write(self.journal.new("note", text=text))

    # -- controls

    def start(self):
        self.wanted = True
        self.stopping.clear()
        if not self.task or self.task.done():
            self.prepared = None        # the model may have been unloaded or changed in the meantime
            self.task = asyncio.ensure_future(self.live())

    async def pause(self):
        self.wanted = False
        self.stopping.set()
        self.interrupt()
        await self.session.broadcast(self.status())

    def interrupt(self):
        if self.thinking and not self.thinking.done():
            self.thinking.cancel()

    async def reset(self):
        """Empty the room. The robot starts afresh, though the log keeps what happened before."""
        self.life += 1
        self.interrupt()
        done = await self.session.run("reset", {})
        self.interrupt()        # it may have begun thinking about the old room again
        self.oldest = 0
        await self.write(self.journal.new("reset"))
        await self.session.broadcast(self.status())
        return done

    def apply(self):
        """Settings changed. Load the model now if the robot is paused; otherwise the next turn does it."""
        if self.task and not self.task.done():
            return

        async def load():
            try:
                await self.ready()
                await self.show("paused", "")
            except ConnectionProblem as problem:
                await self.show("paused", "")
                await self.note(str(problem))
        self.later(load())

    async def close(self):
        self.wanted = False
        tasks = [t for t in (self.task, self.thinking, *self.background) if t and not t.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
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
            wanted = (self.settings.kind, *(self.settings.server[k] for k in ("address", "model", "context", "gpu", "key")))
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

    async def turn(self, connection):
        history, life = self.journal.life(), self.life
        plan, worked = current_plan(history)
        planning = plan is None or worked >= PLAN_TURNS
        offered = PLANNING if planning else ACTING
        limit = max(1500, min(6000, self.settings.server["context"] // 3))
        message = self.message(history, limit, offered, self.intent(plan, worked))
        await self.show("planning" if planning else "thinking")
        self.thinking = asyncio.ensure_future(connection.chat(SYSTEM, message, offered, self.settings.data["temperature"], limit))
        reply = await self.thinking
        if reply.prompt_tokens > 200:
            self.letters_per_token = max(1.5, min(5.0, (len(message) + fixed(offered)) / reply.prompt_tokens))
        if self.life != life:
            return
        if planning:
            made = next((args for tool, args in reply.calls if tool == "make_plan" and args and args.get("plan")), None)
            if made is None:        # some models just say it
                said = re.search(r"I want to [^.!?\n]{4,250}[.!?]?", reply.text)
                if not said:
                    raise ConnectionProblem("The model ran out of room before making a plan." if reply.cut_off
                                            else "The model answered without making a plan.")
                made = {"plan": said[0]}
            text = " ".join(str(made["plan"]).split())[:300]
            log.info("Plan: %s", text)
            await self.write(self.journal.new("plan", plan=text, assessment=str(made.get("assessment") or "").strip()[:2000],
                                              reasoning=reply.reasoning))
            await self.show("planning")
            return
        number = next((e["turn"] for e in reversed(history) if e["kind"] == "turn"), 0) + 1
        entry = self.journal.new("turn", turn=number, reasoning=reply.reasoning, actions=[])
        if not reply.calls:
            entry["said"] = reply.text[:400] or ("(ran out of room while thinking)" if reply.cut_off else "")
        await self.show("acting")
        try:
            for tool, args in reply.calls[:MAX_ACTIONS]:
                if not self.wanted or self.life != life:
                    break
                if not await self.act(entry, tool, args) or tool == "finish_plan":
                    break       # later steps may have depended on one that failed, so think again
        finally:
            if self.life == life:       # otherwise it belongs to a room that is gone
                await self.write(entry)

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
            ok, result = False, f'Error: There is no tool called "{tool}". Tools: {", ".join(TOOLS)}, finish_plan.'
        else:
            done = await asyncio.shield(self.session.run(tool, args))
            ok, result = done["ok"], done["message"]
        action["ok"], action["result"] = ok, result
        await self.write(entry, finished=False)
        return ok

    @staticmethod
    def intent(plan, worked):
        """The end of the message: where the robot is with its plan."""
        if plan is None:
            return "None. Take stock and make one."
        turns = f"{worked} turn{'' if worked == 1 else 's'}"
        if worked >= PLAN_TURNS:
            return (f"{plan['plan']} You have worked on it for {turns}. Take stock now: settle on what you want next, whether that "
                    "is something new or more of the same.")
        return plan["plan"] + (f" ({turns} so far. If it is done well enough, call finish_plan.)" if worked else "")

    def message(self, history, limit, offered, intent):
        """Memory, senses and plan. When memory outgrows the context the oldest part goes, a good piece at a time,
        because the model reads much faster when the start of the message is the same as last turn."""
        senses = f"WHAT YOU SENSE NOW\n{self.session.world.describe()}\n\nYOUR PLAN\n{intent}"
        room = int((self.settings.server["context"] - limit) * self.letters_per_token * 0.95) - fixed(offered) - len(senses) - 200
        kept = [(e["id"], remember(e)) for e in history if e["id"] >= self.oldest]
        if sum(len(m) + 1 for _, m in kept) > room:
            while kept and sum(len(m) + 1 for _, m in kept) > room * 0.7:
                kept.pop(0)
            self.oldest = kept[0][0] if kept else (history[-1]["id"] + 1 if history else 0)
        lines = [m for _, m in kept] or ["Nothing yet."]
        if history and len(kept) < len(history):
            lines.insert(0, "(Older memories have faded.)")
        return "WHAT YOU REMEMBER\n" + "\n".join(lines) + "\n\n" + senses


def fixed(offered):
    """Length of the part of each request that isn't the message."""
    return len(SYSTEM) + len(json.dumps(offered))
