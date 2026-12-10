"""Who hopper runs as.

A hopper's container starts as root, so hopper can set up what a plain user
can't, and then becomes the user named by PUID and PGID for everything else.
Nothing needs doing on the NAS first, and compose needs no ``user:`` or
``group_add:``.

``start`` is called by the ``hopper`` command before any command (except
``links``, which needs root):

- for ``hopper run`` only, as root: the links to the hopper's four folders
  (``/input`` ...), ``/process`` and ``/postprocess`` linked to where setup
  puts the code (``data/process``, ``data/postprocess``: ``setup``), and its
  data folder made and given to the user (a data folder from a hopper that
  once ran as root is taken over);
- for every command: become the user, with the Docker socket's group added,
  so scripts can run tool containers. ``docker exec hopper-movies hopper
  pause`` runs as root, and becomes the user too, so nothing in the data
  folder ends up root's.

Started as another user already (compose's ``user:`` key), hopper changes
nothing. Without PUID it stays root, and ``hopper run`` says so.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import List, Mapping, Optional, Tuple

from . import config, fsops

SOCKET = Path("/var/run/docker.sock")


class UserError(Exception):
    """PUID or PGID can't be used."""


def wanted(env: Mapping[str, str]) -> Optional[Tuple[int, int]]:
    """(uid, gid) from PUID and PGID; PGID defaults to PUID. None without PUID."""
    puid = env.get("PUID", "").strip()
    if not puid:
        return None
    pgid = env.get("PGID", "").strip() or puid
    if not (puid.isdigit() and pgid.isdigit()):
        raise UserError(f"PUID and PGID must be numbers (id <user> on the NAS), "
                        f"not {puid!r} and {pgid!r}")
    return int(puid), int(pgid)


def groups(gid: int, socket: Path = SOCKET) -> List[int]:
    """The user's groups: its own, and the Docker socket's if it's mounted."""
    found = [gid]
    try:
        st = socket.stat()
    except OSError:
        return found
    if stat.S_ISSOCK(st.st_mode) and st.st_gid not in found:
        found.append(st.st_gid)
    return found


def give(folder: Path, uid: int, gid: int) -> List[str]:
    """Make folder and everything in it uid:gid's. Returns what couldn't be changed."""
    problems: List[str] = []

    def own(path: str) -> None:
        try:
            st = os.lstat(path)
            if (st.st_uid, st.st_gid) != (uid, gid):
                os.lchown(path, uid, gid)
        except OSError as exc:
            problems.append(f"can't give {path} to {uid}:{gid}: {exc.strerror}")

    own(str(folder))
    for top, dirs, files in os.walk(folder):
        for name in dirs + files:
            own(os.path.join(top, name))
    return problems


def become(uid: int, gid: int, socket: Path = SOCKET) -> None:
    """Drop root for good: this process and everything it starts run as uid:gid."""
    os.setgroups(groups(gid, socket))
    os.setgid(gid)
    os.setuid(uid)
    if os.environ.get("HOME", "/root") in ("", "/root"):
        os.environ["HOME"] = "/tmp"           # root's home isn't the user's (docker reads ~/.docker)


def code_links(cfg: config.Config, root: Path = Path("/")) -> List[str]:
    """/process and /postprocess -> where setup puts the code, so `ls /process` in the
    container shows the processor that runs. Returns what went wrong, if anything."""
    notes = []
    for name, target in (("process", cfg.process_dir), ("postprocess", cfg.postprocess_dir)):
        link = root / name
        try:
            if os.path.lexists(link):
                if not link.is_symlink():
                    notes.append(f"/{name} is a folder of its own: hopper fills its own "
                                 f"{target} (HOPPER_PROCESS and HOPPER_POSTPROCESS name the code)")
                    continue
                os.unlink(link)
            os.symlink(target, link)
        except OSError as exc:
            notes.append(f"can't make {link}: {exc.strerror}")
    return notes


def start(command: str, env: Optional[Mapping[str, str]] = None, root: Path = Path("/"),
          socket: Path = SOCKET) -> List[str]:
    """Set up as root, then become PUID:PGID (see the module's docstring). Returns notes to
    print; raises UserError if PUID or PGID is wrong."""
    env = os.environ if env is None else env
    if os.getuid() != 0:
        return []
    who = wanted(env)
    notes: List[str] = []
    if command == "run":
        try:
            cfg: Optional[config.Config] = config.load(env)
        except config.ConfigError:
            cfg = None                        # hopper run says what's wrong, once
        if cfg is not None:
            notes += [line for line in fsops.make_links(cfg.spaces(), root) if " -> " not in line]
            notes += code_links(cfg, root)
            if who is not None:
                try:
                    cfg.data_dir.mkdir(parents=True, exist_ok=True)
                    notes += give(cfg.data_dir, *who)
                except OSError as exc:
                    notes.append(f"can't make {cfg.data_dir}: {exc.strerror}")
        if who is None:
            notes.append("PUID isn't set, so hopper runs as root and what it makes belongs to "
                         "root: set PUID and PGID (id <user> on the NAS)")
    if who is not None:
        become(*who, socket=socket)
    return notes
