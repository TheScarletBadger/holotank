"""Saved sessions: the room, the log and the pictures of what the robot looked at, together in one file. The settings are not in it."""
import json
import os
import re
import time
import zipfile
import zlib

from .world import World

KIND = ".zip"
MAX_NAME = 60
MAX_SIZE = 200_000_000      # bytes in one session, unpacked. Far more than 300 pictures and the longest log
PICTURE = re.compile(r"views/(\d+-\d+\.jpg)")
RESERVED = {"con", "prn", "aux", "nul", *(f"{port}{n}" for port in ("com", "lpt") for n in range(10))}     # by Windows


class SessionError(ValueError):
    """A session that can't be saved, loaded or deleted, with a message for the person."""


class Sessions:
    def __init__(self, folder):
        self.folder = folder

    def file(self, name):
        """Where a session is kept. Only plain names, so nothing outside the folder can be reached."""
        name = str(name or "").strip()
        if not name:
            raise SessionError("Give the session a name.")
        if re.search(r'[\\/:*?"<>|]', name) or not name.isprintable() or name[0] == "." or name[-1] == ".":
            raise SessionError('A name can\'t have \\ / : * ? " < > | in it, or start or end with a full stop.')
        if name.split(".")[0].strip().lower() in RESERVED:
            raise SessionError("Windows doesn't allow that name. Choose another.")
        return self.folder / f"{name}{KIND}"

    def listed(self):
        """[{name, saved, objects, plans}], the latest first. What is in a file that can't be read is None."""
        found = []
        for file in self.folder.glob(f"*{KIND}"):
            try:
                about = {"name": file.stem, "saved": file.stat().st_mtime, "objects": None, "plans": None}
                with zipfile.ZipFile(file) as packed:
                    about |= {k: v for k, v in json.loads(packed.read("about.json")).items() if k in ("saved", "objects", "plans") and isinstance(v, (int, float))}
            except FileNotFoundError:
                continue        # deleted just now
            except (OSError, ValueError, KeyError, AttributeError, RuntimeError, NotImplementedError, zipfile.BadZipFile, zlib.error):
                pass
            found.append(about)
        return sorted(found, key=lambda s: s["saved"], reverse=True)

    def save(self, name, room, log, pictures, replace=False):
        """Write a session: the room as a dict, the log as text, and the files with the pictures. False if there is one by that name already."""
        file = self.file(name)
        if len(file.stem) > MAX_NAME:
            raise SessionError(f"That name is too long. Use at most {MAX_NAME} characters.")
        if file.exists() and not replace:
            return False
        about = {"version": 1, "saved": time.time(), "objects": len(room["items"]), "plans": log.count('"kind": "plan"')}
        # Written next to it first, so a full disk or a closed window can't damage the session that was there.
        draft = file.with_suffix(".tmp")
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(draft, "w", zipfile.ZIP_DEFLATED) as packed:
                packed.writestr("about.json", json.dumps(about))
                packed.writestr("room.json", json.dumps(room, indent=1))
                packed.writestr("log.jsonl", log)
                for picture in pictures:
                    try:
                        packed.writestr(f"views/{picture.name}", picture.read_bytes(), zipfile.ZIP_STORED)
                    except FileNotFoundError:
                        pass        # only the latest are kept, so it may be gone by now
            os.replace(draft, file)
        except OSError as error:
            draft.unlink(missing_ok=True)
            raise SessionError(f"The session could not be saved: {error.strerror or error}.") from None
        return True

    def load(self, name):
        """A session as (world, the log as text, {name of a picture: its data}). Nothing changes if it can't be read."""
        file = self.file(name)
        try:
            with zipfile.ZipFile(file) as packed:
                if sum(part.file_size for part in packed.infolist()) > MAX_SIZE:
                    raise SessionError(f'"{file.stem}" is too big to be a session.')
                world = World.from_dict(json.loads(packed.read("room.json")))
                log = packed.read("log.jsonl").decode("utf-8")
                pictures = {match[1]: packed.read(part) for part in packed.namelist() if (match := PICTURE.fullmatch(part))}
        except FileNotFoundError:
            raise SessionError(f'There is no session called "{file.stem}" any more.') from None
        except SessionError:
            raise
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RuntimeError, NotImplementedError, zipfile.BadZipFile, zlib.error):
            raise SessionError(f'"{file.stem}" is damaged and can\'t be loaded. Nothing has changed.') from None
        return world, log, pictures

    def delete(self, name):
        try:
            self.file(name).unlink(missing_ok=True)
        except OSError as error:
            raise SessionError(f"The session could not be deleted: {error.strerror or error}.") from None
