"""A job folder: building it, reading what the script did in it, and placing files.

A job folder looks like this while its script runs::

    <workspace>/movies-0017/
        input/        copies of the job's files, laid out as in the input folder
        output/       empty at first: the script moves what it finished here
        tmp/          the script's scratch space (its TMPDIR); thrown away with the job
        .control/     hopper's: .control/processor/, a copy of the processor's folder
        .progress     the script's, if it likes: its last line shows as progress
        .reasons      the script's, if it likes: why it left a file (path, a tab, why)

The copies in input/ are reflinks: they share the originals' blocks, so they
cost no space and the originals in the input folder are never touched.

Afterwards hopper reads the folder by inode. Each copy keeps its inode when
the script (or a tool container it runs) moves or renames it within the job
folder, so hopper can tell, for every input file:

- its copy is somewhere in output/: the script finished it, under that name;
- its copy is still in the job folder, but not in output/: a leftover;
- its copy is gone: the script consumed it (made something new from it,
  like an encode, and deleted the source);

and every file in output/ that isn't a copy of an input is an extra (new
artwork, an encode).

Nothing here knows about the database: ``publisher`` decides with these.
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from . import content, fsops, scripts

INPUT = "input"
OUTPUT = "output"
TMP = "tmp"
CONTROL = ".control"
PROGRESS = ".progress"
REASONS = ".reasons"
BUILDING = ".unprocessed"      # leftovers gather here before moving to the unprocessed folder
HOPPERS_OWN = {CONTROL, PROGRESS, REASONS, BUILDING}


@dataclass(frozen=True)
class Folder:
    root: Path

    @property
    def input(self) -> Path:
        return self.root / INPUT

    @property
    def output(self) -> Path:
        return self.root / OUTPUT

    @property
    def tmp(self) -> Path:
        return self.root / TMP

    @property
    def control(self) -> Path:
        return self.root / CONTROL

    @property
    def processor(self) -> Path:
        """The job's own copy of its processor's folder."""
        return self.control / "processor"

    @property
    def reasons(self) -> Path:
        return self.root / REASONS

    @property
    def progress(self) -> Path:
        return self.root / PROGRESS

    @property
    def building(self) -> Path:
        return self.root / BUILDING

    def create(self) -> None:
        for path in (self.input, self.output, self.tmp, self.control):
            path.mkdir(parents=True, exist_ok=True)

    def remove(self) -> None:
        fsops.remove_tree(self.root)

    def read_progress(self) -> Optional[str]:
        """The last line the script wrote to .progress, if any."""
        try:
            with open(self.progress, "rb") as fh:
                fh.seek(0, os.SEEK_END)
                fh.seek(max(0, fh.tell() - 1024))
                lines = fh.read().decode("utf-8", "replace").splitlines()
        except OSError:
            return None
        lines = [ln.strip() for ln in lines if ln.strip()]
        return lines[-1][:200] if lines else None

    def read_reasons(self) -> Dict[str, str]:
        """What the script wrote to .reasons: path (relative to input/) -> why it left it.
        One line per file, the path and the reason separated by a tab, escaped as in CHANGES."""
        try:
            text = self.reasons.read_text(errors="replace")
        except OSError:
            return {}
        found: Dict[str, str] = {}
        for line in text.splitlines():
            path, tab, why = line.partition("\t")
            if tab and path.strip() and why.strip():
                found[unescape(path.strip())] = unescape(why.strip())[:300]
        return found


def escape(text: str) -> str:
    """A name fit for one tab-separated field: backslash, tab and newline written as \\\\, \\t, \\n
    (CHANGES files, dry-run reports, .reasons)."""
    return text.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n")


def unescape(text: str) -> str:
    """The reverse of a CHANGES field's escaping: \\t, \\n, \\\\ back to a tab, a newline, \\."""
    out, i = [], 0
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text):
            out.append({"t": "\t", "n": "\n", "\\": "\\"}.get(text[i + 1], text[i:i + 2]))
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


# -- reading what the script did -------------------------------------------------------------

Ident = Tuple[Optional[int], Optional[int]]      # (inode, generation)


