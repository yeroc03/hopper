"""Group: a group's hoppers read together. The web UI's view of its pipelines.

A group is the hoppers whose data folders sit side by side in one folder (a
compose stack: ``media/movies/data``, ``media/tv/data`` ...). Nothing says
how they connect, and nothing needs to: their folders do, read by the spec's graph
(``hopper.spec.graph``, which hopper-yard's board reads too). From it:

- **lanes**: the group's pipelines. A lane is the hoppers joined by folders: a
  series (filter, then FileBot), streams that merge into one output folder (an
  encode chain and FileBot both filing into ``sorted``), a splitter and what
  follows it, a hopper and the one that takes what it sets aside. Independent
  hoppers (movies, tv, music, books) are a lane each, side by side. Every node
  has a depth (its column, left to right) for drawing.
- **trails**: where a job's file came from and where it went. A hopper places a
  file with the inode of its copy (``staged_inode``); the next hopper takes that
  file and records the inode it found (``inode``). So the upstream job is the one
  that placed the file at that path with that inode, and the downstream job the
  one that took it, matched across the two databases. The same goes for a hopper
  that takes what another sets aside: a file neither could place has a reason from
  each, in the order they tried.
- **problems**: two hoppers with one name (the second is left out: names are how
  jobs are named), hoppers in a circle (a file would go round for ever), and
  hoppers whose database is older or newer than this code.

The web UI runs from an image of its own, so it can be older or newer than
the hoppers it reads. Either way the hopper is drawn in its lane, from what it says
it is, and nothing else of it is read, if this code doesn't know its database: a
newer one (update the web UI), or one from before schema 4 (it's upgraded when
the hopper restarts).

Everything here only reads, through ``hopper.view``. Paths are the hoppers' own
(NAS paths): the UI never needs the shares, so they're compared as text,
never resolved.
"""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Set, Tuple

from . import view
from .db import SCHEMA_VERSION, DatabaseError
from .spec import contract
from .spec.graph import OUTPUT, UNPROCESSED, Graph, Node, folder_id, hopper_id

Data = Dict[str, Any]


@dataclass
class Member:
    """One hopper of the group, as its config snapshot describes it."""
    name: str
    data_dir: Path
    id: Optional[str] = None
    input: Optional[str] = None
    output: Optional[str] = None
    unprocessed: Optional[str] = None
    schema: int = 0
    process: Optional[contract.Command] = None      # what it runs; None when this code can't read it
    old: bool = False                               # its database is from before this code can read

    @property
    def newer(self) -> bool:
        """Its database is a schema this code doesn't know: only its config is read."""
        return self.schema > SCHEMA_VERSION

    def check(self) -> None:
        """Raise UnreadError if this code can't read the hopper's database."""
        if self.newer:
            raise NewerError(f"{self.name} runs a newer hopper (schema {self.schema}) than "
                             f"this web UI ({SCHEMA_VERSION}): update the web UI's image")
        if self.old:
            raise OlderError(f"{self.name} hasn't started with this version of hopper yet (its database is "
                             f"schema {self.schema}, this is {SCHEMA_VERSION}): restart it")

    def open(self) -> view.Hopper:
        self.check()
        return view.Hopper(self.data_dir)


class UnreadError(DatabaseError):
    """A hopper's database isn't one this code knows: it isn't read."""


class NewerError(UnreadError):
    """It's newer than this code."""


class OlderError(UnreadError):
    """It's from before this code can read, and is upgraded when the hopper restarts."""


@dataclass
class Group:
    root: Path
    members: Dict[str, Member] = field(default_factory=dict)
    problems: List[Data] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.root.name

    @cached_property
    def graph(self) -> Graph:
        """How they join: asked for once every member is in."""
        return Graph(Node(m.name, m.input, m.output, m.unprocessed, m.process) for m in self.members.values())

    def get(self, name: str) -> Optional[Member]:
        return self.members.get(name)


