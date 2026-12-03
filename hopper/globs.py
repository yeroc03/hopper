"""Globs: how hopper matches a file's path against a pattern, everywhere.

The built-ins ``delete`` and ``cleanup`` and the library's ``move`` (which
has its own copy of these two functions, so it runs without hopper: a test
keeps them the same) all take globs to say which files they act on. They
match with pathlib's own rule (``PurePath.full_match``, Python 3.13), against
the file's path inside the job, with case ignored:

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

from pathlib import PurePosixPath
from typing import Optional, Sequence


def match(rel: str, pattern: str) -> bool:
    """Whether a relative path (with /) matches one glob: pathlib's full_match, case
    ignored, with a pattern that doesn't start with / allowed to start in any folder."""
    if not pattern.strip("/"):
        return False                        # "" and "/" name nothing
    anchored = pattern if pattern.startswith("/") else "/**/" + pattern
    return PurePosixPath("/" + rel).full_match(anchored, case_sensitive=False)


def matching(rel: str, patterns: Sequence[str]) -> Optional[str]:
    """The first of the globs that a path matches, or None."""
    for pattern in patterns:
        if match(rel, pattern):
            return pattern
    return None
