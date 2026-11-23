"""Checks: ``hopper check``, everything that can be verified before a job runs.

Each check gives a finding: ok, warn (works, but you should know) or error
(a pipeline won't work). Nothing here changes anything, apart from a
reflink test that writes and removes two small files in a scratch folder
that already exists.
"""
from __future__ import annotations

import os
import shlex
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from . import docker, fsops, scripts
from .config import Config, Pipeline

OK, WARN, ERROR = "ok", "warn", "error"


@dataclass
class Finding:
    level: str
    subject: str
    message: str

    def as_dict(self) -> Dict[str, str]:
        return {"level": self.level, "subject": self.subject, "message": self.message}


def run(cfg: Config, use_docker: bool = True) -> List[Finding]:
    out: List[Finding] = []
    s = cfg.settings
    out.append(Finding(OK, "config", f"instance {s.instance}, pipelines: "
                       + (", ".join(cfg.names) or "none")))
    if not cfg.pipelines:
        out.append(Finding(ERROR, "config", "no pipelines: set HOPPER_NAME and HOPPER_WATCH_DIR, "
                           "or [[pipeline]] blocks in the HOPPER_CONFIG file"))
    out += check_data_dir(s.data_dir)
    if os.getuid() == 0:
        out.append(Finding(WARN, "user", "running as root: files it makes will belong to root. "
                           "Set user: \"PUID:PGID\" in compose.yaml"))
    for p in cfg.pipelines:
        out += check_pipeline(cfg, p)
    out += check_chains(cfg)
    if use_docker:
        out += check_docker(cfg)
    if os.environ.get("GOTIFY_URL") and os.environ.get("GOTIFY_TOKEN"):
        out.append(Finding(OK, "alerts", f"hopper's own alerts go to {os.environ['GOTIFY_URL']}"))
    else:
        out.append(Finding(OK, "alerts", "GOTIFY_URL/GOTIFY_TOKEN not set: hopper's own alerts "
                           "are only logged"))
    return out


def check_data_dir(data_dir: Path) -> List[Finding]:
    if not data_dir.is_dir():
        if data_dir.parent.is_dir() and os.access(data_dir.parent, os.W_OK):
            return [Finding(OK, "data", f"{data_dir} will be created")]
        return [Finding(ERROR, "data", f"{data_dir} doesn't exist and can't be created")]
    if not os.access(data_dir, os.W_OK | os.X_OK):
        return [Finding(ERROR, "data", f"{data_dir} isn't writable by uid {os.getuid()}")]
    return [Finding(OK, "data", f"{data_dir} is writable")]


def check_pipeline(cfg: Config, p: Pipeline) -> List[Finding]:
    out: List[Finding] = []
    subject = p.name
    if not p.watch_dir.is_dir():
        out.append(Finding(ERROR, subject, f"watch_dir {p.watch_dir} doesn't exist: is the share "
                           "mounted at the same path inside the container?"))
        return out
    if not os.access(p.watch_dir, os.R_OK | os.X_OK):
        out.append(Finding(ERROR, subject, f"can't read {p.watch_dir} as uid {os.getuid()}"))
    out.append(Finding(OK, subject, f"watching {p.watch_dir}"))

    for name, path in (("scratch_dir", p.scratch_dir), ("processed_dir", p.processed_dir),
                       ("unprocessed_dir", p.unprocessed_dir)):
        if path.is_dir():
            if not os.access(path, os.W_OK | os.X_OK):
                out.append(Finding(ERROR, subject, f"{name} {path} isn't writable"))
        elif path.parent.is_dir():
            out.append(Finding(OK, subject, f"{name} {path} will be created"))
        else:
            out.append(Finding(ERROR, subject, f"{name} {path}: {path.parent} doesn't exist"))

    # Where things are, relative to each other.
    for name, path in (("processed_dir", p.processed_dir), ("unprocessed_dir", p.unprocessed_dir)):
        if fsops.inside(path, p.watch_dir):
            out.append(Finding(ERROR, subject, f"{name} is inside the watch folder: its files "
                               "would be processed again"))
    if fsops.inside(p.watch_dir, p.processed_dir):
        out.append(Finding(ERROR, subject, "the watch folder is inside processed_dir"))
    if fsops.inside(p.scratch_dir, p.watch_dir) and not _hidden_below(p.scratch_dir, p.watch_dir):
        out.append(Finding(ERROR, subject, "scratch_dir is inside the watch folder; give it a "
                           "name starting with a dot so scans skip it"))
    if not fsops.same_mount(p.scratch_dir, p.processed_dir, p.unprocessed_dir):
        out.append(Finding(ERROR, subject, "scratch_dir, processed_dir and unprocessed_dir must be "
                           "inside one mount (the share, mounted once, whole): placing a file "
                           "is a rename, and Linux refuses renames between mounts, even two "
                           "mounts of folders on the same disk"))
    if not fsops.same_mount(p.watch_dir, p.scratch_dir):
        level = ERROR if cfg.settings.staging == "reflink" else WARN
        out.append(Finding(level, subject, "the watch folder isn't in the same mount as "
                           "scratch_dir: every file is copied in full, not reflinked"))
    elif p.scratch_dir.is_dir() and os.access(p.scratch_dir, os.W_OK):
        if fsops.can_reflink(p.scratch_dir):
            out.append(Finding(OK, subject, "reflinks work in scratch_dir: staging costs no space"))
        else:
            level = ERROR if cfg.settings.staging == "reflink" else WARN
            out.append(Finding(level, subject, f"{p.scratch_dir} can't make reflinks (not btrfs?): "
                               "every file is copied in full"))

    # Scripts.
    s = cfg.settings
    try:
        script = scripts.process_script(p.name, p.process_script, s.scripts_dir, s.library_dir,
                                        len(cfg.pipelines) == 1)
        where = "hopper's library" if script.from_library else "your scripts"
        out.append(Finding(OK, subject, f"process: {script.label} ({where})"))
        out += check_interpreter(subject, script.path)
    except scripts.ScriptError as exc:
        out.append(Finding(WARN, subject, f"{exc}. Until there is one, jobs wait"))
    post = scripts.postprocess_scripts(p.postprocess_scripts, s.scripts_dir, s.library_dir)
    if not post:
        out.append(Finding(OK, subject, "postprocess: none"))
    for entry in post:
        if isinstance(entry, scripts.Missing):
            out.append(Finding(ERROR, subject, f"postprocess: {entry.message}"))
        else:
            out.append(Finding(OK, subject, f"postprocess: {entry.label}"))
            out += check_interpreter(subject, entry.path)
            out += check_arguments(subject, scripts.POSTPROCESS, entry, s.scripts_dir,
                                   s.library_dir)
    return out


