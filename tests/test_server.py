import asyncio
import base64
import json

from aiohttp.test_utils import TestClient, TestServer

import server
from holotank import tools


def with_server(save, steps):
    async def go():
        async with TestClient(TestServer(server.make_app(save))) as client:
            return await steps(client)
    return asyncio.run(go())


async def send(client, text):
    reply = await client.post("/api/command", json={"text": text})
    return await reply.json()


def test_room_survives_a_restart(tmp_path):
    save = tmp_path / "data" / "room.json"

    async def first(client):
        async with client.ws_connect("/ws") as ws:
            assert (await ws.receive_json())["objects"] == []
            assert (await send(client, 'conjure_object(type="lantern", at=[1, 1])'))["ok"]
            seen = [json.loads((await ws.receive()).data) for _ in range(30)]
            assert any(m["robot"]["gesture"] for m in seen if "robot" in m)
        assert not (await send(client, 'use_object(object="sofa_1")'))["ok"]

    async def second(client):
        return await (await client.get("/api/state")).json()

    with_server(save, first)
    state = with_server(save, second)
    assert [o["id"] for o in state["objects"]] == ["lantern_1"]
    assert "LAST ACTION use_object: Error" in state["map"]


def test_unreadable_save_is_kept(tmp_path):
    save = tmp_path / "room.json"
    save.write_text("{ not json")

    async def steps(client):
        assert (await send(client, 'move(face="east")'))["ok"]
    with_server(save, steps)
    assert [f.read_text() for f in tmp_path.glob("room-unreadable-*.json")] == ["{ not json"]
    assert json.loads(save.read_text())["robot"]["heading"] == 90


def test_paint_is_sent_only_when_it_changes(tmp_path):
    save = tmp_path / "room.json"

    async def steps(client):
        async with client.ws_connect("/ws") as ws:
            assert (await ws.receive_json())["paint"] == []
            assert (await send(client, 'paint_surface(surface="floor", color="navy")'))["ok"]
            assert (await send(client, 'move(face="east")'))["ok"]
            seen = []
            while not seen or "Turned" not in seen[-1].get("map", "") and "LAST ACTION move" not in seen[-1].get("map", ""):
                seen.append(await ws.receive_json(timeout=5))
            assert [[p["id"] for p in m["paint"]] for m in seen if "paint" in m] == [["color_1"]]

    async def restarted(client):
        async with client.ws_connect("/ws") as ws:
            return (await ws.receive_json())["paint"]

    with_server(save, steps)
    assert [p["surface"] for p in with_server(save, restarted)] == ["floor"]


def test_a_painting_is_sent_and_is_the_last_action(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "PAINT_TIME", 0.1)
    svg = "<svg viewBox='0 0 4 3'><rect width='4' height='3' fill='teal'/></svg>"

    async def steps(client):
        assert (await send(client, 'conjure_object(type="canvas", at=[0, 1.5])'))["ok"]
        done = await send(client, f'paint_canvas(object="canvas_1", picture="{svg}", title="Calm")')
        assert done["message"] == 'Painted "Calm" on canvas_1.' and "canvas" not in done
        return await (await client.get("/api/state")).json()
    state = with_server(tmp_path / "room.json", steps)
    assert 'LAST ACTION use_object: Painted "Calm" on canvas_1.' in state["map"]
    assert "<rect" in state["pictures"][state["objects"][0]["picture"]["key"]]


def test_objects_are_built_by_a_browser_page(tmp_path):
    picture = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8 two sides").decode()
    built = {"size": [30, 60, 20], "pieces": 1, "loose": ["a hat"]}

    async def page(ws, asked):
        async for message in ws:
            message = json.loads(message.data)
            if message["type"] == "build":
                asked.append(message["code"])
                if message["code"] == "wrong":
                    await ws.send_json({"number": message["number"], "error": "SyntaxError: no (line 1: wrong)"})
                    continue
                await ws.send_str("not json")
                for answer in ({}, {"built": built}, {"built": {**built, "size": [30, None, 20]}, "picture": picture}, {"built": {"size": [1, 1, 1]}, "picture": picture}):
                    await ws.send_json({"number": message["number"], **answer})       # none of these will do
                await ws.send_json({"number": 99, "built": built, "picture": picture})
                await ws.send_json({"number": message["number"], "built": built, "picture": picture})

    async def steps(client):
        session, asked = client.server.app[server.SESSION], []
        session.world.put(tools.Item("creation_1", "creation", 0, 2, 0.8, 0.8, 0.8))

        async def shape(code, **more):
            reply = await client.post("/api/command", json={"tool": "build_object", "args": {"object": "creation_1", "code": code, **more}})
            return (await reply.json())["message"]
        alone = await shape("right")
        async with client.ws_connect("/ws") as ws:
            task = asyncio.ensure_future(page(ws, asked))
            replies = [await shape("wrong"), await shape("x" * (server.MAX_CODE + 1)), await shape(""), await shape("right", built={"size": [1, 9, 1]})]
            task.cancel()
        return alone, replies, asked, session.world.items["creation_1"], session.made, session.answers
    alone, (wrong, long, empty, right), asked, item, made, left = with_server(tmp_path / "room.json", steps)
    assert alone == "Error: Objects of your own design are built by the page that shows the room, and it isn't open in any browser."
    assert wrong == "Error: SyntaxError: no (line 1: wrong)" and long.startswith("Error: The code is 40001 characters long") and empty.startswith("Error: Give the code")
    assert right.startswith("Created an object, creation_1. It is 0.5 x 0.3 m and 1.0 m high") and asked == ["wrong", "right"]
    assert item.code == "right" and item.code_size == [30, 60, 20] and made["loose"] == ["a hat"] and made["picture"] == b"\xff\xd8 two sides" and not left


def test_a_page_that_never_answers_is_not_waited_for(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "MAKING", 0.1)

    async def steps(client):
        client.server.app[server.SESSION].world.put(tools.Item("creation_1", "creation", 0, 2, 0.8, 0.8, 0.8))
        async with client.ws_connect("/ws"):
            return (await send(client, 'build_object(object="creation_1", code="return 1")'))["message"]
    assert with_server(tmp_path / "room.json", steps).endswith("the page that shows the room, and it didn't answer.")
