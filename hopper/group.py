"""Group: a group's hoppers read together. The web UI's view of its pipelines.

A group is the hoppers whose data folders sit side by side in one folder (a
compose stack: ``media/movies/data``, ``media/tv/data`` ...). Nothing says
how they connect, and nothing needs to: a hopper whose input folder is
another's output folder, or a folder inside it (after a splitter), is the
next stage of a pipeline. From the folders alone this works out:

- **lanes**: the group's pipelines. A lane is the hoppers joined by folders: a
  series (filter, then FileBot), streams that merge into one output folder (an
  encode chain and FileBot both filing into ``sorted``), a splitter and what
  follows it. Independent hoppers (movies, tv, music, books) are a lane each,
  side by side. Each lane is a small graph of hoppers and folders, every node
  with a depth (its column, left to right) for drawing.
- **trails**: where a job's file came from and where it went. A hopper places a
  file with the inode of its copy (``staged_inode``); the next hopper takes that
  file and records the inode it found (``inode``). So the upstream job is the one
  that placed the file at that path with that inode, and the downstream job the
  one that took it, matched across the two databases.
- **problems**: two hoppers with one name (the second is left out: names are how
  jobs are named), hoppers in a circle (a file would go round for ever), and
  hoppers whose database is older or newer than this code.

The web UI runs from an image of its own, so it can be older or newer than
the hoppers it reads. A hopper with an older database (not restarted since an
upgrade) is read as it is: its jobs can't be reverted or followed until it
restarts. A hopper with a newer database is drawn in its lane, from its config
snapshot (the ``kv`` table, which every version has), and nothing else of it
is read: this code doesn't know that schema. Update the web UI.

Everything here only reads, through ``hopper.view``. Paths are the hoppers' own
(NAS paths): the UI never needs the shares, so they're compared as text,
never resolved.
"""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Set, Tuple

from . import view
from .db import SCHEMA_VERSION, DatabaseError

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

    @property
    def newer(self) -> bool:
        """Its database is a schema this code doesn't know: only its config is read."""
        return self.schema > SCHEMA_VERSION

    def check(self) -> None:
        """Raise NewerError if this code can't read the hopper's database."""
        if self.newer:
            raise NewerError(f"{self.name} runs a newer hopper (schema {self.schema}) than "
                             f"this web UI ({SCHEMA_VERSION}): update the web UI's image")

    def open(self) -> view.Hopper:
        self.check()
        return view.Hopper(self.data_dir)


class NewerError(DatabaseError):
    """A hopper's database is newer than this code: it isn't read."""


@dataclass
class Group:
    root: Path
    members: Dict[str, Member] = field(default_factory=dict)
    problems: List[Data] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.root.name

    def get(self, name: str) -> Optional[Member]:
        return self.members.get(name)


def load(root: Path) -> Group:
    """Find the group's hoppers and what each is set up with."""
    group = Group(Path(root))
    for data_dir in view.discover(group.root):
        try:
            with view.Hopper(data_dir) as h:
                folders = h.config
                m = Member(h.name, data_dir, h.id, folders.get("input_dir"),
                           folders.get("output_dir"), folders.get("unprocessed_dir"),
                           h.db.version())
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
                           "revert its jobs and follow its files"})
        elif m.newer:
            group.problems.append({
                "kind": "new", "hoppers": [m.name],
                "message": f"{m.name} runs a newer hopper than this web UI (its database is "
                           f"schema {m.schema}, this UI reads {SCHEMA_VERSION}): it's drawn, "
                           "but nothing else of it is read. Update the web UI's image to the "
                           "hoppers' version"})
        group.members[m.name] = m
    for cycle in cycles(group):
        group.problems.append({
            "kind": "circle", "hoppers": cycle,
            "message": "hoppers in a circle: " + " → ".join(cycle + cycle[:1]) +
                       ". A file could go round for ever (with delete on each, it will)."})
    return group


# -- how hoppers connect ------------------------------------------------------------------------

