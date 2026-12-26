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
from typing import Dict, List, Mapping, Optional, Set

from . import builtins, clash, docker, fsops, notify, repo, scripts
from .spec import contract, rules
from .config import Config
from .publisher import CLASHES
from .given import FILE, Given
from .spec.contract import Command
from .setup import clone_folder

OK, WARN, ERROR = "ok", "warn", "error"


@dataclass
class Finding:
    level: str
    subject: str
    message: str

    def as_dict(self) -> Dict[str, str]:
        return {"level": self.level, "subject": self.subject, "message": self.message}


def run(cfg: Config, use_docker: bool = True, env: Optional[Mapping[str, str]] = None,
        told: Optional[Given] = None) -> List[Finding]:
    """told: what the hopper was given, when there's a file among it (``given``)."""
    where = f" (from {cfg.config_dir / FILE})" if told and told.said else ""
    out: List[Finding] = [Finding(OK, "config", f"{cfg.name}, watching {cfg.input_dir}{where}")]
    out += [Finding(WARN, "config", note) for note in (told.notes if told else ())]
    out += check_data_dir(cfg.data_dir)
    if os.getuid() == 0:
        out.append(Finding(WARN, "user", "running as root, so what it makes belongs to root: "
                           "set PUID and PGID (id <user> on the NAS)"))
    else:
        out.append(Finding(OK, "user", f"running as {os.getuid()}:{os.getgid()}"))
    out += check_folders(cfg)
    out += check_git(cfg)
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


# -- the code: where the processor and steps come from, and whether they can run ---------------
#
# Nothing is fetched here: the hopper clones and fetches when it starts (``setup``), so a
# repository not cloned yet is a warning, not an error.

def check_process(cfg: Config) -> List[Finding]:
    command = cfg.process
    source = command.source
    if source.kind == contract.STANDARD:
        entry = scripts.move_folder(cfg.library_dir) / contract.ENTRY_POINT
        return [Finding(OK, "process", f"{command.shown} (hopper's own)"),
                *check_interpreter("process", entry), *check_rules(entry, command)]
    folder = _code_folder(cfg, source)
    if folder is None:
        return [Finding(WARN, "process", f"{command.shown}: {source} isn't cloned yet; the "
                        "hopper clones it when it starts")]
    if not folder.is_dir():
        return [Finding(ERROR, "process", f"{command.shown}: {folder} isn't a folder this "
                        "hopper can see (is it mounted at the same path?)")]
    entry = folder / contract.ENTRY_POINT
    if not entry.is_file():
        return [Finding(ERROR, "process", f"{command.shown}: {folder} has no "
                        f"{contract.ENTRY_POINT} at its top (a processor's entry point)")]
    return [Finding(OK, "process", f"{command.shown} from {_described(source, folder)}"),
            *check_interpreter("process", entry)]


