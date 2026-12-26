"""File operations: everything hopper does to files, in one place.

- walking an input folder (what counts as a file, what's skipped, what's still
  being written);
- staging: copying a file into a job folder as a reflink, which shares the
  original's blocks and costs no space, or as a real copy where the
  filesystem can't do reflinks;
- publishing: moving a finished file into place without ever overwriting
  anything, atomically, so a reader never sees half a file;
- comparing two files, and spotting names that differ only in case.

None of these know about jobs, hoppers or the database.
"""
from __future__ import annotations

import errno
import fcntl
import fnmatch
import os
import re
import shutil
import stat
import struct
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Set, Tuple

FICLONE = 0x40049409  # Linux ioctl: make dst a copy-on-write clone of src
# Linux ioctl: an inode's generation number, _IOR('v', 1, long)
FS_IOC_GETVERSION = (2 << 30) | (struct.calcsize("l") << 16) | (ord("v") << 8) | 1

# Never treated as files to process, wherever they appear: NAS and OS clutter.
SKIP_DIRS = {"@eaDir", "#recycle", "#snapshot", "lost+found"}
SKIP_FILES = {"Thumbs.db", "desktop.ini"}


class StagingError(Exception):
    """A file couldn't be copied into a job folder."""


@dataclass(frozen=True)
class Entry:
    """A regular file found in a folder."""
    path: str          # relative, with / separators
    inode: int
    size: int
    mtime_ns: int
    ctime_ns: Optional[int] = None


# -- walking -------------------------------------------------------------------------------

def is_hidden(name: str) -> bool:
    return name.startswith(".")


def is_temp(name: str, patterns: Iterable[str]) -> bool:
    """A file another program is still writing (Syncthing, a browser, a torrent client)."""
    return any(fnmatch.fnmatch(name, p) for p in patterns)


