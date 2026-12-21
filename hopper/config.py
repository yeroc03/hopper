"""Config: one hopper as it runs, set up entirely from the environment.

What a hopper *is* (its name, folders, processor and steps) is the contract's
(``hopper.contract``), the form hopper-yard and hop share. This is the same
hopper as it *runs*: hopper's defaults filled in, folders as paths, and the
settings that tune it (timing, staging, where its data is) read and checked.

Everything comes from ``HOPPER_`` variables, so a hopper is made by writing a
compose service and nothing else. ``contract.SHAPE`` and ``SETTINGS`` below are
the whole list; ``docs/parameters.md`` explains each. Any other variable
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
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Tuple

from .spec import contract
from .spec.contract import Command, ContractError

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

STAGING_MODES = ("reflink", "reflink-or-copy", "copy")

# Files that are still being written. A folder holding one of these that is
# still growing isn't quiet yet. Syncthing, browsers and torrent clients.
DEFAULT_TEMP_PATTERNS = (".syncthing.*.tmp", "~syncthing~*.tmp", "*.part", "*.partial",
                         "*.crdownload", "*.!qB", "*.!ut")

DEFAULT_DATA_DIR = "/data"
DEFAULT_LIBRARY_DIR = "/usr/share/hopper"

FIRST_SCANS = ("now", "all")    # what's already there the first time: seen, or new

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
    data_dir: Path = Path(DEFAULT_DATA_DIR)
    library_dir: Path = Path(DEFAULT_LIBRARY_DIR)
    git_token_file: Optional[Path] = None                 # a token for repositories, from a file
    quiet_seconds: int = 120
    max_files: int = 500
    process_timeout_minutes: int = 120                    # 0: no limit
    postprocess_timeout_seconds: int = 300                # 0: no limit
    first_scan: str = "now"     # what's already there the first time: "now" = seen, "all" = new
    scan_seconds: int = 30
    stalled_minutes: int = 30
    max_attempts: int = 2
    staging: str = "reflink-or-copy"
    temp_patterns: Tuple[str, ...] = DEFAULT_TEMP_PATTERNS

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

    def git_sources(self) -> List[contract.Source]:
        """Every repository this hopper's code comes from, once each."""
        found: List[contract.Source] = []
        for command in (self.process, *self.postprocess):
            if command.source.kind == contract.GIT and command.source not in found:
                found.append(command.source)
        return found


# -- the settings that tune a hopper: variable -> (field, how to read it) ---------------------

def _text(raw: str, var: str) -> str:
    return raw


def _number(minimum: int) -> Callable[[str, str], int]:
    """A whole number, at least minimum (0 means no limit, where 0 is allowed)."""
    def read(raw: str, var: str) -> int:
        try:
            value = int(raw)
        except ValueError:
            raise ConfigError(f"{var} must be a whole number, not {raw!r}") from None
        if value < minimum:
            raise ConfigError(f"{var} must be at least 1" if minimum else
                              f"{var} can't be negative (0 means no limit)")
        return value
    return read


def _words(raw: str, var: str) -> Tuple[str, ...]:
    return tuple(raw.split())


SETTINGS: Dict[str, Tuple[str, Callable]] = {
    # when and how much
    "HOPPER_QUIET_SECONDS": ("quiet_seconds", _number(1)),
    "HOPPER_MAX_FILES": ("max_files", _number(1)),
    "HOPPER_PROCESS_TIMEOUT_MINUTES": ("process_timeout_minutes", _number(0)),
    "HOPPER_POSTPROCESS_TIMEOUT_SECONDS": ("postprocess_timeout_seconds", _number(0)),
    "HOPPER_FIRST_SCAN": ("first_scan", _text),
    "HOPPER_SCAN_SECONDS": ("scan_seconds", _number(1)),
    "HOPPER_STALLED_MINUTES": ("stalled_minutes", _number(1)),
    "HOPPER_MAX_ATTEMPTS": ("max_attempts", _number(1)),
    "HOPPER_STAGING": ("staging", _text),
    "HOPPER_TEMP_PATTERNS": ("temp_patterns", _words),
    # repositories behind a token
    "HOPPER_GIT_TOKEN_FILE": ("git_token_file", _text),
    # where its own things are inside the container (rarely changed)
    "HOPPER_DATA_DIR": ("data_dir", _text),
    "HOPPER_LIBRARY_DIR": ("library_dir", _text),
}

