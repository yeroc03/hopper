"""Config: what each pipeline watches, where its results go, which scripts run.

There are two sources, and a container can use either or both:

- Environment variables (``HOPPER_*``) describe one pipeline. That's enough
  for most containers, and it's what makes a hopper easy to set up from a
  compose file or Portainer: no config file at all.
- A TOML file (``HOPPER_CONFIG``) describes one or more pipelines. Settings
  at the top of the file are defaults for every ``[[pipeline]]`` in it.

Global settings (timing, folders hopper keeps its own things in) can come from
either. The environment wins, so a compose file can override a value without
editing the file. Unknown keys and variables are errors, so a typo stops the
container at start instead of being ignored.

Nothing here touches the disk beyond reading the file: folders are checked
later by ``hopper check`` and by the manager.
"""
from __future__ import annotations

import os
import re
import shlex
import socket
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Tuple

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

STAGING_MODES = ("reflink", "reflink-or-copy", "copy")

# Files that are still being written. A folder holding one of these that is
# still growing isn't quiet yet. Syncthing, browsers and torrent clients.
DEFAULT_TEMP_PATTERNS = (".syncthing.*.tmp", "~syncthing~*.tmp", "*.part", "*.partial",
                         "*.crdownload", "*.!qB", "*.!ut")


class ConfigError(Exception):
    """The config can't be used. The message says what to fix."""


@dataclass(frozen=True)
class Settings:
    """Container-wide settings."""
    instance: str                      # this hopper's name: labels, alerts, the web UI
    data_dir: Path                     # database, logs, requests, reports
    scripts_dir: Path                  # your scripts: process/ and postprocess/
    library_dir: Path                  # the scripts that ship in the image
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
    def requests_dir(self) -> Path:
        return self.data_dir / "requests"

    @property
    def heartbeat(self) -> Path:
        return self.data_dir / "heartbeat"


@dataclass(frozen=True)
class Pipeline:
    """One watch folder, its scripts, and its two exits."""
    name: str
    watch_dir: Path
    scratch_dir: Path
    processed_dir: Path
    unprocessed_dir: Path
    # A script is a command: its name, then its own arguments, ("suffix", "_%Y%m%d").
    process_script: Optional[Tuple[str, ...]] = None     # None: found by name in process/
    postprocess_scripts: Optional[Tuple[Tuple[str, ...], ...]] = None   # None: every script in postprocess/
    quiet_seconds: int = 120
    max_files: int = 500
    process_timeout_minutes: int = 120                    # 0: no limit
    postprocess_timeout_seconds: int = 300                # 0: no limit
    first_scan: str = "now"     # what's already there the first time: "now" = seen, "null" = new

    def folders(self) -> Dict[str, Path]:
        return {"watch_dir": self.watch_dir, "scratch_dir": self.scratch_dir,
                "processed_dir": self.processed_dir, "unprocessed_dir": self.unprocessed_dir}


@dataclass(frozen=True)
class Config:
    settings: Settings
    pipelines: Tuple[Pipeline, ...] = field(default_factory=tuple)

    def pipeline(self, name: str) -> Pipeline:
        for p in self.pipelines:
            if p.name == name:
                return p
        raise KeyError(name)

    @property
    def names(self) -> List[str]:
        return [p.name for p in self.pipelines]


# -- the keys, with the type each one takes -------------------------------------------

GLOBAL_KEYS = {
    "instance": str, "data_dir": str, "scripts_dir": str, "library_dir": str,
    "scan_seconds": int, "stalled_minutes": int, "max_attempts": int,
    "staging": str, "temp_patterns": list,
}
PIPELINE_KEYS = {
    "name": str, "watch_dir": str, "scratch_dir": str, "processed_dir": str,
    "unprocessed_dir": str, "process_script": (str, list), "postprocess_scripts": list,
    "quiet_seconds": int, "max_files": int, "process_timeout_minutes": int,
    "postprocess_timeout_seconds": int, "first_scan": str,
}
# Pipeline keys that may also sit at the top of a file, as defaults.
PIPELINE_DEFAULT_KEYS = set(PIPELINE_KEYS) - {"name", "watch_dir"}