def check_arguments(subject: str, kind: str, script: scripts.Script, scripts_dir: Path,
                    library_dir: Path) -> List[Finding]:
    """An argument that's itself a script's name is probably a missing `;`:
    `cleanup gotify` runs cleanup with the argument "gotify"."""
    out = []
    for arg in script.args:
        try:
            scripts.find(kind, arg, scripts_dir, library_dir)
        except scripts.ScriptError:
            continue
        out.append(Finding(WARN, subject, f"{script.name} is given the argument {arg!r}, which "
                           f"is also a {kind} script: to run both, separate them with ; "
                           f"({script.name.split('.')[0]}; {arg})"))
    return out


def check_interpreter(subject: str, path: Path) -> List[Finding]:
    argv = scripts.argv(path)
    interpreter = argv[0]
    if interpreter == "/usr/bin/env" and len(argv) > 2:
        found = shutil.which(argv[1])
        if not found:
            return [Finding(ERROR, subject, f"{path.name} needs {argv[1]}, which isn't installed")]
        return []
    if not (os.path.isfile(interpreter) and os.access(interpreter, os.X_OK)):
        return [Finding(ERROR, subject, f"{path.name}: its interpreter "
                        f"{shlex.quote(interpreter)} isn't installed in this container")]
    return []


def check_chains(cfg: Config) -> List[Finding]:
    """A pipeline may feed another (its processed_dir is the other's watch_dir), never in a circle."""
    feeds = {}
    for a in cfg.pipelines:
        for b in cfg.pipelines:
            if a is not b and _same_path(a.processed_dir, b.watch_dir):
                feeds[a.name] = b.name
    out = []
    for start in feeds:
        seen, current = [start], feeds[start]
        while current in feeds and current not in seen:
            seen.append(current)
            current = feeds[current]
        if current == start:
            out.append(Finding(ERROR, start, "pipelines feed each other in a circle: "
                               + " -> ".join(seen + [start])))
            break
    for a, b in feeds.items():
        out.append(Finding(OK, a, f"feeds {b} (its processed_dir is {b}'s watch folder)"))
    seen = {}
    for p in cfg.pipelines:
        for name in ("processed_dir", "unprocessed_dir"):
            key = (name, os.path.normpath(getattr(p, name)))
            if key in seen:
                out.append(Finding(WARN, p.name, f"shares its {name} with {seen[key]} "
                                   f"({getattr(p, name)}): fine if that's what you meant"))
            seen.setdefault(key, p.name)
    return out


def check_docker(cfg: Config) -> List[Finding]:
    if not docker.available():
        return [Finding(WARN, "docker", "no docker command: scripts can't run tool containers")]
    version = docker.version()
    if version is None:
        return [Finding(WARN, "docker", "can't reach Docker (is /var/run/docker.sock mounted, and "
                        "DOCKER_GID in group_add?): scripts can't run tool containers")]
    out = [Finding(OK, "docker", f"Docker {version} reachable")]
    mounts = docker.own_mounts()
    if mounts is None:
        out.append(Finding(WARN, "docker", "can't see this container's own mounts, so can't "
                           "check they're at the same paths as on the NAS"))
        return out
    for p in cfg.pipelines:
        mount = _mount_for(p.scratch_dir, mounts)
        if mount is None:
            out.append(Finding(WARN, p.name, f"{p.scratch_dir} isn't on a mounted folder"))
        elif mount[0] != mount[1]:
            out.append(Finding(ERROR, p.name, f"{mount[0]} is mounted from {mount[1]} on the NAS: "
                               "mount it at the same path, so the job folder paths scripts hand "
                               "to tool containers are real"))
        else:
            out.append(Finding(OK, p.name, f"{mount[0]} is mounted at its own path: tool "
                               "containers can be handed job folders"))
    return out


def _mount_for(path: Path, mounts: Dict[str, str]):
    best = None
    for dest, src in mounts.items():
        if dest and fsops.inside(path, Path(dest)):
            if best is None or len(dest) > len(best[0]):
                best = (dest, src)
    return best


def _hidden_below(path: Path, root: Path) -> bool:
    rel = path.resolve().relative_to(root.resolve())
    return any(part.startswith(".") for part in rel.parts)


def _nearest(path: Path) -> Optional[Path]:
    while not path.exists() and path != path.parent:
        path = path.parent
    return path if path.exists() else None


def _same_path(a: Path, b: Path) -> bool:
    return os.path.normpath(a) == os.path.normpath(b)