# Secrets a hopper reads from its environment but never keeps as settings:
# they're not in Config, so not in the config snapshot (the database, the web
# UI, hopper check), and scripts don't get them (Lifecycle.env drops every
# HOPPER_ variable). The value itself, so it can sit in the stack's env file
# with the group's other secrets; every hopper of the group gets it, so it's
# never an error where it isn't used.
GIT_TOKEN = "HOPPER_GIT_TOKEN"     # the token for repositories (HOPPER_GIT_TOKEN_FILE: from a file)
SECRETS = {GIT_TOKEN}

# Set by hopper for the scripts it runs, so a script that calls `hopper`
# itself doesn't trip over them. (HOPPER_NAME, HOPPER_WORKSPACE and
# HOPPER_LIBRARY_DIR are settings too: scripts get them as well.)
SCRIPT_VARIABLES = {"HOPPER_ENABLED", "HOPPER_JOB", "HOPPER_JOB_DIR", "HOPPER_LABEL",
                    "HOPPER_USER", "HOPPER_CONTAINER", "HOPPER_DRY_RUN", "HOPPER_RESULT",
                    "HOPPER_REASON", "HOPPER_SCRIPT_DIR"}

DEFAULTS = {"output_dir": "processed", "unprocessed_dir": "_unprocessed"}
DEFAULT_PROCESS = Command(contract.Source(contract.HOPPER, contract.MOVE))   # every file, as it arrived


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
    return set(contract.SHAPE) | set(SETTINGS) | SCRIPT_VARIABLES | SECRETS


def configure(hopper: contract.Hopper, settings: Mapping[str, str],
              has_token: bool = False) -> Config:
    """A hopper as it runs: the contract's hopper, hopper's defaults, and its settings."""
    name = hopper.name
    if not NAME_RE.match(name):
        raise ConfigError(f"HOPPER_NAME {name!r} must be lower-case letters, digits, - or _ "
                          "(at most 32, starting with a letter or digit)")
    if name in ("job", "dry") or name.endswith("-dry"):
        # Job names are <name>-0017 and dry runs <name>-dry-0003; these would read ambiguously.
        raise ConfigError(f"HOPPER_NAME can't be {name!r}: \"job\", \"dry\" and names ending "
                          "in -dry would make job names ambiguous")
    source = Path(hopper.input)
    if not source.is_absolute():
        raise ConfigError(f"HOPPER_INPUT must be an absolute path, not {source}")

    def beside(value: Optional[str], default: str) -> Path:
        # A relative folder sits beside the input folder: same parent, same share.
        path = Path(value or default)
        return path if path.is_absolute() else source.parent / path

    raw = {field: read(settings[var].strip(), var) for var, (field, read) in SETTINGS.items()
           if settings.get(var, "").strip() != ""}
    if raw.get("first_scan", "now") not in FIRST_SCANS:
        raise ConfigError("HOPPER_FIRST_SCAN must be \"now\" (what's there counts as seen) "
                          f"or \"all\" (what's there is new), not {raw['first_scan']!r}")
    if raw.get("staging", "reflink-or-copy") not in STAGING_MODES:
        raise ConfigError(f"HOPPER_STAGING must be one of {', '.join(STAGING_MODES)}, "
                          f"not {raw['staging']!r}")
    if "git_token_file" in raw and has_token:
        raise ConfigError("both HOPPER_GIT_TOKEN and HOPPER_GIT_TOKEN_FILE are set: keep one "
                          "(the token itself in the env file, or a file holding it)")
    for key in ("data_dir", "library_dir", "git_token_file"):
        if key in raw:
            raw[key] = Path(raw[key])
    return Config(
        name=name,
        input_dir=source,
        output_dir=beside(hopper.output, DEFAULTS["output_dir"]),
        unprocessed_dir=beside(hopper.unprocessed, DEFAULTS["unprocessed_dir"]),
        workspace_dir=beside(hopper.workspace, f".hopper/{name}"),
        process=hopper.process or DEFAULT_PROCESS,
        postprocess=hopper.postprocess,
        **raw,
    )


def _unknown(var: str, known_names: List[str]) -> str:
    close = difflib.get_close_matches(var, known_names, n=1)
    hint = f" (did you mean {close[0]}?)" if close else " (every setting is in docs/parameters.md)"
    return f"unknown setting {var!r} in the environment{hint}"
