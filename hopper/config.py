"""Config: one hopper, set up entirely from the environment.

A hopper is one container that watches one folder. Everything it needs to
know comes from ``HOPPER_`` variables, so a hopper is made by writing a
compose service and nothing else. ``SETTINGS`` below is the whole list;
``docs/parameters.md`` explains each.

Any other variable starting with ``HOPPER_`` is an error, with a "did you
mean" hint, so a typo stops the container at once instead of being ignored.
Variables without the prefix are passed to scripts untouched.

Folders: ``HOPPER_INPUT`` is an absolute path; the output, unprocessed and
workspace folders may be relative, and then sit beside the input folder, in
the same share.

Nothing here touches the disk: folders are checked later by ``hopper check``
and by the manager.
"""
from __future__ import annotations

import difflib
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Tuple

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

STAGING_MODES = ("reflink", "reflink-or-copy", "copy")

# Files that are still being written. A folder holding one of these that is
# still growing isn't quiet yet. Syncthing, browsers and torrent clients.
DEFAULT_TEMP_PATTERNS = (".syncthing.*.tmp", "~syncthing~*.tmp", "*.part", "*.partial",
                         "*.crdownload", "*.!qB", "*.!ut")

DEFAULT_DATA_DIR = "/data"
DEFAULT_PROCESS_DIR = "/process"
DEFAULT_POSTPROCESS_DIR = "/postprocess"
DEFAULT_LIBRARY_DIR = "/usr/share/hopper/scripts"

NOTHING = ("none", "null")      # HOPPER_PROCESS or HOPPER_POSTPROCESS: nothing at all
FIRST_SCANS = ("now", "all")    # what's already there the first time: seen, or new


class ConfigError(Exception):
    """The config can't be used. The message says what to fix."""


Command = Tuple[str, ...]          # a script's name, then its own arguments


@dataclass(frozen=True)
class Config:
    """Everything one hopper is set up with."""
    name: str
    input_dir: Path
    output_dir: Path
    unprocessed_dir: Path
    workspace_dir: Path
    data_dir: Path = Path(DEFAULT_DATA_DIR)
    process_dir: Path = Path(DEFAULT_PROCESS_DIR)
    postprocess_dir: Path = Path(DEFAULT_POSTPROCESS_DIR)
    library_dir: Path = Path(DEFAULT_LIBRARY_DIR)
    process: Optional[Command] = None                     # None: . (the module); (): none
    process_repo: Optional[str] = None                    # the module from git: URL[@ref]
    git_token_file: Optional[Path] = None                 # a token for process_repo, from a file
    postprocess: Optional[Tuple[Command, ...]] = None     # None: every script; (): none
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

    def spaces(self) -> Dict[str, Path]:
        """The four folders a hopper works in, by the names they have in its container."""
        return {"input": self.input_dir, "output": self.output_dir,
                "unprocessed": self.unprocessed_dir, "workspace": self.workspace_dir}


# -- the settings: variable -> (field, how to read it) --------------------------------------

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


def _command(raw: str, var: str) -> Command:
    # One command: new lines are only spaces, so a long rule list can be laid
    # out on lines in YAML. "none" (or "null"): nothing runs, and every file of
    # a job is set aside, raw.
    commands = split_commands(raw.replace("\n", " "), var)
    if len(commands) != 1:
        raise ConfigError(f"{var} is one script (and its arguments), not {raw!r}")
    if commands[0][0] in NOTHING:
        if len(commands[0]) > 1:
            raise ConfigError(f"{var}: {commands[0][0]!r} takes no arguments")
        return ()
    _check_script_name(commands[0][0], var)
    return tuple(commands[0])


def _commands(raw: str, var: str) -> Tuple[Command, ...]:
    # "none" (or "null") means no postprocess steps at all; a blank variable is
    # treated as unset, which means "every script in /postprocess", as does a
    # step written "*" among the others: cleanup; *; delete.
    commands = split_commands(raw, var)
    nothing = [c[0] for c in commands if c[0] in NOTHING]
    if nothing:
        if len(commands) > 1 or len(commands[0]) > 1:
            raise ConfigError(f"{var}: {nothing[0]!r} means no steps, so it stands alone")
        return ()
    for c in commands:
        if c[0] == "*":
            if len(c) > 1:
                raise ConfigError(f"{var}: '*' (every script in /postprocess) takes no arguments")
            continue
        _check_script_name(c[0], var)
    return tuple(tuple(c) for c in commands)


