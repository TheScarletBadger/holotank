"""Holotank server. Run it, and the room opens in your browser. Close the terminal to stop it."""
import argparse
import asyncio
import json
import logging
import os
import time
import urllib.request
import webbrowser
from pathlib import Path

from aiohttp import WSMsgType, web

from holotank import tools
from holotank.world import ToolError, World

WEB = Path(__file__).parent / "web"
SAVE = Path(__file__).parent / "data" / "room.json"
TICK = 1 / 30
log = logging.getLogger("holotank")


class Session:
    def __init__(self, save_file):
        self.save_file = Path(save_file)
        self.world = self.load()
        self.clients = set()
        self.lock = asyncio.Lock()  # one command at a time; later ones wait their turn

    def load(self):
        """The saved room, or an empty one. A file that can't be read is set aside, never overwritten."""
        if not self.save_file.exists():
            return World()
        try:
            world = World.from_dict(json.loads(self.save_file.read_text(encoding="utf-8")))
            log.info("Restored the room: %d objects", len(world.items))
            return world
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            aside = self.save_file.with_name(f"{self.save_file.stem}-unreadable-{int(time.time())}.json")
            self.save_file.rename(aside)
            log.warning("Could not read the saved room (%r). Kept it as %s and started empty.", error, aside)
            return World()

    def save(self):
        """Write to a temporary file first, so closing the window mid-save can't damage the room."""
        try:
            self.save_file.parent.mkdir(parents=True, exist_ok=True)
            draft = self.save_file.with_suffix(".tmp")
            draft.write_text(json.dumps(self.world.to_dict(), indent=1), encoding="utf-8")
            os.replace(draft, self.save_file)
        except OSError as error:
            log.error("Could not save the room: %s", error)

    async def broadcast(self, message):
        for ws in list(self.clients):
            try:
                await asyncio.wait_for(ws.send_json(message), 1)
            except (ConnectionError, RuntimeError, asyncio.TimeoutError):
                self.clients.discard(ws)

    async def run(self, name, args):
        async with self.lock:
            log.info("> %s %s", name, args)
            world, loop = self.world, asyncio.get_running_loop()
            try:
                finish = tools.start(world, name, args)
                await self.broadcast(world.snapshot())
                last, ticks, shown = loop.time(), 0, world.version
                while world.moving:
                    await asyncio.sleep(TICK)
                    now = loop.time()
                    elapsed, last = min(now - last, 0.25), now
                    while elapsed > 0 and world.moving:
                        world.step(min(elapsed, TICK))
                        elapsed -= TICK
                    ticks += 1
                    whole = ticks % 8 == 0 or world.version != shown
                    shown = world.version
                    await self.broadcast(world.snapshot() if whole else {"type": "pose", "robot": world.pose()})
                ok, message = True, finish()
            except ToolError as error:
                ok, message = False, f"Error: {error}"
            except Exception:
                log.exception("Something went wrong inside %s", name)
                world.begin([])
                world.gesture = None
                ok, message = False, "Error: something went wrong inside the tool. The details are in the server window."
            if name in tools.TOOLS or not ok:
                world.last_action = f"{name}: {message}"
            log.info("  %s", message)
            self.save()
            await self.broadcast(world.snapshot())
            return {"ok": ok, "message": message, "map": world.describe()}


SESSION = web.AppKey("session", Session)


@web.middleware
async def local_only(request, handler):
    """Stop other websites open in the browser from driving the room."""
    host = request.host.rsplit(":", 1)[0]
    origin = request.headers.get("Origin")
    if host not in ("localhost", "127.0.0.1") or (origin and origin != f"http://{request.host}"):
        raise web.HTTPForbidden(text="Local use only.")
    response = await handler(request)
    if not response.prepared:
        response.headers["Cache-Control"] = "no-cache"
    return response


async def command(request):
    """Body is {"text": "move(to=[1, 2])"} or {"tool": "move", "args": {"to": [1, 2]}}."""
    session = request.app[SESSION]
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError
    except ValueError:
        return web.json_response({"ok": False, "message": "Error: send a JSON object."}, status=400)
    try:
        name, args = tools.parse(str(body["text"])) if "text" in body else (str(body.get("tool")), body.get("args", {}))
    except ToolError as error:
        return web.json_response({"ok": False, "message": f"Error: {error}", "map": session.world.describe()})
    # Shielded so closing the browser halfway through a walk doesn't freeze the robot mid-step.
    return web.json_response(await asyncio.shield(session.run(name, args)))


async def state(request):
    return web.json_response({"app": "holotank", **request.app[SESSION].world.snapshot()})


async def socket(request):
    session = request.app[SESSION]
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(request)
    await ws.send_json(session.world.snapshot())
    session.clients.add(ws)
    log.info("Browser connected")
    try:
        async for message in ws:
            if message.type == WSMsgType.ERROR:
                break
    finally:
        session.clients.discard(ws)
        log.info("Browser disconnected")
    return ws


async def index(_):
    return web.FileResponse(WEB / "index.html")


def make_app(save_file=SAVE):
    app = web.Application(middlewares=[local_only])
    app[SESSION] = Session(save_file)
    app.add_routes([web.get("/", index), web.get("/ws", socket), web.get("/api/state", state),
                    web.post("/api/command", command), web.static("/", WEB)])
    return app


def already_running(url):
    try:
        with urllib.request.urlopen(f"{url}/api/state", timeout=2) as reply:
            return b'"holotank"' in reply.read()
    except OSError:
        return False


async def serve(port, open_browser, save_file):
    url = f"http://127.0.0.1:{port}"  # not "localhost": Windows tries IPv6 first and stalls
    runner = web.AppRunner(make_app(save_file), access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", port).start()
        log.info("Holotank is running at %s", url)
        log.info("Close this window to stop it.")
        if open_browser:
            webbrowser.open(url)
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--save", type=Path, default=SAVE, help="where the room is kept")
    options = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    url = f"http://127.0.0.1:{options.port}"
    if already_running(url):
        print("Holotank is already running. Opening it in your browser.")
        if not options.no_browser:
            webbrowser.open(url)
        return
    try:
        asyncio.run(serve(options.port, not options.no_browser, options.save))
    except KeyboardInterrupt:
        pass
    except OSError as error:
        raise SystemExit(f"Could not start on port {options.port}: {error}")


if __name__ == "__main__":
    main()
