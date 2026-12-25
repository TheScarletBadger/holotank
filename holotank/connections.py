"""Talking to the model: LM Studio, Ollama, or anything that speaks the OpenAI chat format."""
import asyncio
import base64
import json
import logging
import re
from dataclasses import dataclass, field

import aiohttp

from .settings import KINDS

log = logging.getLogger("holotank")
WAIT = aiohttp.ClientTimeout(total=600, sock_connect=6)
QUICK = aiohttp.ClientTimeout(total=15, sock_connect=6)


class ConnectionProblem(Exception):
    """Something the person needs to know about. Lasting ones won't be cured by trying again."""

    def __init__(self, message, lasting=False):
        super().__init__(message)
        self.lasting = lasting


@dataclass
class Reply:
    text: str = ""
    reasoning: str = ""
    calls: list = field(default_factory=list)      # (tool name, arguments or None if they couldn't be read)
    prompt_tokens: int = 0
    reply_tokens: int = 0
    cut_off: bool = False


def arguments(value):
    if isinstance(value, str):
        try:
            value = json.loads(value or "{}")
        except ValueError:
            return None
    return value if isinstance(value, dict) else None


def split_thinking(text):
    """Some servers leave the reasoning inside the message."""
    match = re.match(r"\s*<think>(.*?)(?:</think>|$)(.*)", text, re.S)
    return (match[2].strip(), match[1].strip()) if match else (text.strip(), "")