PIPELINE_DEFAULTS = {
    "scratch_dir": ".hopper", "processed_dir": "processed", "unprocessed_dir": "_unprocessed",
    "quiet_seconds": 120, "max_files": 500, "process_timeout_minutes": 120,
    "postprocess_timeout_seconds": 300, "first_scan": "now",
}

# Environment variables: HOPPER_<KEY>. These hold one pipeline's settings ...
ENV_PIPELINE = {
    "HOPPER_NAME": "name", "HOPPER_WATCH_DIR": "watch_dir", "HOPPER_SCRATCH_DIR": "scratch_dir",
    "HOPPER_PROCESSED_DIR": "processed_dir", "HOPPER_UNPROCESSED_DIR": "unprocessed_dir",
    "HOPPER_PROCESS": "process_script", "HOPPER_POSTPROCESS": "postprocess_scripts",
    "HOPPER_QUIET_SECONDS": "quiet_seconds", "HOPPER_MAX_FILES": "max_files",
    "HOPPER_PROCESS_TIMEOUT_MINUTES": "process_timeout_minutes",
    "HOPPER_POSTPROCESS_TIMEOUT_SECONDS": "postprocess_timeout_seconds",
    "HOPPER_FIRST_SCAN": "first_scan",
}
# ... and these the container's.
ENV_GLOBAL = {
    "HOPPER_INSTANCE": "instance", "HOPPER_DATA_DIR": "data_dir",
    "HOPPER_SCRIPTS_DIR": "scripts_dir", "HOPPER_LIBRARY_DIR": "library_dir",
    "HOPPER_SCAN_SECONDS": "scan_seconds", "HOPPER_STALLED_MINUTES": "stalled_minutes",
    "HOPPER_MAX_ATTEMPTS": "max_attempts", "HOPPER_STAGING": "staging",
    "HOPPER_TEMP_PATTERNS": "temp_patterns",
}
ENV_OTHER = {"HOPPER_CONFIG"}   # read, but not a setting itself
# Set by hopper for the scripts it runs, so a script that calls `hopper`
# itself doesn't trip over them.
ENV_SCRIPT = {"HOPPER_PIPELINE", "HOPPER_JOB", "HOPPER_JOB_DIR", "HOPPER_LABEL", "HOPPER_USER",
              "HOPPER_DRY_RUN", "HOPPER_RESULT", "HOPPER_REASON", "HOPPER_SCRIPT_DIR"}

DEFAULT_DATA_DIR = "/data"
DEFAULT_SCRIPTS_DIR = "/scripts"
DEFAULT_LIBRARY_DIR = "/usr/share/hopper/scripts"


# -- loading ------------------------------------------------------------------------------

def load(env: Optional[Mapping[str, str]] = None) -> Config:
    """Build the config from the environment and, if it names one, a TOML file."""
    env = dict(os.environ if env is None else env)
    _check_env_names(env)

    file_data: Dict = {}
    if env.get("HOPPER_CONFIG"):
        file_data = _read_toml(Path(env["HOPPER_CONFIG"]))

    top = {k: v for k, v in file_data.items() if k != "pipeline"}
    for key in top:
        if key not in GLOBAL_KEYS and key not in PIPELINE_DEFAULT_KEYS:
            raise ConfigError(_unknown(key, "at the top of the config file",
                                       list(GLOBAL_KEYS) + sorted(PIPELINE_DEFAULT_KEYS)))
    global_raw = {k: v for k, v in top.items() if k in GLOBAL_KEYS}
    for var, key in ENV_GLOBAL.items():          # the environment wins
        if env.get(var, "") != "":
            global_raw[key] = _from_env(key, env[var], GLOBAL_KEYS[key])

    pipelines: List[Pipeline] = []
    file_defaults = {k: v for k, v in top.items() if k in PIPELINE_DEFAULT_KEYS}
    blocks = file_data.get("pipeline", [])
    if not isinstance(blocks, list):
        raise ConfigError("pipeline must be a list of [[pipeline]] tables")
    for i, block in enumerate(blocks, 1):
        if not isinstance(block, dict):
            raise ConfigError(f"[[pipeline]] number {i} must be a table")
        for key in block:
            if key not in PIPELINE_KEYS:
                raise ConfigError(_unknown(key, f"in [[pipeline]] number {i}", list(PIPELINE_KEYS)))
        pipelines.append(_pipeline({**file_defaults, **block}, f"[[pipeline]] number {i}"))

    env_pipe = {key: _from_env(key, env[var], PIPELINE_KEYS[key])
                for var, key in ENV_PIPELINE.items() if env.get(var, "") != ""}
    if env_pipe:
        if "watch_dir" not in env_pipe:
            raise ConfigError("HOPPER_WATCH_DIR is required when other HOPPER_ pipeline "
                              "variables are set (" + ", ".join(sorted(
                                  v for v, k in ENV_PIPELINE.items() if k in env_pipe)) + ")")
        if "name" not in env_pipe:
            raise ConfigError("HOPPER_NAME is required with HOPPER_WATCH_DIR")
        pipelines.append(_pipeline(env_pipe, "the HOPPER_ environment variables"))

    names = [p.name for p in pipelines]
    dupes = sorted({n for n in names if names.count(n) > 1})
    if dupes:
        raise ConfigError(f"pipeline names must be unique: {', '.join(dupes)}")

    instance = global_raw.get("instance") or (names[0] if len(names) == 1 else None) \
        or _hostname()
    settings = _settings({**global_raw, "instance": instance})
    return Config(settings=settings, pipelines=tuple(pipelines))