def check_rules(entry: Path, command: Command) -> List[Finding]:
    """move checks its own rules: hopper doesn't need to know them."""
    try:
        done = subprocess.run(scripts.argv(entry, ["--check", *command.arguments]),
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [Finding(WARN, "process", f"couldn't check {command.shown}'s rules: {exc}")]
    words = (done.stdout or done.stderr).strip()
    return [Finding(OK if done.returncode == 0 else ERROR, "process", words)]


def check_postprocess(cfg: Config) -> List[Finding]:
    if not cfg.postprocess:
        return [Finding(OK, "postprocess", "none")]
    out: List[Finding] = []
    names = {step.name for step in cfg.postprocess}
    for step in cfg.postprocess:
        source = step.source
        if source.kind == contract.STANDARD and step.name in contract.BUILT_IN_STEPS:
            out.append(Finding(OK, "postprocess", f"{step.shown} (built in)"))
            if step.name == "clash":
                out += check_clash(cfg, step)
            continue
        if source.kind == contract.STANDARD:
            folder = scripts.step_folder(cfg.library_dir, step.name)
        else:
            folder = _code_folder(cfg, source)
        if folder is None:
            out.append(Finding(WARN, "postprocess", f"{step.shown}: {source} isn't cloned "
                               "yet; the hopper clones it when it starts"))
            continue
        problem = scripts.step_problem(step, folder)
        if problem:
            out.append(Finding(ERROR, "postprocess", f"{step.shown}: {problem}"))
            continue
        where = "hopper's own" if source.kind == contract.STANDARD else _described(source, folder)
        out.append(Finding(OK, "postprocess", f"{step.shown} ({where})"))
        out += check_interpreter("postprocess", folder / contract.STEP_ENTRY_POINT)
        out += check_arguments(step, names)
    built_in = {step.name for step in cfg.postprocess if step.source.kind == contract.STANDARD}
    if {"delete", "cleanup"} <= built_in:
        out.append(Finding(OK, "postprocess", "delete with cleanup: a leftover cleanup throws "
                           "away is removed for good (its original goes too)"))
        if "clash" not in built_in and any(takes_clashes(step) for step in cfg.postprocess):
            out.append(Finding(OK, "postprocess", "with no clash step, a file the processor made whose name "
                               "was taken is thrown away too, and its source with it"))
    return out


def check_clash(cfg: Config, step: Command) -> List[Finding]:
    """Its rules, and that the steps that report what was placed come after it."""
    try:
        found = rules.parse(step.arguments, clash.TEMPLATE)
    except rules.RuleError as exc:
        return [Finding(ERROR, "postprocess", f"clash: {exc}")]
    out = [Finding(OK, "postprocess", f"clash: {' '.join(rule.globs) or '(every clash left)'} -> {rule.destination}")
           for rule in found]
    before = [other.name for other in cfg.postprocess[:cfg.postprocess.index(step)]
              if not (other.source.kind == contract.STANDARD and other.name in contract.BUILT_IN_STEPS)]
    if any(takes_clashes(other) for other in cfg.postprocess[:cfg.postprocess.index(step)]):
        out.append(Finding(WARN, "postprocess", "cleanup comes before clash and throws away the clashes it would "
                           "place: put clash first"))
    if before:
        out.append(Finding(WARN, "postprocess", f"clash comes after {', '.join(before)}, which won't see the "
                           "files it places: put it first"))
    return out


def takes_clashes(step: Command) -> bool:
    """Whether a step is a cleanup that empties the whole clash folder."""
    if step.source != contract.Source(contract.STANDARD, "cleanup"):
        return False
    patterns = builtins.cleanup_patterns(step.arguments, os.environ)
    return rules.matching(f"{CLASHES}/folder/any file at all", patterns) is not None


def check_arguments(step: Command, names: Set[str]) -> List[Finding]:
    """An argument that's itself a step's name is probably a missing `;`:
    `notify cleanup` runs notify with the argument "cleanup"."""
    known = names | set(contract.BUILT_IN_STEPS) | set(contract.LIBRARY_STEPS)
    return [Finding(WARN, "postprocess", f"{step.name} is given the argument {arg!r}, which is "
                    f"also a postprocess step: to run both, separate them with ; "
                    f"({step.name}; {arg})") for arg in step.arguments if arg in known]


def check_git(cfg: Config) -> List[Finding]:
    if cfg.git_sources() and shutil.which("git") is None:
        return [Finding(ERROR, "git", "code comes from a repository, but git isn't installed")]
    return []


def _code_folder(cfg: Config, source: contract.Source) -> Optional[Path]:
    """Where a source's code is: hopper's clone (None until it's made), or the folder."""
    if source.kind == contract.GIT:
        folder = clone_folder(cfg, source)
        return folder if repo.is_repo(folder) else None
    return Path(source.where)


def _described(source: contract.Source, folder: Path) -> str:
    commit = repo.describe(folder)
    return f"{source}, at {commit}" if commit else str(source)


def check_notify(cfg: Config, env: Mapping[str, str]) -> List[Finding]:
    """Where messages go: APPRISE_URLS, APPRISE_URGENT_URLS when it's set, and the
    variable any notify step names with --urls, each read by Apprise itself (a dry
    run) and shown by scheme only, since the URLs hold tokens."""
    out: List[Finding] = []
    steps = [step for step in cfg.postprocess
             if step.source == contract.Source(contract.STANDARD, "notify")]
    value = notify.urls(env)
    if not value:
        what = "hopper's alerts and the notify step are" if steps else "hopper's alerts are"
        out.append(Finding(WARN if steps else OK, "notify",
                           f"{notify.URLS} isn't set: {what} only logged"))
    else:
        out += check_places(notify.URLS, value, env, "messages go to")
    urgent = notify.urls(env, notify.URGENT)
    if urgent:
        out += check_places(notify.URGENT, urgent, env, "failures go to")
    for name in dict.fromkeys(name for step in steps for name in step_urls(step.arguments)):
        try:
            notify.check_variable(name)
        except ValueError as exc:
            out.append(Finding(ERROR, "notify", f"the notify step's {exc}"))
            continue
        named = notify.urls(env, name)
        if not named:
            out.append(Finding(WARN, "notify", f"the notify step sends to {name}, which isn't "
                               "set: its messages are only logged"))
        else:
            out += check_places(name, named, env, "the notify step sends to")
    return out


def step_urls(arguments) -> List[str]:
    """The variables a notify step names with --urls (--urls NAME, --urls=NAME)."""
    found = []
    words = list(arguments)
    for i, word in enumerate(words):
        if word == "--urls" and i + 1 < len(words):
            found.append(words[i + 1])
        elif word.startswith("--urls="):
            found.append(word[len("--urls="):])
    return found


def check_places(variable: str, value: str, env: Mapping[str, str], what: str) -> List[Finding]:
    """One variable's URLs, asked of Apprise with a dry run: how many it understands."""
    places = notify.schemes(value)
    program = shutil.which(notify.APPRISE, path=env.get("PATH"))
    if program is None:
        return [Finding(ERROR, "notify", f"{variable} is set, but the {notify.APPRISE} "
                        "command isn't installed in this container")]
    try:
        done = subprocess.run([program, "--dry-run", "--body", "check"],
                              env={**env, notify.URLS: value}, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [Finding(WARN, "notify", f"couldn't ask {notify.APPRISE} about {variable}: {exc}")]
    understood = sum(1 for line in done.stdout.splitlines() if line.strip()[:1].isdigit())
    if places and understood == len(places):
        where = f"{len(places)} place{'s' if len(places) != 1 else ''}: {', '.join(places)}"
        named = "" if variable == notify.URLS else f" ({variable})"
        return [Finding(OK, "notify", f"{what} {where}{named}")]
    said, _ = notify.explain(done.stderr, value)
    return [Finding(ERROR, "notify", f"{notify.APPRISE} understands {understood} of the "
                    f"{len(places)} URLs in {variable} ({', '.join(places) or 'none'})"
                    + (f": {'; '.join(said[-3:])}" if said else ""))]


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