@dataclass
class Trace:
    """Where every file in a job folder is, by inode and generation.

    The generation tells a moved copy from a new file that was given a
    recycled inode number (ext4 hands a deleted file's number to the next
    new one at once).
    """
    where: Dict[int, List[Tuple[str, Optional[int]]]] = field(default_factory=dict)
    output: Dict[str, Ident] = field(default_factory=dict)      # path in output/ -> identity

    def copies(self, ident: Ident, in_output: bool) -> List[str]:
        """Paths (relative to the job folder) holding this file, in output/ or outside it."""
        inode, gen = ident
        if inode is None:
            return []
        prefix = OUTPUT + "/"
        return [p for p, g in self.where.get(inode, [])
                if p.startswith(prefix) == in_output and _same_gen(gen, g)]


def _same_gen(a: Optional[int], b: Optional[int]) -> bool:
    return a is None or b is None or a == b


def same_identity(a: Ident, b: Ident) -> bool:
    """One file: the same inode, and the same generation where both are known."""
    return a[0] is not None and a[0] == b[0] and _same_gen(a[1], b[1])


def identity(path: Path) -> Ident:
    try:
        inode = path.lstat().st_ino
    except OSError:
        return None, None
    return inode, fsops.generation(path)


def trace(folder: Folder) -> Trace:
    t = Trace()
    for rel, st in fsops.files_under(folder.root):
        if rel.split("/", 1)[0] in HOPPERS_OWN:
            continue
        gen = fsops.generation(folder.root / rel)
        t.where.setdefault(st.st_ino, []).append((rel, gen))
        if rel.startswith(OUTPUT + "/"):
            t.output[rel[len(OUTPUT) + 1:]] = (st.st_ino, gen)
    return t


PROCESSED = "processed"
LEFTOVER = "leftover"
CONSUMED = "consumed"


def classify(staged: Ident, t: Trace) -> Tuple[str, Optional[str]]:
    """What became of one input: (PROCESSED, its path in output/), (LEFTOVER, its path in the
    job folder) or (CONSUMED, None)."""
    out = t.copies(staged, in_output=True)
    if out:
        return PROCESSED, out[0][len(OUTPUT) + 1:]
    rest = t.copies(staged, in_output=False)
    if rest:
        return LEFTOVER, rest[0]
    return CONSUMED, None


def extras(staged: Iterable[Ident], t: Trace) -> List[str]:
    """Files in output/ that aren't copies of an input, by their path in output/."""
    inputs = [s for s in staged if s[0] is not None]
    return sorted(p for p, (ino, gen) in t.output.items()
                  if not any(ino == i and _same_gen(gen, g) for i, g in inputs))


# -- placing files ----------------------------------------------------------------------------

PLACED = "placed"
DUPLICATE = "duplicate"
CLASH = "clash"
UNCHANGED = "unchanged"


def obstacle(root: Path, rel: str, names: Optional[fsops.CaseIndex] = None) -> Optional[str]:
    """Why root/rel can't take a new file without a clash, apart from an existing file there.
    names: the index of root's folders to use (one per job), else each is listed afresh."""
    dst = root / rel
    blocker = fsops.blocked_by_file(dst, root)
    if blocker is not None:
        return f"{blocker.relative_to(root)} is a file where a folder is needed"
    names = names if names is not None else fsops.CaseIndex()
    current = root
    for part in Path(rel).parts:
        current = current / part
        twin = names.twin(current)
        if twin is not None:
            return f"{twin.relative_to(root)} differs from {current.relative_to(root)} only in case"
    if dst.is_dir():
        return "a folder has that name"
    return None


Stamp = Tuple[int, int, int]           # a file's inode, size and mtime: is it still the same?
Compared = Dict[str, Tuple[Stamp, bool]]


def _stamp(path: Path) -> Optional[Stamp]:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_ino, st.st_size, st.st_mtime_ns