def _read_toml(path: Path) -> Dict:
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except FileNotFoundError:
        raise ConfigError(f"HOPPER_CONFIG names {path}, which doesn't exist") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from None


def _check_env_names(env: Mapping[str, str]) -> None:
    known = set(ENV_PIPELINE) | set(ENV_GLOBAL) | ENV_OTHER | ENV_SCRIPT
    for var in env:
        if var.startswith("HOPPER_") and var not in known:
            raise ConfigError(_unknown(var, "in the environment", sorted(known)))


def _from_env(key: str, raw: str, kind):
    """An environment variable's text as the type its key takes."""
    if kind is int:
        try:
            return int(raw)
        except ValueError:
            raise ConfigError(f"{key} must be a whole number, not {raw!r}") from None
    if key == "process_script":
        commands = split_commands(raw, key)
        if len(commands) != 1:
            raise ConfigError(f"{key} is one script (and its arguments), not {raw!r}")
        return commands[0]
    if key == "postprocess_scripts":
        # "none" (or "-") means no postprocess scripts at all; a blank
        # variable is treated as unset, which means "every script in postprocess/".
        if raw.strip() in ("none", "-"):
            return []
        return split_commands(raw, key)
    if kind is list:
        return raw.split()
    return raw


def split_commands(raw: str, key: str = "scripts") -> List[List[str]]:
    """Script command lines, written as in a shell: words are separated by spaces
    and can be quoted; scripts are separated by ; or new lines.

    'cleanup "*.nfo" "*.txt"; gotify problems'  ->  [[cleanup, *.nfo, *.txt], [gotify, problems]]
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
            raise ConfigError(f"{key}: {exc} in {line!r}") from None
        if current:
            commands.append(current)
    return commands


def _settings(raw: Dict) -> Settings:
    for key, value in raw.items():
        _check_type(key, value, GLOBAL_KEYS[key], "setting")
    instance = raw["instance"]
    if not NAME_RE.match(instance):
        raise ConfigError(f"instance {instance!r} must be lower-case letters, digits, - or _ "
                          "(at most 32, starting with a letter or digit)")
    staging = raw.get("staging", "reflink-or-copy")
    if staging not in STAGING_MODES:
        raise ConfigError(f"staging must be one of {', '.join(STAGING_MODES)}, not {staging!r}")
    numbers = {k: raw[k] for k in ("scan_seconds", "stalled_minutes", "max_attempts") if k in raw}
    for key, value in numbers.items():
        if value < 1:
            raise ConfigError(f"{key} must be at least 1")
    temp = raw.get("temp_patterns")
    return Settings(
        instance=instance,
        data_dir=Path(raw.get("data_dir", DEFAULT_DATA_DIR)),
        scripts_dir=Path(raw.get("scripts_dir", DEFAULT_SCRIPTS_DIR)),
        library_dir=Path(raw.get("library_dir", DEFAULT_LIBRARY_DIR)),
        staging=staging,
        temp_patterns=tuple(temp) if temp is not None else DEFAULT_TEMP_PATTERNS,
        **numbers,
    )


def _pipeline(raw: Dict, where: str) -> Pipeline:
    for key, value in raw.items():
        _check_type(key, value, PIPELINE_KEYS[key], f"{key} ({where})")
    for key in ("name", "watch_dir"):
        if key not in raw:
            raise ConfigError(f"{where} needs {key}")
    name = raw["name"]
    if not NAME_RE.match(name):
        raise ConfigError(f"pipeline name {name!r} must be lower-case letters, digits, - or _ "
                          "(at most 32, starting with a letter or digit)")
    watch = Path(raw["watch_dir"])
    if not watch.is_absolute():
        raise ConfigError(f"{name}: watch_dir must be an absolute path, not {watch}")
    values = {**PIPELINE_DEFAULTS, **raw}

    def beside(key: str) -> Path:
        # A relative folder sits beside the watch folder: same parent, same share.
        path = Path(values[key])
        return path if path.is_absolute() else watch.parent / path

    for key in ("quiet_seconds", "max_files"):
        if values[key] < 1:
            raise ConfigError(f"{name}: {key} must be at least 1")
    for key in ("process_timeout_minutes", "postprocess_timeout_seconds"):
        if values[key] < 0:
            raise ConfigError(f"{name}: {key} can't be negative (0 means no limit)")

    if values["first_scan"] not in ("now", "null"):
        raise ConfigError(f"{name}: first_scan must be \"now\" (what's there counts as seen) "
                          f"or \"null\" (what's there is new), not {values['first_scan']!r}")

    post = values.get("postprocess_scripts")
    if post is not None:
        post = tuple(_command(entry, name, "postprocess_scripts entry") for entry in post)
    process = values.get("process_script")
    if process is not None:
        process = _command(process, name, "process_script")

    return Pipeline(
        name=name, watch_dir=watch, scratch_dir=beside("scratch_dir"),
        processed_dir=beside("processed_dir"), unprocessed_dir=beside("unprocessed_dir"),
        process_script=process, postprocess_scripts=post,
        quiet_seconds=values["quiet_seconds"], max_files=values["max_files"],
        process_timeout_minutes=values["process_timeout_minutes"],
        postprocess_timeout_seconds=values["postprocess_timeout_seconds"],
        first_scan=values["first_scan"],
    )


def _command(entry, pipeline: str, what: str) -> Tuple[str, ...]:
    """A script to run: "name", or ["name", "arg", ...]."""
    if isinstance(entry, str):
        entry = [entry]
    if not isinstance(entry, list) or not entry or not all(isinstance(e, str) for e in entry):
        raise ConfigError(f"{pipeline}: {what} must be a name, or a list of a name and its "
                          "arguments")
    _check_script_name(entry[0], pipeline)
    return tuple(entry)


def _check_script_name(name: str, pipeline: str) -> None:
    if not name or "/" in name or name.startswith("."):
        raise ConfigError(f"{pipeline}: script name {name!r} must be a plain file name, "
                          "found in your scripts folder or hopper's own")


def _check_type(key: str, value, kind, label: str) -> None:
    ok = isinstance(value, kind) and not (kind is int and isinstance(value, bool))
    if not ok:
        raise ConfigError(f"{label} must be {_kind_name(kind)}, not {value!r}")
    if kind is list and key == "temp_patterns" and not all(isinstance(v, str) for v in value):
        raise ConfigError("temp_patterns must be a list of patterns")


def _kind_name(kind) -> str:
    if isinstance(kind, tuple):
        return " or ".join(_kind_name(k) for k in kind)
    return {str: "text", int: "a whole number", list: "a list"}[kind]


def _unknown(key: str, where: str, known: List[str]) -> str:
    import difflib
    close = difflib.get_close_matches(key, known, n=1)
    hint = f" (did you mean {close[0]}?)" if close else ""
    return f"unknown setting {key!r} {where}{hint}"


def _hostname() -> str:
    name = re.sub(r"[^a-z0-9_-]", "-", socket.gethostname().lower())[:32].strip("-_")
    return name if NAME_RE.match(name or "") else "hopper"


def with_pipelines(cfg: Config, *pipelines: Pipeline) -> Config:
    """A copy of cfg with other pipelines (tests and dry runs use this)."""
    return replace(cfg, pipelines=tuple(pipelines))
