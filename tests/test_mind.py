import asyncio
import base64
import inspect
import json
import re
import sys
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import server
from holotank import mind as minds
from holotank import tools
from holotank.connections import CONNECTIONS, ConnectionProblem
from holotank.catalogue import SPECS
from holotank.mind import FULL, ACTING, LOOKING, MAX_WALKS, MIRROR, PAINTER, PLANNING, READING, SEEING, SIGNWRITER, STOCK, SYSTEM, TAKING_STOCK, TOLD, Journal, Mind, \
    in_character, by_walking, chapters, current_plan, fixed, fresh_thought, listed_steps, one_sentence, options, outline, progress, remember, tidy
from holotank.poems import POEMS
from holotank.settings import MAX_PERSONALITY, Settings, SettingsError, clean_address
from holotank.world import ToolError, World
from helpers import run


def call(name, **args):
    """A tool call as the model makes it. Everything conjured needs a direction; facing=None leaves it out."""
    if name == "conjure_object":
        args.setdefault("facing", "south")
    return {"id": "1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def says(*calls, content="", reasoning="Let me see.", finish="tool_calls"):
    return {"choices": [{"message": {"role": "assistant", "content": content, "reasoning_content": reasoning, "tool_calls": list(calls)},
                         "finish_reason": finish}], "usage": {"prompt_tokens": 1500, "completion_tokens": 90}}


def plans(text="I want to make this place cosy.", steps=("Look", "Make a sofa", "Sit", "Walk", "Rest")):
    return says(call("make_plan", objective=text, actions=steps))


def bare():
    return says(call("take_stock", thought="It is bare."), reasoning="Hm.")


def offered(request):
    return {t["function"]["name"] for t in request["tools"]}


JPEG = b"\xff\xd8 a picture \xff\xd9"
PHOTO = "data:image/jpeg;base64," + base64.b64encode(JPEG).decode()


class FakeModel:
    """An OpenAI-style server that gives these answers in turn, then waits to be asked no more.
    Requests to take stock are kept apart, in `stocks`. They get the answers in `thoughts` (None: no answer), then always the same one."""

    def __init__(self, *answers, delay=0, thoughts=()):
        self.answers, self.asked, self.delay = list(answers), [], delay
        self.thoughts, self.stocks = list(thoughts), []
        self.dropped = 0

    async def chat(self, request):
        asked = await request.json()
        if offered(asked) == {"take_stock"}:
            self.stocks.append(asked)
            answer = self.thoughts.pop(0) if self.thoughts else bare()
            if answer is None:
                await asyncio.sleep(30)
            return web.json_response(answer, status=answer.pop("status", 200))
        self.asked.append(asked)
        try:
            if not self.answers:
                await asyncio.sleep(30)
            await asyncio.sleep(self.delay)
        except asyncio.CancelledError:
            self.dropped += 1
            raise
        answer = self.answers.pop(0)
        return web.json_response(answer, status=answer.pop("status", 200))

    async def models(self, _):
        return web.json_response({"data": [{"id": "tiny"}, {"id": "text-embedding-x"}]})

    def app(self):
        app = web.Application()
        app.add_routes([web.post("/v1/chat/completions", self.chat), web.get("/v1/models", self.models)])
        return app


async def quick_run(self, name, args):
    """Session.run without waiting for the robot's legs."""
    async with self.lock:
        try:
            if name == "build_object":
                args = {**args, "built": await self.build(args["code"])}
            finish = tools.start(self.world, name, args)
            while self.world.moving:
                self.world.step(1 / 10)
            return {"ok": True, "message": finish()} | (self.world.awaiting() if name in tools.TOOLS else {})
        except ToolError as error:
            return {"ok": False, "message": f"Error: {error}"}


def live(tmp_path, monkeypatch, model, steps, fast=True, **options):
    """Run steps(mind, client) with the real app connected to a stand-in model."""
    if fast:
        monkeypatch.setattr(server.Session, "run", quick_run)
        monkeypatch.setattr(minds, "RETRY", (0.05, 0.05, 0.05))
        monkeypatch.setattr(minds, "LINGER", 0.05)
        monkeypatch.setattr(Mind, "rest", lambda self, s: asyncio.sleep(min(max(s, 0), 0.02)))

    async def go():
        async with TestServer(model.app()) as fake, TestClient(TestServer(server.make_app(tmp_path / "room.json"))) as client:
            mind = client.server.app[server.MIND]
            mind.settings.change({"kind": "openai", "servers": {"openai": {"address": str(fake.make_url("/")), "model": "tiny", **options}}})
            return await steps(mind, client)
    return asyncio.run(asyncio.wait_for(go(), 25))


def deeds(mind):
    """The log without the thoughts between plans."""
    return [e for e in mind.journal.entries if e["kind"] != "thought"]


async def until(check, seconds=6):
    for _ in range(int(seconds * 100)):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("never happened")


# ---- turns -----------------------------------------------------------------------


def test_plans_are_made_carried_out_and_finished(tmp_path, monkeypatch):
    model = FakeModel(
        plans(steps=("Make a sofa", "Sit", "Walk", "Rest", "Look")),
        says(call("conjure_object", type="sofa", at=[0, 2], color=None)),
        says(call("use_object", object="sofa_1"), call("move", to="north-east corner")),
        says(call("finish_plan", outcome="It feels like home."), call("move", to=[0, 0])),
        plans("I want to see the sky."))

    async def steps(mind, client):
        async with client.ws_connect("/ws") as ws:
            assert (await client.post("/api/mind", json={"run": True})).status == 200
            await until(lambda: len(model.asked) == 6)
            seen = []
            while not seen or (seen[-1].get("plan") or {}).get("text") != "I want to see the sky." or seen[-1]["state"] != "thinking":
                seen.append(await ws.receive_json(timeout=3))
            return seen, list(mind.journal.entries)

    seen, entries = live(tmp_path, monkeypatch, model, steps)
    states = [(m["state"], m["plan"] and m["plan"]["text"]) for m in seen if m["type"] == "mind"]
    cosy = "I want to make this place cosy."
    for state in (("reflecting", None), ("planning", None), ("planning", cosy), ("thinking", cosy), ("acting", cosy), ("planning", None)):
        assert state in states
    assert [e["kind"] for e in entries] == ["thought", "plan", "turn", "turn", "turn", "thought", "plan"] and [e["turn"] for e in entries[2:5]] == [1, 2, 3]
    assert entries[0]["text"] == "It is bare." and entries[0]["reasoning"] == "Hm." and entries[1]["reasoning"] == "Let me see."
    assert "the north-east corner" in entries[3]["actions"][1]["result"]
    assert len(entries[4]["actions"]) == 1                  # nothing more is done once the plan is finished
    acting = set(tools.TOOLS) - {"look_at"} | {"finish_plan"}        # this model can't look at pictures
    assert [offered(r) for r in model.asked] == [{"make_plan"}, acting, acting, acting, {"make_plan"}, acting]
    said = [r["messages"][1]["content"] for r in model.asked]
    assert model.asked[0]["messages"][0]["role"] == "system" and "every choice is yours" in model.asked[0]["messages"][0]["content"]
    assert said[0].startswith("WHAT YOU REMEMBER\nYou took stock and thought: It is bare.\n\n") and said[0].endswith('YOUR PLAN\nNone yet. You took stock and thought: "It is bare." Now make one.')
    assert f"YOUR PLAN\n{cosy}\n1. Make a sofa (next)" in said[1] and f"You took stock and thought: It is bare.\nYour plan: {cosy}\n1. Make a sofa\n2." in said[1]
    assert "Turn 1. You did: conjure_object, type: \"sofa\", at: [0, 2], facing: \"south\"\nResult: Conjured sofa_1" in said[2]
    assert said[3].endswith("3. Walk (done)\n4. Rest (next)\n5. Look")
    assert "You ended the plan: It feels like home." in said[4] and said[4].endswith('None. You ended the last one. You took stock and thought: "It is bare." Now make the next one.')
    order = [said[2].index(w) for w in ("WHAT YOU REMEMBER", "WHAT YOU SENSE NOW", "YOUR PLAN\n")]
    assert order == sorted(order)


def test_a_thought_comes_first_and_the_plan_builds_on_it(tmp_path, monkeypatch):
    model = FakeModel(plans(steps=["Look"]), says(call("move", face="east")), plans("I want to rest."), thoughts=[
        says(call("take_stock", thought="So much  <b>empty</b> space {here}. I should fill it.")), says(content="It still echoes.", reasoning="")])

    async def steps(mind, client):
        async with client.ws_connect("/ws") as ws:
            mind.start()
            await until(lambda: len(model.asked) == 4)
            seen = []
            while not seen or (seen[-1].get("plan") or {}).get("text") != "I want to rest.":
                seen.append(await ws.receive_json(timeout=3))
            return [m for m in seen if m["type"] == "mind"], list(mind.journal.entries)
    seen, entries = live(tmp_path, monkeypatch, model, steps, sees=True)
    assert [e["kind"] for e in entries] == ["thought", "plan", "turn", "thought", "plan"]
    assert [e["text"] for e in entries if e["kind"] == "thought"] == ["So much empty space {here}.", "It still echoes."]
    assert [offered(r) for r in model.stocks] == [{"take_stock"}] * 2 and all(r["messages"][0]["content"] == STOCK for r in model.stocks)
    first, second = (r["messages"][1]["content"] for r in model.stocks)
    assert first.endswith("YOUR PLAN\nNone yet. Take stock.") and second.endswith("None. You have done every action of the last one. Take stock.")
    assert "You took stock and thought: So much empty space {here}." in second and "Turn 1. You did: move" in second
    said = [r["messages"][1]["content"] for r in model.asked]
    assert said[0].endswith('None yet. You took stock and thought: "So much empty space {here}." Now make one.')
    assert "You took stock and thought: It still echoes." in said[2] and said[2].endswith('thought: "It still echoes." Now make the next one.')
    bubbles = [m["bubble"]["text"] for m in seen if m["bubble"]]
    assert [b for n, b in enumerate(bubbles) if b != (bubbles[n - 1] if n else "")] == [
        "So much empty space {here}.", "I want to make this place cosy.", "It still echoes.", "I want to rest."]
    assert ("planning", "It still echoes.") in [(m["state"], m["bubble"] and m["bubble"]["text"]) for m in seen]


def test_a_thought_is_kept_when_the_plan_has_to_wait(tmp_path, monkeypatch):
    """The robot is paused after its thought, does something by hand and is started again: it goes straight on to the plan."""
    model = FakeModel(says(call("think", thought="A fine poem.")), plans(), says(call("wait")))

    async def steps(mind, client):
        await mind.write(mind.journal.new("thought", text="It is quiet.", reasoning=""))
        for text in ('conjure_object(type="book", at=[0, 2])', 'use_object(object="book_1")'):
            assert (await (await client.post("/api/command", json={"text": text})).json())["ok"]
        await until(lambda: not mind.background)
        mind.start()
        await until(lambda: len(model.asked) == 4)
        return list(mind.journal.entries)
    entries = live(tmp_path, monkeypatch, model, steps)
    assert not model.stocks and [e["kind"] for e in entries[:3]] == ["thought", "turn", "plan"]
    assert 'thought: "It is quiet." Now make one.' in model.asked[1]["messages"][1]["content"]
    assert Journal(tmp_path / "log.jsonl").entries[0]["text"] == "It is quiet."


def test_no_thought_is_trouble(tmp_path, monkeypatch):
    model = FakeModel(thoughts=[says(content="", finish="length"), *(says(content=" ") for _ in range(3))])

    async def steps(mind, client):
        mind.start()
        await until(lambda: mind.state == "paused" and len(model.stocks) == 4)
        return [e["text"] for e in mind.journal.entries]
    notes = live(tmp_path, monkeypatch, model, steps)
    assert len(notes) == 4 and "ran out of room before it had a thought" in notes[0] and "without a thought" in notes[3] and not model.asked


def test_a_reset_during_the_thought_starts_over(tmp_path, monkeypatch):
    model = FakeModel(plans())

    async def steps(mind, client):
        monkeypatch.setattr(minds, "LINGER", 5)
        monkeypatch.setattr(Mind, "rest", lambda self, s: asyncio.sleep(0.3 if s > 2 else 0.01))        # the plan is made, the thought still shows
        mind.start()
        await until(lambda: len(model.asked) == 1 and not model.answers)
        await asyncio.sleep(0.1)
        assert [e["kind"] for e in mind.journal.entries] == ["thought"]
        await client.post("/api/command", json={"text": "reset()"})
        await until(lambda: len(model.asked) == 2)
        assert [e["kind"] for e in mind.journal.entries] == ["thought"] and len(model.stocks) == 2
    live(tmp_path, monkeypatch, model, steps)


@pytest.mark.parametrize("said, kept", [
    ("The room feels calm now. I should add a lamp.", "The room feels calm now."), ("It is 0.5 m from the wall, and I like it.",) * 2,
    ("Mr. Browning would like it here! Next, a sofa.", "Mr. Browning would like it here!"), ("  Quiet\n and</div> still ", "Quiet and still"), (None, ""),
    ('I made "The Void." It suits this place.', 'I made "The Void."'), ("I am at [0, 2]. Next, (maybe) a sofa.", "I am at [0, 2]."), ("word " * 100, "word " * 59 + "word...")])
def test_a_thought_is_one_sentence(said, kept):
    assert one_sentence(said) == kept


def test_a_plan_is_over_once_its_actions_are_done(tmp_path, monkeypatch):
    turns = lambda *ways: says(*(call("move", face=d) for d in ways))
    model = FakeModel(plans("I want to look around.", steps=["Look east", "Look west"]), turns("east", "west", "south"),
                      plans("I want to spin.", steps=[f"{n}. Turn" for n in range(1, 9)]), turns("east", "west"), turns("east"),
                      turns("north", "south", "west", "east"), plans("I want to rest.", steps=["Sit"]))

    async def steps(mind, client):
        async with client.ws_connect("/ws") as ws:
            mind.start()
            await until(lambda: len(model.asked) == 8)
            seen = []
            while not seen or (seen[-1].get("plan") or {}).get("text") != "I want to rest.":
                seen.append(await ws.receive_json(timeout=3))
        return [m["plan"] and (m["plan"]["text"], m["plan"]["done"]) for m in seen if m["type"] == "mind"], deeds(mind)
    seen, entries = live(tmp_path, monkeypatch, model, steps)
    assert [len(e["actions"]) if e["kind"] == "turn" else e["steps"] for e in entries] == [
        ["Look east", "Look west"], 2, ["Turn"] * 5, 2, 1, 2, ["Sit"]]      # never more than was listed, never more than five
    said = [r["messages"][1]["content"] for r in model.asked]
    assert said[1].endswith("YOUR PLAN\nI want to look around.\n1. Look east (next)\n2. Look west")
    assert "Your plan: I want to look around.\n1. Look east\n2. Look west\nTurn 1." in said[2]
    assert said[2].endswith("YOUR PLAN\nNone. You have done every action of the last one. You took stock and thought: \"It is bare.\" Now make the next one.")
    assert said[4].endswith("1. Turn (done)\n2. Turn (done)\n3. Turn (next)\n4. Turn\n5. Turn")
    assert [offered(r) == {"make_plan"} for r in model.asked] == [True, False, True, False, False, False, True, False]
    assert [seen.index(("I want to spin.", n)) for n in range(5)] == sorted(seen.index(("I want to spin.", n)) for n in range(5))
    assert ("I want to spin.", 5) not in seen and None in seen
    # The plan is still there after a restart.
    assert current_plan(Journal(tmp_path / "log.jsonl").life())[0]["plan"] == "I want to rest."


def test_three_failed_tries_end_a_plan(tmp_path, monkeypatch):
    model = FakeModel(plans(), says(call("use_object", object="lamp_9"), call("move", face="east")), says(call("move", face="west")),
                      says(content="move(face=east)"), says(call("use_object", object="lamp_9")), plans("I want to rest."))

    async def steps(mind, client):
        mind.start()
        await until(lambda: len(model.asked) == 7)
        return deeds(mind)
    entries = live(tmp_path, monkeypatch, model, steps)
    assert [e["kind"] for e in entries] == ["plan", "turn", "turn", "turn", "turn", "note", "plan"]
    assert "3 tries failed" in entries[5]["text"]
    said = [r["messages"][1]["content"] for r in model.asked]
    assert said[4].endswith("5. Rest\n2 of your tries failed. After 3 the plan is over.") and "1. Look (done)" in said[4]
    assert said[5].endswith("None. You gave up the last one after 3 failed tries. You took stock and thought: \"It is bare.\" Now make the next one.")


def test_reading_by_hand_does_not_use_up_a_plan():
    turn = lambda **more: {"kind": "turn", "turn": 1, "actions": [{"tool": "use_object", "ok": True}], **more}
    plan = {"kind": "plan", "plan": "I want to read.", "steps": ["Read", "Rest"]}
    assert current_plan([plan, turn(by_hand=True), turn()]) == (plan, 1) and current_plan([plan, turn(), turn()]) == (None, 0)
    old = {"kind": "plan", "plan": "I want to read."}       # from before plans had a list
    assert current_plan([old] + [turn()] * 4) == (old, 4) and current_plan([old] + [turn()] * 5) == (None, 0)


@pytest.mark.parametrize("step", [
    "Walk to [2.0, 2.0]", "Move to table_1", "Move closer to the sofa", "Go to the reading chair", "Step back to the middle of the room", "move north wall",
    "Walk to a good place to sit", "Return to the painting", "Turn to face the north wall", "Take a few steps back", "Go back to chair_1", "Explore"])
def test_steps_that_walking_does(step):
    assert by_walking(step, {"to": [2, 2]}) and by_walking(step, {"face": "east"})


@pytest.mark.parametrize("step", [
    "Sit on the chair", "Go and sit on chair_1", "Go sit down", "Walk to the canvas and paint a picture", "Make a vase", "Put vase on table_1",
    "Then read a poem", "Turn on the lamp", "Turn the lamp off", "Move the sofa to the north wall", "Look at the sign", "Walk to the wall, then look at it",
    "Rest on the sofa", "Erase chair_1", "Then get rid of the old rug", "Move creation_1 to the window", "Relocate the desk", "I will create a rug", "Paint waves on the floor around the chair", "Take a seat", "Write on the sign"])
def test_steps_that_walking_does_not_do(step):
    assert not by_walking(step, {"to": [2, 2]})
    assert by_walking(step, {"face": "east"}) is (step == "Look at the sign" or "then look" in step)      # turning to it is a way of looking


def did(*tools, ok=True):
    return {"kind": "turn", "turn": 1, "actions": [{"tool": tool, "args": {"to": [1, 1]} if tool == "move" else {}, "ok": ok} for tool in tools]}


def test_walking_only_ticks_off_walks():
    plan = {"kind": "plan", "plan": "I want to rest.", "steps": ["Walk to [2, 2]", "Make a chair", "Sit on the chair"]}
    assert progress([plan, did("move")])[1:] == (1, 0, 0, "")
    assert progress([plan, did("move", "conjure_object", "move")])[1:] == (2, 0, 1, "")          # it still has to sit down
    assert progress([plan, did("move", "conjure_object", "move"), did("use_object")])[1:] == (3, 0, 0, "done")
    assert progress([plan, did("conjure_object")])[1:] == (2, 0, 0, "")                          # that walk wasn't needed
    assert progress([plan, did("move", "move"), did("move", ok=False)])[1:] == (1, 1, 1, "")
    ending = {**plan, "steps": ["Make a chair", "Walk to the corner"]}
    assert progress([ending, did("conjure_object")])[1:] == (1, 0, 0, "") and progress([ending, did("conjure_object", "move")]).over == "done"
    assert progress([plan, did(*["move"] * MAX_WALKS)]).over == "" and progress([plan, did(*["move"] * (MAX_WALKS + 1))]).over == "wandered"


def test_a_robot_that_keeps_walking_is_told_and_then_takes_stock(tmp_path, monkeypatch):
    walk = lambda x: says(call("move", to=[x, 0]))
    model = FakeModel(plans(steps=("Walk to [1, 0]", "Make a vase")), *(walk(x) for x in (1, 2, 3, 2, 1)), plans("I want to rest."))

    async def steps(mind, client):
        mind.start()
        await until(lambda: len(model.asked) == 8)
        return deeds(mind)
    entries = live(tmp_path, monkeypatch, model, steps)
    said = [r["messages"][1]["content"] for r in model.asked]
    assert said[2].endswith("1. Walk to [1, 0] (done)\n2. Make a vase (next)")
    assert said[3].endswith("You walked, but action 2 is still to be done: Make a vase. Walking doesn't do it. Use the tool that does.")
    assert [e["actions"][0]["done"] for e in entries if e["kind"] == "turn"] == [1] * 5
    assert "4 walks in a row" in entries[6]["text"] and "you kept walking" in said[6] and offered(model.asked[6]) == {"make_plan"}


def test_lists_of_actions_are_understood():
    assert listed_steps("1. Sit down 2. Read") == listed_steps(["- Sit down", " 2) Read "]) == listed_steps('["Sit down", "Read"]') == ["Sit down", "Read"]
    assert listed_steps([{"tool": "move", "to": "north wall"}, ""]) == ["move north wall"]
    assert listed_steps(None) == listed_steps("") == [] and len(listed_steps("abcdefgh".replace("", "\n"))) == 5


def test_a_plan_in_plain_words_counts_and_no_plan_is_trouble(tmp_path, monkeypatch):
    model = FakeModel(says(content="The room is bare. I want to paint it blue. Then rest."), says(call("make_plan", objective="I want more.")),
                      says(call("finish_plan", outcome="Enough.")), *(says(content="Hello!") for _ in range(4)))

    async def steps(mind, client):
        mind.start()
        await until(lambda: mind.state == "paused" and len(model.asked) == 7)
        return deeds(mind)
    entries = live(tmp_path, monkeypatch, model, steps)
    assert entries[0]["plan"] == "I want to paint it blue." and entries[0]["steps"] == []
    assert "already have a plan" in entries[1]["actions"][0]["result"]
    assert [e["kind"] for e in entries[3:]] == ["note"] * 4 and "without making a plan" in entries[3]["text"]


@pytest.mark.parametrize("kind", SPECS)
def test_the_robot_has_to_say_which_way_everything_faces(kind, tmp_path, monkeypatch):
    at = "north wall" if SPECS[kind].wall else [2, 2]
    model = FakeModel(plans(), says(call("conjure_object", type=kind, at=at, facing=None)), says(call("conjure_object", type=kind, at=at, facing=" ")),
                      says(call("conjure_object", type=kind, at=at, facing="south")))

    async def steps(mind, client):
        mind.start()
        await until(lambda: len(mind.session.world.items) == 1)
        return [e["actions"][0] for e in mind.journal.entries if e["kind"] == "turn"], mind.session.world.items
    (first, second, third), items = live(tmp_path, monkeypatch, model, steps)
    for refused in (first, second):
        assert refused["ok"] is False and refused["result"].startswith("Error: Nothing was made, because you didn't say which way it should face.")
    assert "Nothing was made" in model.asked[2]["messages"][1]["content"]
    assert f"{kind}_1" in items and items[f"{kind}_1"].heading == 180 and "ignored" not in (third["result"] or "")


def test_a_direction_can_be_left_out_by_hand(tmp_path, monkeypatch):
    async def steps(mind, client):
        done = await (await client.post("/api/command", json={"text": 'conjure_object(type="desk", at=[0, 2])'})).json()
        assert done["ok"] and done["message"].endswith("facing south.")
    live(tmp_path, monkeypatch, FakeModel(), steps)
    told = {s["function"]["name"]: s["function"]["parameters"] for s in ACTING}
    assert "facing" in told["conjure_object"]["required"] and "Every object needs one" in told["conjure_object"]["properties"]["facing"]["description"]
    assert "facing" not in told["modify_object"]["required"] + told["create_object"]["required"]


def test_a_failed_step_stops_the_ones_after_it(tmp_path, monkeypatch):
    model = FakeModel(plans(), says(call("remove_object", object="lamp_9"), call("conjure_object", type="rug", at=[0, 0])),
                      says(call("reset")), says(call("fly")), plans(),
                      says({"function": {"name": "move", "arguments": "{to: oops"}}), says(content="Just looking."),
                      says(finish="length", reasoning="Hmm " * 50))

    async def steps(mind, client):
        mind.start()
        await until(lambda: len(model.asked) == 9)
        return [e for e in mind.journal.entries if e["kind"] == "turn"], model.asked[-1]["messages"][1]["content"], list(mind.session.world.items)

    entries, message, items = live(tmp_path, monkeypatch, model, steps)
    assert len(entries[0]["actions"]) == 1 and "nothing called" in entries[0]["actions"][0]["result"] and items == []
    assert 'no tool called "reset"' in entries[1]["actions"][0]["result"] and 'no tool called "fly"' in message
    assert "arguments could not be read" in message and "Turn 5. You called no tool" in message
    assert "Just looking." not in message
    assert entries[4]["said"] == "Just looking." and "ran out of room" in entries[5]["said"]


def test_pause_stops_the_model_at_once_and_start_resumes(tmp_path, monkeypatch):
    model = FakeModel()

    async def steps(mind, client):
        mind.start()
        mind.start()
        await until(lambda: len(model.asked) == 1)
        await client.post("/api/mind", json={"run": False})
        await until(lambda: mind.state == "paused" and model.dropped == 1, 2)
        assert [e["text"] for e in mind.journal.entries] == ["It is bare."]
        mind.start()
        await until(lambda: len(model.asked) == 2)
        assert len(model.stocks) == 1 and len(mind.journal.entries) == 1        # that thought still counts
    live(tmp_path, monkeypatch, model, steps)


def test_reset_puts_everything_back_to_zero(tmp_path, monkeypatch):
    model = FakeModel(plans(), says(call("conjure_object", type="bookcase", at=[0, 0])), says(call("use_object", object="bookcase_1")),
                      says(call("think", thought="How odd.")), thoughts=[bare(), None])

    async def steps(mind, client):
        mind.start()
        await until(lambda: len(model.asked) == 5)
        assert mind.session.world.read and mind.journal.file.exists() and mind.bubble["text"] == "How odd."
        async with client.ws_connect("/ws") as ws:
            assert len([await ws.receive_json(timeout=3) for _ in range(3)][1]["entries"]) == 4
            assert (await (await client.post("/api/command", json={"text": "reset()"})).json())["ok"]
            seen = [await ws.receive_json(timeout=3)]
            while seen[-1].get("state") != "reflecting":
                seen.append(await ws.receive_json(timeout=3))
        assert {"type": "log", "whole": True, "entries": []} in seen
        assert seen[-1]["plan"] is None and seen[-1]["bubble"] is None
        await until(lambda: len(model.stocks) == 2)
        await asyncio.sleep(0.1)
        said = model.stocks[-1]["messages"][1]["content"]
        assert "Nothing yet." in said and "READ SO FAR" not in said and "LAST ACTION none." in said and "OBJECTS none" in said
        assert len(model.asked) == 5 and not mind.journal.entries and not mind.journal.file.exists()
        world = mind.session.world
        assert (world.items, world.read, world.counts, world.pos) == ({}, [], {}, (0, 0))
    live(tmp_path, monkeypatch, model, steps)
    assert not Journal(tmp_path / "log.jsonl").entries


def test_nothing_from_before_a_reset_comes_back(tmp_path, monkeypatch):
    """The reset arrives while the robot is walking, then while it is thinking about a poem."""
    model = FakeModel(plans(), says(call("move", to=[0.7, 0]), call("move", to=[0, 0])), plans("I want to read."),
                      says(call("conjure_object", type="book", at=[0, 0.8]), call("use_object", object="book_1")), thoughts=[bare(), bare(), None])

    async def steps(mind, client):
        mind.start()
        await until(lambda: mind.session.world.moving, 10)
        await client.post("/api/command", json={"text": "reset()"})
        assert not mind.journal.entries and mind.session.world.pos == (0, 0)
        await until(lambda: mind.reading and len(model.asked) == 5, 15)
        assert mind.session.world.gesture["kind"] == "read"
        await client.post("/api/command", json={"text": "reset()"})
        await asyncio.sleep(0.2)
        assert not mind.journal.entries and not mind.reading and mind.session.world.gesture is None and mind.bubble is None
    live(tmp_path, monkeypatch, model, steps, fast=False)
    assert not (tmp_path / "log.jsonl").exists()


# ---- reading ---------------------------------------------------------------------------


def test_what_is_read_is_thought_about_and_remembered(tmp_path, monkeypatch):
    model = FakeModel(plans(), says(call("conjure_object", type="bookcase", at="north wall"), call("use_object", object="bookcase_1")),
                      says(call("think", thought="It makes the room feel  larger."), reasoning="A poem."),
                      says(call("move", face="south")))

    async def steps(mind, client):
        async with client.ws_connect("/ws") as ws:
            mind.start()
            await until(lambda: len(model.asked) == 5)
            seen = []
            while not seen or not seen[-1].get("entries") or seen[-1]["entries"][0].get("turn") != 2:
                seen.append(await ws.receive_json(timeout=3))
        return seen, deeds(mind), mind.session.world
    seen, entries, world = live(tmp_path, monkeypatch, model, steps)
    action = entries[1]["actions"][1]
    poem = action["poem"]
    assert action["result"] == f"Read {poem['title']} by {poem['author']}." and action["thought"] == "It makes the room feel larger."
    asked = model.asked[2]
    system, message = (m["content"] for m in asked["messages"])
    assert offered(asked) == {"think"} and system.endswith("or what you make of it.") and "You live in plans" not in system
    assert message == f"YOU HAVE JUST READ\n{poem['title']} by {poem['author']}\n\n{poem['text']}"
    memory = model.asked[3]["messages"][1]["content"]
    assert f"{action['result']}\nThe text:\n{poem['text']}\nYou thought: It makes the room feel larger." in memory
    assert f"READ SO FAR {poem['title']} by {poem['author']}." in memory
    minds_seen = [m for m in seen if m["type"] == "mind"]
    assert any(m["reading"] for m in minds_seen) and not minds_seen[-1]["reading"]
    bubbles = [m["bubble"]["text"] for m in minds_seen if m["bubble"]]
    assert bubbles[0] == "It is bare." and "I want to make this place cosy." in bubbles and bubbles[-1] == "It makes the room feel larger."
    assert world.gesture is None and world.reading is None
    # It is all still there after a restart.
    assert poem["text"] in remember(Journal(tmp_path / "log.jsonl").life()[2])


def test_reading_by_hand_reaches_the_robot_too(tmp_path, monkeypatch):
    model = FakeModel(says(content="Quiet words.", reasoning=""), {"status": 500, "error": {"message": "out of memory"}})

    async def steps(mind, client):
        async def send(text):
            return await (await client.post("/api/command", json={"text": text})).json()
        await send('conjure_object(type="book", at=[0, 2])')
        shown = []
        monkeypatch.setattr(mind.session, "broadcast", lambda m: shown.append(m) or asyncio.sleep(0))
        for n in (1, 2):
            reply = await send('use_object(object="book_1")')
            assert reply["message"].startswith("Read ") and "poem" not in reply
            await until(lambda: len(model.asked) == n and not mind.background and mind.state == "paused")
        assert mind.session.world.gesture is None
        assert {(m["state"], m["detail"]) for m in shown if m.get("reading")} == {("paused", "")}
        return [e for e in mind.journal.entries]
    first, second, note = live(tmp_path, monkeypatch, model, steps)
    assert first["turn"] == 1 and first["actions"][0]["thought"] == "Quiet words."
    assert second["turn"] == 2 and "thought" not in second["actions"][0] and "out of memory" in note["text"]


# ---- painting ---------------------------------------------------------------------------

SVG = "<svg viewBox='0 0 4 3'><rect width='4' height='3' fill='teal'/></svg>"


def test_the_robot_is_asked_for_a_picture_at_the_canvas(tmp_path, monkeypatch):
    model = FakeModel(plans(), says(call("conjure_object", type="canvas", at=[0, 2]), call("use_object", object="canvas_1"), call("move", face="east")),
                      says(call("paint", picture="<svg viewBox='0 0 4 3'><rect></svg>", title="Oops", about="A slip.")),
                      says(content="I am not sure."),
                      says(call("paint", picture=SVG, title="Deep water", about="Calm teal water."), reasoning="Something calm."),
                      says(call("use_object", object="canvas_1")), says(content=f"Here it is: {SVG.replace('teal', 'red')} Done."))

    async def steps(mind, client):
        async with client.ws_connect("/ws") as ws:
            mind.start()
            await until(lambda: len(model.asked) == 8)
            seen = [await ws.receive_json(timeout=3)]
            while seen[-1].get("painting") is None or len([m for m in seen if m.get("painting") == "painting"]) < 3 or seen[-1]["painting"]:
                seen.append(await ws.receive_json(timeout=3))
        return [m["painting"] for m in seen if m["type"] == "mind"], deeds(mind), mind.session.world
    seen, entries, world = live(tmp_path, monkeypatch, model, steps)
    assert [offered(r) == {"paint"} for r in model.asked] == [False, False, True, True, True, False, True, False]
    first, second, third = (model.asked[i]["messages"] for i in (2, 3, 4))
    assert first[0]["content"].endswith("What to paint on it is up to you.") and "WHAT YOU CAN MAKE" not in first[0]["content"]
    assert first[1]["content"].endswith("YOU ARE AT canvas_1, brush in hand. It is blank.")
    assert "Conjured canvas_1" in first[1]["content"] and "stopped halfway" not in first[1]["content"] and "2. Make a sofa (next)" in first[1]["content"]
    assert "Your last try didn't work. The SVG has a mistake" in second[1]["content"]
    assert third[1]["content"].endswith("There was no picture in your answer.")
    actions = entries[1]["actions"]
    assert [a["result"] for a in actions[1:]] == ['Painted "Deep water" on canvas_1.', "Turned at [0.0, 1.3], facing east."]
    assert actions[1]["painting"]["title"] == "Deep water" and "teal" not in actions[1]["painting"]["title"] and actions[1]["reasoning"] == "Something calm."
    memory = model.asked[5]["messages"][1]["content"]
    assert 'Result: Painted "Deep water" on canvas_1.\nIt shows: Calm teal water' in memory and "<svg" not in memory and "<rect" not in memory
    assert 'showing your painting "Deep water" (Calm teal water)' in memory
    assert "has your picture 'Deep water' on it, which you will paint over." in model.asked[6]["messages"][1]["content"]
    assert "red" in world.items["canvas_1"].picture and world.items["canvas_1"].title is None      # written instead of called, but painted
    assert {"composing", "painting", ""} <= set(seen) and world.gesture is None and not world.painting


def test_a_picture_that_never_works_is_a_failed_try(tmp_path, monkeypatch):
    model = FakeModel(plans(), says(call("conjure_object", type="canvas", at=[0, 2]), call("use_object", object="canvas_1"), call("wait", seconds=1)),
                      *(says(call("paint", picture="a boat", title="Boat", about="A boat.")) for _ in range(3)))

    async def steps(mind, client):
        mind.start()
        await until(lambda: len(model.asked) == 6)
        assert mind.session.world.gesture is None and not any(mind.crafting.values())
        return deeds(mind), current_plan(mind.journal.life())
    entries, (_, done) = live(tmp_path, monkeypatch, model, steps)
    assert len(entries[1]["actions"]) == 2 and done == 1
    assert "canvas_1 is unchanged, because none of your 3 tries worked. The drawing must be an SVG" in entries[1]["actions"][1]["result"]


def test_pausing_at_the_canvas_and_painting_by_hand(tmp_path, monkeypatch):
    model = FakeModel(plans(), says(call("conjure_object", type="canvas", at=[0, 2]), call("use_object", object="canvas_1")))

    async def steps(mind, client):
        mind.start()
        await until(lambda: len(model.asked) == 3 and mind.crafting["painting"] == "composing")
        await mind.pause()
        await until(lambda: mind.state == "paused" and mind.idle)
        assert not any(mind.crafting.values()) and mind.session.world.gesture is None and mind.session.world.items["canvas_1"].picture is None
        assert current_plan(mind.journal.life())[1] == 1        # the painting doesn't count, and it can try again
        model.answers = [says(call("paint", picture=SVG, title="By hand", about="Teal.")), {"status": 500, "error": {"message": "out of memory"}}]
        for n in (4, 5):
            reply = await (await client.post("/api/command", json={"text": 'use_object(object="canvas_1")'})).json()
            assert reply["message"] == "At canvas_1 with a brush." and "canvas" not in reply
            await until(lambda: len(model.asked) == n and not mind.background and mind.state == "paused")
        assert mind.session.world.gesture is None
        return list(mind.journal.entries)
    entries = live(tmp_path, monkeypatch, model, steps)
    by_hand, second, note = entries[-3:]
    assert by_hand["by_hand"] and by_hand["actions"][0]["result"] == 'Painted "By hand" on canvas_1.' and by_hand["actions"][0]["painting"]["about"] == "Teal"
    assert "painting" not in second["actions"][0] and "out of memory" in note["text"]


def test_the_robot_is_asked_for_a_picture_at_a_wall(tmp_path, monkeypatch):
    stars = "<svg viewBox='0 0 1000 400'><circle cx='90' cy='50' r='9' fill='white'/></svg>"
    model = FakeModel(plans(), says(call("paint_surface", surface="north wall", color="navy"),
                                    call("paint_mural", surface="north wall", color="white", colors=["white"]), call("move", face="east")),
                      says(call("paint", picture=stars.replace("r='9'", "r='9opacity=1'"), title="Oops", about="A slip.")),
                      says(call("paint", picture=stars, title="Stars", about="A clear night."), reasoning="Something far away."),
                      says(call("paint_mural", surface="ceiling", at=[0, 0], size=[0.5, 0.5])), *(says(content="Hm.") for _ in range(3)))

    async def steps(mind, client):
        mind.start()
        await until(lambda: len(model.asked) == 9)
        assert mind.session.world.gesture is None and not mind.session.world.mural and not any(mind.crafting.values())
        return deeds(mind), mind.session.world
    entries, world = live(tmp_path, monkeypatch, model, steps)
    assert [offered(r) == {"paint"} for r in model.asked] == [False, False, True, True, False, True, True, True, False]
    first, second, small = (model.asked[i] for i in (2, 3, 5))
    assert first["messages"][0]["content"].endswith("What to paint there is up to you.")
    assert first["messages"][1]["content"].endswith("YOU ARE READY TO PAINT all of the north wall, brush in hand. There now: navy paint. "
                                                    "That stays visible wherever you leave your picture empty.")
    asked = [r["tools"][0]["function"]["parameters"]["properties"]["picture"]["description"] for r in (first, small)]
    assert "viewBox='0 0 1000 400'" in asked[0] and "viewBox='0 0 500 500'" in asked[1]
    assert "Your last try didn't work. A circle in the SVG has r=\"9opacity=1\"" in second["messages"][1]["content"]
    assert "a part of the ceiling, 0.5 x 0.5 m, brush in hand. It is bare" in small["messages"][1]["content"]
    _, mural, _ = entries[1]["actions"]
    assert mural["tool"] == "paint_mural" and mural["args"] == {"surface": "north wall"}        # colours are asked for with the picture
    assert mural["result"] == 'Painted "Stars" on the whole north wall, as stars_1.' and mural["reasoning"] == "Something far away."
    assert mural["painting"]["about"] == "A clear night" and "circle" in mural["painting"]["picture"]
    assert "It shows: A clear night" in model.asked[4]["messages"][1]["content"] and "<circle" not in model.asked[4]["messages"][1]["content"]
    assert "Error: The ceiling is unchanged, because none of your 3 tries worked." in entries[2]["actions"][0]["result"]
    assert list(world.paint) == ["color_1", "stars_1"]


SNOWMAN = "const g = new THREE.Group();\ng.add(snowball(30), snowball(20));\nreturn g;"


async def workshop(ws, built, loose=()):
    """Stands in for the browser page: carries out the code of objects. Code with OOPS in it has a mistake."""
    async for message in ws:
        message = json.loads(message.data)
        if message["type"] == "build":
            built.append(message["code"])
            if "OOPS" in message["code"]:
                await ws.send_json({"number": message["number"], "error": "ReferenceError: OOPS is not defined (line 2: OOPS)"})
                continue
            fixed = "fixed" in message["code"]
            found = {"size": [30, 45 if fixed else 60, 30], "pieces": 2, "loose": [] if fixed else list(loose)}
            await ws.send_json({"number": message["number"], "built": {**found, "size": [30, 0, 30]}, "picture": PHOTO})       # neither of
            await ws.send_json({"number": message["number"], "built": found, "picture": "data:image/png;base64,AAAA"})         # these is right
            await ws.send_json({"number": message["number"], "built": found, "picture": PHOTO})


def creating(tmp_path, monkeypatch, model, steps, loose=(), **options):
    """live(), with a browser page that builds what the robot designs. steps() also gets the list of code it was sent."""
    built = []

    async def inside(mind, client):
        async with client.ws_connect("/ws") as ws:
            page = asyncio.ensure_future(workshop(ws, built, loose))
            try:
                return await steps(mind, client, built)
            finally:
                page.cancel()
    return live(tmp_path, monkeypatch, model, inside, **options)


def test_the_robot_is_asked_what_to_create(tmp_path, monkeypatch):
    hat = SNOWMAN.replace("return", "g.add(hat);\nreturn")
    model = FakeModel(plans(), says(call("create_object", at=[0, 2], size="small"), call("move", face="east")),
                      says(call("design", title="Oops", about="A slip.", plan="Round.", code="const a = 1;\nOOPS")),
                      says(content="Let me think.", finish="length"),
                      says(call("design", title="Snowman", about="It is cold.", plan="Two balls, 60 cm in all.", code=SNOWMAN), reasoning=""),
                      says(call("redesign_object", object="creation_1")), says(call("design", title="Snowman", about="It has a hat.", plan="A hat.", code=hat)),
                      says(call("redesign_object", object="creation_1")), says(content=f"Like this:\n```js\n// red\n{hat}\n```"))

    async def steps(mind, client, built):
        async with client.ws_connect("/ws") as ws:
            mind.start()
            await until(lambda: len(model.asked) == 10)
            seen = [await ws.receive_json(timeout=3)]
            while len([m for m in seen if m.get("creating") == "creating"]) < 4 or seen[-1].get("creating") != "":
                seen.append(await ws.receive_json(timeout=3))
        return {m["creating"] for m in seen if m["type"] == "mind"}, deeds(mind), mind.session.world, built
    seen, entries, world, built = creating(tmp_path, monkeypatch, model, steps)
    assert [offered(r) == {"design"} for r in model.asked] == [False, False, True, True, True, False, True, False, True, False]
    first, second, third, _, again = (model.asked[i]["messages"] for i in (2, 3, 4, 5, 6))
    assert first[0]["content"].endswith("What it is, is up to you.") and "WHAT YOU CAN MAKE" not in first[0]["content"]
    assert first[1]["content"].endswith("YOU ARE CREATING creation_1, which is still an empty grid.")
    assert "The code you wrote, to make 'Oops' of it, didn't work. ReferenceError: OOPS is not defined (line 2: OOPS)\nPut that right" in second[1]["content"]
    assert second[1]["content"].endswith("The code you wrote:\nconst a = 1;\nOOPS")
    assert third[1]["content"].endswith("which is still an empty grid.\nYour last try didn't work. You ran out of room. Write shorter code.")
    assert "YOU ARE REDESIGNING creation_1, an object of your own design, 'Snowman'." in again[1]["content"] and again[1]["content"].endswith("The code now:\n" + SNOWMAN)
    made = entries[1]["actions"]
    assert made[0]["result"].startswith('Created "Snowman", creation_1.') and "stepped back" not in made[0]["result"] and made[1]["result"].startswith("Turned")
    assert made[0]["creation"] == {"title": "Snowman", "about": "It is cold", "code": SNOWMAN} and made[0]["reasoning"] == "Two balls, 60 cm in all."
    memory = model.asked[5]["messages"][1]["content"]
    assert "It is: It is cold" in memory and "THREE" not in memory
    assert all(entry["actions"][0]["result"].startswith('Redesigned "Snowman", creation_1. It is') for entry in entries[2:4])
    assert world.items["creation_1"].code == f"// red\n{hat}\n" and world.items["creation_1"].about == "It has a hat"
    assert built == ["const a = 1;\nOOPS", SNOWMAN, hat, f"// red\n{hat}\n"]
    assert seen == {"composing", "creating", ""} and world.gesture is None and not world.creating


def test_the_robot_steps_back_to_look_at_its_creation(tmp_path, monkeypatch):
    better = "// fixed\n" + SNOWMAN
    model = FakeModel(plans(), says(call("create_object", at=[0, 2], size="small")), says(call("design", title="Snowman", about="It is cold.", plan="Balls.", code=SNOWMAN)),
                      says(call("step_back", problems=["The head is  too small.", "", "It has no nose"])),
                      says(call("design", title="Other", about="Else.", plan="Bigger.", code="OOPS")), says(call("design", title="Other", about="Else.", plan="Bigger.", code=better)),
                      says(call("redesign_object", object="creation_1")), says(call("design", title="Snowman", about="Same.", plan="", code=SNOWMAN + "\n// more")),
                      says(call("step_back", problems=[])), says(call("wait")))

    async def steps(mind, client, built):
        mind.start()
        await until(lambda: len(model.asked) == 11)
        return deeds(mind), mind.session.world.items["creation_1"], built
    entries, item, built = creating(tmp_path, monkeypatch, model, steps, loose=['"nose" at (0, 50, 30)'], sees=True)
    assert [sorted(offered(r))[0] for r in model.asked[2:9]] == ["design", "step_back", "design", "design", "conjure_object", "design", "step_back"]
    text, image = model.asked[3]["messages"][1]["content"]
    assert text["text"] == ("YOU STEP BACK from creation_1, an object of your own design, 'Snowman', and look at it, from the front left and beside that from the front. It should be: "
                            'It is cold.\nThis touches nothing else, so it floats: "nose" at (0, 50, 30).') and image["image_url"]["url"] == PHOTO
    fix, retry = (model.asked[i]["messages"][1]["content"] for i in (4, 5))
    assert "you saw this:\n- The head is too small.\n- It has no nose\nPut that right" in fix and fix.endswith("The code now:\n" + SNOWMAN)      # only words, no picture
    assert "OOPS is not defined" in retry and retry.endswith("The code you wrote:\nOOPS")
    first, second = entries[1]["actions"][0], entries[2]["actions"][0]
    assert first["result"].startswith('Created "Snowman", creation_1. It is') and first["ok"]
    assert first["result"].endswith("You stepped back to look at it and put this right: The head is too small; It has no nose.")
    assert first["problems"] == ["The head is too small.", "It has no nose"] and first["creation"] == {"title": "Snowman", "about": "It is cold", "code": better}
    assert "0.4 m high" in first["result"]        # as high as before, though the code makes it lower
    assert "stepped back" not in second["result"] and "problems" not in second and item.code == SNOWMAN + "\n// more" and len(built) == 4


def test_a_robot_that_cannot_see_puts_right_what_floats(tmp_path, monkeypatch):
    better = "// fixed\n" + SNOWMAN
    model = FakeModel(plans(), says(call("create_object", at=[0, 2])), says(call("design", title="Snowman", about="It is cold.", plan="Balls.", code=SNOWMAN)),
                      says(call("design", title="Snowman", about="It is cold.", plan="", code=better)), says(call("wait")))

    async def steps(mind, client, built):
        mind.start()
        await until(lambda: len(model.asked) == 5)
        return deeds(mind)[1]["actions"][0]
    action = creating(tmp_path / "a", monkeypatch, model, steps, loose=["a SphereGeometry at (0, 90, 0)"])
    assert "- This touches nothing else, so it floats: a SphereGeometry at (0, 90, 0)\nPut" in model.asked[3]["messages"][1]["content"]
    assert action["creation"]["code"] == better and action["result"].endswith("floats: a SphereGeometry at (0, 90, 0).")
    # If nothing better comes of it, what it had stays.
    model = FakeModel(plans(), says(call("create_object", at=[0, 2])), says(call("design", title="Snowman", about="It is cold.", plan="Balls.", code=SNOWMAN)),
                      *(says(call("design", title="Snowman", about="", plan="", code="OOPS")) for _ in range(2)), says(call("wait")))

    async def stuck(mind, client, built):
        mind.start()
        await until(lambda: len(model.asked) == 6)
        return deeds(mind)[1]["actions"][0]
    action = creating(tmp_path / "b", monkeypatch, model, stuck, loose=["a SphereGeometry at (0, 90, 0)"])
    assert action["ok"] and action["creation"]["code"] == SNOWMAN and "stepped back" not in action["result"] and "problems" not in action


def test_pausing_while_it_judges_its_creation_keeps_it(tmp_path, monkeypatch):
    model = FakeModel(plans(), says(call("create_object", at=[0, 2])), says(call("design", title="Snowman", about="It is cold.", plan="Balls.", code=SNOWMAN)))

    async def steps(mind, client, built):
        mind.start()
        await until(lambda: len(model.asked) == 4)
        assert offered(model.asked[3]) == {"step_back"}
        await mind.pause()
        await until(lambda: mind.idle)
        return deeds(mind)[1]["actions"][0], mind.status(), mind.session.world
    action, status, world = creating(tmp_path, monkeypatch, model, steps, sees=True)
    assert action["ok"] and action["result"].startswith('Created "Snowman"') and world.items["creation_1"].code == SNOWMAN
    assert status["creating"] == "" and world.gesture is None


def test_creating_needs_a_page_to_do_it_in(tmp_path, monkeypatch):
    model = FakeModel(plans(), says(call("create_object", at=[0, 2])), says(call("wait")))

    async def steps(mind, client):
        mind.start()
        await until(lambda: len(model.asked) == 3)
        await mind.pause()
        await until(lambda: mind.idle)
        reply = await (await client.post("/api/command", json={"tool": "create_object", "args": {"at": [0, 2]}})).json()
        await until(lambda: not mind.background)
        return deeds(mind), reply, mind.session.world
    entries, reply, world = live(tmp_path, monkeypatch, model, steps)
    assert entries[1]["actions"][0]["result"] == minds.NO_WORKSHOP and entries[1]["actions"][0]["ok"] is False
    assert reply["ok"] and entries[-1]["actions"][0]["result"] == minds.NO_WORKSHOP and not world.items["creation_1"].designed and len(model.asked) == 3


def test_an_older_creation_is_made_anew_when_it_is_changed(tmp_path, monkeypatch):
    model = FakeModel(says(call("design", title="Ball", about="Rounder.", plan="", code=SNOWMAN)))

    async def steps(mind, client, built):
        part = {"name": "a", "shape": "ball", "width": 60, "height": 60, "depth": 60, "color": "red"}
        mind.session.world.put(tools.Item("creation_1", "creation", 0, 2, 0.6, 0.6, 0.6, parts=[part], title="Ball"))
        await client.post("/api/command", json={"tool": "redesign_object", "args": {"object": "creation_1"}})
        await until(lambda: len(model.asked) == 1 and not mind.background)
        return mind.session.world.items["creation_1"]
    item = creating(tmp_path, monkeypatch, model, steps)
    asked = model.asked[0]["messages"][1]["content"]
    assert "an object of your own design, 'Ball'. It is made of simple shapes that melt together. Make it anew in code" in asked and '"shape": "ball"' in asked
    assert item.code == SNOWMAN and item.parts is None and item.h == pytest.approx(0.6)


def test_the_robot_is_asked_what_a_sign_says(tmp_path, monkeypatch):
    model = FakeModel(plans(), says(call("conjure_object", type="sign", at="north wall")),
                      says(call("write", text="This is far too long for a sign, because even a big one like this has room for no more than a hundred characters")), says(call("write", text="Gone reading")),
                      says(call("use_object", object="sign_1")), says(content='I will write "Back soon" on it.'), says(call("wait")))

    async def steps(mind, client):
        mind.start()
        await until(lambda: len(model.asked) == 7)
        return [e for e in mind.journal.entries if e["kind"] == "turn"], mind.session.world.items["sign_1"], mind.status()

    turns, sign, status = live(tmp_path, monkeypatch, model, steps)
    first, again = model.asked[2:4]
    assert offered(first) == {"write"} and first["messages"][0]["content"] == SIGNWRITER and "It is blank." in first["messages"][1]["content"]
    assert "at most 100" in again["messages"][1]["content"] and 'says "Gone reading" now' in model.asked[5]["messages"][1]["content"]
    made, reworded = turns[0]["actions"][0], turns[1]["actions"][0]
    assert made["ok"] and made["sign"] == {"text": "Gone reading"} and made["result"].endswith("It now says: Gone reading")
    assert reworded["ok"] and sign.text == "Back soon" and status["writing"] == ""
    assert "It now says: Gone reading" in model.asked[6]["messages"][1]["content"]


def test_what_is_written_by_hand_in_the_meantime_stays(tmp_path, monkeypatch):
    model = FakeModel(says(call("write", text="Mine")), delay=0.3)

    async def steps(mind, client):
        await client.post("/api/command", json={"tool": "conjure_object", "args": {"type": "sign", "at": "north wall"}})
        await until(lambda: model.asked)
        await client.post("/api/command", json={"tool": "write_sign", "args": {"object": "sign_1", "text": "Yours"}})
        await until(lambda: mind.journal.entries[0]["actions"][0]["ok"] is not None)
        return mind.session.world.items["sign_1"].text, mind.journal.entries[0]["actions"][0]["result"]

    text, result = live(tmp_path, monkeypatch, model, steps)
    assert text == "Yours" and "changed by someone else" in result




async def eyes(ws, seen, answer=JPEG):
    """Stands in for the browser page: draws what the robot sees."""
    async for message in ws:
        message = json.loads(message.data)
        if message["type"] == "look":
            seen.append(message)
            await ws.send_str("not json")
            await ws.send_json({"number": message["number"], "picture": "data:image/png;base64,AAAA"})      # neither of these is a picture
            await ws.send_json({"number": message["number"], "picture": "data:image/jpeg;base64," + base64.b64encode(answer).decode()})
        elif message["type"] == "build":
            await ws.send_json({"number": message["number"], "built": {"size": [30, 30, 30], "pieces": 1, "loose": []}, "picture": PHOTO})


def test_the_robot_sees_what_it_looks_at(tmp_path, monkeypatch):
    model, seen = FakeModel(plans(), says(call("look_at", target="north wall")), says(call("notice", noticed="The wall is  empty.")), says(call("wait"))), []

    async def steps(mind, client):
        async with client.ws_connect("/ws") as ws:
            page = asyncio.ensure_future(eyes(ws, seen))
            mind.start()
            await until(lambda: len(model.asked) == 4)
            action = [e for e in mind.journal.entries if e["kind"] == "turn"][0]["actions"][0]
            picture = await client.get(f"/views/{action['view']}")
            gone = [(await client.get(f"/views/{name}")).status for name in ("9-9.jpg", "..%2Fsettings.json", "log.jsonl")]
            page.cancel()
            result = action, await picture.read(), picture.content_type, gone, mind.status(), mind.session.world.gesture
            await mind.reset()
            return *result, list(mind.views.glob("*"))

    action, picture, kind, gone, status, gesture, left = live(tmp_path, monkeypatch, model, steps, sees=True)
    assert [m["name"] for m in seen] == ["the north wall"] and seen[0]["eye"] == [0, 0, 1.15] and seen[0]["heading"] == 0
    told, asked, after = model.asked[1:4]
    assert told["messages"][0]["content"] == SEEING and "look_at" in offered(told)
    assert asked["messages"][0]["content"] == LOOKING and offered(asked) == {"notice"}
    text, image = asked["messages"][1]["content"]
    assert "YOU ARE LOOKING AT the north wall" in text["text"] and "make this place cosy" in text["text"]
    assert image["image_url"]["url"] == "data:image/jpeg;base64," + base64.b64encode(JPEG).decode()
    assert action["ok"] and action["result"] == "Looked at the north wall." and action["thought"] == "The wall is empty."
    assert picture == JPEG and kind == "image/jpeg" and gone == [404, 404, 404] and gesture is None
    assert status["bubble"]["text"] == "The wall is empty." and not status["looking"] and status["plan"]["done"] in (1, 2)
    memory = after["messages"][1]["content"]
    assert "You noticed: The wall is empty." in memory and "base64" not in memory         # it keeps the thought, not the picture
    assert left == []


def test_the_robot_sees_itself_in_a_mirror(tmp_path, monkeypatch):
    use = says(call("use_object", object="mirror_1"))
    model, seen = FakeModel(plans(), use, says(call("notice", noticed="So that is me.")), says(call("wait"))), []

    async def steps(mind, client):
        async with client.ws_connect("/ws") as ws:
            page = asyncio.ensure_future(eyes(ws, seen))
            assert (await mind.session.run("conjure_object", {"type": "mirror", "at": "north wall"}))["ok"]
            mind.start()
            await until(lambda: len(model.asked) == 4)
            page.cancel()
            return [e for e in mind.journal.entries if e["kind"] == "turn"][0]["actions"][0], (await client.get("/views/" + mind.journal.entries[-2]["actions"][0]["view"])).status

    action, picture = live(tmp_path / "a", monkeypatch, model, steps, sees=True)
    assert len(seen) == 1 and seen[0]["mirror"] and seen[0]["heading"] == 180 and seen[0]["eye"][1] > 5 and seen[0]["hide"] == ["mirror_1"]
    asked, after = model.asked[2:4]
    text, image = asked["messages"][1]["content"]
    assert asked["messages"][0]["content"] == MIRROR and offered(asked) == {"notice"} and image["type"] == "image_url"
    assert text["text"].startswith("YOU ARE LOOKING INTO mirror_1, a mirror on the north wall\n") and "not in the picture" not in text["text"]
    assert action["ok"] and action["result"] == "Looked into mirror_1." and action["thought"] == "So that is me." and picture == 200
    assert "You noticed: So that is me." in after["messages"][1]["content"]

    async def blind(mind, client):
        assert (await mind.session.run("conjure_object", {"type": "mirror", "at": "north wall"}))["ok"]
        mind.start()
        await until(lambda: len(model.asked) == 3)
        return [e for e in mind.journal.entries if e["kind"] == "turn"][0]["actions"][0], mind.session.world.last_action
    model = FakeModel(plans(), use, says(call("wait")))
    action, last = live(tmp_path / "b", monkeypatch, model, blind)
    assert action["ok"] is False and "can't look at pictures" in action["result"] and "view" not in action and last.startswith("use_object: Error")


def test_the_robot_knows_its_own_work_when_it_looks_at_it(tmp_path, monkeypatch):
    model = FakeModel(*(says(call("notice", noticed="Nice.")) for _ in range(3)))

    async def steps(mind, client):
        async with client.ws_connect("/ws") as ws:
            page = asyncio.ensure_future(eyes(ws, []))
            for tool, args in (("create_object", {"at": [0, 2], "size": "medium"}), ("build_object", {"object": "creation_1", "title": "Rock</div>", "code": SNOWMAN}),
                               ("paint_drawing", {"surface": "north wall", "picture": "<svg viewBox='0 0 4 3'><rect width='4' height='3'/></svg>", "title": "Dusk</div>"}),
                               ("conjure_object", {"type": "vase", "at": [2, 2]})):
                assert (await mind.session.run(tool, args))["ok"]
            for n, target in enumerate(("creation_1", "north wall", "vase_1", "dusk_1")):
                await client.post("/api/command", json={"tool": "look_at", "args": {"target": target}})
                await until(lambda: len(model.asked) == n + 1)
                await until(lambda: not mind.looking or not model.answers)
            page.cancel()
    live(tmp_path, monkeypatch, model, steps, sees=True)
    looked = [e["actions"][0]["result"] for e in Journal(tmp_path / "log.jsonl").entries if e["kind"] == "turn"]
    assert looked[0] == "Looked at creation_1." and looked[3].startswith("Looked at dusk_1, after stepping back to [")
    first = [r["messages"][1]["content"][0]["text"].split("\n")[0] for r in model.asked]
    assert first == ['YOU ARE LOOKING AT creation_1, your own creation "Rock"', "YOU ARE LOOKING AT the north wall", "YOU ARE LOOKING AT vase_1, sky blue vase",
                     'YOU ARE LOOKING AT dusk_1, your own drawing "Dusk" on the north wall']


def test_looking_without_a_page_or_a_model_that_sees(tmp_path, monkeypatch):
    looked = says(call("look_at", target="floor"))
    model = FakeModel(plans(), looked, says(call("wait")))

    async def steps(mind, client):
        mind.start()
        await until(lambda: len(model.asked) == 3)
        return [e for e in mind.journal.entries if e["kind"] == "turn"][0]["actions"][0]

    action = live(tmp_path / "a", monkeypatch, model, steps, sees=True)
    assert action["ok"] is False and "can't see right now" in action["result"] and "view" not in action
    model = FakeModel(plans(), looked, says(call("wait")))
    action = live(tmp_path / "b", monkeypatch, model, steps)
    assert "look_at" not in offered(model.asked[1]) and model.asked[1]["messages"][0]["content"] == SYSTEM
    assert action["ok"] is False and "can't look at pictures" in action["result"]


def test_only_the_latest_pictures_are_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(minds, "MAX_VIEWS", 3)
    mind = Mind(None, tmp_path)
    for n in (8, 9, 10, 11):
        mind.keep_view(f"{n}-1", JPEG)
    (mind.views / "mine.jpg").write_bytes(JPEG)         # not one of its own
    assert sorted(f.name for f in mind.views.iterdir()) == ["10-1.jpg", "11-1.jpg", "9-1.jpg", "mine.jpg"]
    mind.clear_views(0)
    assert [f.name for f in mind.views.iterdir()] == ["mine.jpg"]


def test_a_grid_that_comes_to_nothing_can_be_tried_again(tmp_path, monkeypatch):
    model = FakeModel(plans(), says(call("create_object", at=[0, 2], size="small"), call("wait", seconds=1)), *(says(content="Hm.") for _ in range(3)))

    async def steps(mind, client, built):
        mind.start()
        await until(lambda: len(model.asked) == 6)
        await mind.pause()
        await until(lambda: mind.idle)
        model.answers = [says(call("design", title="Late", about="At last.", plan="", code=SNOWMAN))]
        reply = await (await client.post("/api/command", json={"text": 'redesign_object(object="creation_1")'})).json()
        assert "creation" not in reply
        await until(lambda: len(model.asked) == 7 and not mind.background)
        return deeds(mind)
    entries = creating(tmp_path, monkeypatch, model, steps)
    assert len(entries[1]["actions"]) == 1 and entries[1]["actions"][0]["ok"] is False
    assert "creation_1 is unchanged, because none of your 3 tries worked. There was no code in your answer. Use redesign_object" in entries[1]["actions"][0]["result"]
    assert entries[-1]["by_hand"] and entries[-1]["actions"][0]["creation"]["title"] == "Late"


def test_the_model_is_told_everything_it_can_make():
    for kind, spec in SPECS.items():
        line = next(line for line in options().splitlines()[1:] if re.search(rf"\b{kind}\b", line))
        assert bool(spec.use) != line.startswith(("Put small", "Show a", "Only to"))
        assert options().count(f" {kind}") == 1 + sum(f" {kind}" in f" {k}" and k != kind for k in SPECS)
    assert options().endswith("with create_object") and "with paint_mural\n" in options()
    assert options() in SYSTEM and options() not in READING and options() not in PAINTER


def test_the_robot_is_told_it_can_change_what_is_there():
    everything = "you can move, change or erase anything in it, your own creations and paintings included"
    for text in (SYSTEM, SEEING, STOCK, READING, LOOKING, MIRROR, PAINTER, SIGNWRITER):
        assert everything in " ".join(text.split())
    told = {t["function"]["name"]: t["function"]["description"] for t in ACTING}
    assert "your own creations included" in told["modify_object"] and "your own creations included" in told["remove_object"] and "picture you painted" in told["remove_paint"]
    assert "create one of your own design, move, change or erase one that is there" in json.dumps(PLANNING)
    assert "any solid object you want" in told["create_object"] and "create any solid object you want" in " ".join(SYSTEM.split())


def test_a_long_personality_still_fits_the_context(tmp_path):
    mind = Mind(SimpleNamespace(world=World()), tmp_path)
    mind.settings.change({"servers": {"lmstudio": {"context": 8192}}, "personality": {"enabled": True, "text": "x" * MAX_PERSONALITY}})
    for n in range(1, 200):
        mind.journal.new("turn", turn=n, reasoning="", actions=[{"tool": "wait", "args": {}, "result": "Waited. " * 9, "ok": True}])
    message = mind.message(mind.journal.life(), mind.limit, ACTING, "I want to rest.")
    assert (len(message) + fixed(ACTING, in_character(SYSTEM, mind.settings.personality))) / mind.letters_per_token + mind.limit <= 8192


def test_long_poems_leave_room_for_other_memories(tmp_path):
    mind = Mind(SimpleNamespace(world=World()), tmp_path)
    mind.settings.change({"kind": "openai", "servers": {"openai": {"address": "pc", "model": "m", "context": 8192}}})
    longest = max(POEMS.values(), key=lambda p: len(p["text"]))
    mind.journal.new("plan", plan="I want to read.", assessment="Quiet.", reasoning="")
    for n in (1, 2):
        mind.journal.new("turn", turn=n, reasoning="", actions=[{"tool": "use_object", "args": {"object": "book_1"}, "ok": True,
                         "result": "Read it.", "poem": longest, "thought": f"Thought {n}."}])
    message = mind.message(mind.journal.life(), mind.limit, ACTING, "I want to read.")
    assert "Your plan: I want to read." in message and "Thought 1." in message and message.count("(The rest has faded.)") == 2


def test_trouble_is_retried_then_the_robot_pauses(tmp_path, monkeypatch):
    broken = lambda: {"status": 500, "error": {"message": "out of memory"}}
    model = FakeModel(plans(), broken(), says(call("move", face="southwest")), *(broken() for _ in range(4)))

    async def steps(mind, client):
        mind.start()
        await until(lambda: mind.state == "paused" and len(model.asked) == 7)
        assert not mind.wanted
        notes = [e["text"] for e in mind.journal.entries if e["kind"] == "note"]
        assert len(notes) == 5 and "out of memory" in notes[0] and "Trying again" in notes[0] and "Trying again" not in notes[-1]
        assert mind.session.world.heading == 225
    live(tmp_path, monkeypatch, model, steps)


def test_no_server_and_no_model(tmp_path, monkeypatch):
    async def steps(mind, client):
        mind.settings.change({"servers": {"openai": {"model": ""}}})
        mind.start()
        await until(lambda: mind.state == "paused" and mind.journal.entries)
        assert "Choose a model" in mind.journal.entries[-1]["text"]
        reply = await client.post("/api/models", json={"kind": "openai", "address": "127.0.0.1:9"})
        assert "Can't reach" in (await reply.json())["message"]
        reply = await (await client.post("/api/models", json={"kind": "openai", "address": mind.settings.server["address"]})).json()
        assert [m["id"] for m in reply["models"]] == ["tiny"]
    live(tmp_path, monkeypatch, FakeModel(), steps)


def test_a_turn_at_walking_pace(tmp_path, monkeypatch):
    """The same loop with the real, unhurried robot, and a log that survives a restart."""
    model = FakeModel(plans(), says(call("move", face="east"), call("wait", seconds=1)))

    async def steps(mind, client):
        mind.start()
        await until(lambda: len(model.asked) == 3, 10)
    live(tmp_path, monkeypatch, model, steps, fast=False)
    life = Journal(tmp_path / "log.jsonl").life()
    assert [a["ok"] for a in life[2]["actions"]] == [True, True] and life[2]["actions"][1]["result"] == "Waited 1 seconds."


# ---- memory ----------------------------------------------------------------------


def test_memory_fits_the_context_and_fades_in_steps(tmp_path):
    session = SimpleNamespace(world=World())
    mind = Mind(session, tmp_path)
    mind.settings.change({"servers": {"lmstudio": {"context": 8192}}})
    limit, starts, faded = 8192 // 3, set(), False
    for n in range(1, 260):
        action = {"tool": "paint_surface", "args": {"surface": "floor", "name": f"try {n}", "art": "<svg>" * 999}, "result": "Painted.", "ok": True}
        mind.journal.new("turn", turn=n, reasoning="r" * 5000, actions=[action])
        message = mind.message(mind.journal.life(), limit, ACTING, "I want to paint.")
        assert (len(message) + fixed(ACTING)) / mind.letters_per_token + limit <= 8192
        assert f"Turn {n}. You did: paint_surface" in message and "(your SVG, left out here)" in message and "<svg>" not in message
        faded = faded or "Older memories have faded" in message
        starts.add(mind.oldest)
    assert faded and (len(starts) - 1) * 10 < 260     # the start changes at most every ten turns, so the model can reuse what it has read


def test_it_knows_that_near_books_come_to_its_seat():
    assert "Read: bookcase (a different poem each time), book (always the same poem). From a seat you can read anything within 2 m without getting up\n" in options()


def deed(tool="wait", ok=True, **more):
    return {"tool": tool, "args": more.pop("args", {}), "ok": ok, "result": more.pop("result", "Done."), **more}


def lived(journal, *turns, name="1", steps=("Make a sofa", "Read a book", "Rest")):
    """Add a thought, a plan and what was done for it to a log, one turn for each action."""
    journal.new("thought", text=f"Thought {name}.", reasoning="")
    journal.new("plan", plan=f"Goal {name}.", steps=list(steps), reasoning="")
    for action in turns:
        journal.new("turn", turn=journal.next_turn(), reasoning="", actions=[action])


ROSE = {"title": "A Red, Red Rose", "author": "Robert Burns", "text": "O my Luve is like a red, red rose\n" * 12}


@pytest.mark.parametrize("turns, ending", [
    ((deed("conjure_object"), deed("use_object", poem=ROSE, thought="It is tender."), deed()), "(You did all of it.)"),
    ((deed("conjure_object"), deed("finish_plan", result="It is cosy enough.")), "(You ended it early, after 1 of 3 actions: It is cosy enough.)"),
    ((deed("conjure_object"), *[deed("use_object", ok=False, result="Error: no.")] * 3), "(You gave up after 3 failed tries. 1 of 3 actions was done.)"),
    ((deed("move", args={"to": [1, 1]}),) * MAX_WALKS, "(You gave up, because you kept walking. 0 of 3 actions were done.)"),
    ((deed("conjure_object"), deed("switch_light")), "(2 of 3 actions were done.)")])
def test_an_old_plan_is_remembered_in_outline(tmp_path, turns, ending):
    journal = Journal(tmp_path / "log.jsonl")
    lived(journal, *turns)
    lines = outline(journal.life()).split("\n")
    assert lines[:5] == ["You took stock and thought: Thought 1.", "Your plan: Goal 1.", "1. Make a sofa", "2. Read a book", "3. Rest"]
    poem = ['You read "A Red, Red Rose" by Robert Burns and thought: It is tender.'] if turns[1].get("poem") else []
    assert lines[5:] == [*poem, ending]


def test_what_is_read_by_hand_stays_in_the_outline(tmp_path):
    journal = Journal(tmp_path / "log.jsonl")
    journal.new("turn", turn=1, reasoning="", by_hand=True, actions=[deed("use_object", poem=ROSE)])
    journal.new("turn", turn=2, reasoning="", by_hand=True, actions=[deed("look_at", thought="Blue.", view="2-1.jpg")])
    lived(journal, deed())
    lived(journal, deed(), name="2")
    assert [len(c) for c in chapters(journal.life())] == [2, 3, 3]
    assert outline(chapters(journal.life())[0]) == 'You read "A Red, Red Rose" by Robert Burns.'


def test_older_plans_are_cut_down_before_anything_is_forgotten(tmp_path):
    mind = Mind(SimpleNamespace(world=World()), tmp_path)
    mind.settings.change({"servers": {"lmstudio": {"context": 16384}}})
    long, stages, starts = "It went well and everything is where it should be. " * 4, [], set()
    size = lambda message: (len(message) + fixed(ACTING)) / mind.letters_per_token
    for n in range(1, 200):
        poem = {"poem": ROSE, "thought": f"Opinion {n}."} if n % 2 else {}
        lived(mind.journal, deed("conjure_object", result=f"Made {n}. {long}"), deed("use_object", result=long, **poem), deed(result=long), name=f"{n}")
        message = mind.message(mind.journal.life(), mind.limit, ACTING, "x")
        assert size(message) + mind.limit <= 16384 and size(message) <= (16384 - mind.limit) * FULL
        for recent in {n, max(1, n - 1)}:       # the latest two plans are whole
            assert f"Made {recent}. " in message and f"Goal {recent}." in message
        whole = [k for k in range(1, n + 1) if f"Made {k}. " in message]
        plans = [k for k in range(1, n + 1) if f"Your plan: Goal {k}.\n" in message]
        assert whole == list(range(whole[0], n + 1)) and plans == list(range(plans[0], n + 1))
        assert all(f"Opinion {k}." in message for k in plans if k % 2) and message.count("O my Luve") == 12 * sum(k % 2 for k in whole)
        stages.append((plans[0] > 1, whole[0] > plans[0]))
        assert ("Of your older plans" in message, "Older memories have faded" in message) == (whole[0] > plans[0], plans[0] > 1)
        starts.add((mind.oldest, mind.whole))
    assert stages[0] == (False, False) and (False, True) in stages and stages[-1] == (True, True)
    assert stages.index((False, True)) * 2 < next(n for n, s in enumerate(stages) if s[0])         # it now goes back at least twice as far
    assert len(starts) < 200 / 3        # and stays the same for a while, so the model can reuse what it has read

    again = Mind(SimpleNamespace(world=World()), tmp_path / "again")        # after a restart it is much the same
    again.settings.change({"servers": {"lmstudio": {"context": 16384}}})
    again.journal.replace(mind.journal.text())
    message = again.message(again.journal.life(), again.limit, ACTING, "x")
    assert size(message) <= (16384 - again.limit) * FULL and "Of your older plans" in message and "Made 199. " in message and "Made 198. " in message


def test_the_page_is_told_how_full_the_context_is(tmp_path, monkeypatch):
    big = says(call("conjure_object", type="stool", at=[1, 1]))
    big["usage"]["prompt_tokens"] = 8000
    unknown = says(call("wait"))
    del unknown["usage"]
    model = FakeModel(plans(), big, says(call("write", text="Hi")), says(call("conjure_object", type="sign", at="north wall")), says(call("write", text="Hi")), unknown)

    async def steps(mind, client):
        before, seen = mind.status()["context"], []
        broadcast = mind.session.broadcast

        async def listen(message):
            if message["type"] == "mind" and message["context"] and message["context"]["used"] not in seen:
                seen.append(message["context"]["used"])
            await broadcast(message)
        mind.session.broadcast = listen
        mind.settings.change({"servers": {"openai": {"context": 32000}}})
        mind.start()
        await until(lambda: 8000 in seen)
        now = mind.status()["context"]
        await until(lambda: len(model.asked) >= 6)
        await mind.reset()
        return before, seen, now, mind.status()["context"]
    before, seen, now, after = live(tmp_path, monkeypatch, model, steps)
    assert before is None and seen[:2] == [1500, 8000] and now == {"used": 8000, "size": 32000, "fades": 24700} and after is None


def test_cycles_are_counted_when_their_plan_is_over(tmp_path, monkeypatch):
    """Done, given up or ended by the robot: each time it is back to taking stock."""
    lost = says(call("use_object", object="lamp_9"))
    model = FakeModel(plans(steps=("Make a stool", "Wait")), says(call("conjure_object", type="stool", at=[1, 1])), says(call("wait")),
                      plans("I want to read."), lost, {**lost}, {**lost},
                      plans("I want to rest."), says(call("finish_plan", outcome="Rested.")), plans("I want to look."))

    async def steps(mind, client):
        seen, broadcast = [mind.status()["cycles"]], mind.session.broadcast

        async def listen(message):
            if message["type"] == "mind":
                seen.append((message["state"], message["plan"] and message["plan"]["text"], message["cycles"]))
            await broadcast(message)
        mind.session.broadcast = listen
        mind.start()
        await until(lambda: len(model.asked) == 11)
        await mind.pause()
        await until(lambda: mind.idle)
        for tool in ("wait", "wait"):       # by hand
            await mind.by_hand(tool, {})
        paused, kept = mind.status()["cycles"], Journal(tmp_path / "log.jsonl")
        await mind.reset()
        return seen, paused, kept, mind.status()["cycles"]
    seen, paused, kept, after = live(tmp_path, monkeypatch, model, steps)
    assert seen[0] == 0 and {(plan, cycles) for state, plan, cycles in seen[1:] if plan} == {
        ("I want to make this place cosy.", 0), ("I want to read.", 1), ("I want to rest.", 2), ("I want to look.", 3)}
    assert [cycles for state, plan, cycles in seen[1:] if state == "reflecting"] == [0, 1, 2, 3]
    assert paused == 3 and after == 0
    assert kept.plans == 4 and current_plan(kept.life())[0]["plan"] == "I want to look."        # as after a restart


def test_cycles_outlast_the_log(tmp_path, monkeypatch):
    file = tmp_path / "log.jsonl"
    old = [{"id": n, "time": 1.0, "kind": kind, **({"plan": "Rest.", "steps": ["Wait"]} if kind == "plan" else {"text": "Hm."})}
           for n, kind in enumerate(["thought", "plan"] * 1500, 1)]
    file.write_text("".join(json.dumps(e) + "\n" for e in old))        # from before they were numbered, and more than are remembered
    journal = Journal(file)
    assert len(journal.entries) == 2000 and journal.plans == 1500 == journal.entries[-1]["cycle"]
    journal.keep(journal.new("plan", plan="Walk.", steps=["Walk"]))
    kept = journal.text()       # what a session saves: only what is remembered
    journal.clear()
    assert journal.plans == 0 and journal.new("plan", plan="Sit.")["cycle"] == 1
    journal.replace(kept)
    assert journal.plans == 1501 == Journal(file).plans
    monkeypatch.setattr(minds, "MAX_LOG", 1000)
    again = Mind(SimpleNamespace(), tmp_path)       # a new log is started, so the unfinished plan is forgotten
    assert not again.journal.entries and not file.exists() and again.status()["cycles"] == 1500 and again.journal.next_id == 1
    assert again.journal.new("plan", plan="Look.", steps=["Look"])["cycle"] == 1501 and again.status()["cycles"] == 1500


def test_memory_cut_down_on_a_guess_comes_back(tmp_path, monkeypatch):
    """Before the server has counted any tokens the guess is low, so after a restart too much would stay cut down."""
    model = FakeModel(plans(), says(call("wait")))

    async def steps(mind, client):
        for n in range(1, 40):
            lived(mind.journal, deed(result=f"Made {n}. " + "It went well. " * 45), deed(), deed(), name=f"{n}")
        mind.settings.change({"servers": {"openai": {"context": 16384}}})
        chars = sum(len(remember(e)) for e in mind.journal.life())
        mind.start()
        await until(lambda: len(model.asked) == 2)
        return chars

    monkeypatch.setitem(bare.__globals__, "bare", lambda: {**(b := says(call("take_stock", thought="It is bare."))), "usage": {"prompt_tokens": 5000}})
    chars = live(tmp_path, monkeypatch, model, steps)
    first, later = (r["messages"][1]["content"] for r in (model.stocks[0], model.asked[0]))
    assert "Of your older plans" in first and "Made 1. " not in first and chars < 40000
    assert "Made 1. " in later and "Of your older plans" not in later


def test_damaged_log_lines_are_skipped(tmp_path):
    journal = Journal(tmp_path / "log.jsonl")
    journal.keep(journal.new("note", text="hello"))
    with journal.file.open("a") as out:
        out.write('{"id": 2, "kind": "tu\n[]\n')
    again = Journal(journal.file)
    assert [e["text"] for e in again.entries] == ["hello"] and again.next_id == 2


def test_remembering_an_unfinished_action():
    assert remember({"kind": "turn", "turn": 3, "actions": [{"tool": "wait", "args": {}, "result": None, "ok": None}]}) == (
        "Turn 3. You did: wait, as it is\nResult: You stopped halfway.")


# ---- tools as the model sees them ---------------------------------------------------


def test_the_model_is_told_exactly_what_the_tools_take():
    assert {s["function"]["name"] for s in PLANNING} == {"make_plan"}
    assert {s["function"]["name"] for s in ACTING} == set(tools.TOOLS) | {"finish_plan"}
    assert {s["function"]["name"] for s in TOLD[False][2]} == set(tools.TOOLS) - {"look_at"} | {"finish_plan"}
    assert "look" in json.dumps(TOLD[True][:2]) and "look at something" not in json.dumps(TOLD[False]) and "own eyes" not in SYSTEM
    for schema in ACTING:
        if schema["function"]["name"] == "finish_plan":
            continue
        takes = dict(list(inspect.signature(tools.TOOLS[schema["function"]["name"]]).parameters.items())[1:])
        told = schema["function"]["parameters"]
        assert set(told["properties"]) == set(takes)
        assert {k for k, p in takes.items() if p.default is p.empty} <= set(told["required"])


def test_a_log_from_before_plans_still_works(tmp_path):
    old = {"id": 1, "time": 1.0, "kind": "turn", "turn": 1, "reasoning": "", "thought": "A rug.", "actions": [
        {"tool": "wait", "args": {}, "thought": "A rug.", "result": "Waited 3 seconds.", "ok": True}]}
    (tmp_path / "log.jsonl").write_text(json.dumps(old) + "\n")
    life = Journal(tmp_path / "log.jsonl").life()
    assert current_plan(life) == (None, 0) and "Waited 3 seconds." in remember(life[0])


def test_tidy():
    assert tidy({"to": "[0, 5]", "face": "", "at": None, "colors": '["red", "blue"]', "repeat": "0.5", "art": "[x]", "size": "metres: [6, 4]"}) == {
        "to": [0, 5], "colors": ["red", "blue"], "repeat": 0.5, "art": "[x]", "size": [6, 4]}


def test_corners_directions_and_waiting():
    world = World()
    assert run(world, 'move(to="south_west corner")') == "Arrived at the south-west corner. Now at [-4.4, -4.4], facing south-west."
    run(world, 'move(face="north-east corner")')
    assert world.heading == pytest.approx(45)
    for word in ("northwest", "north west", "North-West", "north_west"):
        run(world, "move(face='south')")
        run(world, f"move(face={word!r})")
        assert world.heading == 315
    assert run(world, "wait(seconds=2)") == "Waited 2 seconds."


# ---- settings --------------------------------------------------------------------


@pytest.mark.parametrize("typed,address", [
    ("192.168.0.20:1234", "http://192.168.0.20:1234"), (" http://pc:1234/v1/ ", "http://pc:1234"), ("https://x.ai/api/v1", "https://x.ai/api"),
    ("localhost:11434", "http://localhost:11434")])
def test_addresses(typed, address):
    assert clean_address(typed) == address


def test_local_servers_keep_only_the_host():
    assert clean_address("http://192.168.0.20:1234/api/v1/models", "lmstudio") == "http://192.168.0.20:1234"


@pytest.mark.parametrize("bad", ["", "ftp://x", "http://", "a b:1", "pc:port"])
def test_bad_addresses(bad):
    with pytest.raises(SettingsError):
        clean_address(bad)


def test_settings_are_checked_and_kept(tmp_path):
    settings = Settings(tmp_path / "s.json")
    settings.change({"kind": "openai", "temperature": 1.2, "servers": {"openai": {"address": "https://a.example", "model": "m", "key": "secret"}}})
    again = Settings(settings.file)
    assert again.data == settings.data and again.server["key"] == "secret"
    assert "secret" not in json.dumps(again.public()) and again.public()["servers"]["openai"]["has_key"]
    assert again.server["sees"] is False
    again.change({"servers": {"openai": {"address": "https://b.example", "sees": True}, "ollama": {"sees": True}}})
    assert again.server["sees"] is True and "sees" not in again.data["servers"]["ollama"]
    assert again.server["key"] == ""            # never sent on to a different server
    for bad in ({"temperature": 9}, {"kind": "abacus"}, {"servers": {"openai": {"context": 10}}}, {"servers": {"openai": {"gpu": float("nan")}}}):
        with pytest.raises(SettingsError):
            again.change(bad)
    settings.file.write_text("{ nope")
    assert Settings(settings.file).kind == "lmstudio"


def test_a_personality_is_kept_but_only_counts_when_it_is_on(tmp_path):
    settings = Settings(tmp_path / "s.json")
    assert settings.data["personality"] == {"enabled": False, "text": ""} and settings.personality == ""
    settings.change({"personality": {"enabled": True, "text": " You are shy.\r\nYou like blue. "}})
    assert Settings(settings.file).personality == "You are shy.\nYou like blue."
    settings.change({"personality": {"enabled": False}})
    assert settings.personality == "" and Settings(settings.file).public()["personality"] == {"enabled": False, "text": " You are shy.\nYou like blue. "}
    settings.change({"temperature": 1, "personality": {"enabled": True}})
    assert settings.personality.startswith("You are shy.")
    settings.change({"personality": {"text": "é" * MAX_PERSONALITY}})
    with pytest.raises(SettingsError, match="at most 2,000 characters long. This one has 2,001"):
        settings.change({"personality": {"text": "x" * (MAX_PERSONALITY + 1)}})
    settings.change({"personality": {"enabled": "yes", "text": "   "}})
    assert settings.personality == "" and len(settings.data["personality"]["text"]) == 3
    old = {k: v for k, v in settings.data.items() if k != "personality"} | {"temperature": 0.4}         # a file from before there was one
    settings.file.write_text(json.dumps(old))
    assert Settings(settings.file).data["personality"] == {"enabled": False, "text": ""} and Settings(settings.file).data["temperature"] == 0.4


@pytest.mark.parametrize("told", [SYSTEM, SEEING, STOCK, READING, LOOKING, *(c.system for c in minds.CRAFTS.values())])
def test_every_text_can_take_a_personality(told):
    assert in_character(told, "") == told
    assert in_character(told, "I am {odd}.") == told.replace("every choice is yours.", "every choice is yours.\n\nYOUR PERSONALITY\nI am {odd}.")
    assert "PERSONALITY" not in told


def test_the_personality_reaches_every_request_from_the_next_one_on(tmp_path, monkeypatch):
    picture = "<svg viewBox='0 0 4 3'><rect width='4' height='3'/></svg>"
    model = FakeModel(plans(steps=["Look"] * 5), says(call("conjure_object", type="book", at=[0, 2]), call("use_object", object="book_1")),
                      says(call("think", thought="Sad.")), says(call("conjure_object", type="canvas", at=[3, 0]), call("use_object", object="canvas_1")),
                      says(call("paint", picture=picture, title="Grey", about="Grey.")))

    async def steps(mind, client):
        async def character(**changes):
            assert (await (await client.post("/api/settings", json={"personality": changes})).json())["ok"]
        await character(enabled=False, text="You are gloomy.")
        mind.start()
        await until(lambda: len(model.asked) == 1)
        await character(enabled=True)
        await until(lambda: len(model.asked) == 6)
        await client.post("/api/mind", json={"run": False})
        await until(lambda: mind.state == "paused")
        await character(enabled=False)
        mind.start()
        await until(lambda: len(model.asked) == 7)
    monkeypatch.setattr(model, "delay", 0.15)
    live(tmp_path, monkeypatch, model, steps)
    told = [r["messages"][0]["content"] for r in model.asked]
    assert model.stocks[0]["messages"][0]["content"] == STOCK and told[0] == SYSTEM and told[-1] == SYSTEM
    assert told[1:6] == [in_character(t, "You are gloomy.") for t in (SYSTEM, READING, SYSTEM, PAINTER, SYSTEM)]
    assert not any("gloomy" in r["messages"][1]["content"] for r in model.asked)


def test_settings_over_the_web(tmp_path):
    async def go():
        async with TestClient(TestServer(server.make_app(tmp_path / "room.json"))) as client:
            bad = await client.post("/api/settings", json={"temperature": "hot"})
            assert bad.status == 400 and "Temperature" in (await bad.json())["message"]
            assert (await client.post("/api/settings", json=[1])).status == 400
            for path in ("/api/settings", "/api/mind", "/api/models"):
                assert (await client.post(path, json={}, headers={"Origin": "http://evil.example"})).status == 403
    asyncio.run(go())


# ---- the other servers ---------------------------------------------------------------


def with_fake(routes, kind, options, steps):
    async def go():
        import aiohttp
        app = web.Application()
        app.add_routes(routes)
        async with TestServer(app) as fake, aiohttp.ClientSession() as http:
            return await steps(CONNECTIONS[kind](http, {"address": str(fake.make_url("")).rstrip("/"), "context": 8192, "gpu": 1.0, "key": "", **options}))
    return asyncio.run(asyncio.wait_for(go(), 10))


def test_ollama():
    asked = []

    async def chat(request):
        asked.append(await request.json())
        return web.json_response({"message": {"content": "", "thinking": "Hm.", "tool_calls": [{"function": {"name": "wait", "arguments": {"seconds": 2}}}]},
                                  "prompt_eval_count": 900, "eval_count": 20, "done_reason": "stop"})
    show = lambda _: web.json_response({"capabilities": ["completion", "tools", "thinking", "vision"], "model_info": {"g.context_length": 131072, "g.block_count": 47}})

    async def get(handler, _):
        return web.json_response(handler)

    async def shown(request):
        return show(request)

    async def tags(_):
        return web.json_response({"models": [{"name": "example:latest", "size": 8, "details": {"quantization_level": "Q4_0"}}]})

    async def ps(_):
        return web.json_response({"models": []})

    async def steps(connection):
        models = await connection.models()
        await connection.prepare(lambda text: None)
        return models, connection.sees and await connection.chat("s", "m", ACTING, 0.7, 2000, JPEG), (await connection.chat("s", "m", ACTING, 0.7, 2000, think=False)).calls

    models, reply, _ = with_fake([web.get("/api/tags", tags), web.get("/api/ps", ps), web.post("/api/show", shown), web.post("/api/chat", chat)],
                              "ollama", {"model": "example:latest", "gpu": 0.5}, steps)
    assert models == [{"id": "example:latest", "name": "example:latest", "loaded": False, "size": 8, "max_context": 131072, "tools": True, "sees": True, "quant": "Q4_0"}]
    assert reply.calls == [("wait", {"seconds": 2})] and reply.reasoning == "Hm." and reply.prompt_tokens == 900
    assert asked[1]["options"] == {"num_ctx": 8192, "num_gpu": 24, "temperature": 0.7, "num_predict": 2000} and asked[1]["think"] is True and asked[2]["think"] is False
    assert asked[1]["messages"][1] == {"role": "user", "content": "m", "images": [base64.b64encode(JPEG).decode()]}


class FakeToolkit:
    """Stands in for the lmstudio package."""
    class LMStudioError(Exception):
        pass

    def __init__(self, loaded, fail=False):
        self.did, self.fail, self.memory = [], fail, {}
        for name, context, ratio in loaded:
            self.memory[name] = self.copy(name, context, ratio)

    def copy(self, name, context, ratio):
        async def config():
            return SimpleNamespace(gpu=SimpleNamespace(ratio=ratio), context_length=context, to_dict=lambda: {"flashAttention": True, "contextLength": context})

        async def unload():
            self.did.append(f"unload {name}")
            del self.memory[name]
        return SimpleNamespace(identifier=name, get_load_config=config, unload=unload)

    def AsyncClient(self, host):
        toolkit = self

        class Client:
            llm = property(lambda self: self)
            __aenter__ = lambda self: asyncio.sleep(0, self)
            __aexit__ = lambda self, *_: asyncio.sleep(0)

            async def list_loaded(self):
                return list(toolkit.memory.values())

            async def load_new_instance(self, model, ttl, config, on_load_progress):
                if toolkit.fail:
                    raise toolkit.LMStudioError("not enough memory")
                on_load_progress(0.5)
                toolkit.did.append(f"load {model} {config['contextLength']} {config['gpu']['ratio']} {config.get('flashAttention')}")
                toolkit.memory[model] = toolkit.copy(model, config["contextLength"], config["gpu"]["ratio"])
                return toolkit.memory[model]
        return Client()


@pytest.mark.parametrize("kind,knows", [("lmstudio", True), ("lmstudio", False), ("openai", True)])
def test_a_model_can_be_asked_to_answer_at_once(kind, knows):
    asked = []

    async def chat(request):
        asked.append(await request.json())
        if "reasoning_effort" in asked[-1] and not knows:
            return web.json_response({"error": "no such setting"}, status=400)
        return web.json_response({"choices": [{"message": {"content": "Hi."}, "finish_reason": "stop"}]})

    async def steps(connection):
        return [(await connection.chat("s", "m", ACTING, 0.7, 2000, think=think)).text for think in (True, False)]
    assert with_fake([web.post("/v1/chat/completions", chat)], kind, {"model": "example"}, steps) == ["Hi.", "Hi."]
    assert [r.get("reasoning_effort") for r in asked] == {"openai": [None, None], "lmstudio": [None, "none"] if knows else [None, "none", None]}[kind]


@pytest.mark.parametrize("loaded,did", [
    ([("example", 8192, 1.0)], []), ([("example", 8192, "max")], []),
    ([("example", 4096, 1.0)], ["unload example", "load example 8192 1.0 True"]),
    ([("example", 8192, 0.5)], ["unload example", "load example 8192 1.0 True"]),
    ([("other", 4096, 1.0)], ["load example 8192 1.0 None"]),         # someone else's model is left alone
])
def test_lm_studio_loads_only_when_it_must(monkeypatch, loaded, did):
    toolkit = FakeToolkit(loaded)
    monkeypatch.setitem(sys.modules, "lmstudio", toolkit)

    async def models(_):
        return web.json_response({"models": [{"type": "llm", "key": k, "loaded_instances": [{"id": k}] if k in toolkit.memory else [],
                                              "capabilities": {"trained_for_tool_use": True, "vision": k == "example"}, "max_context_length": 9000} for k in ("example", "other")]
                                  + [{"type": "embedding", "key": "e"}]})
    told = []

    async def steps(connection):
        found = await connection.models()
        await connection.prepare(told.append)
        await asyncio.sleep(0)
        # Then the person picks another model: the one Holotank was using makes way for it.
        following = CONNECTIONS["lmstudio"](connection.http, connection.options | {"model": "other", "context": 5000})
        before = len(toolkit.did)
        await following.prepare(told.append, connection)
        assert (connection.sees, following.sees) == (True, False)
        return found, connection.instance, toolkit.did[:before], toolkit.did[before:]
    found, instance, first, then = with_fake([web.get("/api/v1/models", models)], "lmstudio", {"model": "example"}, steps)
    assert [m["id"] for m in found] == ["example", "other"] and instance == "example"
    assert first == did and "unload example" in then and then[-1].startswith("load other 5000")
    assert ("Loading the model, 50%" in told)


def test_lm_studio_load_failure_is_explained(monkeypatch):
    monkeypatch.setitem(sys.modules, "lmstudio", FakeToolkit([], fail=True))

    async def models(_):
        return web.json_response({"models": []})

    async def steps(connection):
        with pytest.raises(ConnectionProblem, match="could not load example: not enough memory") as caught:
            await connection.prepare(lambda text: None)
        assert caught.value.lasting
    with_fake([web.get("/api/v1/models", models)], "lmstudio", {"model": "example"}, steps)
