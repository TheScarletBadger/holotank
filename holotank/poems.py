"""The poems in books and bookcases. To add one, put its title, author and text in poems.json."""
import json
import random
from pathlib import Path

POEMS = {f"{p['title']} by {p['author']}": p for p in json.loads(Path(__file__).with_name("poems.json").read_text(encoding="utf-8"))}


def pick(read, taken=()):
    """The name of a poem that hasn't been read yet, or the one read longest ago. Those taken are only a last resort."""
    fresh = [name for name in POEMS if name not in read]
    choice = [name for name in fresh if name not in taken] or fresh
    return random.choice(choice) if choice else read[0]
