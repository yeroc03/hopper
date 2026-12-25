"""graph: a .stack opened, its hoppers and folders as a graph: to ask things of, to change, to save.

It's a networkx MultiDiGraph. Hoppers and folders are its nodes, and every line joins one of each:

    folder ──▶ hopper                   the hopper watches it
    hopper ──▶ folder   output          files go there
    hopper ──▶ folder   unprocessed     and there the ones it couldn't place

A hopper's node (#movies) has its item from the .stack, without the three folders: those are its lines.
A folder's node goes by its real path, variables filled in, so two ways to write one folder are one node;
it has the path as it's ``written``. Two lines can join the same two nodes, hence a Multi graph.

``to_graph`` opens a design in two steps:

1. Each hopper by itself: its node, its folders, its lines. Hoppers with a folder in common are joined
   by that alone. A folder left to hopper is there too, its line marked ``default``.
2. A splitter's: a hopper whose input is inside another's output is fed by that one. move says where it
   puts files, so it has to have a rule that reaches the folder, and the line has those rules' globs
   (``files``). What any other processor does with its output can't be known, so it's taken to.
   Outputs are looked up by the folders above each input, so it's one pass, not each hopper by each other.

``to_design`` is the way back, and gives the same .stack. A hopper has one output: of the lines step 2
gave a splitter, the rest are inside it.

This is the one part of the library that needs networkx (``pip install networkx``), and hopper itself uses
none of it: its image goes without. Paths are compared as text and never looked up.
"""
from __future__ import annotations

import json
from pathlib import PurePosixPath
from typing import Any, Dict, List, Mapping, Optional, Tuple

import networkx as nx

from . import contract, folders
from .design import Design, fill, known_values
from .move import Routes

OUTPUT, UNPROCESSED = "output", "unprocessed"       # a hopper's two exits
EXITS = {OUTPUT: folders.OUTPUT, UNPROCESSED: folders.UNPROCESSED}      # and the folder each has by default
Graph = nx.MultiDiGraph


def hopper_id(name: str) -> str:
    return f"#{name}"


# -- opening and saving --------------------------------------------------------------------------

def to_graph(design: Design, values: Mapping[str, str] = {}) -> Graph:
    """A design, opened. values are an env file's; a variable that has none keeps its name."""
    known = known_values(design, values)
    found = Graph(stack=design.name, variables=dict(design.variables))
    for item in design.hoppers:
        _add_hopper(found, item, known)
    for folder in design.unattached_folders:
        _folder(found, folder, folder, known)
    _fan_out(found, known)
    return found


def _add_hopper(found: Graph, item: Mapping[str, Any], known: Mapping[str, Optional[str]]) -> None:
    me, watched = hopper_id(item["name"]), item.get("input")
    found.add_node(me, kind="hopper", hopper={key: value for key, value in item.items() if key not in ("input", *EXITS)})
    if watched:
        found.add_edge(_folder(found, watched, None, known), me, **_own_words(found, watched, None, known))
    for exit, default in EXITS.items():
        said = item.get(exit)
        if said or watched:                             # with neither, there's no telling where it is
            folder = _folder(found, said or default, watched, known)
            found.add_edge(me, folder, exit=exit, **(_own_words(found, said, watched, known) if said else {"default": True}))


def _folder(found: Graph, written: str, watched: Optional[str], known: Mapping[str, Optional[str]]) -> str:
    """The node of a folder a hopper writes like this, beside the one it watches."""
    real = _real(written, watched, known)
    if real not in found:
        said = folders.beside(watched, written) if watched else written
        found.add_node(real, kind="folder", written=said if folders.is_absolute(said) else real)
    return real


def _real(written: str, watched: Optional[str], known: Mapping[str, Optional[str]]) -> str:
    written = fill(written, known)
    return str(PurePosixPath(folders.beside(fill(watched, known), written) if watched else written))


def _own_words(found: Graph, written: str, watched: Optional[str], known: Mapping[str, Optional[str]]) -> Dict[str, str]:
    """How this hopper writes the folder, when that's not how the node does (sorted, beside its input)."""
    return {} if found.nodes[_real(written, watched, known)]["written"] == written else {"written": written}