def walk(root: Path, temp_patterns: Iterable[str] = (),
         errors: Optional[List[str]] = None) -> Tuple[Dict[str, Entry], Dict[str, Entry]]:
    """The regular files under root, and the temp files, each by relative path.

    Hidden files and folders (names starting with a dot), NAS clutter and
    symbolic links are left out. Temp files are returned separately: they
    aren't files to process, but while they grow the folder isn't quiet.
    Folders that can't be read are listed in errors, if given.
    """
    files: Dict[str, Entry] = {}
    temps: Dict[str, Entry] = {}
    patterns = tuple(temp_patterns)

    def onerror(exc: OSError) -> None:
        if errors is not None:
            errors.append(f"{exc.filename}: {exc.strerror}")

    for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not is_hidden(d))
        base = Path(dirpath)
        for name in sorted(filenames):
            temp = is_temp(name, patterns)
            if not temp and (is_hidden(name) or name in SKIP_FILES):
                continue
            full = base / name
            try:
                st = full.lstat()
            except OSError as exc:
                if errors is not None and exc.errno != errno.ENOENT:
                    errors.append(f"{full}: {exc.strerror}")
                continue
            if not _is_regular(st.st_mode):
                continue
            rel = full.relative_to(root).as_posix()
            entry = Entry(rel, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
            (temps if temp else files)[rel] = entry
    return files, temps


def _is_regular(mode: int) -> bool:
    return stat.S_ISREG(mode)


def top_name(rel_path: str) -> str:
    """The first part of a relative path: the release folder, or the file itself."""
    return PurePosixPath(rel_path).parts[0]


def files_under(root: Path) -> Iterator[Tuple[str, os.stat_result]]:
    """Every regular file under root (hidden ones included), with its stat."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            full = Path(dirpath) / name
            try:
                st = full.lstat()
            except FileNotFoundError:
                continue
            if _is_regular(st.st_mode):
                yield full.relative_to(root).as_posix(), st


def generation(path: Path) -> Optional[int]:
    """The generation number of path's inode, or None where the filesystem has none.

    An inode number can be reused: delete a file and the next new one may get
    its number (ext4 does this at once). The generation changes each time,
    so inode and generation together name one file for as long as it exists.
    btrfs, ext4 and xfs all keep one.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        buf = fcntl.ioctl(fd, FS_IOC_GETVERSION, bytes(8))
        return struct.unpack("i", buf[:4])[0]      # the kernel writes an int
    except OSError:
        return None
    finally:
        os.close(fd)


# -- staging ---------------------------------------------------------------------------------

def reflink(src: Path, dst: Path) -> None:
    """Make dst a copy-on-write clone of src: instant, and no extra space."""
    with open(src, "rb") as s, open(dst, "xb") as d:
        fcntl.ioctl(d.fileno(), FICLONE, s.fileno())
    shutil.copystat(src, dst)


def stage(src: Path, dst: Path, mode: str,
          copy: Callable[[Path, Path], object] = shutil.copy2) -> Tuple[int, bool]:
    """Copy src to dst. Returns the copy's inode, and whether it had to be a real copy.

    mode is "reflink" (refuse a real copy), "reflink-or-copy" or "copy"; copy makes a real one.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    if mode == "copy":
        copy(src, dst)
        return dst.stat().st_ino, True
    try:
        reflink(src, dst)
        return dst.stat().st_ino, False
    except OSError as exc:
        dst.unlink(missing_ok=True)
        if mode == "reflink" or exc.errno in (errno.ENOENT, errno.ENOSPC, errno.EACCES):
            raise StagingError(f"can't copy {src} into the job folder: {exc.strerror}"
                               + (" (HOPPER_STAGING=reflink-or-copy allows real copies)"
                                  if mode == "reflink" else "")) from exc
        copy(src, dst)
        return dst.stat().st_ino, True


def can_reflink(folder: Path) -> bool:
    """Whether folder's filesystem can make reflinks (writes and removes two test files)."""
    folder.mkdir(parents=True, exist_ok=True)
    src, dst = folder / ".hopper-reflink-test", folder / ".hopper-reflink-test.copy"
    try:
        src.write_bytes(b"hopper")
        dst.unlink(missing_ok=True)
        reflink(src, dst)
        return True
    except OSError:
        return False
    finally:
        src.unlink(missing_ok=True)
        dst.unlink(missing_ok=True)


# -- publishing -----------------------------------------------------------------------------

def publish(src: Path, dst: Path) -> None:
    """Move src to dst, never replacing anything already at dst.

    A hard link then an unlink: the link either succeeds atomically or fails
    because dst exists, so there's no moment where a reader sees a partial
    file, and two publishers can't overwrite each other. The file keeps its
    inode. Raises FileExistsError if dst exists.
    """
    link(src, dst)
    if os.path.lexists(src):
        os.unlink(src)


def link(src: Path, dst: Path) -> None:
    """The first half of publish: the file is at dst as well, and src is still there for
    whoever wants to write down where it went before letting go of it. (On a filesystem
    without hard links it's moved, and src is gone.)"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dst)
    except FileExistsError:
        raise
    except OSError as exc:
        if exc.errno not in (errno.EPERM, errno.EXDEV, errno.ENOTSUP, errno.EOPNOTSUPP,
                             errno.EMLINK):
            raise
        # A filesystem without hard links: check, then rename. Not atomic
        # against another publisher, but still never overwrites knowingly.
        if os.path.lexists(dst):
            raise FileExistsError(errno.EEXIST, "exists", str(dst)) from None
        os.rename(src, dst)


def keep_twin(src: Path, dst: Path) -> None:
    """The same file at dst as well, with src always still there: a hard link, which costs no
    space, or on a filesystem without them a copy (under its name only once it's whole)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dst)
    except FileExistsError:
        raise
    except OSError:
        part = dst.with_name(f".{dst.name}.part")
        part.unlink(missing_ok=True)
        stage(src, part, "reflink-or-copy")
        os.rename(part, dst)


def move(src: Path, dst: Path) -> None:
    """Move src to dst, never replacing anything at dst: publish, or across mounts a copy
    (under a hidden name, so scans skip it) published in its place, then src deleted.
    Raises FileExistsError if dst exists."""
    try:
        publish(src, dst)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV or isinstance(exc, FileExistsError):
            raise
    tmp = dst.with_name(f".hopper-{dst.name}.tmp")
    shutil.copy2(src, tmp)
    try:
        publish(tmp, dst)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    src.unlink()


def same_content(a: Path, b: Path, chunk: int = 1 << 20,
                 beat: Optional[Callable[[], None]] = None) -> bool:
    """Whether two files hold the same bytes. Sizes first, so most answers are instant.
    beat, when given, is called after each chunk: two big files take minutes, and the
    hopper's heartbeat has to go on meanwhile."""
    try:
        if a.stat().st_size != b.stat().st_size:
            return False
        with open(a, "rb") as fa, open(b, "rb") as fb:
            while True:
                x, y = fa.read(chunk), fb.read(chunk)
                if beat is not None:
                    beat()
                if x != y:
                    return False
                if not x:
                    return True
    except OSError:
        return False


def case_twin(path: Path) -> Optional[Path]:
    """Another entry beside path whose name differs from it only in upper or lower case.

    Windows clients over SMB can't tell such names apart, so they count as a clash.
    """
    return CaseIndex().twin(path)


class CaseIndex:
    """The names in folders, case folded, each folder listed once: ``case_twin`` for many
    files going into one library (a job's worth), without listing a folder of thousands
    once for every file. ``add`` keeps it up to date as files are placed.

    It's a snapshot: a name another hopper makes in the same folder meanwhile is seen only
    by a new index. An exact name is never missed, whatever the index says: placing a
    file is a hard link, which fails when the name is taken.
    """

    def __init__(self) -> None:
        self._folders: Dict[Path, Dict[str, Set[str]]] = {}

    def _names(self, folder: Path) -> Dict[str, Set[str]]:
        found = self._folders.get(folder)
        if found is None:
            found = {}
            try:
                for name in os.listdir(folder):
                    found.setdefault(name.casefold(), set()).add(name)
            except OSError:
                pass                        # not there (yet): no names
            self._folders[folder] = found
        return found

    def twin(self, path: Path) -> Optional[Path]:
        others = self._names(path.parent).get(path.name.casefold(), set()) - {path.name}
        return path.with_name(min(others)) if others else None

    def add(self, path: Path, root: Path) -> None:
        """path (and the folders it made, below root) now exists."""
        current = path
        while current != root and current != current.parent:
            known = self._folders.get(current.parent)
            if known is not None:
                known.setdefault(current.name.casefold(), set()).add(current.name)
            current = current.parent


def blocked_by_file(path: Path, root: Path) -> Optional[Path]:
    """A file standing where one of path's parent folders (below root) would have to be."""
    current = root
    for part in path.relative_to(root).parts[:-1]:
        current = current / part
        if current.exists() and not current.is_dir():
            return current
    return None


# -- tidying ---------------------------------------------------------------------------------

def remove_empty_dirs(root: Path, keep_root: bool = True) -> None:
    """Delete empty folders under root (and root itself, unless keep_root)."""
    if not root.is_dir():
        return
    for dirpath, _dirnames, _filenames in os.walk(root, topdown=False):
        path = Path(dirpath)
        if path == root and keep_root:
            continue
        try:
            path.rmdir()
        except OSError:
            pass


def unique_path(path: Path) -> Path:
    """path, or path-2, path-3 ... if that name is taken."""
    if not os.path.lexists(path):
        return path
    n = 2
    while os.path.lexists(path.with_name(f"{path.name}-{n}")):
        n += 1
    return path.with_name(f"{path.name}-{n}")


def remove_tree(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


MOUNTINFO = Path("/proc/self/mountinfo")


def mount_points(text: Optional[str] = None) -> List[str]:
    """Every mount point this process can see, from /proc/self/mountinfo
    (or the given text, in its format). Empty where there's no such file."""
    if text is None:
        try:
            text = MOUNTINFO.read_text()
        except OSError:
            return []
    points = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) > 4:
            # a space in a mount point is written \040, and so on
            points.append(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), fields[4]))
    return points


