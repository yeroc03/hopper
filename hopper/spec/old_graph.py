"""old_graph: how a stack's hoppers join, worked out from their folders.

``graph`` takes its place. This one stays while hopper-stack's page and hopper-yard's board
are drawn from it, and goes when they aren't.

Nothing says how hoppers connect, and nothing needs to. One feeds another when
the folder it fills is the one the other watches:

    output         a's output is b's input: a series; several filling one is a
                   fan-in
    output         b's input is a folder inside a's output: a fan-out, a the
                   splitter and b one of its takers
    unprocessed    what a sets aside is b's input: a fallback

**A splitter's output holds more than its own.** The folders between hoppers
sit side by side in .hopperstack/<stack> (``folders``), and a splitter's output
is that folder itself, so other hoppers' folders are inside it too. move says
where it puts files, so for move the rules decide (``move.reaches``): a file
has to be able to land there. Any other processor could use any folder in its
output, so all of them count.

Paths are compared as text and never looked up. hopper's web UI, hopper-yard's
board and its checks all read this.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Dict, Iterable, List, Optional, Set, Tuple

from . import contract, move
from .folders import chain, resolve

# How one hopper feeds another.
OUTPUT = "output"
UNPROCESSED = "unprocessed"

Line = Tuple[str, str, str]         # from, to (ids), and "in", "out", "aside" or "inside"


@dataclass(frozen=True)
class Node:
    """A hopper as the graph sees it: its folders, all of them given, and what it runs."""
    name: str
    input: Optional[str]
    output: Optional[str]
    unprocessed: Optional[str]
    process: Optional[contract.Command] = None      # None: none chosen, so move


def node(hopper: contract.Hopper) -> Node:
    where = resolve(hopper)
    return Node(hopper.name, where.input, where.output, where.unprocessed, hopper.process)


@dataclass(frozen=True)
class Edge:
    """One hopper feeding another."""
    feeder: str
    taker: str
    kind: str                       # OUTPUT or UNPROCESSED
    within: str = ""                # the taker's input inside the feeder's output ("": all of it)


@dataclass
class Folder:
    """A folder the stack's hoppers use, and who does what with it."""
    path: str
    watched_by: List[str] = field(default_factory=list)
    filled_by: List[str] = field(default_factory=list)      # it's their output, or inside it and reached
    set_aside_by: List[str] = field(default_factory=list)
    within: List[str] = field(default_factory=list)         # the outputs it's inside, and is filled through
    holds: List[str] = field(default_factory=list)          # the watched folders inside it that it fills


@dataclass
class Lane:
    """Hoppers joined by folders, however far: a pipeline, drawn on its own."""
    hoppers: List[str]              # in the order they're drawn: by depth, then name
    folders: List[str]              # paths, the same way
    depth: Dict[str, int]           # id -> column, from where the lane starts
    lines: List[Line]


