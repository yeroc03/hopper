"""Inbox: how anything other than the manager asks a hopper to do something.

The manager is the only thing that changes files, the database or Docker.
The CLI and the web UI never do; they drop a request file in
``<data_dir>/requests/`` and the manager carries it out within a second or
so, then writes the answer to ``<data_dir>/requests/answers/<id>.json``.

A request is a small JSON object::

    {"id": "20261123T045210-3f2a", "v": 1, "action": "pause", "by": "cli"}

``v`` is the request format's version (``VERSION``). The web UI runs from an
image of its own and can be newer than a hopper, so a hopper refuses a
request in a format newer than its own, saying so, rather than guessing at
it; one without ``v`` is version 1. Unknown actions and fields are refused
the same way, whatever the version.

Actions and their fields:

    pause, resume                            stop starting jobs, or start again
    stop                 job?                stop the running job (it fails, inputs go raw
                                             to unprocessed)
    retry                job                 its leftovers whose originals are still in the
                                             input folder go back into the queue
    reset                mode                mode "now" (what's there counts as seen) or
                                             "all" (what's there is new)
    post                 job                 run the postprocess steps again
    dry_run              source?, process?, limit?
                                             process is what runs and its arguments, as in
                                             HOPPER_PROCESS: ". TheTVDB {n}", "copy *.mkv"
    start                                    start the next job now, without waiting for the
                                             folder to be quiet (even when paused)
    revert               job, files?, extras?, check?
                                             take what the job placed out of the output folder,
                                             raw, into its unprocessed folder: everything, or
                                             the inputs named in files (paths where they
                                             arrived) and the extras named in extras (paths in
                                             output/); check: only say what would happen

A job is named in full (movies-0017), by its number (17), or as dry-3.
An answer is ``{"id": ..., "ok": true|false, "message": "...", "job": "movies-dry-0003"?}``,
and revert's has ``plan``: one ``{kind, path, action, library, to, how, why}`` per file
(see ``hopper.revert.Step``).

Writing is atomic (a temporary name, then a rename), so the manager never
reads half a request. Anything that can write to the requests folder can
ask; nothing else is needed, which is what keeps the web UI simple.
"""
from __future__ import annotations

import json
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, Optional, Tuple

ACTIONS: Dict[str, Tuple[Tuple[str, ...], Tuple[str, ...]]] = {
    # action: (required fields, optional fields)
    "pause": ((), ()),
    "resume": ((), ()),
    "stop": ((), ("job",)),
    "retry": (("job",), ()),
    "reset": (("mode",), ()),
    "post": (("job",), ()),
    "dry_run": ((), ("source", "process", "limit")),
    "start": ((), ()),
    "revert": (("job",), ("files", "extras", "check")),
}
COMMON = ("id", "v", "action", "by", "at")
VERSION = 1                     # the request format; raise it when a field changes meaning
ANSWERS = "answers"
KEEP_ANSWERS_SECONDS = 24 * 3600


class RequestError(ValueError):
    pass


@dataclass
class Request:
    id: str
    action: str
    fields: Dict
    path: Optional[Path] = None

    def get(self, key: str, default=None):
        return self.fields.get(key, default)


def validate(data: Dict) -> Request:
    if not isinstance(data, dict):
        raise RequestError("a request must be a JSON object")
    version = data.get("v", 1)
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise RequestError("v (the request format) must be a whole number, at least 1")
    if version > VERSION:
        raise RequestError(f"this request is in format {version}, newer than this hopper's "
                           f"({VERSION}): it comes from a newer web UI or CLI, so update "
                           "this hopper to the same version")
    action = data.get("action")
    if action not in ACTIONS:
        raise RequestError(f"unknown action {action!r}; one of {', '.join(ACTIONS)}")
    required, optional = ACTIONS[action]
    for key in data:
        if key not in COMMON and key not in required and key not in optional:
            raise RequestError(f"{action} doesn't take {key!r}")
    for key in required:
        if data.get(key) in (None, ""):
            raise RequestError(f"{action} needs {key}")
    if action == "reset" and data["mode"] not in ("now", "all"):
        raise RequestError('reset mode must be "now" or "all"')
    if "limit" in data and data["limit"] is not None:
        if not isinstance(data["limit"], int) or isinstance(data["limit"], bool) or data["limit"] < 1:
            raise RequestError("limit must be a whole number, at least 1")
    for key in ("job", "source", "process", "mode", "by"):
        if key in data and data[key] is not None and not isinstance(data[key], str):
            raise RequestError(f"{key} must be text")
    for key in ("files", "extras"):
        value = data.get(key)
        if value is not None and (not isinstance(value, list) or not all(
                isinstance(v, str) and v for v in value)):
            raise RequestError(f"{key} must be a list of paths")
    if data.get("check") is not None and not isinstance(data["check"], bool):
        raise RequestError("check must be true or false")
    rid = str(data.get("id") or new_id())
    fields = {k: v for k, v in data.items() if k not in ("id", "v", "action")}
    return Request(rid, action, fields)


def new_id() -> str:
    return time.strftime("%Y%m%dT%H%M%S") + "-" + secrets.token_hex(3)


def _write_json(path: Path, data: Dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    os.replace(tmp, path)


def submit(requests_dir: Path, action: str, by: str = "cli", **fields) -> str:
    """Drop a request for the manager. Returns its id."""
    data = {"action": action, "by": by, "at": time.time(),
            **{k: v for k, v in fields.items() if v is not None}}
    req = validate({**data, "id": new_id()})
    _write_json(requests_dir / f"{req.id}.json",
                {"id": req.id, "v": VERSION, "action": action, **req.fields})
    return req.id


def answer_path(requests_dir: Path, rid: str) -> Path:
    return requests_dir / ANSWERS / f"{rid}.json"


def wait(requests_dir: Path, rid: str, seconds: float = 15.0,
         step: float = 0.25) -> Optional[Dict]:
    """The manager's answer to a request, once it has one (None if it didn't answer in time)."""
    path = answer_path(requests_dir, rid)
    deadline = time.monotonic() + seconds
    while True:
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            pass
        if time.monotonic() >= deadline:
            return None
        time.sleep(step)


# -- the manager's side ------------------------------------------------------------------------

def pending(requests_dir: Path) -> Iterator[Tuple[Path, Optional[Request], Optional[str]]]:
    """Requests waiting, oldest first: (file, request, None) or (file, None, what's wrong)."""
    if not requests_dir.is_dir():
        return
    for path in sorted(requests_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text())
            req = validate(data)
            req.path = path
            yield path, req, None
        except (OSError, ValueError) as exc:
            yield path, None, str(exc)


def reply(requests_dir: Path, path: Path, rid: Optional[str], ok: bool, message: str,
          **extra) -> None:
    """Answer a request and remove it."""
    rid = rid or path.stem
    _write_json(answer_path(requests_dir, rid),
                {"id": rid, "ok": ok, "message": message, "at": time.time(), **extra})
    path.unlink(missing_ok=True)


def tidy(requests_dir: Path, now: Optional[float] = None) -> None:
    """Delete answers older than a day."""
    now = time.time() if now is None else now
    folder = requests_dir / ANSWERS
    if not folder.is_dir():
        return
    for path in folder.glob("*.json"):
        try:
            if now - path.stat().st_mtime > KEEP_ANSWERS_SECONDS:
                path.unlink()
        except OSError:
            pass

