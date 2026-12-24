"""Which model server to use, how to run the model, and the robot's personality. Kept in data/settings.json."""
import json
import logging
import math
import os
import re
from copy import deepcopy
from urllib.parse import urlsplit

log = logging.getLogger("holotank")

KINDS = {"lmstudio": "LM Studio", "ollama": "Ollama", "openai": "Other (OpenAI-compatible)"}
DEFAULTS = {
    "kind": "lmstudio",
    "temperature": 0.8,
    "personality": {"enabled": False, "text": ""},
    "servers": {
        "lmstudio": {"address": "http://127.0.0.1:1234", "model": "", "context": 16384, "gpu": 1.0, "key": ""},
        "ollama": {"address": "http://127.0.0.1:11434", "model": "", "context": 16384, "gpu": 1.0, "key": ""},
        "openai": {"address": "", "model": "", "context": 32768, "gpu": 1.0, "key": "", "sees": False},
    },
}
MIN_CONTEXT, MAX_CONTEXT = 4096, 2_000_000
MAX_PERSONALITY = 2000       # characters


class SettingsError(ValueError):
    """A setting that can't be used, with a message for the person."""


def clean_address(value, kind="openai"):
    """The start of the server's address. Pasting in a longer one, ending in /v1 or similar, is fine."""
    text = str(value).strip().rstrip("/")
    if not text:
        raise SettingsError("Enter the server's address, such as 192.168.0.20:1234.")
    if "://" not in text:
        text = "http://" + text
    try:
        parts = urlsplit(text)
        parts.port
    except ValueError:
        parts = None
    if not parts or parts.scheme not in ("http", "https") or not parts.hostname or parts.netloc.endswith(":") or re.search(r"\s", text):
        raise SettingsError(f'"{value}" is not an address. Write it like 192.168.0.20:1234.')
    path = re.sub(r"/v1$", "", parts.path) if kind == "openai" else ""      # hosted services often live under a path
    return f"{parts.scheme}://{parts.netloc}{path}"


def number(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise SettingsError(f"{name} must be a number from {low:g} to {high:g}.")
    return value


class Settings:
    def __init__(self, file):
        self.file = file
        self.data = deepcopy(DEFAULTS)
        if file.exists():
            try:
                self.data = self.merged(json.loads(file.read_text(encoding="utf-8")))
            except (ValueError, TypeError, AttributeError, KeyError) as error:
                log.warning("Could not read %s (%r). Using the usual settings.", file, error)

    @property
    def kind(self):
        return self.data["kind"]

    @property
    def server(self):
        return self.data["servers"][self.kind]

    @property
    def personality(self):
        """What the person wrote about the robot's personality. Empty when that is switched off."""
        saved = self.data["personality"]
        return saved["text"].strip() if saved["enabled"] else ""

    def merged(self, new):
        """The settings with these changes made, after checking them."""
        data = deepcopy(self.data)
        kind = new.get("kind", data["kind"])
        if kind not in KINDS:
            raise SettingsError(f"There is no connection type called {kind!r}.")
        data["kind"] = kind
        data["temperature"] = float(number(new.get("temperature", data["temperature"]), "Temperature", 0, 2))
        personality, changes = data["personality"], new.get("personality", {})
        personality["enabled"] = changes.get("enabled", personality["enabled"]) is True
        personality["text"] = str(changes.get("text", personality["text"])).replace("\r\n", "\n")
        if len(personality["text"]) > MAX_PERSONALITY:
            raise SettingsError(f"The personality can be at most {MAX_PERSONALITY:,} characters long. This one has {len(personality['text']):,}.")
        for name, changes in new.get("servers", {}).items():
            if name not in KINDS:
                continue
            server = data["servers"][name]
            old = server["address"]
            if "address" in changes and (changes["address"] or name == kind):
                server["address"] = clean_address(changes["address"], name)
            if server["address"] != old:
                server["key"] = ""      # a key is only ever sent to the server it was entered for
            if changes.get("key") is not None:
                server["key"] = str(changes["key"]).strip()
            server["model"] = str(changes.get("model", server["model"]))
            server["context"] = int(number(changes.get("context", server["context"]), "Context length", MIN_CONTEXT, MAX_CONTEXT))
            if "sees" in server:        # the other kinds of server say so themselves
                server["sees"] = changes.get("sees", server["sees"]) is True
            server["gpu"] = round(float(number(changes.get("gpu", server["gpu"]), "GPU offload", 0, 1)), 2)
        return data

    def change(self, new):
        self.data = self.merged(new)
        self.file.parent.mkdir(parents=True, exist_ok=True)
        draft = self.file.with_suffix(".tmp")
        draft.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
        os.replace(draft, self.file)

    def public(self):
        """For the browser: everything but the keys themselves."""
        data = deepcopy(self.data)
        for server in data["servers"].values():
            server["has_key"] = bool(server.pop("key"))
        return data | {"kinds": KINDS, "min_context": MIN_CONTEXT, "max_personality": MAX_PERSONALITY}