def compare_taken(output: Path, root: Path, rels: Iterable[str],
                  beat: Optional[Callable[[], None]] = None, keep: bool = False) -> Compared:
    """Compare first, place after: for each name in rels already taken in root by a
    regular file, whether the job's file (output/rel) holds the same bytes.

    Two big files take minutes to compare. Done before anything is placed, the
    placing itself is a quick run of renames, so whatever reads the output folder
    (another hopper) sees a job's files arrive close together. Each answer is
    kept with the taken file's stamp; place() uses it only if that file is still
    the same one, and compares again otherwise. beat is called as the bytes are
    read, so the hopper's heartbeat goes on meanwhile. keep: by their hashes, and
    both files carry theirs from here on (``content.compare``), so the next time
    there's nothing to read.
    """
    found: Compared = {}
    for rel in rels:
        dst = root / rel
        stamp = _stamp(dst)
        if stamp is None or not os.path.isfile(dst) or os.path.islink(dst):
            continue
        same, mine, theirs = content.compare(output / rel, dst, beat, keep)
        for path, sha256 in ((output / rel, mine), (dst, theirs)):
            if sha256 and content.known(path) is None:
                content.mark(path, sha256)
        found[rel] = (stamp, same)
        if beat is not None:
            beat()                      # many small ones take a while too
    return found


def place(src: Path, root: Path, rel: str, compared: Optional[Compared] = None,
          names: Optional[fsops.CaseIndex] = None) -> Tuple[str, Optional[str]]:
    """Move src to root/rel without overwriting anything.

    Returns (PLACED, None), (DUPLICATE, None) when an identical file is
    already there (src is left where it is), or (CLASH, why). compared: the
    answers of compare_taken, used while still true. names: the job's index of
    root's folders (``fsops.CaseIndex``), kept up to date here.
    """
    why = obstacle(root, rel, names)
    if why:
        return CLASH, why
    dst = root / rel
    try:
        fsops.publish(src, dst)
        if names is not None:
            names.add(dst, root)
        return PLACED, None
    except FileExistsError:
        known = (compared or {}).get(rel)
        if known is not None and known[0] == _stamp(dst):
            same = known[1]
        else:
            same = fsops.same_content(src, dst)
        if same:
            return DUPLICATE, None
        return CLASH, "a different file already has that name"


def preview(src: Path, root: Path, rel: str, itself: Optional[Path] = None,
            names: Optional[fsops.CaseIndex] = None) -> Tuple[str, Optional[str]]:
    """What place() would do, without doing it. itself: the file's own current place,
    for a dry run over the folder it would be placed in."""
    dst = root / rel
    if itself is not None and os.path.lexists(dst) and _same_file(dst, itself):
        return UNCHANGED, None
    why = obstacle(root, rel, names)
    if why:
        return CLASH, why
    if os.path.lexists(dst):
        if fsops.same_content(src, dst):
            return DUPLICATE, None
        return CLASH, "a different file already has that name"
    return PLACED, None


def _same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


# -- getting an input back, raw ---------------------------------------------------------------

RAW_COPY = "the job's copy"
FRESH = "a fresh copy of the original"
CHANGED_COPY = "the job's copy, changed by the script"


def raw_source(staged: Ident, size: int, mtime_ns: int, t: Trace, folder: Folder,
               original: Path, original_inode: int, include_output: bool
               ) -> Tuple[Optional[Path], str]:
    """Where to get an input back from, untouched: (path, how) or (None, why not).

    In order: the job's copy if the script left it as it was (moved or renamed
    is fine); else the original in the input folder, if it's still the same
    file; else the job's copy even though the script changed it; else nothing.
    """
    paths = t.copies(staged, in_output=False)
    if include_output:
        paths = t.copies(staged, in_output=True) + paths
    for rel in paths:
        st = (folder.root / rel).stat()
        if (st.st_size, st.st_mtime_ns) == (size, mtime_ns):
            return folder.root / rel, RAW_COPY
    try:
        if original.lstat().st_ino == original_inode:
            return original, FRESH
    except OSError:
        pass
    if paths:
        return folder.root / paths[0], CHANGED_COPY
    return None, "the original has left the input folder and the job's copy is gone"


def take(src: Path, how: str, dst: Path, staging: str) -> bool:
    """Put an input at dst: move the job's copy there, or copy the original afresh.
    True if that took a real copy rather than a reflink."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if how == FRESH:
        return fsops.stage(src, dst, staging)[1]
    os.rename(src, dst)
    return False


def snapshot(processor: Path, folder: Folder) -> Path:
    """The job's own copy of its processor's folder (helpers included): a new checkout
    or an edit mid-job changes nothing for a job already running."""
    folder.control.mkdir(parents=True, exist_ok=True)
    dst = folder.processor
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(processor.resolve(), dst, symlinks=True,
                    ignore=shutil.ignore_patterns(*scripts.NOT_CODE))
    return dst
