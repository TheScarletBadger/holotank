import asyncio
import json
import zipfile

import pytest

from helpers import run
from holotank import sessions
from holotank.sessions import SessionError, Sessions
from holotank.world import World
from test_mind import JPEG, FakeModel, call, eyes, live, plans, says, until


async def post(client, **body):
    reply = await client.post("/api/sessions", json=body)
    return await reply.json()


async def command(client, tool, **args):
    return await (await client.post("/api/command", json={"tool": tool, "args": args})).json()


async def everything(client):
    state = await (await client.get("/api/state")).json()
    async with client.ws_connect("/ws") as ws:
        await ws.receive_json()
        return state, (await ws.receive_json())["entries"]


def test_a_session_comes_back_after_a_reset(tmp_path, monkeypatch):
    model = FakeModel(plans(steps=("Make a sofa", "Look at the sofa", "Read a book", "Rest", "Wait")), says(call("conjure_object", type="sofa", at=[0, 2])),
                      says(call("look_at", target="sofa_1")), says(call("notice", noticed="Soft.")))

    async def steps(mind, client):
        mind.settings.change({"personality": {"enabled": True, "text": "SECRET-CHARACTER"}, "servers": {"openai": {"key": "SECRET-KEY"}}})
        async with client.ws_connect("/ws") as ws:
            page = asyncio.ensure_future(eyes(ws, []))
            mind.start()
            await until(lambda: len(model.asked) == 5)      # it is thinking about the third step
            await mind.pause()
            await until(lambda: mind.idle)
            page.cancel()
        for tool, args in (("paint_surface", {"surface": "north wall", "color": "teal"}), ("move", {"to": [2, -2]})):
            await command(client, tool, **args)
        mind.session.save()     # quick_run leaves this out
        before = await everything(client)
        assert (await post(client, do="save", name="Cosy corner"))["ok"]
        await mind.reset()
        mind.session.save()
        empty = await everything(client)
        mind.letters_per_token, mind.counted = 4.9, True        # as measured with hardly any memories
        assert not empty[0]["objects"] and not empty[1] and not list(mind.views.glob("*"))
        await command(client, "conjure_object", type="vase", at=[1, 1])
        async with client.ws_connect("/ws") as ws:
            for _ in range(3):
                await ws.receive_json()
            assert (await post(client, do="load", name="Cosy corner"))["ok"]
            while (await ws.receive_json())["type"] != "reload":
                pass
        assert mind.letters_per_token == 3.0 and not mind.counted       # too much memory could be sent otherwise
        after, status = await everything(client), mind.status()
        views = {f.name: f.read_bytes() for f in mind.views.glob("*")}
        model.answers.append(says(call("wait")))
        mind.start()
        await until(lambda: len(model.asked) == 6)
        return before, after, status, views, mind.settings.personality

    before, after, status, views, personality = live(tmp_path, monkeypatch, model, steps, sees=True)
    assert after == before and [o["id"] for o in after[0]["objects"]] == ["sofa_1"] and after[0]["paint"]
    assert status["state"] == "paused" and not status["running"] and status["plan"]["done"] == 2 and status["context"] is None
    assert status["cycles"] == 0 and [e["cycle"] for e in after[1] if e["kind"] == "plan"] == [1]
    assert list(views.values()) == [JPEG] and personality == "SECRET-CHARACTER"
    told = model.asked[5]["messages"][1]["content"]
    assert "3. Read a book (next)" in told and "You noticed: Soft." in told and "sofa_1" in told
    with zipfile.ZipFile(tmp_path / "sessions" / "Cosy corner.zip") as packed:      # nothing from the settings is in the file
        assert sorted(packed.namelist())[:3] == ["about.json", "log.jsonl", "room.json"] and packed.testzip() is None
        text = b"".join(packed.read(n) for n in packed.namelist())
    assert not any(secret in text for secret in (b"SECRET", b"127.0.0.1", b"tiny"))
    assert json.loads((tmp_path / "room.json").read_text())["items"][0]["id"] == "sofa_1"        # and it is there after a restart
    assert '"thought": "Soft."' in (tmp_path / "log.jsonl").read_text(encoding="utf-8")


