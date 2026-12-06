"""Repo: a hopper's module from git (``HOPPER_PROCESS_REPO``).

There is only ever one repo, the one the setting names, and it lives in one
of two places:

- **Nothing mounted at /process** (or an empty folder): hopper's own clone,
  ``<data>/process``, kept in the data folder so it survives the container
  being recreated, with ``/process`` a link to it. It's hopper's: a copy it
  can always clone again, which nobody edits. If it holds a different repo
  (the setting changed), it's deleted and cloned again.
- **A clone mounted at /process**: yours. hopper never deletes, resets or
  replaces it. Behind the setting's commit and clean, it's fast-forwarded
  (``merge --ff-only``, as ``git pull`` would). Ahead, dirty or diverged,
  it runs as it is: "dev code", and hopper says so. A mounted folder that
  isn't a git repo, or holds a different repo, is an error.

"The same repo" means shared history (``git merge-base``), not the same
URL: Gitea over HTTPS, an SSH URL and the NAS's file:// mirror are one repo.
The setting's branches and tags are fetched by URL into ``refs/hopper/...``,
so a mounted clone's own remotes, branches and tags are never touched. A
mounted clone is compared without writing to it (``ls-remote``, and the
objects it already has), so a read-only mount works: it's written to only
to fetch a pin it doesn't have yet, or to fast-forward it.

``sync`` is the check. The manager runs it when it starts, and again every
scan until it succeeds. A tag or commit never moves; a branch is followed
when the hopper restarts. Nothing here runs while a job is staging, and
every job runs from its own copy of the module anyway (``jobs.snapshot``,
which leaves ``.git`` out), so a checkout is never seen half done.

A token is sent as an HTTP header through git's environment, never in the
URL or on a command line. It's ``HOPPER_GIT_TOKEN`` (the token itself, in the
stack's env file with the group's other secrets) or ``HOPPER_GIT_TOKEN_FILE``
(a file holding it): never both (config refuses).
"""
from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from .config import GIT_TOKEN, Config, split_repo

CLONE = "process"                 # hopper's own clone, in the data folder
NAMESPACE = "refs/hopper"         # where the setting's branches and tags are fetched to
TIMEOUT = 600                     # seconds for one git command (a first clone, say)


class RepoError(Exception):
    """The module can't be had from git. The message says why."""


@dataclass
class Sync:
    """What the check found: the module's folder, its commit, and anything to say."""
    folder: Path
    commit: str                       # short, with +dirty if there are uncommitted changes
    notes: List[str] = field(default_factory=list)
    dev: bool = False                 # a mounted clone that isn't the setting's commit

    @property
    def summary(self) -> str:
        return "; ".join([f"{self.folder} at {self.commit}", *self.notes])


def own_clone(cfg: Config) -> Path:
    return cfg.data_dir / CLONE


def is_mounted(folder: Path) -> bool:
    """Something of yours at /process: a folder with anything in it. hopper's own link to
    its clone, an empty folder, or nothing at all isn't."""
    if folder.is_symlink() or not folder.is_dir():
        return False
    try:
        return any(folder.iterdir())
    except OSError:
        return True                   # there, but unreadable: not hopper's either


def module_dir(cfg: Config) -> Path:
    """Where the module is: hopper's own clone when the repo is set and nothing's mounted,
    else the process folder, as without git."""
    if cfg.process_repo and not is_mounted(cfg.process_dir):
        return own_clone(cfg)
    return cfg.process_dir


def is_repo(folder: Path) -> bool:
    return (folder / ".git").exists()


# -- git ---------------------------------------------------------------------------------------