def _words(raw: str, var: str) -> Tuple[str, ...]:
    return tuple(raw.split())


SETTINGS: Dict[str, Tuple[str, Callable]] = {
    # what this hopper is and where it works
    "HOPPER_NAME": ("name", _text),
    "HOPPER_INPUT": ("input_dir", _text),
    "HOPPER_OUTPUT": ("output_dir", _text),
    "HOPPER_UNPROCESSED": ("unprocessed_dir", _text),
    "HOPPER_WORKSPACE": ("workspace_dir", _text),
    # what it runs
    "HOPPER_PROCESS": ("process", _command),
    "HOPPER_POSTPROCESS": ("postprocess", _commands),
    "HOPPER_PROCESS_REPO": ("process_repo", _text),
    "HOPPER_GIT_TOKEN_FILE": ("git_token_file", _text),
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
    # where its own things are inside the container (rarely changed)
    "HOPPER_DATA_DIR": ("data_dir", _text),
    "HOPPER_PROCESS_DIR": ("process_dir", _text),
    "HOPPER_POSTPROCESS_DIR": ("postprocess_dir", _text),
    "HOPPER_LIBRARY_DIR": ("library_dir", _text),
}

# Secrets a hopper reads from its environment but never keeps as settings:
# they're not in Config, so not in the config snapshot (the database, the web
# UI, hopper check), and scripts don't get them (Lifecycle.env drops every
# HOPPER_ variable). The value itself, so it can sit in the stack's env file
# with the group's other secrets; every hopper of the group gets it, so it's
# never an error where it isn't used.
GIT_TOKEN = "HOPPER_GIT_TOKEN"     # the token for HOPPER_PROCESS_REPO (HOPPER_GIT_TOKEN_FILE: from a file)
SECRETS = {GIT_TOKEN}

# Set by hopper for the scripts it runs, so a script that calls `hopper`
# itself doesn't trip over them. (HOPPER_NAME, HOPPER_WORKSPACE and
# HOPPER_LIBRARY_DIR are settings too: scripts get them as well.)
SCRIPT_VARIABLES = {"HOPPER_ENABLED", "HOPPER_JOB", "HOPPER_JOB_DIR", "HOPPER_LABEL",
                    "HOPPER_USER", "HOPPER_CONTAINER", "HOPPER_DRY_RUN", "HOPPER_RESULT",
                    "HOPPER_REASON", "HOPPER_SCRIPT_DIR"}

DEFAULTS = {"output_dir": "processed", "unprocessed_dir": "_unprocessed"}


# -- loading ------------------------------------------------------------------------------

