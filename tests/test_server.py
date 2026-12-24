import asyncio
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