def git_env(cfg: Optional[Config] = None) -> Dict[str, str]:
    """The environment git runs with: never asking for a password, any owner's repo
    allowed (a mounted clone belongs to the NAS user), and the token as a header."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    settings = [("safe.directory", "*")]
    token = git_token(cfg, env) if cfg is not None else None
    env.pop(GIT_TOKEN, None)                          # in the header, if anywhere: git needn't carry it
    if token:
        # Gitea takes a token as the password of HTTP basic authentication.
        cred = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        settings.append(("http.extraHeader", f"Authorization: Basic {cred}"))
    env["GIT_CONFIG_COUNT"] = str(len(settings))
    for i, (key, value) in enumerate(settings):
        env[f"GIT_CONFIG_KEY_{i}"] = key
        env[f"GIT_CONFIG_VALUE_{i}"] = value
    return env


def git_token(cfg: Config, env: Dict[str, str]) -> Optional[str]:
    """The token for the module's repo: HOPPER_GIT_TOKEN's value, else
    HOPPER_GIT_TOKEN_FILE's contents, else none. Only for a hopper that has a
    repo: the env file gives the token to every hopper of the group."""
    if not cfg.process_repo:
        return None
    value = env.get(GIT_TOKEN, "").strip()
    if value:
        return value
    if cfg.git_token_file is None:
        return None
    try:
        return cfg.git_token_file.read_text().strip() or None
    except OSError as exc:
        raise RepoError(f"can't read HOPPER_GIT_TOKEN_FILE {cfg.git_token_file}: "
                        f"{exc.strerror}") from None


def git(folder: Path, *args: str, env: Dict[str, str], check: bool = True
        ) -> subprocess.CompletedProcess:
    try:
        done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True,
                              text=True, env=env, timeout=TIMEOUT)
    except FileNotFoundError:
        raise RepoError("git isn't installed (it's in hopper's image: rebuild it)") from None
    except subprocess.TimeoutExpired:
        raise RepoError(f"git {args[0]} took more than {TIMEOUT} seconds") from None
    if check and done.returncode != 0:
        lines = (done.stderr or done.stdout).strip().splitlines()
        raise RepoError(f"git {args[0]}: {lines[-1] if lines else 'failed'}")
    return done


def _out(folder: Path, *args: str, env: Dict[str, str]) -> Optional[str]:
    done = git(folder, *args, env=env, check=False)
    return done.stdout.strip() if done.returncode == 0 else None


def describe(folder: Optional[Path], env: Optional[Dict[str, str]] = None) -> Optional[str]:
    """A git module's commit, short, with +dirty for uncommitted changes (untracked files
    included: they're copied into jobs too). None if it isn't a git repo."""
    if folder is None or not is_repo(folder):
        return None
    env = env or git_env()
    try:
        head = _out(folder, "rev-parse", "--short", "HEAD", env=env)
        if head is None:
            return None
        return head + ("+dirty" if _dirty(folder, env) else "")
    except RepoError:
        return None


def _dirty(folder: Path, env: Dict[str, str]) -> bool:
    # --no-optional-locks: status doesn't rewrite a mounted clone's index.
    return bool(git(folder, "--no-optional-locks", "status", "--porcelain", env=env).stdout.strip())


def _fetch(folder: Path, url: str, ref: Optional[str], env: Dict[str, str]) -> str:
    """Fetch the setting's branches and tags (and HEAD, without a ref) into refs/hopper/,
    and return the full commit the setting names."""
    specs = [f"+refs/heads/*:{NAMESPACE}/heads/*", f"+refs/tags/*:{NAMESPACE}/tags/*"]
    if ref is None:
        specs.append(f"+HEAD:{NAMESPACE}/HEAD")
    git(folder, "fetch", "--quiet", "--prune", "--no-tags", url, *specs, env=env)
    return _resolve(folder, url, ref, env)


def _resolve(folder: Path, url: str, ref: Optional[str], env: Dict[str, str]) -> str:
    names = ([f"{NAMESPACE}/HEAD"] if ref is None else
             [f"{NAMESPACE}/heads/{ref}", f"{NAMESPACE}/tags/{ref}", ref])
    for name in names:
        found = _out(folder, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}", env=env)
        if found:
            return found
    raise RepoError(f"{ref} isn't a branch, tag or commit of {url}")


def _related(folder: Path, a: str, b: str, env: Dict[str, str]) -> bool:
    return git(folder, "merge-base", a, b, env=env, check=False).returncode == 0


def _ancestor(folder: Path, a: str, b: str, env: Dict[str, str]) -> bool:
    return git(folder, "merge-base", "--is-ancestor", a, b, env=env, check=False).returncode == 0


# -- the check ------------------------------------------------------------------------------------

def sync(cfg: Config) -> Sync:
    """Make /process the setting's module (see the module's docstring). Raises RepoError
    when there's no module to run."""
    if not cfg.process_repo:
        raise RepoError("HOPPER_PROCESS_REPO isn't set")
    url, ref = split_repo(cfg.process_repo)
    env = git_env(cfg)
    pin = ref or "the default branch"
    if is_mounted(cfg.process_dir):
        return _sync_mount(cfg.process_dir, url, ref, pin, env)
    return _sync_own(own_clone(cfg), url, ref, pin, env)