class Graph:
    def __init__(self, nodes: Iterable[Node]):
        self.nodes = list(nodes)
        self.folders = self._folders()
        self.edges = self._edges()

    # -- the folders, and the edges through them ---------------------------------------------

    def _folders(self) -> Dict[str, Folder]:
        found: Dict[str, Folder] = {}

        def used(path: Optional[str], how: str, name: str) -> None:
            if path:
                path = tidy(path)
                getattr(found.setdefault(path, Folder(path)), how).append(name)
        for n in self.nodes:
            used(n.input, "watched_by", n.name)
            used(n.output, "filled_by", n.name)
            used(n.unprocessed, "set_aside_by", n.name)
        for folder in [f for f in found.values() if f.watched_by]:
            for n in self.nodes:
                if not reach(n, folder.path):
                    continue                            # it can't, or it's the output itself
                if n.name not in folder.filled_by:
                    folder.filled_by.append(n.name)
                outer = found[tidy(n.output)]
                if outer.path not in folder.within:
                    folder.within.append(outer.path)
                    outer.holds.append(folder.path)
        return found

    def _edges(self) -> List[Edge]:
        found: List[Edge] = []
        for feeder in self.nodes:
            for taker in self.nodes:
                within = reach(feeder, taker.input)
                if within is not None:
                    found.append(Edge(feeder.name, taker.name, OUTPUT, within))
                if taker.input and feeder.unprocessed and tidy(taker.input) == tidy(feeder.unprocessed):
                    found.append(Edge(feeder.name, taker.name, UNPROCESSED))
        return found

    def fed_by(self, name: str) -> List[Edge]:
        """What a hopper feeds."""
        return [edge for edge in self.edges if edge.feeder == name]

    def feeding(self, name: str) -> List[Edge]:
        """What feeds a hopper."""
        return [edge for edge in self.edges if edge.taker == name]

    # -- circles -------------------------------------------------------------------------------

    def circles(self) -> List[List[str]]:
        """Hoppers in a circle, where a file could go round for ever: each circle once, from
        its first name. A hopper that feeds itself is a circle of one."""
        takers: Dict[str, List[str]] = {n.name: [] for n in self.nodes}
        for edge in self.edges:
            if edge.taker not in takers[edge.feeder]:
                takers[edge.feeder].append(edge.taker)
        found: List[List[str]] = []

        def walk(start: str, path: List[str]) -> None:
            for name in takers[path[-1]]:
                if name == start:
                    found.append(list(path))
                elif name > start and name not in path:     # a circle is found from its first name
                    walk(start, path + [name])
        for name in sorted(takers):
            walk(name, [name])
        return found

    # -- lanes -----------------------------------------------------------------------------------

    def lines(self) -> List[Line]:
        """The graph as lines between hoppers and folders. A folder files are set aside into
        is on it only when a hopper watches it. A splitter's output isn't when it's the
        stack's own folder, which nobody named and other splitters share: its lines go
        straight to the folders it fills."""
        found: List[Line] = []
        unseen = {path for path, folder in self.folders.items()
                  if folder.holds and (chain(path) or ("", ""))[1] is None}
        for n in self.nodes:
            me = hopper_id(n.name)
            if n.input:
                found.append((folder_id(n.input), me, "in"))
            if n.output and tidy(n.output) in unseen:
                found += [(me, folder_id(inner), "out") for inner in self.folders[tidy(n.output)].holds
                          if reach(n, inner)]
            elif n.output:
                found.append((me, folder_id(n.output), "out"))
            if n.unprocessed and self.folders[tidy(n.unprocessed)].watched_by:
                found.append((me, folder_id(n.unprocessed), "aside"))
        for folder in self.folders.values():
            if folder.path not in unseen:
                found += [(folder_id(folder.path), folder_id(inner), "inside") for inner in folder.holds]
        return found

    def lanes(self) -> List[Lane]:
        """The stack's pipelines: hoppers joined by folders, side by side with the ones they
        have nothing to do with."""
        lines = self.lines()
        links: Dict[str, Set[str]] = {hopper_id(n.name): set() for n in self.nodes}
        for a, b, _kind in lines:
            links.setdefault(a, set()).add(b)
            links.setdefault(b, set()).add(a)
        found: List[Lane] = []
        seen: Set[str] = set()
        for start in sorted(hopper_id(n.name) for n in self.nodes):
            if start in seen:
                continue
            part, todo = set(), [start]
            while todo:
                one = todo.pop()
                if one not in part:
                    part.add(one)
                    todo.extend(links[one] - part)
            seen |= part
            mine = [line for line in lines if line[0] in part]
            depth = _depths(part, mine)
            in_order = sorted(part, key=lambda one: (depth[one], one.split(":", 1)[1]))
            found.append(Lane([one.split(":", 1)[1] for one in in_order if one.startswith("hopper:")],
                              [one.split(":", 1)[1] for one in in_order if one.startswith("folder:")],
                              depth, mine))
        return found


def hopper_id(name: str) -> str:
    return "hopper:" + name


def folder_id(path: str) -> str:
    return "folder:" + tidy(path)


def tidy(path: str) -> str:
    """A path as it's compared: without a trailing slash."""
    return str(PurePosixPath(path))


def reach(feeder: Node, path: Optional[str]) -> Optional[str]:
    """If a hopper can put files in this folder: the folder inside its output ("" for the
    output itself). None if it can't."""
    if not path or not feeder.output:
        return None
    try:
        inside = PurePosixPath(path).relative_to(PurePosixPath(feeder.output)).as_posix()
    except ValueError:
        return None
    if inside == ".":
        return ""
    runs = feeder.process
    if runs is None or runs.source.kind == contract.STANDARD:
        return inside if move.reaches(runs.arguments if runs else (), inside) else None
    return inside


def _depths(part: Set[str], lines: List[Line]) -> Dict[str, int]:
    """Each one's column: the longest way to it from where the lane starts. A line that
    closes a circle is left out (``circles`` says so)."""
    out: Dict[str, List[str]] = {one: [] for one in part}
    into: Dict[str, int] = {one: 0 for one in part}
    for a, b, _kind in lines:
        out[a].append(b)
        into[b] += 1
    closing: Set[Tuple[str, str]] = set()
    state: Dict[str, int] = {}

    def walk(one: str) -> None:
        state[one] = 1
        for following in sorted(out[one]):
            if state.get(following) == 1:
                closing.add((one, following))
            elif following not in state:
                walk(following)
        state[one] = 2
    for one in sorted(part, key=lambda one: (into[one] != 0, one)):
        if one not in state:
            walk(one)
    waits = {one: 0 for one in part}
    for a in part:
        for b in out[a]:
            waits[b] += (a, b) not in closing
    depth = {one: 0 for one in part}
    ready = sorted(one for one in part if waits[one] == 0)
    while ready:
        one = ready.pop(0)
        for following in sorted(out[one]):
            if (one, following) in closing:
                continue
            depth[following] = max(depth[following], depth[one] + 1)
            waits[following] -= 1
            if waits[following] == 0:
                ready.append(following)
    return depth
