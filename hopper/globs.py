"""Globs: how hopper matches a file's path against a pattern, everywhere.

The built-ins ``delete`` and ``cleanup`` and the library's ``move`` (which
has its own copy of these two functions, so it runs without hopper: a test
keeps them the same) all take globs to say which files they act on. They
match the way pathlib does (``PurePath.full_match``), against the file's
path inside the job, with case ignored:

    *.jpg          a name, at any depth: a.jpg, Album/CD1/a.JPG
    CD1/*.jpg      a folder and a name, at any depth: Album/CD1/a.jpg
    /*.jpg         a leading / anchors at the top: a.jpg, but not Album/a.jpg
    Sample/**      everything under any folder called Sample
    **/*.nfo       ** is any number of folders (the same as *.nfo here)

``*``, ``?`` and ``[...]`` never match across a ``/``: ``Album/*.jpg``
matches ``Album/a.jpg`` but not ``Album/CD1/a.jpg``. A ``**`` at the end
needs at least one more part: ``Sample/**`` matches the files inside a
Sample folder, not a file called Sample.
"""
from __future__ import annotations

import fnmatch
from typing import List, Optional, Sequence


def match(rel: str, pattern: str) -> bool:
    """Whether a relative path (with /) matches one glob."""
    parts = [p.lower() for p in pattern.split("/") if p]
    if not parts:
        return False
    if not pattern.startswith("/"):
        parts = ["**"] + parts              # not anchored: it may start in any folder
    return _match([n.lower() for n in rel.split("/") if n], parts)


def _match(names: List[str], parts: List[str]) -> bool:
    if not parts:
        return not names
    head, rest = parts[0], parts[1:]
    if head == "**":
        if not rest:                        # at the end: one or more parts
            return len(names) > 0
        return any(_match(names[i:], rest) for i in range(len(names) + 1))
    return bool(names) and fnmatch.fnmatchcase(names[0], head) and _match(names[1:], rest)


def matching(rel: str, patterns: Sequence[str]) -> Optional[str]:
    """The first of the globs that a path matches, or None."""
    for pattern in patterns:
        if match(rel, pattern):
            return pattern
    return None
