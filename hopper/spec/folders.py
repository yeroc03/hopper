"""folders: where a hopper's folders are.

A hopper watches one folder, and its other three sit beside it unless they're
given as absolute paths: files move by rename, so they have to be in the same
share. Beside /volume2/movies/_download that's

    /volume2/movies/processed          the output
    /volume2/movies/_unprocessed       what's set aside
    /volume2/movies/.hopper/movies     its workspace

**The folders between two hoppers** of a stack are nobody's to name, so the
spec does, after the one hopper that watches each:

    /volume2/movies/.hopperstack/<stack>/<hopper fed>

A hopper watches one folder and names are unique in a stack, so these never
collide, however many hoppers fill one. A splitter fills several: its output
is .hopperstack/<stack> itself, and its rules put files in the folders of the
hoppers it feeds. A hopper fed from one of these has its own folders beside
.hopperstack, not inside it.

Paths are text here, never looked up. One can begin with a compose variable
(${MOVIES:-/volume2/movies}/sorted), which counts as absolute.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Optional, Tuple

from .contract import Hopper

STACK_FOLDER = ".hopperstack"           # in each share: the folders between hoppers, by stack
WORKSPACE_FOLDER = ".hopper"            # in each share: hoppers' workspaces, by name

VOLUME = re.compile(r"volume\d+")       # a Synology's disks: the folders in one are its shares

OUTPUT = "processed"                    # what they're called when they aren't given
UNPROCESSED = "_unprocessed"


@dataclass(frozen=True)
class Folders:
    """A hopper's four folders, every one given."""
    input: str
    output: str
    unprocessed: str
    workspace: str


def resolve(hopper: Hopper) -> Folders:
    """A hopper's folders as it uses them: what isn't given filled in, a relative one
    placed beside the input."""
    return Folders(hopper.input,
                   beside(hopper.input, hopper.output or OUTPUT),
                   beside(hopper.input, hopper.unprocessed or UNPROCESSED),
                   beside(hopper.input, hopper.workspace or default_workspace(hopper.name)))


def default_workspace(name: str) -> str:
    return f"{WORKSPACE_FOLDER}/{name}"


def beside(watched: str, folder: str) -> str:
    """A hopper's folder, given the one it watches: an absolute path is itself, a relative
    one is in the watched folder's parent."""
    return folder if is_absolute(folder) else str(PurePosixPath(base(watched)) / folder)


def base(watched: str) -> str:
    """The folder a hopper's own folders are in: the watched folder's parent, or, for a
    folder between hoppers, the one that holds .hopperstack."""
    path = PurePosixPath(watched)
    if STACK_FOLDER in path.parts:
        return str(PurePosixPath(*path.parts[:path.parts.index(STACK_FOLDER)]))
    return str(path.parent)


def is_absolute(path: str) -> bool:
    return path.startswith(("/", "$"))


def share(path: str) -> Optional[str]:
    """The share a path is in, as far as a path can say: /volume2/movies on a Synology. Anywhere else
    there's no telling where a disk is mounted, so it's the first folder (/srv). None when even
    that can't be told: it begins with a variable."""
    if not path.startswith("/"):
        return None
    parts = [part for part in path.split("/") if part]
    return "/" + "/".join(parts[:2 if parts and VOLUME.fullmatch(parts[0]) else 1])


def chain_folder(where: str, stack: str, taker: Optional[str] = None) -> str:
    """The folder that feeds one of a stack's hoppers; without one, a splitter's output,
    which holds them. where: the folder .hopperstack is in (``base``)."""
    folder = PurePosixPath(where) / STACK_FOLDER / stack
    return str(folder / taker if taker else folder)


def chain(path: Optional[str]) -> Optional[Tuple[str, Optional[str]]]:
    """Whose folder a path in .hopperstack is: (stack, the hopper fed), the second None for
    a splitter's output. None for any other path."""
    parts = PurePosixPath(path).parts if path else ()
    after = parts[parts.index(STACK_FOLDER) + 1:] if STACK_FOLDER in parts else ()
    if not after:
        return None
    return after[0], after[1] if len(after) > 1 else None