def test_loading_while_the_robot_is_busy(tmp_path, monkeypatch):
    """Whatever it is doing or thinking belongs to the old room, and leaves nothing behind in the new one."""
    model = FakeModel(plans(steps=("Walk", "Wait", "Walk", "Wait", "Rest")), says(call("wait", seconds=30)))

    async def steps(mind, client):
        assert (await post(client, do="save", name="Empty"))["ok"]
        mind.start()
        await until(lambda: mind.session.world.moving)
        saved = asyncio.ensure_future(post(client, do="save", name="Busy"))
        assert (await saved)["ok"] and mind.session.world.moving       # saving doesn't wait for it, or stop it
        loop = asyncio.get_running_loop()
        began = loop.time()
        assert (await post(client, do="load", name="Empty"))["ok"]
        took = loop.time() - began
        await asyncio.sleep(0.3)
        left = list(mind.journal.entries), mind.state, mind.idle, mind.session.world.moving, (tmp_path / "log.jsonl").read_text()
        assert (await post(client, do="load", name="Busy"))["ok"]
        return took, left, [e["kind"] for e in mind.journal.entries], mind.journal.entries[-1]["actions"][0]["result"], mind.journal.next_id

    took, left, kinds, result, following = live(tmp_path, monkeypatch, model, steps, fast=False)
    assert took < 3 and left == ([], "paused", True, False, "")
    assert kinds == ["thought", "plan", "turn"] and result is None and following == 4


def test_a_command_by_hand_from_before_loading_leaves_nothing_in_the_log(tmp_path, monkeypatch):
    async def steps(mind, client):
        await command(client, "conjure_object", type="book", at=[1, 1])
        mind.session.save()
        assert (await post(client, do="save", name="Book"))["ok"]
        reading = asyncio.ensure_future(command(client, "use_object", object="book_1"))
        await until(lambda: mind.session.world.moving)
        assert (await post(client, do="load", name="Book"))["ok"]
        await reading
        await asyncio.sleep(0.2)
        return list(mind.journal.entries), mind.session.world.reading
    assert live(tmp_path, monkeypatch, FakeModel(), steps, fast=False) == ([], None)


def test_saving_over_deleting_and_listing(tmp_path, monkeypatch):
    async def steps(mind, client):
        first = await post(client, do="save", name="  One ")
        await command(client, "conjure_object", type="vase", at=[1, 1])
        mind.session.save()
        taken = await post(client, do="save", name="One")
        two = await post(client, do="save", name="Two é 漢 24.12")
        over = await post(client, do="save", name="One", replace=True)
        gone = await post(client, do="delete", name="Two é 漢 24.12")
        missing = await post(client, do="load", name="Two é 漢 24.12")
        listed = await (await client.get("/api/sessions")).json()
        return first, taken, two, over, gone, missing, listed, await post(client, do="dance", name="One"), [o["id"] for o in (await everything(client))[0]["objects"]]

    first, taken, two, over, gone, missing, listed, nonsense, objects = live(tmp_path, monkeypatch, FakeModel(), steps)
    assert first["ok"] and [(s["name"], s["objects"], s["plans"]) for s in first["sessions"]] == [("One", 0, 0)]
    assert not taken["ok"] and taken["taken"] and "already" in taken["message"] and taken["sessions"][0]["objects"] == 0
    assert [s["name"] for s in two["sessions"]] == ["Two é 漢 24.12", "One"] and over["ok"] and over["sessions"][0] == {**over["sessions"][0], "name": "One", "objects": 1}
    assert gone["ok"] and [s["name"] for s in gone["sessions"]] == ["One"] == [s["name"] for s in listed["sessions"]]
    assert not missing["ok"] and "no session called" in missing["message"] and not nonsense["ok"] and objects == ["vase_1"]
    assert [f.name for f in (tmp_path / "sessions").iterdir()] == ["One.zip"]


