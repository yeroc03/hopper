"""Checks: ``hopper check``, everything that can be verified before a job runs.

Each check gives a finding: ok, warn (works, but you should know) or error
(the hopper won't work). Nothing here changes anything, apart from a reflink
test that writes and removes two small files in a workspace that already
exists.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Mapping, Optional

from . import docker, fsops, notify, repo, scripts
from .config import Config

OK, WARN, ERROR = "ok", "warn", "error"
MOVE = "move.py"          # the library's move (copy, rename): it can check its own rules


@dataclass
class Finding:
    level: str
    subject: str
    message: str

    def as_dict(self) -> Dict[str, str]:
        return {"level": self.level, "subject": self.subject, "message": self.message}


def run(cfg: Config, use_docker: bool = True,
        env: Optional[Mapping[str, str]] = None) -> List[Finding]:
    out: List[Finding] = [Finding(OK, "config", f"{cfg.name}, watching {cfg.input_dir}")]
    out += check_data_dir(cfg.data_dir)
    if os.getuid() == 0:
        out.append(Finding(WARN, "user", "running as root, so what it makes belongs to root: "
                           "set PUID and PGID (id <user> on the NAS)"))
    else:
        out.append(Finding(OK, "user", f"running as {os.getuid()}:{os.getgid()}"))
    out += check_folders(cfg)
    out += check_repo(cfg)
    out += check_process(cfg)
    out += check_postprocess(cfg)
    if use_docker:
        out += check_docker(cfg)
    out += check_notify(cfg, os.environ if env is None else env)
    return out


def check_data_dir(data_dir: Path) -> List[Finding]:
    if not data_dir.is_dir():
        if data_dir.parent.is_dir() and os.access(data_dir.parent, os.W_OK):
            return [Finding(OK, "data", f"{data_dir} will be created")]
        return [Finding(ERROR, "data", f"{data_dir} doesn't exist and can't be created")]
    if not os.access(data_dir, os.W_OK | os.X_OK):
        return [Finding(ERROR, "data", f"{data_dir} isn't writable by uid {os.getuid()}")]
    return [Finding(OK, "data", f"{data_dir} is writable")]


def check_folders(cfg: Config) -> List[Finding]:
    out: List[Finding] = []
    source = cfg.input_dir
    if not source.is_dir():
        if not source.parent.is_dir():
            out.append(Finding(ERROR, "input", f"{source} doesn't exist, nor does "
                               f"{source.parent}: is the share mounted at the same path inside "
                               "the container?"))
            return out
        out.append(Finding(WARN, "input", f"{source} doesn't exist yet: hopper will make it "
                           "(fine if another hopper feeds it; otherwise, a typo?)"))
    elif not os.access(source, os.R_OK | os.X_OK):
        out.append(Finding(ERROR, "input", f"can't read {source} as uid {os.getuid()}"))
    else:
        out.append(Finding(OK, "input", f"watching {source}"))

    for name, path in (("output", cfg.output_dir), ("unprocessed", cfg.unprocessed_dir),
                       ("workspace", cfg.workspace_dir)):
        if path.is_dir():
            if not os.access(path, os.W_OK | os.X_OK):
                out.append(Finding(ERROR, name, f"{path} isn't writable"))
            else:
                out.append(Finding(OK, name, str(path)))
        elif path.parent.is_dir() or (name == "workspace" and path.parent.parent.is_dir()):
            out.append(Finding(OK, name, f"{path} will be created"))
        else:
            out.append(Finding(ERROR, name, f"{path}: {path.parent} doesn't exist"))

    # Where things are, relative to each other.
    for name, path in (("output", cfg.output_dir), ("unprocessed", cfg.unprocessed_dir)):
        if fsops.inside(path, source):
            out.append(Finding(ERROR, name, f"{path} is inside the input folder: its files "
                               "would be processed again"))
    if fsops.inside(source, cfg.output_dir):
        out.append(Finding(ERROR, "input", "the input folder is inside the output folder"))
    if fsops.inside(cfg.workspace_dir, source) and not _hidden_below(cfg.workspace_dir, source):
        out.append(Finding(ERROR, "workspace", "the workspace is inside the input folder; give "
                           "it a name starting with a dot so scans skip it"))
    if not fsops.same_mount(cfg.workspace_dir, cfg.output_dir, cfg.unprocessed_dir):
        out.append(Finding(ERROR, "mounts", "the workspace, output and unprocessed folders must "
                           "be inside one mount (the share, mounted once, whole): placing a file "
                           "is a rename, and Linux refuses renames between mounts, even two "
                           "mounts of folders on the same disk"))
    workspace = cfg.workspace_dir if cfg.workspace_dir.is_dir() else cfg.workspace_dir.parent
    if not fsops.same_mount(source, workspace):
        level = ERROR if cfg.staging == "reflink" else WARN
        out.append(Finding(level, "mounts", "the input folder isn't in the same mount as the "
                           "workspace: every file is copied in full, not reflinked"))
    elif workspace.is_dir() and os.access(workspace, os.W_OK):
        if fsops.can_reflink(workspace):
            out.append(Finding(OK, "mounts", "reflinks work in the workspace: staging costs no "
                               "space"))
        else:
            level = ERROR if cfg.staging == "reflink" else WARN
            out.append(Finding(level, "mounts", f"{workspace} can't make reflinks (not btrfs?): "
                               "every file is copied in full"))
    return out


def check_repo(cfg: Config) -> List[Finding]:
    """HOPPER_PROCESS_REPO: which copy of the repo will run. Nothing is fetched here: the
    hopper compares it with the setting when it starts (``repo.sync``)."""
    if not cfg.process_repo:
        return []
    out: List[Finding] = []
    if shutil.which("git") is None:
        out.append(Finding(ERROR, "repo", "HOPPER_PROCESS_REPO is set, but git isn't installed"))
        return out
    try:
        env = repo.git_env(cfg)
    except repo.RepoError as exc:
        return [Finding(ERROR, "repo", str(exc))]
    spec = cfg.process_repo
    if repo.is_mounted(cfg.process_dir):
        folder = cfg.process_dir
        if not repo.is_repo(folder):
            out.append(Finding(ERROR, "repo", f"{folder} is mounted but isn't a git repo: mount "
                               f"a clone of {spec} there, or nothing"))
        else:
            out.append(Finding(OK, "repo", f"your clone at {folder}, at "
                               f"{repo.describe(folder, env)}: compared with {spec} when the "
                               "hopper starts (fast-forwarded if it's behind and clean)"))
    else:
        folder = repo.own_clone(cfg)
        if repo.is_repo(folder):
            out.append(Finding(OK, "repo", f"{spec}: hopper's clone in {folder}, at "
                               f"{repo.describe(folder, env)}"))
        else:
            out.append(Finding(WARN, "repo", f"{spec}: not cloned yet; the hopper clones it "
                               f"into {folder} when it starts"))
    return out


def check_process(cfg: Config) -> List[Finding]:
    out: List[Finding] = []
    try:
        entry = scripts.find_process(cfg.process, repo.module_dir(cfg), cfg.library_dir)
    except scripts.ScriptError as exc:
        missing = str(exc).startswith("no process script")    # a module still to come
        return [Finding(WARN if missing else ERROR, "process",
                        f"{exc}. Until there is one, jobs wait" if missing else str(exc))]
    if entry.is_none:
        return [Finding(OK, "process", "none: nothing runs, and every file is kept raw in "
                        f"{cfg.unprocessed_dir}")]
    where = "hopper's library" if entry.from_library else str(entry.folder)
    out.append(Finding(OK, "process", f"{entry.label} (in {where})"))
    out += check_interpreter("process", entry.path)
    if entry.from_library and entry.path.resolve().name == MOVE:
        out += check_rules(entry)
    if entry.from_library and scripts._matches(repo.module_dir(cfg), scripts.PROCESS):
        out.append(Finding(WARN, "process", f"a module is in {repo.module_dir(cfg)}, but "
                           f"HOPPER_PROCESS runs the library's {entry.name}, so the module isn't "
                           "used: to run it, start HOPPER_PROCESS with ."))
    return out


def check_rules(entry: scripts.Script) -> List[Finding]:
    """move (copy, rename) checks its own rules: hopper doesn't need to know them."""
    try:
        done = subprocess.run(scripts.argv(entry.path, ["--check", *entry.args]),
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [Finding(WARN, "process", f"couldn't check {entry.name}'s rules: {exc}")]
    words = (done.stdout or done.stderr).strip()
    return [Finding(OK if done.returncode == 0 else ERROR, "process", words)]


def check_postprocess(cfg: Config) -> List[Finding]:
    out: List[Finding] = []
    for name in scripts.BUILTINS:
        if scripts._matches(cfg.postprocess_dir, name):
            out.append(Finding(ERROR, "postprocess", f"{cfg.postprocess_dir} has a script called "
                               f"{name!r}, the name of a built-in step: rename it"))
    module = repo.module_dir(cfg)
    steps = scripts.postprocess_steps(cfg.postprocess, cfg.postprocess_dir, cfg.library_dir,
                                      module)
    if not steps:
        out.append(Finding(OK, "postprocess", "none"))
    if cfg.postprocess and any(c[0] == scripts.ALL_STEPS for c in cfg.postprocess) and \
            not scripts.entries(cfg.postprocess_dir):
        out.append(Finding(WARN, "postprocess", f"'*' runs every script in "
                           f"{cfg.postprocess_dir}, and there are none"))
    for step in steps:
        if isinstance(step, scripts.Missing):
            out.append(Finding(ERROR, "postprocess", step.message))
        elif isinstance(step, scripts.Builtin):
            out.append(Finding(OK, "postprocess", f"{step.label} (built in)"))
        else:
            whose = " (the module's)" if step.path.parent == module / scripts.POSTPROCESS else ""
            out.append(Finding(OK, "postprocess", step.label + whose))
            out += check_interpreter("postprocess", step.path)
            out += check_arguments(cfg, step)
            if not whose and not step.from_library and \
                    scripts._matches(module / scripts.POSTPROCESS, step.name):
                out.append(Finding(WARN, "postprocess", f"{step.name} in {cfg.postprocess_dir} "
                                   "is used instead of the module's own step of that name"))
    names = {step.name for step in steps if isinstance(step, scripts.Builtin)}
    if {"delete", "cleanup"} <= names:
        out.append(Finding(OK, "postprocess", "delete with cleanup: a leftover cleanup throws "
                           "away is removed for good (its original goes too)"))
    return out


def check_notify(cfg: Config, env: Mapping[str, str]) -> List[Finding]:
    """Where messages go: APPRISE_URLS, read by Apprise itself (a dry run), shown by
    scheme only, since the URLs hold tokens."""
    out: List[Finding] = []
    old = [name for name in ("GOTIFY_URL", "GOTIFY_TOKEN", "GOTIFY_PRIORITY") if env.get(name)]
    if old:
        names = " and ".join([", ".join(old[:-1]), old[-1]] if len(old) > 1 else old)
        out.append(Finding(WARN, "notify", f"{names} {'is' if len(old) == 1 else 'are'} "
                           "no longer read: messages go where APPRISE_URLS says, "
                           "gotify://HOST/TOKEN for Gotify (docs/notifications.md)"))
    named = any(entry[0] == "notify" for entry in cfg.postprocess or ())
    value = notify.urls(env)
    if not value:
        what = "hopper's alerts and the notify step are" if named else "hopper's alerts are"
        out.append(Finding(WARN if named else OK, "notify",
                           f"{notify.URLS} isn't set: {what} only logged"))
        return out
    places = notify.schemes(value)
    program = shutil.which(notify.APPRISE, path=env.get("PATH"))
    if program is None:
        out.append(Finding(ERROR, "notify", f"{notify.URLS} is set, but the {notify.APPRISE} "
                           "command isn't installed in this container"))
        return out
    try:
        done = subprocess.run([program, "--dry-run", "--body", "check"], env=dict(env),
                              stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        out.append(Finding(WARN, "notify", f"couldn't ask {notify.APPRISE} about "
                           f"{notify.URLS}: {exc}"))
        return out
    understood = sum(1 for line in done.stdout.splitlines() if line.strip()[:1].isdigit())
    if places and understood == len(places):
        out.append(Finding(OK, "notify", f"messages go to {len(places)} "
                           f"place{'s' if len(places) != 1 else ''}: {', '.join(places)}"))
    else:
        said, _ = notify.explain(done.stderr, value)
        out.append(Finding(ERROR, "notify", f"{notify.APPRISE} understands {understood} of the "
                           f"{len(places)} URLs in {notify.URLS} ({', '.join(places) or 'none'})"
                           + (f": {'; '.join(said[-3:])}" if said else "")))
    return out


def check_arguments(cfg: Config, step: scripts.Script) -> List[Finding]:
    """An argument that's itself a step's name is probably a missing `;`:
    `notify jellyfin` runs notify with the argument "jellyfin"."""
    out = []
    for arg in step.args:
        known = arg in scripts.BUILTINS
        if not known:
            try:
                scripts.find_postprocess(arg, cfg.postprocess_dir, cfg.library_dir,
                                         module_dir=repo.module_dir(cfg))
                known = True
            except scripts.ScriptError:
                pass
        if known:
            out.append(Finding(WARN, "postprocess", f"{step.name} is given the argument {arg!r}, "
                               "which is also a postprocess step: to run both, separate them "
                               f"with ; ({step.name.split('.')[0]}; {arg})"))
    return out


def check_interpreter(subject: str, path: Path) -> List[Finding]:
    argv = scripts.argv(path)
    interpreter = argv[0]
    if interpreter == "/usr/bin/env" and len(argv) > 2:
        if not shutil.which(argv[1]):
            return [Finding(ERROR, subject, f"{path.name} needs {argv[1]}, which isn't installed")]
        return []
    if not (os.path.isfile(interpreter) and os.access(interpreter, os.X_OK)):
        return [Finding(ERROR, subject, f"{path.name}: its interpreter "
                        f"{shlex.quote(interpreter)} isn't installed in this container")]
    return []


def check_docker(cfg: Config) -> List[Finding]:
    if not docker.available():
        return [Finding(WARN, "docker", "no docker command: scripts can't run tool containers")]
    version = docker.version()
    if version is None:
        return [Finding(OK, "docker", "no Docker socket: fine for a hopper whose scripts start "
                        "no tool containers")]
    out = [Finding(OK, "docker", f"Docker {version} reachable")]
    mounts = docker.own_mounts()
    if mounts is None:
        out.append(Finding(WARN, "docker", "can't see this container's own mounts, so can't "
                           "check they're at the same paths as on the NAS"))
        return out
    mount = _mount_for(cfg.workspace_dir, mounts)
    if mount is None:
        out.append(Finding(WARN, "docker", f"{cfg.workspace_dir} isn't on a mounted folder"))
    elif mount[0] != mount[1]:
        out.append(Finding(ERROR, "docker", f"{mount[0]} is mounted from {mount[1]} on the NAS: "
                           "mount it at the same path, so the job folder paths scripts hand "
                           "to tool containers are real"))
    else:
        out.append(Finding(OK, "docker", f"{mount[0]} is mounted at its own path: tool "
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
