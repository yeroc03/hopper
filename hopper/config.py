"""Config: one hopper as it runs, set up entirely from the environment.

What a hopper *is* (its name, folders, processor and steps) is the spec's
(``hopper.spec``), the form hopper-yard and hop share, with its settings and
every default. This is the same hopper as it *runs*: all of it read from the
environment, checked, and filled in.

Everything comes from ``HOPPER_`` variables, so a hopper is made by writing a
compose service and nothing else. ``contract.SHAPE`` and ``settings.SETTINGS``
are the whole list; ``docs/parameters.md`` explains each. Any other variable
starting with ``HOPPER_`` is an error, with a "did you mean" hint, so a typo
stops the container at once instead of being ignored. Variables without the
prefix are passed to scripts untouched.

Folders: ``HOPPER_INPUT`` is an absolute path; the output, unprocessed and
workspace folders may be relative, and then sit beside the input folder, in
the same share.

Nothing here touches the disk: folders are checked later by ``hopper check``
and by the manager, and the processor and steps are put in place by
``hopper.setup``.
"""
from __future__ import annotations

import difflib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Tuple

from .spec import contract, folders, settings
from .spec.contract import Command, ContractError
from .spec.settings import BY_VARIABLE as SETTINGS, DEFAULTS, GIT_TOKEN, SECRETS

# In the data folder: what setup puts in place (``hopper.setup``).
PROCESS = "process"             # the processor's folder: a link to it, or hopper's clone
POSTPROCESS = "postprocess"     # the steps, one link each, named for the step
SOURCES = "sources"             # hopper's clones of repositories


class ConfigError(Exception):
    """The config can't be used. The message says what to fix."""


@dataclass(frozen=True)
class Config:
    """One hopper as it runs."""
    name: str
    input_dir: Path
    output_dir: Path
    unprocessed_dir: Path
    workspace_dir: Path
    process: Command
    postprocess: Tuple[Command, ...] = ()
    data_dir: Path = Path(DEFAULTS["data_dir"])
    library_dir: Path = Path(DEFAULTS["library_dir"])
    config_dir: Path = Path(DEFAULTS["config_dir"])                 # where its config.json is, if it has one
    git_token_file: Optional[Path] = DEFAULTS["git_token_file"]     # a token for repositories, from a file
    quiet_seconds: int = DEFAULTS["quiet_seconds"]
    max_files: int = DEFAULTS["max_files"]
    process_timeout_minutes: int = DEFAULTS["process_timeout_minutes"]          # 0: no limit
    postprocess_timeout_seconds: int = DEFAULTS["postprocess_timeout_seconds"]  # 0: no limit
    first_scan: str = DEFAULTS["first_scan"]    # what's already there the first time: "now" = seen, "all" = new
    scan_seconds: int = DEFAULTS["scan_seconds"]
    stalled_minutes: int = DEFAULTS["stalled_minutes"]
    max_attempts: int = DEFAULTS["max_attempts"]
    staging: str = DEFAULTS["staging"]
    temp_patterns: Tuple[str, ...] = DEFAULTS["temp_patterns"]
    hash: str = DEFAULTS["hash"]                # when files are hashed: greedy, lazy or none

    @property
    def database(self) -> Path:
        return self.data_dir / "hopper.db"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def reports_dir(self) -> Path:
        return self.data_dir / "dry-runs"

    @property
    def changes_dir(self) -> Path:
        return self.data_dir / "changes"

    @property
    def requests_dir(self) -> Path:
        return self.data_dir / "requests"

    @property
    def heartbeat(self) -> Path:
        return self.data_dir / "heartbeat"

    @property
    def process_dir(self) -> Path:
        """The processor, as setup put it in place (/process links here)."""
        return self.data_dir / PROCESS

    @property
    def postprocess_dir(self) -> Path:
        """The steps that are scripts, as setup put them in place (/postprocess links here)."""
        return self.data_dir / POSTPROCESS

    @property
    def sources_dir(self) -> Path:
        return self.data_dir / SOURCES

    def spaces(self) -> Dict[str, Path]:
        """The four folders a hopper works in, by the names they have in its container."""
        return {"input": self.input_dir, "output": self.output_dir,
                "unprocessed": self.unprocessed_dir, "workspace": self.workspace_dir}

    def as_of(self, hopper: Optional[contract.Hopper]) -> "Config":
        """This hopper with the folders it had when a job ran (None: not known, so today's). A
        job's files are where it put them, whatever the settings have become since."""
        if hopper is None:
            return self
        where = folders.resolve(hopper)
        return replace(self, input_dir=Path(where.input), output_dir=Path(where.output),
                       unprocessed_dir=Path(where.unprocessed))

    def git_sources(self) -> List[contract.Source]:
        """Every repository this hopper's code comes from, once each."""
        found: List[contract.Source] = []
        for command in (self.process, *self.postprocess):
            if command.source.kind == contract.GIT and command.source not in found:
                found.append(command.source)
        return found