def load(root: Path) -> Group:
    """Find the group's hoppers and what each is set up with."""
    group = Group(Path(root))
    for data_dir in view.discover(group.root):
        try:
            with view.Hopper(data_dir) as h:
                m = Member(h.name, data_dir, h.id, h.folders["input"], h.folders["output"], h.folders["unprocessed"],
                           h.schema, h.hopper.process if h.hopper else None, h.is_old)
        except (DatabaseError, sqlite3.Error, OSError, ValueError) as exc:
            group.problems.append({"kind": "unreadable", "hoppers": [],
                                   "message": f"can't read {data_dir}: {exc}"})
            continue
        twin = group.members.get(m.name)
        if twin is not None:
            group.problems.append({
                "kind": "duplicate", "hoppers": [m.name],
                "message": f"two hoppers are called {m.name} ({twin.data_dir} and "
                           f"{m.data_dir}): job names would collide, so the second is left "
                           "out. Give it another HOPPER_NAME."})
            continue
        if m.schema < SCHEMA_VERSION:
            group.problems.append({
                "kind": "old", "hoppers": [m.name],
                "message": f"{m.name} hasn't started with this version yet (its database is "
                           f"schema {m.schema}, this is {SCHEMA_VERSION}): restart it to "
                           "see its jobs"})
        elif m.newer:
            group.problems.append({
                "kind": "new", "hoppers": [m.name],
                "message": f"{m.name} runs a newer hopper than this web UI (its database is "
                           f"schema {m.schema}, this UI reads {SCHEMA_VERSION}): it's drawn, "
                           "but nothing else of it is read. Update the web UI's image to the "
                           "hoppers' version"})
        group.members[m.name] = m
    for cycle in group.graph.circles():
        group.problems.append({
            "kind": "circle", "hoppers": cycle,
            "message": "hoppers in a circle: " + " → ".join(cycle + cycle[:1]) +
                       ". A file could go round for ever (with delete on each, it will)."})
    return group


# -- how hoppers connect ------------------------------------------------------------------------

def downstream(group: Group, m: Member) -> List[Tuple[Member, str]]:
    """The hoppers that take what this one places, each with its input inside m's output
    ("" for all of it)."""
    return [(group.members[e.taker], e.within) for e in group.graph.fed_by(m.name)
            if e.kind == OUTPUT and e.taker != m.name]


def upstream(group: Group, m: Member) -> List[Tuple[Member, str]]:
    """The hoppers that place what this one takes, each with m's input inside its output."""
    return [(group.members[e.feeder], e.within) for e in group.graph.feeding(m.name)
            if e.kind == OUTPUT and e.feeder != m.name]


def fallbacks(group: Group, m: Member) -> List[Member]:
    """The hoppers that take what this one sets aside."""
    return [group.members[e.taker] for e in group.graph.fed_by(m.name)
            if e.kind == UNPROCESSED and e.taker != m.name]


def _label(path: str) -> str:
    """A folder's short name: its share and the rest (movies/_download), as people say it."""
    parts = PurePosixPath(path).parts
    if len(parts) >= 3 and parts[1].startswith("volume"):
        return "/".join(parts[2:])
    return "/".join(parts[-2:]) if len(parts) > 2 else path


def lanes(group: Group) -> List[Data]:
    """The group's pipelines (``spec.graph``) as the page draws them: each lane's hoppers and
    folders, every one with its column, and the lines between them."""
    result = []
    for lane in group.graph.lanes():
        nodes: List[Data] = [{"id": hopper_id(name), "type": "hopper", "name": name} for name in lane.hoppers]
        for path in lane.folders:
            folder = group.graph.folders[path]
            fed = folder.filled_by or (folder.set_aside_by and folder.watched_by)
            read = folder.watched_by or folder.holds
            nodes.append({"id": folder_id(path), "type": "folder", "path": path, "label": _label(path),
                          "hidden": "/." in path, "producers": folder.filled_by, "consumers": folder.watched_by,
                          "role": "handoff" if fed and read else ("source" if read else "library")})
        nodes = sorted((dict(n, depth=lane.depth[n["id"]]) for n in nodes),
                       key=lambda n: (n["depth"], n.get("name") or n.get("path")))
        ends = [n["label"] for n in nodes if n["type"] == "folder" and n["role"] == "library"]
        result.append({"id": "lane:" + lane.hoppers[0],
                       "name": ", ".join(ends) or ", ".join(lane.hoppers),   # where it all ends up
                       "hoppers": lane.hoppers, "nodes": nodes,
                       "edges": [{"from": x, "to": y, "kind": kind} for x, y, kind in lane.lines]})
    return result