class OpenAI:
    """Any server with /v1/chat/completions. Context length and GPU use can't be set from here."""
    kind = "openai"
    at_once = {}        # what to add to a request to have it answered without reasoning first

    def __init__(self, http, options):
        self.http, self.options = http, options
        self.address, self.model = options["address"], options["model"]
        self.sees = bool(options.get("sees"))       # can the model look at pictures?
        self.name = KINDS[self.kind] if self.kind != "openai" else "the model server"

    async def call(self, path, body=None, timeout=QUICK):
        headers = {"Authorization": f"Bearer {self.options['key']}"} if self.options.get("key") else {}
        try:
            async with self.http.request("POST" if body is not None else "GET", self.address + path, json=body,
                                         headers=headers, timeout=timeout) as reply:
                raw = await reply.text()
                if reply.status >= 400:
                    raise ConnectionProblem(f"{self.name} said: {self.complaint(raw) or reply.reason} ({reply.status})",
                                            lasting=reply.status in (400, 401, 403, 404, 405, 422))
                return json.loads(raw)
        except (asyncio.TimeoutError, aiohttp.ClientError, OSError) as error:
            if isinstance(error, asyncio.TimeoutError) and not isinstance(error, aiohttp.ClientError):
                raise ConnectionProblem(f"{self.name} at {self.address} took too long to answer.") from None
            raise ConnectionProblem(f"Can't reach {self.name} at {self.address}. Is its server switched on?") from None
        except ValueError:
            raise ConnectionProblem(f"{self.name} at {self.address} gave an answer that isn't JSON. Is the address right?", True) from None

    @staticmethod
    def complaint(raw):
        try:
            error = json.loads(raw)
            error = error.get("error", error) if isinstance(error, dict) else error
            return str(error.get("message", error) if isinstance(error, dict) else error)[:400]
        except ValueError:
            return re.sub(r"<[^>]+>|\s+", " ", raw).strip()[:200]

    async def models(self):
        """What can be used: [{id, name, loaded, max_context, tools, sees}], unknown details left as None."""
        data = await self.call("/v1/models")
        return [{"id": m["id"], "name": m["id"], "loaded": None, "max_context": None, "tools": None, "sees": None}
                for m in data.get("data") or [] if "embed" not in m["id"]]

    async def prepare(self, report, before=None):
        """Get the model ready with the chosen settings. `before` is the connection used until now."""
        if not self.model:
            raise ConnectionProblem("Choose a model in the settings first.", True)

    async def chat(self, system, message, tools, temperature, limit, picture=None, think=True):
        """Ask the model. A picture is given as the bytes of a JPEG. Without `think` a model that reasons first is asked not to."""
        body = self.body(system, message, tools, temperature, limit) | ({} if think else self.at_once)
        if picture:
            url = f"data:image/jpeg;base64,{base64.b64encode(picture).decode()}"
            body["messages"][-1]["content"] = [{"type": "text", "text": message}, {"type": "image_url", "image_url": {"url": url}}]
        try:
            data = await self.call("/v1/chat/completions", body, WAIT)
        except ConnectionProblem as problem:
            if think or not self.at_once or not problem.lasting:
                raise
            data = await self.call("/v1/chat/completions", {k: v for k, v in body.items() if k not in self.at_once}, WAIT)     # it may not know the setting
        try:
            choice, usage = data["choices"][0], data.get("usage") or {}
            answer = choice["message"]
        except (KeyError, IndexError, TypeError):
            raise ConnectionProblem(f"{self.name} sent an answer without a message: {str(data)[:200]}") from None
        text, inline = split_thinking(answer.get("content") or "")
        calls = [(c["function"].get("name", ""), arguments(c["function"].get("arguments"))) for c in answer.get("tool_calls") or []]
        return Reply(text, (answer.get("reasoning_content") or answer.get("reasoning") or inline).strip(), calls,
                     usage.get("prompt_tokens") or 0, usage.get("completion_tokens") or 0, choice.get("finish_reason") == "length")

    def body(self, system, message, tools, temperature, limit):
        return {"model": self.model, "tools": tools, "temperature": temperature,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": message}]}


class LMStudio(OpenAI):
    """Models are listed over LM Studio's web API and loaded with its own toolkit, the only way to set GPU offload."""
    kind = "lmstudio"
    at_once = {"reasoning_effort": "none"}
    instance = None

    async def models(self):
        data = await self.call("/api/v1/models")
        if "models" not in data:
            return await super().models()
        return [{"id": m["key"], "name": m.get("display_name") or m["key"], "loaded": bool(m.get("loaded_instances")),
                 "max_context": m.get("max_context_length"), "tools": (m.get("capabilities") or {}).get("trained_for_tool_use"),
                 "sees": (m.get("capabilities") or {}).get("vision"),
                 "size": m.get("size_bytes"), "quant": (m.get("quantization") or {}).get("name")}
                for m in data["models"] if m.get("type") == "llm"]

    async def loaded_as(self, model):
        """Names of the copies of a model that are in memory now. Also finds out whether it can look at pictures."""
        found = [m for m in (await self.call("/api/v1/models")).get("models", []) if m["key"] == model]
        self.sees = any((m.get("capabilities") or {}).get("vision") for m in found)
        return [i["id"] for m in found for i in m.get("loaded_instances") or []]

    async def prepare(self, report, before=None):
        await super().prepare(report)
        try:
            import lmstudio
        except ImportError:
            raise ConnectionProblem("LM Studio's toolkit is missing. Run: pip install -r requirements.txt", True) from None
        names = await self.loaded_as(self.model)
        host = self.address.split("://", 1)[1]
        try:
            async with lmstudio.AsyncClient(host) as client:
                copies = [m for m in await client.llm.list_loaded() if m.identifier in names]
                keep = {}
                for copy in copies:
                    config = await copy.get_load_config()
                    ratio = getattr(config.gpu, "ratio", None)
                    ratio = {"max": 1.0, "off": 0.0, None: 1.0}.get(ratio, ratio)
                    if config.context_length == self.options["context"] and abs(ratio - self.options["gpu"]) < 0.005:
                        self.instance = copy.identifier
                        return
                    keep = config.to_dict()     # the person's other choices, such as flash attention, stay as they were
                if (isinstance(before, LMStudio) and before.instance and before.address == self.address
                        and before.model != self.model):
                    copies += [m for m in await client.llm.list_loaded() if m.identifier == before.instance]
                for copy in copies:
                    report("Unloading the model")
                    await copy.unload()
                report("Loading the model")
                loop = asyncio.get_running_loop()
                model = await client.llm.load_new_instance(
                    self.model, ttl=None,
                    config={**keep, "contextLength": self.options["context"], "gpu": {**(keep.get("gpu") or {}), "ratio": self.options["gpu"]}},
                    on_load_progress=lambda p: loop.call_soon_threadsafe(report, f"Loading the model, {p:.0%}"))
                self.instance = model.identifier
        except lmstudio.LMStudioError as error:
            text = " ".join(str(error).split())
            raise ConnectionProblem(f"LM Studio could not load {self.model}: {text[:400]}", True) from None

    def body(self, system, message, tools, temperature, limit):
        body = super().body(system, message, tools, temperature, limit)
        return body | {"model": self.instance or self.model, "max_tokens": limit}


class Ollama(OpenAI):
    kind = "ollama"
    layers, thinks = None, False

    async def models(self):
        found = (await self.call("/api/tags")).get("models") or []
        shown = await asyncio.gather(*(self.call("/api/show", {"model": m["name"]}) for m in found), return_exceptions=True)
        running = {m["name"] for m in (await self.call("/api/ps")).get("models") or []}
        result = []
        for m, details in zip(found, shown):
            details = {} if isinstance(details, BaseException) else details
            can = details.get("capabilities") or []
            if can and "completion" not in can:
                continue
            info = details.get("model_info") or {}
            result.append({"id": m["name"], "name": m["name"], "loaded": m["name"] in running, "size": m.get("size"),
                           "max_context": next((v for k, v in info.items() if k.endswith(".context_length")), None),
                           "tools": "tools" in can if can else None, "sees": "vision" in can if can else None, "quant": (m.get("details") or {}).get("quantization_level")})
        return result

    async def prepare(self, report, before=None):
        await super().prepare(report)
        details = await self.call("/api/show", {"model": self.model})
        self.thinks, self.sees = (what in (details.get("capabilities") or []) for what in ("thinking", "vision"))
        self.layers = next((v for k, v in (details.get("model_info") or {}).items() if k.endswith(".block_count")), None)
        report("Loading the model")
        await self.call("/api/chat", {"model": self.model, "messages": [], "options": self.running()}, WAIT)

    def running(self):
        options = {"num_ctx": self.options["context"]}
        if self.options["gpu"] < 1 and self.layers:      # at 100% Ollama fits as much on the GPU as it can by itself
            options["num_gpu"] = round(self.options["gpu"] * (self.layers + 1))
        return options

    async def chat(self, system, message, tools, temperature, limit, picture=None, think=True):
        body = super().body(system, message, tools, temperature, limit)
        del body["temperature"]
        if picture:
            body["messages"][-1]["images"] = [base64.b64encode(picture).decode()]
        data = await self.call("/api/chat", body | {
            "stream": False, **({"think": think} if self.thinks else {}),
            "options": self.running() | {"temperature": temperature, "num_predict": limit}}, WAIT)
        answer = data.get("message") or {}
        text, inline = split_thinking(answer.get("content") or "")
        calls = [(c["function"].get("name", ""), arguments(c["function"].get("arguments"))) for c in answer.get("tool_calls") or []]
        return Reply(text, (answer.get("thinking") or inline).strip(), calls, data.get("prompt_eval_count") or 0,
                     data.get("eval_count") or 0, data.get("done_reason") == "length")


CONNECTIONS = {c.kind: c for c in (LMStudio, Ollama, OpenAI)}