def _fan_out(found: Graph, known: Mapping[str, Optional[str]]) -> None:
    """Step 2: a line from each splitter to every watched folder inside its output that it can reach."""
    filled = {folder: filling(found, folder) for folder, at in found.nodes(data=True) if at["kind"] == "folder"}
    splitters: Dict[str, Tuple[Optional[Routes], Dict[str, str]]] = {}
    for folder in filled:
        if not watching(found, folder):
            continue
        for outer in map(str, PurePosixPath(folder).parents):
            for name in filled.get(outer, ()):
                if name not in splitters:               # its rules are read once, however many it feeds
                    splitters[name] = _routes(found.nodes[hopper_id(name)]["hopper"], known)
                routes, by_name = splitters[name]
                if routes is None:
                    found.add_edge(hopper_id(name), folder, exit=OUTPUT)
                elif rules := routes.into(str(PurePosixPath(folder).relative_to(outer))):
                    files = dict.fromkeys(by_name.get(glob, glob) for rule in rules for glob in rule.globs or ["*"])
                    found.add_edge(hopper_id(name), folder, exit=OUTPUT, files=list(files))


def _routes(item: Mapping[str, Any], known: Mapping[str, Optional[str]]) -> Tuple[Optional[Routes], Dict[str, str]]:
    """Where hopper's own move puts files (None for another processor, which nobody can tell), and its
    arguments as they're written, by what they are with their variables filled in."""
    command = _command(item.get("process"))
    if command.source.kind != contract.STANDARD:
        return None, {}
    return Routes(fill(list(command.arguments), known)), {fill(word, known): word for word in command.arguments}


def _command(said: Optional[Mapping[str, Any]]) -> contract.Command:
    """A process of a .stack, as hopper reads it. Without one, hopper runs move."""
    said = said or {"kind": contract.STANDARD, "name": contract.MOVE}
    arguments = said.get("arguments", [])
    if said["kind"] == contract.STANDARD:
        return contract.process_command([said["name"], *arguments])
    where = contract.split_address(said["location"]) if said["kind"] == contract.GIT else (said["location"],)
    return contract.Command(contract.Source(said["kind"], *where), tuple(arguments))


def to_design(found: Graph) -> Design:
    """The design a graph is."""
    def written(folder: str, line: Mapping[str, Any]) -> str:
        return line.get("written") or found.nodes[folder]["written"]
    hoppers = []
    for me in (node for node, at in found.nodes(data=True) if at["kind"] == "hopper"):
        item = dict(found.nodes[me]["hopper"])
        for folder, _, line in found.in_edges(me, data=True):
            item["input"] = written(folder, line)
        for exit in EXITS:
            folder = exit_of(found, item["name"], exit)
            line = next((line for line in found.get_edge_data(me, folder, default={}).values() if line["exit"] == exit), {"default": True})
            if not line.get("default"):
                item[exit] = written(folder, line)
        hoppers.append(item)
    alone = tuple(found.nodes[node]["written"] for node in nx.isolates(found) if found.nodes[node]["kind"] == "folder")
    return Design(found.graph["stack"], tuple(hoppers), dict(found.graph["variables"]), alone)


# -- asking ----------------------------------------------------------------------------------------

def hoppers(found: Graph) -> List[str]:
    """The names of the hoppers in it."""
    return [at["hopper"]["name"] for _, at in found.nodes(data=True) if at["kind"] == "hopper"]


def runs(found: Graph, name: str) -> contract.Command:
    """What a hopper runs, and its arguments, as hopper reads them. Variables stay by name."""
    return _command(found.nodes[hopper_id(name)]["hopper"].get("process"))


def input_of(found: Graph, name: str) -> Optional[str]:
    """The folder a hopper watches."""
    return next(iter(found.predecessors(hopper_id(name))), None)


def exit_of(found: Graph, name: str, exit: str) -> Optional[str]:
    """The folder that is a hopper's output or its unprocessed folder."""
    return next(iter(_out_of(found, name, exit)), None)


def filled_by(found: Graph, name: str) -> List[str]:
    """Every folder a hopper puts what it made in: its output first, then, for a splitter, each one in it
    that another watches."""
    return _out_of(found, name, OUTPUT)


