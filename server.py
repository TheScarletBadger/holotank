"""Holotank server. Run it, and the room opens in your browser. Close the terminal to stop it."""
import argparse
import asyncio
import base64
import json
import logging
import math
import os
import re
import time
import urllib.request
import webbrowser
from pathlib import Path

from aiohttp import WSMsgType, web

from holotank import tools
from holotank.connections import ConnectionProblem
from holotank.mind import SHOWN, Mind
from holotank.sessions import SessionError
from holotank.settings import KINDS, SettingsError, clean_address
from holotank.world import ToolError, World

WEB = Path(__file__).parent / "web"
SAVE = Path(__file__).parent / "data" / "room.json"
TICK = 1 / 30
BLINK = 12           # seconds a browser gets to draw what the robot sees
MAKING = 25          # and to carry out the code of an object the robot designed
MAX_CODE = 40_000    # letters
log = logging.getLogger("holotank")


def jpeg(message):
    """The picture in an answer from a browser page. Raises an error if it isn't one."""
    head, _, data = message["picture"].partition(",")
    picture = base64.b64decode(data, validate=True)
    if head != "data:image/jpeg;base64" or not picture.startswith(b"\xff\xd8"):
        raise ValueError("not a JPEG")
    return picture


def made(message):
    """What a browser page made of the code of an object, or what is wrong with it. Raises an error if it is neither."""
    if "error" in message:
        return {"error": str(message["error"])[:800]}
    built = message["built"]
    size = [float(v) for v in built["size"]]
    if len(size) != 3 or not all(math.isfinite(v) and v >= 0 for v in size) or not size[1]:
        raise ValueError("not a size")
    return {"size": size, "pieces": int(built["pieces"]), "loose": [str(text)[:200] for text in built["loose"]][:4], "picture": jpeg(message)}