def _sync_own(folder: Path, url: str, ref: Optional[str], pin: str,
              env: Dict[str, str]) -> Sync:
    notes: List[str] = []
    if is_repo(folder):
        head = _out(folder, "rev-parse", "HEAD", env=env)
        try:
            commit = _fetch(folder, url, ref, env)
        except RepoError as exc:
            if head and _out(folder, "config", "hopper.url", env=env) == url:
                return Sync(folder, head[:7], [f"can't fetch {url} ({exc}): running the "
                                               "commit already checked out"])
            raise RepoError(f"can't fetch {url}: {exc}") from None
        if head and _related(folder, head, commit, env):
            git(folder, "checkout", "--quiet", "--force", "--detach", commit, env=env)
            git(folder, "config", "hopper.url", url, env=env)
            if head != commit:
                notes.append(f"moved from {head[:7]} to {pin}")
            return Sync(folder, commit[:7], notes)
        shutil.rmtree(folder)                      # hopper's own, and a different repo
        if head:
            notes.append("the old clone was a different repo: cloned again")
    _clone(folder, url, ref, env)
    commit = _out(folder, "rev-parse", "--short", "HEAD", env=env) or "?"
    return Sync(folder, commit, [f"cloned {url} at {pin}", *notes])


def _clone(folder: Path, url: str, ref: Optional[str], env: Dict[str, str]) -> None:
    """A fresh clone, made under a temporary name and renamed into place when complete."""
    tmp = folder.with_name(folder.name + ".new")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    try:
        git(tmp, "init", "--quiet", env=env)
        commit = _fetch(tmp, url, ref, env)
        git(tmp, "checkout", "--quiet", "--detach", commit, env=env)
        git(tmp, "config", "hopper.url", url, env=env)
    except RepoError as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        raise RepoError(f"can't clone {url}: {exc}") from None
    os.rename(tmp, folder)