# settings.SECRETS (the token for repositories) aren't in Config, so not in the
# config snapshot (the database, the web UI, hopper check), and scripts don't
# get them (Lifecycle.env drops every HOPPER_ variable). Every hopper of a
# stack gets the token, so it's never an error where it isn't used.

# Set by hopper for the scripts it runs, so a script that calls `hopper`
# itself doesn't trip over them. (HOPPER_NAME, HOPPER_WORKSPACE and
# HOPPER_LIBRARY_DIR are settings too: scripts get them as well.)
SCRIPT_VARIABLES = {"HOPPER_ENABLED", "HOPPER_JOB", "HOPPER_JOB_DIR", "HOPPER_LABEL",
                    "HOPPER_USER", "HOPPER_CONTAINER", "HOPPER_DRY_RUN", "HOPPER_RESULT",
                    "HOPPER_REASON", "HOPPER_SCRIPT_DIR"}

DEFAULT_PROCESS = Command(contract.Source(contract.STANDARD, contract.MOVE))   # every file, as it arrived


# -- loading --------------------------------------------------------------------------------

def load(env: Optional[Mapping[str, str]] = None) -> Config:
    """The hopper's config, from the environment."""
    import os
    env = dict(os.environ if env is None else env)
    for var in env:
        if var.startswith("HOPPER_") and var not in known():
            raise ConfigError(_unknown(var, sorted(set(contract.SHAPE) | set(SETTINGS))))
    try:
        hopper = contract.read({k: v for k, v in env.items() if k in contract.SHAPE})
    except ContractError as exc:
        raise ConfigError(str(exc)) from None
    return configure(hopper, {k: v for k, v in env.items() if k in SETTINGS},
                     has_token=bool(env.get(GIT_TOKEN, "").strip()))


def known() -> set:
    return set(contract.SHAPE) | set(SETTINGS) | SCRIPT_VARIABLES | set(SECRETS)


def configure(hopper: contract.Hopper, given: Mapping[str, str],
              has_token: bool = False) -> Config:
    """A hopper as it runs: the contract's hopper, hopper's defaults, and its settings."""
    problem = contract.name_problem(hopper.name)
    if problem:
        raise ConfigError(f"HOPPER_NAME: {problem}")
    if not Path(hopper.input).is_absolute():
        raise ConfigError(f"HOPPER_INPUT must be an absolute path, not {hopper.input}")
    try:
        values = settings.read(given)
    except ContractError as exc:
        raise ConfigError(str(exc)) from None
    if "git_token_file" in values and has_token:
        raise ConfigError("both HOPPER_GIT_TOKEN and HOPPER_GIT_TOKEN_FILE are set: keep one "
                          "(the token itself in the env file, or a file holding it)")
    for key in ("data_dir", "library_dir", "config_dir", "git_token_file"):
        if key in values:
            values[key] = Path(values[key])
    where = folders.resolve(hopper)
    for var, path in ((contract.OUTPUT, where.output), (contract.UNPROCESSED, where.unprocessed),
                      (contract.WORKSPACE, where.workspace)):
        if not path.startswith("/"):
            raise ConfigError(f"{var} is {path}: a variable that hasn't been filled in")
    return Config(
        name=hopper.name,
        input_dir=Path(where.input),
        output_dir=Path(where.output),
        unprocessed_dir=Path(where.unprocessed),
        workspace_dir=Path(where.workspace),
        process=hopper.process or DEFAULT_PROCESS,
        postprocess=hopper.postprocess,
        **values,
    )


def _unknown(var: str, known_names: List[str]) -> str:
    close = difflib.get_close_matches(var, known_names, n=1)
    hint = f" (did you mean {close[0]}?)" if close else " (every setting is in docs/parameters.md)"
    return f"unknown setting {var!r} in the environment{hint}"