class Session:
    def __init__(self, save_file):
        self.save_file = Path(save_file)
        self.world = self.load()
        self.kept = self.world.to_dict()    # the room as it was last saved
        self.clients = set()
        self.shown_paint = self.world.paint_version
        self.answers, self.asked = {}, 0    # what browser pages were asked: {number: (future, how to read the answer)}, and how many so far
        self.made = None                    # what is known of the object that was built last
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
        self.kept = self.world.to_dict()
        try:
            self.save_file.parent.mkdir(parents=True, exist_ok=True)
            draft = self.save_file.with_suffix(".tmp")
            draft.write_text(json.dumps(self.kept, indent=1), encoding="utf-8")
            os.replace(draft, self.save_file)
        except OSError as error:
            log.error("Could not save the room: %s", error)

    def hurry(self):
        """Finish what the robot is doing at once, because the room is about to be replaced."""
        try:
            while self.world.moving:
                self.world.step(0.1)
        except Exception:
            log.exception("Something went wrong while finishing an action early")
            self.world.begin([])

    def replace(self, world):
        """Go on with another room."""
        self.world, self.shown_paint = world, None
        self.save()

    def picture(self):
        """The state to send out, with the paint only if it has changed since last time."""
        changed = self.shown_paint != self.world.paint_version
        self.shown_paint = self.world.paint_version
        return self.world.snapshot(paint=changed)

    async def broadcast(self, message):
        for ws in list(self.clients):
            try:
                await asyncio.wait_for(ws.send_json(message), 1)
            except (ConnectionError, RuntimeError, asyncio.TimeoutError):
                self.clients.discard(ws)

    async def ask_page(self, request, read, seconds):
        """Ask the open browser pages for something only they can work out. The first answer that read() can make sense of counts.
        None if there is no page, or none answers in time."""
        if not self.clients:
            return None
        self.asked = number = self.asked + 1
        answer = asyncio.get_running_loop().create_future()
        self.answers[number] = answer, read
        try:
            await self.broadcast({**request, "number": number})
            return await asyncio.wait_for(answer, seconds)
        except asyncio.TimeoutError:
            log.warning("No browser page answered when asked to %s.", request["type"])
            return None
        finally:
            del self.answers[number]

    def answered(self, text):
        """A message from a browser page: the answer to something it was asked."""
        try:
            message = json.loads(text)
            answer, read = self.answers[message["number"]]
            found = read(message)
        except (ValueError, KeyError, TypeError, AttributeError):
            return
        if not answer.done():
            answer.set_result(found)

    async def look(self, view):
        """What the robot sees, as a JPEG drawn by an open browser page. None if there is no page to draw it."""
        return await self.ask_page({"type": "look", **view}, jpeg, BLINK)

    async def build(self, code):
        """Have a browser page carry out the code of an object, which it does where the code can do no harm (see web/model.js).
        Returns its size, how many pieces it has, which of them float, and a JPEG of two of its sides. A mistake in the code is raised as a ToolError."""
        code = str(code)
        if len(code) > MAX_CODE:
            raise ToolError(f"The code is {len(code)} characters long, and the most is {MAX_CODE}. Use loops for what is repeated.")
        found = await self.ask_page({"type": "build", "code": code}, made, MAKING)
        if not found:
            raise ToolError("Objects of your own design are built by the page that shows the room, and " +
                            ("it didn't answer." if self.clients else "it isn't open in any browser."))
        if "error" in found:
            raise ToolError(found["error"])
        self.made = found
        return found

    async def run(self, name, args):
        async with self.lock:
            log.info("> %s %s", name, {k: v if len(str(v)) < 200 else f"{str(v)[:200]}..." for k, v in args.items()}
                     if isinstance(args, dict) else args)
            world, loop = self.world, asyncio.get_running_loop()
            try:
                if name == "build_object" and isinstance(args, dict):
                    args = {**args, "built": await self.build(args["code"]) if args.get("code") else None}
                finish = tools.start(world, name, args)
                await self.broadcast(self.picture())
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
                    await self.broadcast(self.picture() if whole else {"type": "pose", "robot": world.pose()})
                ok, message = True, finish()
            except ToolError as error:
                ok, message = False, f"Error: {error}"
            except Exception:
                log.exception("Something went wrong inside %s", name)
                world.begin([])
                world.gesture = None
                ok, message = False, "Error: something went wrong inside the tool. The details are in the server window."
            if name in tools.TOOLS or name in tools.FOLLOW_UPS or not ok:
                world.last_action = f"{tools.FOLLOW_UPS.get(name, name)}: {message}"
            log.info("  %s", message)
            self.save()
            await self.broadcast(self.picture())
            return {"ok": ok, "message": message, "map": world.describe()} | (world.awaiting() if ok and name in tools.TOOLS else {})

    async def put_down(self):
        self.world.put_down()
        await self.broadcast({"type": "pose", "robot": self.world.pose()})


SESSION = web.AppKey("session", Session)
MIND = web.AppKey("mind", Mind)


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


async def read(request):
    try:
        body = await request.json()
        if isinstance(body, dict):
            return body
    except ValueError:
        pass
    raise web.HTTPBadRequest(text=json.dumps({"ok": False, "message": "Error: send a JSON object."}), content_type="application/json")


async def command(request):
    """Body is {"text": "move(to=[1, 2])"} or {"tool": "move", "args": {"to": [1, 2]}}."""
    session = request.app[SESSION]
    body = await read(request)
    try:
        name, args = tools.parse(str(body["text"])) if "text" in body else (str(body.get("tool")), body.get("args", {}))
    except ToolError as error:
        return web.json_response({"ok": False, "message": f"Error: {error}", "map": session.world.describe()})
    if name == "reset" and not args:
        return web.json_response(await asyncio.shield(request.app[MIND].reset()))
    # Shielded so closing the browser halfway through a walk doesn't freeze the robot mid-step.
    return web.json_response(await asyncio.shield(request.app[MIND].by_hand(name, args)))


async def state(request):
    return web.json_response({"app": "holotank", **request.app[SESSION].world.snapshot()})