@pytest.mark.parametrize("name", ["", "  ", None, "../settings", "..\\settings", "a/b", "C:\\x", "a:b", "what?", "a*", "x" * 61, ".hidden", "..", "dot.", "con", "NUL.x", "Lpt1", "a\nb", "a\0b"])
def test_names_that_are_refused(tmp_path, name):
    kept = Sessions(tmp_path / "sessions")
    with pytest.raises(SessionError):
        kept.save(name, World().to_dict(), "", [])
    if name != "x" * 61:
        for act in (kept.load, kept.delete):
            with pytest.raises(SessionError):
                act(name)
    assert not list(tmp_path.rglob("*.zip")) and not list(tmp_path.rglob("*.tmp"))


def damage(file, how):
    parts = {}
    with zipfile.ZipFile(file) as packed:
        parts = {name: packed.read(name) for name in packed.namelist()}
    if how == "not a zip":
        file.write_bytes(b"hello")
    elif how == "cut short":
        file.write_bytes(file.read_bytes()[:-60])
    elif how == "changed":
        data = bytearray(file.read_bytes())
        place = data.index(b"room.json") + 40
        data[place:place + 20] = bytes(20)
        file.write_bytes(bytes(data))
    else:
        parts = {k: v for k, v in parts.items() if k != how} | ({"room.json": b'{"items": [{"id": "x"}]}'} if how == "bad room" else {}) | ({"room.json": b"[]"} if how == "list" else {})
        with zipfile.ZipFile(file, "w") as packed:
            for name, data in parts.items():
                packed.writestr(name, data)


@pytest.mark.parametrize("how", ["not a zip", "cut short", "changed", "room.json", "log.jsonl", "bad room", "list", "too big"])
def test_damaged_sessions_change_nothing(tmp_path, monkeypatch, how):
    async def steps(mind, client):
        await command(client, "conjure_object", type="vase", at=[1, 1])
        await mind.note("Still here.")
        mind.session.save()
        assert (await post(client, do="save", name="Bad"))["ok"]
        if how == "too big":
            monkeypatch.setattr(sessions, "MAX_SIZE", 10)
        else:
            damage(tmp_path / "sessions" / "Bad.zip", how)
        before, life = await everything(client), mind.life
        reply = await post(client, do="load", name="Bad")
        assert mind.life == life and await everything(client) == before and len(before[1]) == 1
        return reply
    reply = live(tmp_path, monkeypatch, FakeModel(), steps)
    assert not reply["ok"] and ("too big" if how == "too big" else "damaged") in reply["message"] and [s["name"] for s in reply["sessions"]] == ["Bad"]


def test_only_pictures_come_out_of_a_session(tmp_path):
    kept, world = Sessions(tmp_path / "sessions"), World()
    run(world, 'conjure_object(type="vase", at=[1, 1])')
    (tmp_path / "3-1.jpg").write_bytes(JPEG)
    assert kept.save("A", world.to_dict(), "", [tmp_path / "3-1.jpg", tmp_path / "gone-1.jpg"])
    with zipfile.ZipFile(tmp_path / "sessions" / "A.zip", "a") as packed:
        for name in ("views/../../evil.jpg", "views/evil.exe", "../settings.json", "views/x/4-1.jpg"):
            packed.writestr(name, b"x")
    room, log, pictures = kept.load("A")
    assert list(room.items) == ["vase_1"] and log == "" and pictures == {"3-1.jpg": JPEG}


def test_a_failed_save_leaves_the_old_one(tmp_path, monkeypatch):
    kept = Sessions(tmp_path / "sessions")
    kept.save("A", World().to_dict(), "old", [])

    def full(*_, **__):
        raise OSError(28, "No space left on device")
    with monkeypatch.context() as patch:
        patch.setattr(zipfile.ZipFile, "writestr", full)
        with pytest.raises(SessionError, match="No space left"):
            kept.save("A", World().to_dict(), "new", [], replace=True)
    assert kept.load("A")[1] == "old" and [f.name for f in kept.folder.iterdir()] == ["A.zip"]