def board(group: Group, now: Optional[float] = None, recent: int = 8) -> Data:
    """Everything the board shows: each hopper's status, the lanes, the problems, and the
    group's latest events (each hopper's database opened once for all of it)."""
    now = time.time() if now is None else now
    hoppers: Dict[str, Data] = {}
    events: List[Data] = []
    for m in group.members.values():
        try:
            with m.open() as h:
                hoppers[m.name] = view.status(h, now)
                events += [{"hopper": m.name, **e}
                           for e in view.history(h, limit=recent)["events"]]
        except (DatabaseError, sqlite3.Error, OSError) as exc:
            hoppers[m.name] = {"name": m.name, "error": str(exc),
                               "newer": isinstance(exc, NewerError), "older": isinstance(exc, OlderError)}
    return {"group": group.name, "root": str(group.root), "hoppers": hoppers,
            "lanes": lanes(group), "problems": group.problems,
            "recent": _newest(events, recent)}


# -- trails: following a file from one hopper to the next ---------------------------------------

def _came_from(group: Group, m: Member, path: str, inode: Optional[int]) -> List[Data]:
    """The upstream jobs that placed this input (path in m's input folder, its inode there)."""
    if inode is None:
        return []
    found = []
    for u, q in upstream(group, m):
        rel = f"{q}/{path}" if q else path
        for hit in _safely(u, lambda h: view.placed_as(h, rel, inode)):
            found.append({"hopper": u.name, **hit})
    for u in group.members.values():
        if m in fallbacks(group, u):
            for hit in _safely(u, lambda h: view.set_aside_as(h, path, inode)):
                found.append({"hopper": u.name, **hit})
    return found


def _went_to(group: Group, m: Member, row: Data, kind: str = "file") -> List[Data]:
    """The downstream jobs that took one of a job's files (a row of view.job's): from where it was
    placed, in m's output folder, or from where it was set aside."""
    inode = row.get("inode" if kind == "extra" else "staged_inode")
    path = row.get("final_path")
    placed = row.get("reverted_from") if row.get("reverted") else (
        path if row.get("outcome") == "processed" else None)
    if inode is None:
        return []
    found = []
    for d, q in downstream(group, m) if placed else []:
        if q and not placed.startswith(q + "/"):
            continue
        rel = placed[len(q) + 1:] if q else placed
        for hit in _safely(d, lambda h: view.taken_by(h, rel, inode)):
            found.append({"hopper": d.name, **hit})
    if path and row.get("outcome") in ("unprocessed", "cleared", "trashed"):
        for d in fallbacks(group, m):
            for hit in _safely(d, lambda h: view.taken_by(h, path, inode)):
                found.append({"hopper": d.name, **hit})
    return found


def _safely(m: Member, read) -> List[Data]:
    """Read another hopper; one that can't be read (old schema, gone) just has nothing."""
    try:
        with m.open() as h:
            return read(h)
    except (DatabaseError, sqlite3.Error, OSError):
        return []


def trail(group: Group, m: Member, job: Data) -> Data:
    """One step up and down for each of a job's files (view.job's result): {path: {...}} for
    inputs, and for the extras its script made."""
    return {"files": {f["path"]: {"from": _came_from(group, m, f["path"], f.get("inode")),
                                  "to": _went_to(group, m, f)} for f in job.get("files") or []},
            "extras": {x["path"]: {"from": [], "to": _went_to(group, m, x, "extra")}
                       for x in job.get("extras") or []}}