async def settings(request):
    """GET the settings, or POST changes to them."""
    mind = request.app[MIND]
    if request.method == "POST":
        try:
            mind.settings.change(await read(request))
        except (SettingsError, AttributeError, TypeError) as error:
            message = str(error) if isinstance(error, SettingsError) else "Those settings could not be read."
            return web.json_response({"ok": False, "message": message}, status=400)
        except OSError as error:
            return web.json_response({"ok": False, "message": f"Could not save the settings: {error}"}, status=500)
        mind.apply()
        await mind.session.broadcast(mind.status())
    return web.json_response({"ok": True, **mind.settings.public()})


async def models(request):
    """The models on a server that may not be saved in the settings yet. Body: {"kind", "address", "key"}."""
    mind, body = request.app[MIND], await read(request)
    try:
        kind = body.get("kind")
        if kind not in KINDS:
            raise SettingsError("Choose a connection type.")
        address, saved = clean_address(body.get("address", ""), kind), mind.settings.data["servers"][kind]
        key = body.get("key") or (saved["key"] if saved["address"] == address else "")
        found = await mind.connect(kind, {"address": address, "model": "", "key": key}).models()
    except (SettingsError, ConnectionProblem) as error:
        return web.json_response({"ok": False, "message": str(error)})
    return web.json_response({"ok": True, "address": address, "models": found})


async def sessions(request):
    """GET the saved sessions, or POST {"do": "save", "load" or "delete", "name"}. Saving over another one needs "replace": true."""
    mind, answer, status = request.app[MIND], {"ok": True}, 200
    if request.method == "POST":
        body = await read(request)
        do, name = body.get("do"), str(body.get("name") or "").strip()
        try:
            if do == "save":
                if not await mind.save_session(name, body.get("replace") is True):
                    answer = {"ok": False, "taken": True, "message": f'There is already a session called "{name}".'}
            elif do == "load":
                await asyncio.shield(mind.load_session(name))       # finished even if the page is closed halfway
            elif do == "delete":
                await asyncio.to_thread(mind.sessions.delete, name)
            else:
                raise SessionError("Say what to do: save, load or delete.")
        except (SessionError, OSError) as error:
            answer, status = {"ok": False, "message": str(error)}, 400
    return web.json_response(answer | {"sessions": await asyncio.to_thread(mind.sessions.listed)}, status=status)


async def run_mind(request):
    """Body is {"run": true} to set the robot going or {"run": false} to pause it."""
    mind = request.app[MIND]
    if (await read(request)).get("run"):
        mind.start()
    else:
        await mind.pause()
    return web.json_response({"ok": True, **mind.status()})


async def socket(request):
    session, mind = request.app[SESSION], request.app[MIND]
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(request)
    await ws.send_json(session.world.snapshot())
    await ws.send_json({"type": "log", "whole": True, "entries": list(mind.journal.entries)[-SHOWN:]})
    await ws.send_json(mind.status())
    session.clients.add(ws)
    log.info("Browser connected")
    try:
        async for message in ws:
            if message.type == WSMsgType.ERROR:
                break
            if message.type == WSMsgType.TEXT:
                session.answered(message.data)
    finally:
        session.clients.discard(ws)
        log.info("Browser disconnected")
    return ws


async def view(request):
    """A picture of something the robot looked at."""
    name = request.match_info["name"]
    file = request.app[MIND].views / name
    if not re.fullmatch(r"\d+-\d+\.jpg", name) or not file.is_file():
        raise web.HTTPNotFound
    return web.FileResponse(file)


async def index(_):
    return web.FileResponse(WEB / "index.html")


def make_app(save_file=SAVE):
    app = web.Application(middlewares=[local_only])
    app[SESSION] = Session(save_file)
    app[MIND] = Mind(app[SESSION], Path(save_file).parent)
    app.add_routes([web.get("/", index), web.get("/ws", socket), web.get("/api/state", state), web.post("/api/command", command),
                    web.get("/api/settings", settings), web.post("/api/settings", settings), web.post("/api/models", models),
                    web.post("/api/mind", run_mind), web.get("/api/sessions", sessions), web.post("/api/sessions", sessions),
                    web.get("/views/{name}", view), web.static("/", WEB)])

    async def stop_thinking(app):
        await app[MIND].close()
    app.on_shutdown.append(stop_thinking)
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
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
    log.setLevel(logging.INFO)      # other packages only speak up when something is wrong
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