def _out_of(found: Graph, name: str, exit: str) -> List[str]:
    """The one they're all in comes first."""
    lines = [folder for _, folder, line in found.out_edges(hopper_id(name), data=True) if line["exit"] == exit]
    return sorted(lines, key=lambda folder: len(PurePosixPath(folder).parts))


def watching(found: Graph, folder: str) -> List[str]:
    """The hoppers that watch a folder."""
    return [name.removeprefix("#") for name in found.successors(folder)]


def filling(found: Graph, folder: str) -> List[str]:
    """The hoppers that put what they made in a folder: it's their output, or inside it."""
    return _into(found, folder, OUTPUT)


def setting_aside(found: Graph, folder: str) -> List[str]:
    """The hoppers that put what they couldn't place in a folder."""
    return _into(found, folder, UNPROCESSED)


def _into(found: Graph, folder: str, exit: str) -> List[str]:
    return [name.removeprefix("#") for name, _, line in found.in_edges(folder, data=True) if line["exit"] == exit]


def feeds(found: Graph) -> nx.DiGraph:
    """Which hopper feeds which, by name, the folders between them left out."""
    joined = nx.DiGraph()
    joined.add_nodes_from(hoppers(found))
    for name in hoppers(found):
        joined.add_edges_from((name, taker) for folder in found.successors(hopper_id(name)) for taker in watching(found, folder))
    return joined


def circles(found: Graph) -> List[List[str]]:
    """Hoppers in a circle, where a file could go round for ever: each circle once, from its
    first name. A hopper that feeds itself is a circle of one."""
    def from_the_first(circle: List[str]) -> List[str]:
        names = [found.nodes[node]["hopper"]["name"] for node in circle if found.nodes[node]["kind"] == "hopper"]
        start = names.index(min(names))
        return names[start:] + names[:start]
    return sorted(map(from_the_first, nx.simple_cycles(nx.DiGraph(found))))


def pipelines(found: Graph) -> List[List[str]]:
    """The hoppers that have to do with one another, however far, a list for each set. A folder of
    rejects that nobody watches joins nothing, and nor does the one that holds every splitter's folders."""
    joined = nx.Graph()
    joined.add_nodes_from(hoppers(found))
    for folder in (node for node, at in found.nodes(data=True) if at["kind"] == "folder"):
        if (folders.chain(folder) or ("", ""))[1] is None:
            continue
        watchers = watching(found, folder)
        joining = watchers + filling(found, folder) + (setting_aside(found, folder) if watchers else [])
        joined.add_edges_from((name, (folder,)) for name in joining)
    part_of = {node: number for number, part in enumerate(nx.connected_components(joined)) for node in part}
    parts: Dict[int, List[str]] = {}
    for name in hoppers(found):
        parts.setdefault(part_of[name], []).append(name)
    return list(parts.values())


# -- a .graph's text -------------------------------------------------------------------------------

def write(found: Graph) -> str:
    """The text of a .graph, for a person to look at or another program to draw: networkx's own form
    (node_link_data), each hopper, node and line on a line of its own, and the hoppers in an array."""
    data = nx.node_link_data(found, edges="edges")
    whole = {**data["graph"], "hoppers": [node.pop("hopper") for node in map(dict, data["nodes"]) if "hopper" in node]}
    nodes = [{"id": node["id"], **{key: value for key, value in node.items() if key not in ("id", "hopper")}} for node in data["nodes"]]
    edges = [{"source": edge["source"], "target": edge["target"], **edge} for edge in data["edges"]]

    def one(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)

    def rows(values: List[Any], indent: str) -> str:
        return "[" + ",".join(f"\n{indent}  {one(value)}" for value in values) + (f"\n{indent}]" if values else "]")
    return f"""\
{{
  "directed": true,
  "multigraph": true,
  "graph": {{
    "stack": {one(whole["stack"])},
    "variables": {one(whole["variables"])},
    "hoppers": {rows(whole["hoppers"], "    ")}
  }},
  "nodes": {rows(nodes, "  ")},
  "edges": {rows(edges, "  ")}
}}
"""