def follow(group: Group, name: str, job_name: str, path: str, kind: str = "file") -> List[Data]:
    """A file's whole way through the group's pipelines: one step per hopper's job, from
    where it first arrived to where it is now. path: the input's path where it arrived in
    that job (or, kind "extra", the path in output/ of a file the job's script made)."""
    steps: List[Data] = []
    seen: Set[Tuple[str, str]] = set()

    def step_of(m: Member, jname: str, p: str, k: str) -> Optional[Data]:
        def read(h):
            j = view.job(h, jname)
            if j is None:
                return None
            rows = j["files"] if k == "file" else j["extras"]
            row = next((r for r in rows if r["path"] == p), None)
            return None if row is None else {"hopper": m.name, "job": j["name"], "kind": k,
                                             "state": j["state"], "finished_at": j["finished_at"],
                                             "folders": {"input": m.input, "output": m.output},
                                             **row}
        try:
            with m.open() as h:
                return read(h)
        except (DatabaseError, sqlite3.Error, OSError):
            return None

    first = group.get(name)
    here = step_of(first, job_name, path, kind) if first else None
    if here is None:
        return []
    steps.append(here)
    seen.add((name, here["job"]))
    # Up: who placed what this job took.
    m, cur = first, here
    while cur["kind"] == "file":
        ups = _came_from(group, m, cur["path"], cur.get("inode"))
        if not ups:
            break
        u = ups[0]
        um = group.get(u["hopper"])
        prev = step_of(um, u["job"], u["path"], u["kind"]) if um else None
        if prev is None or (um.name, prev["job"]) in seen:
            break
        seen.add((um.name, prev["job"]))
        steps.insert(0, prev)
        m, cur = um, prev
    # Down: who took what this job placed.
    m, cur = first, here
    while True:
        downs = _went_to(group, m, cur, cur["kind"])
        if not downs:
            break
        d = downs[0]
        dm = group.get(d["hopper"])
        nxt = step_of(dm, d["job"], d["path"], "file") if dm else None
        if nxt is None or (dm.name, nxt["job"]) in seen:
            break
        seen.add((dm.name, nxt["job"]))
        steps.append(nxt)
        m, cur = dm, nxt
    return steps


# -- the group's timeline ----------------------------------------------------------------------

def _when(at: str) -> float:
    try:
        return datetime.fromisoformat(at).timestamp()
    except (TypeError, ValueError):
        return 0.0


def activity(group: Group, limit: int = 60, hopper: Optional[str] = None) -> Data:
    """Every hopper's history, merged, newest first."""
    events: List[Data] = []
    for m in group.members.values():
        if hopper and m.name != hopper:
            continue
        for e in _safely(m, lambda h: view.history(h, limit=limit)["events"]):
            events.append({"hopper": m.name, **e})
    return {"events": _newest(events, limit)}


def unprocessed(group: Group, hopper: Optional[str] = None, limit: int = 200) -> Data:
    """What waits for you in each hopper's unprocessed folder, hopper by hopper (in name
    order), job by job (newest first): ``view.unprocessed`` for the whole group. A hopper
    that can't be read is listed with why, so a count never quietly leaves it out."""
    hoppers: List[Data] = []
    for name in sorted(group.members):
        m = group.members[name]
        if hopper and name != hopper:
            continue
        entry: Data = {"name": name, "folder": m.unprocessed, "jobs": []}
        try:
            with m.open() as h:
                entry["jobs"] = view.unprocessed(h, limit=limit)["jobs"]
                entry["leftovers"] = view.leftovers(h)
        except (DatabaseError, sqlite3.Error, OSError) as exc:
            entry["error"] = str(exc)
        hoppers.append(entry)
    return {"hoppers": hoppers}


def unprocessed_count(group: Group) -> Data:
    """How many files wait for you across the group, and in how many hoppers' folders."""
    files = hoppers = 0
    for m in group.members.values():
        n = sum(_safely(m, lambda h: [view.leftovers(h)["files"]]))
        files += n
        hoppers += bool(n)
    return {"files": files, "hoppers": hoppers}


def _newest(events: List[Data], limit: int) -> List[Data]:
    """Several hoppers' events as one timeline, newest first."""
    return sorted(events, key=lambda e: (_when(e["at"]), e["id"]), reverse=True)[:limit]
