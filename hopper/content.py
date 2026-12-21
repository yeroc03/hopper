"""Content: telling files apart by what's in them, without reading them twice.

Two ways to say what a file holds:

- its **sha256**: every byte. The same sha256 is the same file, and nothing
  else is ever taken as proof of that;
- its **fingerprint**: the sha256 of its first and last MiB, a few
  milliseconds whatever the size. A different one is a different file; the same
  one proves nothing, and is only used to notice that a file has changed.
  Of a file of 2 MiB or less it's every byte, so it's the sha256 too.

**A file carries its hash.** Once hopper has read all of a file, the sha256 is
kept in an extended attribute of the file itself (``user.hopper.sha256``),
where it moves with it from hopper to hopper and outlives any database. With
it are the file's size, modification time and fingerprint as they were, and
``known`` believes the hash only while all three still fit: a tag rewritten in
a song's padding keeps the size, and some programs put the time back, but the
ends of the file show it.

A hash saves work and is never needed: a filesystem without attributes, a
file hopper may not write to, a damaged mark, all just mean reading the file.
Nothing here knows about jobs or the database, or decides when to hash
(``HOPPER_HASH``: ``stager``, ``publisher``, ``hasher``).
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import time
from pathlib import Path
from typing import Callable, Optional, Tuple

from . import fsops

ATTRIBUTE = "user.hopper.sha256"
ENDS = 1 << 20                  # how much of each end the fingerprint reads
CHUNK = 1 << 20
SHA256 = re.compile(r"[0-9a-f]{64}")

Beat = Optional[Callable[[], None]]
Tape = Tuple[int, int]          # a file's size and its modification time


def is_small(size: int) -> bool:
    """So small that its fingerprint is its sha256."""
    return size <= 2 * ENDS


def fingerprint(path: Path) -> str:
    """The sha256 of a file's first and last MiB; of all of it, when there's no more than that."""
    found = hashlib.sha256()
    with open(path, "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        if is_small(size):
            found.update(fh.read())
        else:
            found.update(fh.read(ENDS))
            fh.seek(-ENDS, os.SEEK_END)
            found.update(fh.read(ENDS))
    return found.hexdigest()


# -- the hash a file carries -------------------------------------------------------------------

def known(path: Path) -> Optional[str]:
    """A file's sha256, if it can be told without reading all of it: it carries one that still
    fits it, or it's small. None otherwise."""
    try:
        st = os.stat(path)
        if is_small(st.st_size):
            return fingerprint(path)
        said = os.getxattr(path, ATTRIBUTE).decode("ascii").split(" ")
        if len(said) != 4 or not SHA256.fullmatch(said[0]) \
                or said[1:3] != [str(st.st_size), str(st.st_mtime_ns)]:
            return None
        return said[0] if said[3] == fingerprint(path) else None
    except (OSError, ValueError):
        return None


def mark(path: Path, sha256: str, ends: Optional[str] = None, was: Optional[Tape] = None) -> bool:
    """Have a file carry its hash. False if it can't (or needn't: it's small). ends: its
    fingerprint, if it's known already. was: its size and time when it was read, which
    is what the hash is of: a file that has changed since then carries one that doesn't fit it."""
    try:
        size, mtime_ns = was or _tape(os.stat(path))
        if is_small(size):
            return False
        value = f"{sha256} {size} {mtime_ns} {ends or fingerprint(path)}"
        os.setxattr(path, ATTRIBUTE, value.encode("ascii"))
        return True
    except OSError:
        return False


def unchanged(path: Path, size: int, mtime_ns: int, ends: Optional[str]) -> bool:
    """Whether a file is still what it was: its size and time, and its first and last MiB."""
    try:
        st = os.stat(path)
        return (st.st_size, st.st_mtime_ns) == (size, mtime_ns) and ends is not None and fingerprint(path) == ends
    except OSError:
        return False


# -- reading a whole file ------------------------------------------------------------------------

class Reading:
    """A file being hashed, a slice at a time, so a long one can be fitted between other
    work. The file is held open: deleted meanwhile, it can still be read to its end."""

    def __init__(self, path: Path):
        self.path = path
        self.fh = open(path, "rb")
        self.was = _tape(os.fstat(self.fh.fileno()))        # as it is while it's read
        self.hash = hashlib.sha256()
        self.done = False

    def step(self, most: int = 0, seconds: float = 0, beat: Beat = None) -> bool:
        """Read on: at most this many bytes, for at most this long (0: to the end). True once
        the end is reached."""
        until = time.monotonic() + seconds if seconds else None
        read = 0
        while not self.done and (not most or read < most) and (until is None or time.monotonic() < until):
            data = self.fh.read(CHUNK)
            if beat is not None:
                beat()
            if data:
                self.hash.update(data)
                read += len(data)
            else:
                self.done = True
        return self.done

    def digest(self) -> Optional[str]:
        """The sha256, once it's done. None if the file changed while it was read. Closes it."""
        unchanged = self.done and _tape(os.fstat(self.fh.fileno())) == self.was
        self.close()
        return self.hash.hexdigest() if unchanged else None

    def close(self) -> None:
        self.fh.close()


def _tape(st: os.stat_result) -> Tape:
    return st.st_size, st.st_mtime_ns


def sha256(path: Path, beat: Beat = None) -> Optional[str]:
    """A file's sha256, by reading all of it; the file carries it from then on. None if it
    changed meanwhile."""
    reading = Reading(path)
    try:
        reading.step(beat=beat)
        found = reading.digest()
    finally:
        reading.close()
    if found:
        mark(path, found, was=reading.was)
    return found


def copy(src: Path, dst: Path, beat: Beat = None) -> str:
    """A real copy (shutil.copy2: the times, the permissions, the attributes), hashed as it's
    read. Returns the sha256 of what was copied."""
    found = hashlib.sha256()
    with open(src, "rb") as reads, open(dst, "wb") as writes:
        while data := reads.read(CHUNK):
            found.update(data)
            writes.write(data)
            if beat is not None:
                beat()
    shutil.copystat(src, dst)
    return found.hexdigest()


def stage(src: Path, dst: Path, mode: str, keep: bool = True, beat: Beat = None) -> Tuple[bool, Optional[str]]:
    """fsops.stage, hashing a copy that has to be a real one (it's read in full anyway).
    Returns whether it was, and its sha256 if so."""
    found = []
    _inode, copied = fsops.stage(src, dst, mode, copy=(lambda a, b: found.append(copy(a, b, beat)))
                                 if keep else shutil.copy2)
    return copied, found[0] if found else None


def compare(a: Path, b: Path, beat: Beat = None, keep: bool = True) -> bool:
    """Whether two files hold the same bytes.

    Sizes first, so most answers are instant. Then the hashes they carry; one that carries
    none is read to its end, even once they're seen to differ, and carries its hash the
    next time (keep=False: the bytes are compared instead, up to the first difference).
    beat is called as they're read: two big files take minutes."""
    try:
        if os.stat(a).st_size != os.stat(b).st_size:
            return False
        if not keep:
            return fsops.same_content(a, b, beat=beat)
        one = known(a) or sha256(a, beat)
        other = known(b) or sha256(b, beat)
        return one is not None and one == other
    except OSError:
        return False