def mount_of(path: Path, points: List[str]) -> Optional[str]:
    """The mount point a path is on: the longest one it's at or below."""
    p = os.path.realpath(path)
    best = None
    for m in points:
        if m == "/" or p == m or p.startswith(m.rstrip("/") + "/"):
            if best is None or len(m) > len(best):
                best = m
    return best


def same_mount(*paths: Path, points: Optional[List[str]] = None) -> bool:
    """Whether the paths are all inside one mount.

    Renames, hard links and reflinks only work within one mount. Between two
    mounts they fail even when both are folders on the same disk (two bind
    mounts of one share), which comparing st_dev can't tell: it's the same.
    """
    points = mount_points() if points is None else points
    if not same_filesystem(*paths):
        return False
    if not points:                         # no mountinfo: the filesystem is all we know
        return True
    return len({mount_of(p, points) for p in paths}) == 1


def same_filesystem(*paths: Path) -> bool:
    """Whether the paths (or their nearest existing parents) are on one filesystem."""
    devices = set()
    for p in paths:
        q = p
        while not q.exists() and q != q.parent:
            q = q.parent
        devices.add(q.stat().st_dev)
    return len(devices) == 1


def inside(path: Path, other: Path) -> bool:
    """Whether path is other, or somewhere below it."""
    try:
        path.resolve().relative_to(other.resolve())
        return True
    except ValueError:
        return False


def make_links(links: Dict[str, Path], root: Path) -> List[str]:
    """Symlinks root/<name> -> path, so a container shows its spaces by name (/input ...).
    An existing link is replaced; anything else at that name is left alone. Returns what
    happened, one line each."""
    done = []
    for name, target in links.items():
        link = root / name
        if link.is_symlink():
            if os.readlink(link) == str(target):
                done.append(f"{link} -> {target}")
                continue
            link.unlink()
        elif os.path.lexists(link):
            done.append(f"{link} is already there and isn't a link: left alone")
            continue
        try:
            os.symlink(target, link)
            done.append(f"{link} -> {target}")
        except OSError as exc:
            done.append(f"can't make {link}: {exc.strerror}")
    return done