def _rel(inner: Optional[str], outer: Optional[str]) -> Optional[str]:
    """inner relative to outer ("" for the same folder), or None if it isn't inside it."""
    if not inner or not outer:
        return None
    a, b = PurePosixPath(inner), PurePosixPath(outer)
    if a == b:
        return ""
    try:
        return a.relative_to(b).as_posix()
    except ValueError:
        return None


def feeds(up: Member, down: Member) -> Optional[str]:
    """If down's input is up's output (or inside it): down's input relative to up's output."""
    if up.name == down.name:
        return None
    return _rel(down.input, up.output)


def downstream(group: Group, m: Member) -> List[Tuple[Member, str]]:
    return [(d, q) for d in group.members.values() for q in [feeds(m, d)] if q is not None]


def upstream(group: Group, m: Member) -> List[Tuple[Member, str]]:
    return [(u, q) for u in group.members.values() for q in [feeds(u, m)] if q is not None]


def cycles(group: Group) -> List[List[str]]:
    """Hoppers in a circle, each circle once, starting from its first name."""
    found: List[List[str]] = []
    seen: Set[Tuple[str, ...]] = set()

    def visit(m: Member, path: List[str]) -> None:
        for d, _q in downstream(group, m):
            if d.name in path:
                cycle = path[path.index(d.name):]
                start = cycle.index(min(cycle))
                key = tuple(cycle[start:] + cycle[:start])
                if key not in seen:
                    seen.add(key)
                    found.append(list(key))
            elif len(path) < len(group.members):
                visit(d, path + [d.name])
    for name in sorted(group.members):
        visit(group.members[name], [name])
    return found


# -- the board: lanes --------------------------------------------------------------------------

def _folder_id(path: str) -> str:
    return "folder:" + path


def _label(path: str) -> str:
    """A folder's short name: its share and the rest (movies/_download), as people say it."""
    parts = PurePosixPath(path).parts
    if len(parts) >= 3 and parts[1].startswith("volume"):
        return "/".join(parts[2:])
    return "/".join(parts[-2:]) if len(parts) > 2 else path


def lanes(group: Group) -> List[Data]:
    """The group's pipelines: hoppers joined by folders, each with its nodes and edges."""
    nodes: Dict[str, Data] = {}
    edges: List[Tuple[str, str, str]] = []
    for m in group.members.values():
        hid = "hopper:" + m.name
        nodes[hid] = {"id": hid, "type": "hopper", "name": m.name}
        for path, kind in ((m.input, "in"), (m.output, "out")):
            if not path:
                continue
            fid = _folder_id(path)
            nodes.setdefault(fid, {"id": fid, "type": "folder", "path": path,
                                   "label": _label(path), "hidden": "/." in path,
                                   "producers": [], "consumers": []})
            if kind == "in":
                edges.append((fid, hid, "in"))
                nodes[fid]["consumers"].append(m.name)
            else:
                edges.append((hid, fid, "out"))
                nodes[fid]["producers"].append(m.name)
    # A hopper reading a folder inside another's output (after a splitter).
    folders = [n for n in nodes.values() if n["type"] == "folder"]
    for inner in folders:
        parents = [o for o in folders if o is not inner and _rel(inner["path"], o["path"])]
        if parents:                                   # the nearest one
            outer = max(parents, key=lambda o: len(o["path"]))
            edges.append((outer["id"], inner["id"], "inside"))
    for n in folders:
        fed = n["producers"] or any(e[1] == n["id"] and e[2] == "inside" for e in edges)
        read = n["consumers"] or any(e[0] == n["id"] and e[2] == "inside" for e in edges)
        n["role"] = "handoff" if fed and read else ("source" if read else "library")

    # Lanes: the connected parts of that graph.
    links: Dict[str, Set[str]] = {k: set() for k in nodes}
    for a, b, _k in edges:
        links[a].add(b)
        links[b].add(a)
    seen: Set[str] = set()
    result = []
    for start in sorted(k for k in nodes if k.startswith("hopper:")):
        if start in seen:
            continue
        part, todo = set(), [start]
        while todo:
            k = todo.pop()
            if k not in part:
                part.add(k)
                todo.extend(links[k] - part)
        seen |= part
        lane_edges = [e for e in edges if e[0] in part]
        depth = _depths(part, lane_edges)
        lane_nodes = sorted((dict(nodes[k], depth=depth[k]) for k in part),
                            key=lambda n: (n["depth"], n.get("name") or n.get("path")))
        hoppers = [n["name"] for n in lane_nodes if n["type"] == "hopper"]
        ends = [n["label"] for n in lane_nodes if n["type"] == "folder" and n["role"] == "library"]
        result.append({"id": "lane:" + hoppers[0],
                       "name": ", ".join(ends) or ", ".join(hoppers),   # where it all ends up
                       "hoppers": hoppers, "nodes": lane_nodes,
                       "edges": [{"from": a, "to": b, "kind": k} for a, b, k in lane_edges]})
    return result


