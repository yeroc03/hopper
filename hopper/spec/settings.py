"""settings: what tunes a hopper, beside what it is (``contract.SHAPE``).

One table, SETTINGS: each setting's variable, its default, how its value is
read, and where it sits in a stack's JSON (``resolved``). hopper's ``config``
fills its Config from it; hop's ``^base(--quiet 10m)`` is the same table by
its options; ``docs/parameters.md`` explains each.

The places are the parts of a hopper:

    preprocess    taking work in: when files are ready, how many make a job,
                  how they're copied
    process       its limits
    postprocess   its limits, the same for every step
    container     where hopper's own things are inside its container; rarely
                  changed, and nothing about what the hopper does
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from .contract import ContractError

STAGING_MODES = ("reflink", "reflink-or-copy", "copy")
FIRST_SCANS = ("now", "all")    # what's already there the first time: seen, or new
GREEDY, LAZY, NO_HASH = "greedy", "lazy", "none"
HASHES = (GREEDY, LAZY, NO_HASH)        # when files are hashed: each arrival, when read anyway, never

# Files that are still being written. A folder holding one of these that is
# still growing isn't quiet yet. Syncthing, browsers and torrent clients.
TEMP_PATTERNS = (".syncthing.*.tmp", "~syncthing~*.tmp", "*.part", "*.partial",
                 "*.crdownload", "*.!qB", "*.!ut")

PREPROCESS = "preprocess"
PROCESS = "process"
POSTPROCESS = "postprocess"
CONTAINER = "container"


# -- how a value is read: from its text, or an error saying what it can be ---------------------

def _text(raw: str, variable: str) -> str:
    return raw


def _number(minimum: int) -> Callable[[str, str], int]:
    """A whole number, at least minimum (0 means no limit, where 0 is allowed)."""
    def read(raw: str, variable: str) -> int:
        try:
            value = int(raw)
        except ValueError:
            raise ContractError(f"{variable} must be a whole number, not {raw!r}") from None
        if value < minimum:
            raise ContractError(f"{variable} must be at least 1" if minimum else
                                f"{variable} can't be negative (0 means no limit)")
        return value
    return read


def _words(raw: str, variable: str) -> Tuple[str, ...]:
    return tuple(raw.split())


def _first_scan(raw: str, variable: str) -> str:
    if raw not in FIRST_SCANS:
        raise ContractError(f"{variable} must be \"now\" (what's there counts as seen) "
                            f"or \"all\" (what's there is new), not {raw!r}")
    return raw


def _one_of(choices: Tuple[str, ...]) -> Callable[[str, str], str]:
    def read(raw: str, variable: str) -> str:
        if raw not in choices:
            raise ContractError(f"{variable} must be one of {', '.join(choices)}, not {raw!r}")
        return raw
    return read


# -- the table ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class Setting:
    variable: str                       # HOPPER_STALLED_MINUTES
    field: str                          # stalled_minutes: its name in hopper's Config
    default: Any
    read: Callable[[str, str], Any]     # (its text, its variable) -> its value
    place: str                          # the part of a hopper it belongs to
    key: str = ""                       # stalled_seconds: its name in the JSON
    seconds: Optional[int] = None       # a time: how many seconds one of it is (60)
    option: Optional[str] = None        # --stalled: its name in hop's ^base


SETTINGS = (
    Setting("HOPPER_QUIET_SECONDS", "quiet_seconds", 120, _number(1), PREPROCESS, "quiet_seconds", 1, "--quiet"),
    Setting("HOPPER_STALLED_MINUTES", "stalled_minutes", 30, _number(1), PREPROCESS, "stalled_seconds", 60,
            "--stalled"),
    Setting("HOPPER_SCAN_SECONDS", "scan_seconds", 30, _number(1), PREPROCESS, "scan_seconds", 1, "--scan"),
    Setting("HOPPER_MAX_FILES", "max_files", 500, _number(1), PREPROCESS, "max_files", None, "--max-files"),
    Setting("HOPPER_STAGING", "staging", "reflink-or-copy", _one_of(STAGING_MODES), PREPROCESS, "staging", None,
            "--staging"),
    Setting("HOPPER_FIRST_SCAN", "first_scan", "now", _first_scan, PREPROCESS, "first_scan", None, "--first-scan"),
    Setting("HOPPER_TEMP_PATTERNS", "temp_patterns", TEMP_PATTERNS, _words, PREPROCESS, "temp_patterns", None,
            "--temp-patterns"),
    Setting("HOPPER_HASH", "hash", LAZY, _one_of(HASHES), PREPROCESS, "hash", None, "--hash"),
    Setting("HOPPER_PROCESS_TIMEOUT_MINUTES", "process_timeout_minutes", 120, _number(0), PROCESS,
            "timeout_seconds", 60),                                                     # 0: no limit
    Setting("HOPPER_MAX_ATTEMPTS", "max_attempts", 2, _number(1), PROCESS, "max_attempts"),
    Setting("HOPPER_POSTPROCESS_TIMEOUT_SECONDS", "postprocess_timeout_seconds", 300, _number(0), POSTPROCESS,
            "timeout_seconds", 1),                                                      # 0: no limit
    Setting("HOPPER_GIT_TOKEN_FILE", "git_token_file", None, _text, CONTAINER),
    Setting("HOPPER_DATA_DIR", "data_dir", "/data", _text, CONTAINER),
    Setting("HOPPER_LIBRARY_DIR", "library_dir", "/usr/share/hopper", _text, CONTAINER),
    Setting("HOPPER_CONFIG_DIR", "config_dir", "/config", _text, CONTAINER),
)
# Not settings: what a hopper reads from its environment and never keeps. The token
# for repositories, itself, so it can sit in the stack's env file with the other secrets.
GIT_TOKEN = "HOPPER_GIT_TOKEN"
SECRETS = (GIT_TOKEN,)
NO_SECRET = ("PUID", "PGID", "TZ")      # and what's plainly none: who a hopper runs as, and where

BY_VARIABLE: Dict[str, Setting] = {setting.variable: setting for setting in SETTINGS}
DEFAULTS: Dict[str, Any] = {setting.field: setting.default for setting in SETTINGS}


def of(place: str) -> Tuple[Setting, ...]:
    """A place's settings, in the order the JSON has them."""
    return tuple(setting for setting in SETTINGS if setting.place == place)


def read(given: Mapping[str, str]) -> Dict[str, Any]:
    """The values these variables give, by field; a blank one is as good as unset, and
    what isn't a setting is left alone."""
    return {setting.field: setting.read(given[setting.variable].strip(), setting.variable)
            for setting in SETTINGS if given.get(setting.variable, "").strip()}


def problem(variable: str, value: str) -> Optional[str]:
    """What's wrong with a value for a setting, or None. A blank one is wrong here: it's
    written to be read, and hopper takes it as unset."""
    if variable not in BY_VARIABLE:
        return f"{variable} isn't one of hopper's settings"
    if not value.strip():
        return f"{variable} has no value"
    try:
        BY_VARIABLE[variable].read(value.strip(), variable)
    except ContractError as error:
        return str(error)
    return None