def _sync_mount(folder: Path, url: str, ref: Optional[str], pin: str,
                env: Dict[str, str]) -> Sync:
    """Your clone: compared without writing to it (the pin's commit read with ls-remote,
    checked against the objects the clone already has), so a read-only mount works. Only a
    pin the clone doesn't have yet is fetched into it (into refs/hopper/), and only a clean
    clone that's behind is fast-forwarded."""
    if not is_repo(folder):
        raise RepoError(f"{folder} is mounted but isn't a git repo, and HOPPER_PROCESS_REPO "
                        f"is set: mount a clone of {url} there, or nothing")
    head = _out(folder, "rev-parse", "HEAD", env=env)
    if head is None:
        raise RepoError(f"{folder} is a git repo without a commit")
    dirty = _dirty(folder, env)
    shown = head[:7] + ("+dirty" if dirty else "")
    notes: List[str] = []
    try:
        commit = _remote_commit(folder, url, ref, env)
        offline = None
    except RepoError as exc:
        commit, offline = None, f"can't reach {url} ({exc})"
    if commit is None:
        commit = _local_pin(folder, ref, env)       # a commit pin, or offline: what it has
        if commit is None and offline is None and not _hexish(ref):
            raise RepoError(f"{ref} isn't a branch or tag of {url}")
    if offline:
        if commit is None or not _has(folder, commit, env):
            return Sync(folder, shown, [f"{offline}: running your clone as it is"], dev=True)
        notes.append(f"{offline}: compared with what your clone already has")
    elif commit is None or not _has(folder, commit, env):
        try:
            commit = _fetch(folder, url, ref, env)   # the one write a comparison may need
        except RepoError as exc:
            what = f"{pin} ({commit[:7]})" if commit else pin
            return Sync(folder, shown, [f"{what} isn't in your clone and can't be fetched into it "
                                        f"({exc}): it's behind, or a different repo; running it "
                                        "as it is"], dev=True)
    if head != commit and not _related(folder, head, commit, env):
        raise RepoError(f"{folder} holds a different repo from {url} (no shared history): "
                        "mount a clone of it, or nothing")
    if head == commit:
        if dirty:
            notes.append(f"dev code: at {pin}, with uncommitted changes")
        return Sync(folder, shown, notes, dev=dirty)
    behind = _ancestor(folder, head, commit, env)
    ahead = _ancestor(folder, commit, head, env)
    if behind and not dirty:
        problem = _fast_forward(folder, commit, env)
        if problem is None:
            return Sync(folder, commit[:7], notes + [f"fast-forwarded your clone to {pin}"])
        return Sync(folder, shown, notes + [f"behind {pin}, and can't fast-forward it "
                                            f"({problem}): running your clone as it is"],
                    dev=True)
    if behind:
        notes.append(f"dev code: behind {pin}, with uncommitted changes")
    elif ahead:
        count = _out(folder, "rev-list", "--count", f"{commit}..{head}", env=env) or "some"
        commits = "1 commit" if count == "1" else f"{count} commits"
        notes.append(f"dev code: {commits} ahead of {pin}"
                     + (", with uncommitted changes" if dirty else ""))
    else:
        notes.append(f"dev code: diverged from {pin}"
                     + (", with uncommitted changes" if dirty else ""))
    return Sync(folder, shown, notes, dev=True)


def _remote_commit(folder: Path, url: str, ref: Optional[str], env: Dict[str, str]
                   ) -> Optional[str]:
    """The commit the pin names on the remote, read with ls-remote: nothing is written.
    None when the remote has no branch or tag by that name (the pin may be a commit)."""
    listed: Dict[str, str] = {}
    for line in git(folder, "ls-remote", url, env=env).stdout.splitlines():
        sha, _, name = line.partition("\t")
        listed[name] = sha
    names = (["HEAD"] if ref is None else
             [f"refs/heads/{ref}", f"refs/tags/{ref}^{{}}", f"refs/tags/{ref}"])
    return next((listed[n] for n in names if n in listed), None)


def _local_pin(folder: Path, ref: Optional[str], env: Dict[str, str]) -> Optional[str]:
    """The pin from what the clone already has: a commit, a tag, or what hopper fetched last
    time. Never your own branches: a local main isn't the remote's."""
    names = ([f"{NAMESPACE}/HEAD"] if ref is None else
             [f"{NAMESPACE}/heads/{ref}", f"{NAMESPACE}/tags/{ref}", f"refs/tags/{ref}"]
             + ([ref] if _hexish(ref) else []))
    for name in names:
        found = _out(folder, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}", env=env)
        if found:
            return found
    return None


def _hexish(ref: Optional[str]) -> bool:
    return ref is not None and re.fullmatch(r"[0-9a-f]{4,40}", ref) is not None


def _has(folder: Path, commit: str, env: Dict[str, str]) -> bool:
    return git(folder, "cat-file", "-e", f"{commit}^{{commit}}", env=env,
               check=False).returncode == 0


def _fast_forward(folder: Path, commit: str, env: Dict[str, str]) -> Optional[str]:
    """Move a clean clone forward to commit, as git pull would. None if done, else why not."""
    on_branch = git(folder, "symbolic-ref", "--quiet", "HEAD", env=env, check=False).returncode == 0
    try:
        if on_branch:
            git(folder, "merge", "--quiet", "--ff-only", commit, env=env)
        else:
            git(folder, "checkout", "--quiet", "--detach", commit, env=env)
    except RepoError as exc:
        return str(exc)
    return None