def _depths(part: Set[str], edges: List[Tuple[str, str, str]]) -> Dict[str, int]:
    """Each node's column: the longest way to it from where the lane starts. Edges that
    close a circle are left out (the circle is reported as a problem)."""
    out: Dict[str, List[str]] = {k: [] for k in part}
    into: Dict[str, int] = {k: 0 for k in part}
    for a, b, _k in edges:
        out[a].append(b)
    # Leave out the edges that close a circle: found by walking from the starts.
    back: Set[Tuple[str, str]] = set()
    state: Dict[str, int] = {}

    def walk(k: str) -> None:
        state[k] = 1
        for n in sorted(out[k]):
            if state.get(n) == 1:
                back.add((k, n))
            elif n not in state:
                walk(n)
        state[k] = 2
    for a, b, _k in edges:
        into[b] += 1
    for k in sorted(part, key=lambda k: (into[k] != 0, k)):
        if k not in state:
            walk(k)
    depth = {k: 0 for k in part}
    order, indeg = [], {k: 0 for k in part}
    for a in part:
        for b in out[a]:
            if (a, b) not in back:
                indeg[b] += 1
    ready = sorted(k for k in part if indeg[k] == 0)
    while ready:
        k = ready.pop(0)
        order.append(k)
        for n in sorted(out[k]):
            if (k, n) in back:
                continue
            depth[n] = max(depth[n], depth[k] + 1)
            indeg[n] -= 1
            if indeg[n] == 0:
                ready.append(n)
    return depth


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
                               "newer": isinstance(exc, NewerError)}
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
    return found


def _went_to(group: Group, m: Member, final_path: Optional[str],
             inode: Optional[int]) -> List[Data]:
    """The downstream jobs that took this placed file (path in m's output folder)."""
    if final_path is None or inode is None:
        return []
    found = []
    for d, q in downstream(group, m):
        if q and not final_path.startswith(q + "/"):
            continue
        rel = final_path[len(q) + 1:] if q else final_path
        for hit in _safely(d, lambda h: view.taken_by(h, rel, inode)):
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
    files, extras = {}, {}
    for f in job.get("files") or []:
        placed = f.get("reverted_from") if f.get("reverted") else (
            f.get("final_path") if f.get("outcome") == "processed" else None)
        files[f["path"]] = {"from": _came_from(group, m, f["path"], f.get("inode")),
                            "to": _went_to(group, m, placed, f.get("staged_inode"))}
    for x in job.get("extras") or []:
        placed = x.get("reverted_from") if x.get("reverted") else (
            x.get("final_path") if x.get("outcome") == "processed" else None)
        extras[x["path"]] = {"from": [], "to": _went_to(group, m, placed, x.get("inode"))}
    return {"files": files, "extras": extras}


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
        placed = cur.get("reverted_from") if cur.get("reverted") else (
            cur.get("final_path") if cur.get("outcome") == "processed" else None)
        ident = cur.get("staged_inode") if cur["kind"] == "file" else cur.get("inode")
        downs = _went_to(group, m, placed, ident)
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
