"""Inbox: how anything other than the manager asks a hopper to do something.

The manager is the only thing that changes files, the database or Docker.
The CLI and the web UI never do; they drop a request file in
``<data_dir>/requests/`` and the manager carries it out within a second or
so, then writes the answer to ``<data_dir>/requests/answers/<id>.json``.

A request is a small JSON object::

    {"id": "20261123T045210-3f2a", "action": "pause", "pipeline": "movies",
     "by": "cli"}

Actions and their fields (``pipeline`` may be left out when the hopper has
just one):

    pause, resume        pipeline
    stop                 pipeline or job     stop the running job (it fails, inputs go raw
                                             to unprocessed)
    retry                job                 its leftovers whose originals are still in the
                                             watch folder go back into the queue
    reset                pipeline, mode      mode "now" (what's there counts as seen) or
                                             "null" (what's there is new)
    post                 job                 run the postprocess scripts again
    dry_run              pipeline, source?, process?, limit?
                                             process is a script and its arguments, written
                                             as in a shell: "suffix _%Y%m%d"

An answer is ``{"id": ..., "ok": true|false, "message": "...", "job": "dry-0003"?}``.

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
from typing import Dict, Iterator, List, Optional, Tuple

ACTIONS: Dict[str, Tuple[Tuple[str, ...], Tuple[str, ...]]] = {
    # action: (required fields, optional fields)
    "pause": ((), ("pipeline",)),
    "resume": ((), ("pipeline",)),
    "stop": ((), ("pipeline", "job")),
    "retry": (("job",), ()),
    "reset": (("mode",), ("pipeline",)),
    "post": (("job",), ()),
    "dry_run": ((), ("pipeline", "source", "process", "limit")),
}
COMMON = ("id", "action", "by", "at")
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
    if action == "reset" and data["mode"] not in ("now", "null"):
        raise RequestError('reset mode must be "now" or "null"')
    if "limit" in data and data["limit"] is not None:
        if not isinstance(data["limit"], int) or isinstance(data["limit"], bool) or data["limit"] < 1:
            raise RequestError("limit must be a whole number, at least 1")
    for key in ("pipeline", "job", "source", "process", "mode", "by"):
        if key in data and data[key] is not None and not isinstance(data[key], str):
            raise RequestError(f"{key} must be text")
    rid = str(data.get("id") or new_id())
    fields = {k: v for k, v in data.items() if k not in ("id", "action")}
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
    _write_json(requests_dir / f"{req.id}.json", {"id": req.id, "action": action, **req.fields})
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


def actions() -> List[str]:
    return list(ACTIONS)
