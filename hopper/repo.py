"""Repo: hopper's own clones of the repositories a hopper's code comes from.

A processor or a step named by a repository (``https://…/x.git@v1.0``) is
cloned by hopper into its data folder (``data/sources/<name>-<id>``, one
clone for each address and ref), where it survives the container being
recreated. The clone is hopper's: a copy it can always make again, which
nobody edits. Code of yours that you're working on isn't a repository source:
name its folder instead, and hopper runs it as it is (``hopper.setup``).

The pin's branches and tags are fetched by address into ``refs/hopper/...``.

``sync`` runs when the manager starts (``hopper.setup``), and again every scan
until it succeeds. A tag or commit never moves; a branch is followed when the
hopper restarts. Every job runs from its own copy of the processor
(``jobs.snapshot``, which leaves ``.git`` out), so a checkout is never seen
half done.

A token is sent as an HTTP header through git's environment, never in the
address or on a command line. It's ``HOPPER_GIT_TOKEN`` (the token itself, in
the stack's env file with the group's other secrets) or
``HOPPER_GIT_TOKEN_FILE`` (a file holding it): never both (config refuses).
"""
from __future__ import annotations

import base64
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Mapping, Optional

from .config import GIT_TOKEN, Config

NAMESPACE = "refs/hopper"         # where the pin's branches and tags are fetched to
TIMEOUT = 600                     # seconds for one git command (a first clone, say)


class RepoError(Exception):
    """A repository can't be had. The message says why."""


@dataclass
class Sync:
    """What a sync found: the clone, its commit, and anything to say."""
    folder: Path
    commit: str                       # short
    notes: List[str] = field(default_factory=list)

    @property
    def summary(self) -> str:
        return "; ".join([f"at {self.commit}", *self.notes])


def is_repo(folder: Path) -> bool:
    return (folder / ".git").exists()


# -- git -----------------------------------------------------------------------------------------

def git_env(token: Optional[str] = None) -> Dict[str, str]:
    """The environment git runs with: never asking for a password, any owner's repository
    allowed (a mounted folder belongs to the NAS user), and the token as a header."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG_")}
    env.pop(GIT_TOKEN, None)                          # in the header, if anywhere
    env["GIT_TERMINAL_PROMPT"] = "0"
    settings = [("safe.directory", "*")]
    if token:
        # Gitea takes a token as the password of HTTP basic authentication.
        cred = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        settings.append(("http.extraHeader", f"Authorization: Basic {cred}"))
    env["GIT_CONFIG_COUNT"] = str(len(settings))
    for i, (key, value) in enumerate(settings):
        env[f"GIT_CONFIG_KEY_{i}"] = key
        env[f"GIT_CONFIG_VALUE_{i}"] = value
    return env


def token(cfg: Config, env: Mapping[str, str]) -> Optional[str]:
    """The token for repositories: HOPPER_GIT_TOKEN's value, else HOPPER_GIT_TOKEN_FILE's
    contents, else none."""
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
    """A folder's commit, short, with +dirty for uncommitted changes (untracked files
    included: they're copied into jobs too). None if it isn't a git checkout."""
    if folder is None or not is_repo(folder):
        return None
    env = env or git_env()
    try:
        head = _out(folder, "rev-parse", "--short", "HEAD", env=env)
        if head is None:
            return None
        dirty = git(folder, "--no-optional-locks", "status", "--porcelain", env=env).stdout.strip()
        return head + ("+dirty" if dirty else "")
    except RepoError:
        return None


# -- a clone -------------------------------------------------------------------------------------

def sync(folder: Path, address: str, ref: Optional[str], env: Dict[str, str]) -> Sync:
    """Make folder hopper's clone of address at ref: fetched and checked out if it's there
    (a branch moves on), else cloned. The folder is named for the address and ref
    (``setup.clone_folder``), so what's in it is always that repository."""
    pin = ref or "the default branch"
    if not is_repo(folder):
        _clone(folder, address, ref, env)
        return Sync(folder, _out(folder, "rev-parse", "--short", "HEAD", env=env) or "?",
                    [f"cloned at {pin}"])
    head = _out(folder, "rev-parse", "HEAD", env=env)
    try:
        commit = _fetch(folder, address, ref, env)
    except RepoError as exc:
        if head is None:
            raise
        return Sync(folder, head[:7], [f"can't fetch ({exc}): running the commit already "
                                       "checked out"])
    git(folder, "checkout", "--quiet", "--force", "--detach", commit, env=env)
    notes = [f"moved from {head[:7]} to {pin}"] if head and head != commit else []
    return Sync(folder, commit[:7], notes)


def _fetch(folder: Path, address: str, ref: Optional[str], env: Dict[str, str]) -> str:
    """Fetch the pin's branches and tags (and HEAD, without a ref) into refs/hopper/,
    and return the full commit the pin names."""
    specs = [f"+refs/heads/*:{NAMESPACE}/heads/*", f"+refs/tags/*:{NAMESPACE}/tags/*"]
    if ref is None:
        specs.append(f"+HEAD:{NAMESPACE}/HEAD")
    git(folder, "fetch", "--quiet", "--prune", "--no-tags", address, *specs, env=env)
    names = ([f"{NAMESPACE}/HEAD"] if ref is None else
             [f"{NAMESPACE}/heads/{ref}", f"{NAMESPACE}/tags/{ref}", ref])
    for name in names:
        found = _out(folder, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}", env=env)
        if found:
            return found
    raise RepoError(f"{ref} isn't a branch, tag or commit of {address}")


def _clone(folder: Path, address: str, ref: Optional[str], env: Dict[str, str]) -> None:
    """A fresh clone, made under a temporary name and renamed into place when complete."""
    tmp = folder.with_name(folder.name + ".new")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    try:
        git(tmp, "init", "--quiet", env=env)
        commit = _fetch(tmp, address, ref, env)
        git(tmp, "checkout", "--quiet", "--detach", commit, env=env)
    except RepoError as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        raise RepoError(f"can't clone {address}: {exc}") from None
    os.rename(tmp, folder)
