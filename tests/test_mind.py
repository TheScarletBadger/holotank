import asyncio
import inspect
import json
import sys
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import server
from holotank import mind as minds
from holotank import tools
from holotank.connections import CONNECTIONS, ConnectionProblem
from holotank.mind import ACTING, PLAN_TURNS, PLANNING, Journal, Mind, current_plan, fixed, remember, tidy
from holotank.settings import Settings, SettingsError, clean_address
from holotank.world import ToolError, World
from helpers import run


def call(name, **args):
    return {"id": "1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def says(*calls, content="", reasoning="Let me see.", finish="tool_calls"):
    return {"choices": [{"message": {"role": "assistant", "content": content, "reasoning_content": reasoning, "tool_calls": list(calls)},
                         "finish_reason": finish}], "usage": {"prompt_tokens": 1500, "completion_tokens": 90}}


def plans(text="I want to make this place cosy.", assessment="It is bare."):
    return says(call("make_plan", assessment=assessment, plan=text))


def offered(request):
    return {t["function"]["name"] for t in request["tools"]}


class FakeModel:
    """An OpenAI-style server that gives these answers in turn, then waits to be asked no more."""

    def __init__(self, *answers, delay=0):
        self.answers, self.asked, self.delay = list(answers), [], delay
        self.dropped = 0

    async def chat(self, request):
        self.asked.append(await request.json())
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
            finish = tools.start(self.world, name, args)
            while self.world.moving:
                self.world.step(1 / 10)
            return {"ok": True, "message": finish()}
        except ToolError as error:
            return {"ok": False, "message": f"Error: {error}"}


def live(tmp_path, monkeypatch, model, steps, fast=True, **options):
    """Run steps(mind, client) with the real app connected to a stand-in model."""
    if fast:
        monkeypatch.setattr(server.Session, "run", quick_run)
        monkeypatch.setattr(minds, "RETRY", (0.05, 0.05, 0.05))
        monkeypatch.setattr(Mind, "rest", lambda self, s: asyncio.sleep(min(max(s, 0), 0.02)))

    async def go():
        async with TestServer(model.app()) as fake, TestClient(TestServer(server.make_app(tmp_path / "room.json"))) as client:
            mind = client.server.app[server.MIND]
            mind.settings.change({"kind": "openai", "servers": {"openai": {"address": str(fake.make_url("/")), "model": "tiny", **options}}})
            return await steps(mind, client)
    return asyncio.run(asyncio.wait_for(go(), 25))


async def until(check, seconds=6):
    for _ in range(int(seconds * 100)):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("never happened")


# ---- turns -----------------------------------------------------------------------


def test_plans_are_made_carried_out_and_finished(tmp_path, monkeypatch):
    model = FakeModel(
        plans(),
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
    for state in (("planning", None), ("planning", cosy), ("thinking", cosy), ("acting", cosy), ("planning", None)):
        assert state in states
    assert [e["kind"] for e in entries] == ["plan", "turn", "turn", "turn", "plan"] and [e["turn"] for e in entries[1:4]] == [1, 2, 3]
    assert entries[0]["assessment"] == "It is bare." and entries[0]["reasoning"] == "Let me see."
    assert "the north-east corner" in entries[2]["actions"][1]["result"]
    assert len(entries[3]["actions"]) == 1                  # nothing more is done once the plan is finished
    acting = set(tools.TOOLS) | {"finish_plan"}
    assert [offered(r) for r in model.asked] == [{"make_plan"}, acting, acting, acting, {"make_plan"}, acting]
    said = [r["messages"][1]["content"] for r in model.asked]
    assert model.asked[0]["messages"][0]["role"] == "system" and "every choice is yours" in model.asked[0]["messages"][0]["content"]
    assert "Nothing yet." in said[0] and said[0].endswith("YOUR PLAN\nNone. Take stock and make one.")
    assert said[1].endswith(f"YOUR PLAN\n{cosy}") and f"You took stock: It is bare.\nYour plan: {cosy}" in said[1]
    assert "Turn 1. You did: conjure_object, type: \"sofa\", at: [0, 2]\nResult: Conjured sofa_1" in said[2]
    assert said[3].endswith("(2 turns so far. If it is done well enough, call finish_plan.)")
    assert "You finished the plan: It feels like home." in said[4] and said[4].endswith("None. Take stock and make one.")
    order = [said[2].index(w) for w in ("WHAT YOU REMEMBER", "WHAT YOU SENSE NOW", "YOUR PLAN\n")]
    assert order == sorted(order)


def test_a_long_plan_is_looked_at_again(tmp_path, monkeypatch):
    model = FakeModel(plans(), *(says(call("move", face=d)) for d in ["east", "west"] * (PLAN_TURNS // 2)), plans("I want to keep turning."),
                      says(call("move", face="south")))

    async def steps(mind, client):
        mind.start()
        await until(lambda: len(model.asked) == PLAN_TURNS + 4)
        plan, worked = current_plan(mind.journal.life())
        assert plan["plan"] == "I want to keep turning." and worked == 1
    live(tmp_path, monkeypatch, model, steps)
    look_again = model.asked[PLAN_TURNS + 1]
    assert offered(look_again) == {"make_plan"} and f"worked on it for {PLAN_TURNS} turns. Take stock now" in look_again["messages"][1]["content"]
    # The plan is still there after a restart.
    assert current_plan(Journal(tmp_path / "log.jsonl").life())[0]["plan"] == "I want to keep turning."


def test_a_plan_in_plain_words_counts_and_no_plan_is_trouble(tmp_path, monkeypatch):
    model = FakeModel(says(content="The room is bare. I want to paint it blue. Then rest."), says(call("make_plan", plan="I want more.")),
                      says(call("finish_plan", outcome="Enough.")), *(says(content="Hello!") for _ in range(4)))

    async def steps(mind, client):
        mind.start()
        await until(lambda: mind.state == "paused" and len(model.asked) == 7)
        return list(mind.journal.entries)
    entries = live(tmp_path, monkeypatch, model, steps)
    assert entries[0]["plan"] == "I want to paint it blue."
    assert "already have a plan" in entries[1]["actions"][0]["result"]
    assert [e["kind"] for e in entries[3:]] == ["note"] * 4 and "without making a plan" in entries[3]["text"]


def test_a_failed_step_stops_the_ones_after_it(tmp_path, monkeypatch):
    model = FakeModel(plans(), says(call("remove_object", object="lamp_9"), call("conjure_object", type="rug", at=[0, 0])),
                      says(call("reset")), says(call("fly")),
                      says({"function": {"name": "move", "arguments": "{to: oops"}}), says(content="Just looking."),
                      says(finish="length", reasoning="Hmm " * 50))

    async def steps(mind, client):
        mind.start()
        await until(lambda: len(model.asked) == 8)
        return list(mind.journal.entries)[1:], model.asked[-1]["messages"][1]["content"], list(mind.session.world.items)

    entries, message, items = live(tmp_path, monkeypatch, model, steps)
    assert len(entries[0]["actions"]) == 1 and "nothing called" in entries[0]["actions"][0]["result"] and items == []
    assert 'no tool called "reset"' in entries[1]["actions"][0]["result"] and 'no tool called "fly"' in message
    assert "arguments could not be read" in message and "Turn 5. You called no tool" in message
    assert entries[4]["said"] == "Just looking." and "ran out of room" in entries[5]["said"]


def test_pause_stops_the_model_at_once_and_start_resumes(tmp_path, monkeypatch):
    model = FakeModel()

    async def steps(mind, client):
        mind.start()
        mind.start()
        await until(lambda: len(model.asked) == 1)
        await client.post("/api/mind", json={"run": False})
        await until(lambda: mind.state == "paused" and model.dropped == 1, 2)
        assert not mind.journal.entries
        mind.start()
        await until(lambda: len(model.asked) == 2)
    live(tmp_path, monkeypatch, model, steps)


def test_reset_makes_a_fresh_start(tmp_path, monkeypatch):
    model = FakeModel(plans(), says(call("conjure_object", type="rug", at=[0, 0])))

    async def steps(mind, client):
        mind.start()
        await until(lambda: len(model.asked) == 3)
        reply = await (await client.post("/api/command", json={"text": "reset()"})).json()
        assert reply["ok"]
        await until(lambda: "OBJECTS none" in model.asked[-1]["messages"][1]["content"])
        await asyncio.sleep(0.1)
        assert "Nothing yet." in model.asked[-1]["messages"][1]["content"]
        assert offered(model.asked[-1]) == {"make_plan"}
        assert [e["kind"] for e in mind.journal.entries] == ["plan", "turn", "reset"]
    live(tmp_path, monkeypatch, model, steps)
    assert not Journal(tmp_path / "log.jsonl").life()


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
    assert [a["ok"] for a in life[1]["actions"]] == [True, True] and life[1]["actions"][1]["result"] == "Waited 1 seconds."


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
        assert f"Turn {n}. You did: paint_surface" in message and "(your drawing)" in message and "<svg>" not in message
        faded = faded or "Older memories have faded" in message
        starts.add(mind.oldest)
    assert faded and len(starts) < 12       # the start changes rarely, so the model can reuse what it has read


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
    ("192.168.1.6:1234", "http://192.168.1.6:1234"), (" http://pc:1234/v1/ ", "http://pc:1234"), ("https://x.ai/api/v1", "https://x.ai/api"),
    ("localhost:11434", "http://localhost:11434")])
def test_addresses(typed, address):
    assert clean_address(typed) == address


def test_local_servers_keep_only_the_host():
    assert clean_address("http://192.168.1.6:1234/api/v1/models", "lmstudio") == "http://192.168.1.6:1234"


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
    again.change({"servers": {"openai": {"address": "https://b.example"}}})
    assert again.server["key"] == ""            # never sent on to a different server
    for bad in ({"temperature": 9}, {"kind": "abacus"}, {"servers": {"openai": {"context": 10}}}, {"servers": {"openai": {"gpu": float("nan")}}}):
        with pytest.raises(SettingsError):
            again.change(bad)
    settings.file.write_text("{ nope")
    assert Settings(settings.file).kind == "lmstudio"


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
    show = lambda _: web.json_response({"capabilities": ["completion", "tools", "thinking"], "model_info": {"g.context_length": 131072, "g.block_count": 47}})

    async def get(handler, _):
        return web.json_response(handler)

    async def shown(request):
        return show(request)

    async def tags(_):
        return web.json_response({"models": [{"name": "gemma4:12b", "size": 8, "details": {"quantization_level": "Q4_0"}}]})

    async def ps(_):
        return web.json_response({"models": []})

    async def steps(connection):
        models = await connection.models()
        await connection.prepare(lambda text: None)
        return models, await connection.chat("s", "m", ACTING, 0.7, 2000)

    models, reply = with_fake([web.get("/api/tags", tags), web.get("/api/ps", ps), web.post("/api/show", shown), web.post("/api/chat", chat)],
                              "ollama", {"model": "gemma4:12b", "gpu": 0.5}, steps)
    assert models == [{"id": "gemma4:12b", "name": "gemma4:12b", "loaded": False, "size": 8, "max_context": 131072, "tools": True, "quant": "Q4_0"}]
    assert reply.calls == [("wait", {"seconds": 2})] and reply.reasoning == "Hm." and reply.prompt_tokens == 900
    assert asked[1]["options"] == {"num_ctx": 8192, "num_gpu": 24, "temperature": 0.7, "num_predict": 2000} and asked[1]["think"] is True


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


@pytest.mark.parametrize("loaded,did", [
    ([("gemma", 8192, 1.0)], []), ([("gemma", 8192, "max")], []),
    ([("gemma", 4096, 1.0)], ["unload gemma", "load gemma 8192 1.0 True"]),
    ([("gemma", 8192, 0.5)], ["unload gemma", "load gemma 8192 1.0 True"]),
    ([("other", 4096, 1.0)], ["load gemma 8192 1.0 None"]),         # someone else's model is left alone
])
def test_lm_studio_loads_only_when_it_must(monkeypatch, loaded, did):
    toolkit = FakeToolkit(loaded)
    monkeypatch.setitem(sys.modules, "lmstudio", toolkit)

    async def models(_):
        return web.json_response({"models": [{"type": "llm", "key": k, "loaded_instances": [{"id": k}] if k in toolkit.memory else [],
                                              "capabilities": {"trained_for_tool_use": True}, "max_context_length": 9000} for k in ("gemma", "other")]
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
        return found, connection.instance, toolkit.did[:before], toolkit.did[before:]
    found, instance, first, then = with_fake([web.get("/api/v1/models", models)], "lmstudio", {"model": "gemma"}, steps)
    assert [m["id"] for m in found] == ["gemma", "other"] and instance == "gemma"
    assert first == did and "unload gemma" in then and then[-1].startswith("load other 5000")
    assert ("Loading the model, 50%" in told)


def test_lm_studio_load_failure_is_explained(monkeypatch):
    monkeypatch.setitem(sys.modules, "lmstudio", FakeToolkit([], fail=True))

    async def models(_):
        return web.json_response({"models": []})

    async def steps(connection):
        with pytest.raises(ConnectionProblem, match="could not load gemma: not enough memory") as caught:
            await connection.prepare(lambda text: None)
        assert caught.value.lasting
    with_fake([web.get("/api/v1/models", models)], "lmstudio", {"model": "gemma"}, steps)