def load(env: Optional[Mapping[str, str]] = None) -> Config:
    """The hopper's config, from the environment."""
    import os
    env = dict(os.environ if env is None else env)
    for var in env:
        if var.startswith("HOPPER_") and var not in SETTINGS and var not in SCRIPT_VARIABLES \
                and var not in SECRETS:
            raise ConfigError(_unknown(var, sorted(SETTINGS)))
    raw = {field: read(env[var], var) for var, (field, read) in SETTINGS.items()
           if env.get(var, "").strip() != ""}

    name = raw.get("name")
    if not name:
        raise ConfigError("HOPPER_NAME is required: the hopper's name (lower case, digits, - and _)")
    if not NAME_RE.match(name):
        raise ConfigError(f"HOPPER_NAME {name!r} must be lower-case letters, digits, - or _ "
                          "(at most 32, starting with a letter or digit)")
    if name in ("job", "dry") or name.endswith("-dry"):
        # Job names are <name>-0017 and dry runs <name>-dry-0003; these would read ambiguously.
        raise ConfigError(f"HOPPER_NAME can't be {name!r}: \"job\", \"dry\" and names ending "
                          "in -dry would make job names ambiguous")
    if "input_dir" not in raw:
        raise ConfigError("HOPPER_INPUT is required: the folder this hopper watches")
    source = Path(raw["input_dir"])
    if not source.is_absolute():
        raise ConfigError(f"HOPPER_INPUT must be an absolute path, not {source}")

    def beside(key: str, default: str) -> Path:
        # A relative folder sits beside the input folder: same parent, same share.
        path = Path(raw.get(key, default))
        return path if path.is_absolute() else source.parent / path

    if raw.get("first_scan", "now") not in FIRST_SCANS:
        raise ConfigError("HOPPER_FIRST_SCAN must be \"now\" (what's there counts as seen) "
                          f"or \"all\" (what's there is new), not {raw['first_scan']!r}")
    if raw.get("staging", "reflink-or-copy") not in STAGING_MODES:
        raise ConfigError(f"HOPPER_STAGING must be one of {', '.join(STAGING_MODES)}, "
                          f"not {raw['staging']!r}")
    if "process_repo" in raw:
        raw["process_repo"] = raw["process_repo"].strip()
        split_repo(raw["process_repo"])                   # says what's wrong, if anything is
    elif "git_token_file" in raw:
        raise ConfigError("HOPPER_GIT_TOKEN_FILE is only for HOPPER_PROCESS_REPO, which isn't set")
    if "git_token_file" in raw and env.get(GIT_TOKEN, "").strip():
        raise ConfigError("both HOPPER_GIT_TOKEN and HOPPER_GIT_TOKEN_FILE are set: keep one "
                          "(the token itself in the env file, or a file holding it)")
    for key in ("data_dir", "process_dir", "postprocess_dir", "library_dir", "git_token_file"):
        if key in raw:
            raw[key] = Path(raw[key])

    fields = {k: v for k, v in raw.items()
              if k not in ("input_dir", "output_dir", "unprocessed_dir", "workspace_dir")}
    return Config(
        input_dir=source,
        output_dir=beside("output_dir", DEFAULTS["output_dir"]),
        unprocessed_dir=beside("unprocessed_dir", DEFAULTS["unprocessed_dir"]),
        workspace_dir=beside("workspace_dir", f".hopper/{name}"),
        **fields,
    )


def split_commands(raw: str, var: str = "scripts") -> List[List[str]]:
    """Script command lines, written as in a shell: words are separated by spaces
    and can be quoted; scripts are separated by ; or new lines.

    'cleanup "*.nfo" "*.txt"; notify problems'  ->  [[cleanup, *.nfo, *.txt], [notify, problems]]
    """
    commands: List[List[str]] = []
    for line in raw.splitlines():
        lexer = shlex.shlex(line, posix=True, punctuation_chars=";")
        lexer.whitespace_split = True
        current: List[str] = []
        try:
            for token in lexer:
                if token and set(token) == {";"}:
                    if current:
                        commands.append(current)
                    current = []
                else:
                    current.append(token)
        except ValueError as exc:
            raise ConfigError(f"{var}: {exc} in {line!r}") from None
        if current:
            commands.append(current)
    return commands


def split_repo(spec: str) -> Tuple[str, Optional[str]]:
    """HOPPER_PROCESS_REPO as (URL, ref): the ref is what follows the last @, if that @
    comes after the URL's last / and what follows it has no : (refs can't), so
    git@gitea:doug/m.git is a URL without a ref. No ref means the default branch.

    'https://gitea.home.lan/doug/m.git@v1.3'  ->  ('https://gitea.home.lan/doug/m.git', 'v1.3')
    """
    at = spec.rfind("@")
    if at > spec.rfind("/") and ":" not in spec[at + 1:]:
        url, ref = spec[:at], spec[at + 1:]
        if not ref:
            raise ConfigError(f"HOPPER_PROCESS_REPO {spec!r} ends in @: name a tag, branch "
                              "or commit after it, or leave the @ out for the default branch")
    else:
        url, ref = spec, None
    if not url or any(c.isspace() for c in spec):
        raise ConfigError(f"HOPPER_PROCESS_REPO must be a git URL, then @ and a tag, branch "
                          f"or commit (optional), not {spec!r}")
    return url, ref


def _check_script_name(name: str, var: str) -> None:
    if name == ".":                     # HOPPER_PROCESS: the module mounted at /process
        return
    if not name or "/" in name or name.startswith("."):
        raise ConfigError(f"{var}: script name {name!r} must be a plain file name, "
                          "found in /process (or /postprocess) or hopper's own library")


def _unknown(var: str, known: List[str]) -> str:
    close = difflib.get_close_matches(var, known, n=1)
    hint = f" (did you mean {close[0]}?)" if close else " (every setting is in docs/parameters.md)"
    return f"unknown setting {var!r} in the environment{hint}"
