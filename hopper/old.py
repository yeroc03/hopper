"""Old: what a database from before schema 4 says about its hopper.

Until 0.13 the hopper's configuration was kept as a snapshot of ``Config``, in
the ``kv`` table: the folders as paths, the processor and steps as they were
written, and every setting under Config's own name for it. This turns one into
the hopper it described. The upgrade reads it (``db``), and so does a web UI
that meets a hopper which hasn't restarted since (``view``).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional

from .model import Outcome
from .spec import contract, settings
from .spec.contract import Hopper

FIRST_WITH_CONFIGS = 4          # the schema that has a configs table instead


def snapshot(raw: Optional[str]) -> Dict[str, Any]:
    """The kv table's config: {version, id, config}."""
    try:
        found = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def hopper(config: Optional[Mapping[str, Any]]) -> Optional[Hopper]:
    """The hopper a snapshot's config describes; None if it can't be told (from before the
    processor was named by its source, 0.8)."""
    if not config or not config.get("name") or not config.get("input_dir"):
        return None
    try:
        process = contract.read_process(config["process"]) if config.get("process") else None
        steps = contract.read_postprocess("\n".join(config.get("postprocess") or []))
    except (contract.ContractError, TypeError, AttributeError):
        return None
    given = {}
    for setting in settings.SETTINGS:
        value = config.get(setting.field)
        value = tuple(value) if isinstance(value, list) else value
        if value is not None and value != setting.default:
            given[setting.variable] = " ".join(value) if isinstance(value, tuple) else str(value)
    return Hopper(config["name"], config["input_dir"], config.get("output_dir"), config.get("unprocessed_dir"),
                  config.get("workspace_dir"), process, steps, given)


# -- a job's files, as schema 3 kept them ---------------------------------------------------------
#
# One column, reason, said why a file was set aside and then, over it, what had happened to it
# since. These take the two apart as far as that can still be done: a reason that was written
# over is gone for good.

TRASHED = re.compile(r"(deleted by (.+?)) \((.*)\)", re.DOTALL)
RETRIED = re.compile(r"(queued again by retry|put back in the input folder by retry) \((.*)\)", re.DOTALL)
REVERTED = re.compile(r"reverted by (.+?): (.*)", re.DOTALL)
CLASHED = re.compile(r"already in the library as (.*) \(.*\)", re.DOTALL)


@dataclass
class Became:
    """What became of a file, as schema 4 keeps it."""
    decision: Optional[str] = None
    outcome: Optional[str] = None
    wanted_path: Optional[str] = None
    current_path: Optional[str] = None
    fate_note: Optional[str] = None
    reason: Optional[str] = None
    author: Optional[str] = None        # of the reason: None is the job itself


def became(outcome: Optional[str], final_path: Optional[str], reason: Optional[str],
           reverted: Optional[str], reverted_from: Optional[str], made: Optional[str] = None) -> Became:
    """A row of job_files or job_extras (made: its path in output/)."""
    found = Became(outcome=outcome, wanted_path=made or reverted_from, current_path=final_path)
    was_placed = bool(reverted or reverted_from or outcome == Outcome.REVERTING)
    if outcome is None:                                 # being placed when it was cut off
        found.wanted_path, found.current_path = final_path, None
    elif outcome in (Outcome.PROCESSED, Outcome.DUPLICATE):
        found.decision, found.wanted_path, found.fate_note = outcome, final_path, reason
    elif outcome in (Outcome.CONSUMED, Outcome.LOST):
        found.decision, found.fate_note = outcome, reason
    else:
        found.decision = Outcome.PROCESSED if was_placed else Outcome.UNPROCESSED
        said = reason
        if outcome == Outcome.TRASHED and (match := TRASHED.fullmatch(reason or "")):
            deleted, by, before = match.groups()        # cleanup's own (...) is the glob it matched
            found.fate_note, said = (reason, None) if by == "cleanup" else (deleted, before)
        elif outcome == Outcome.RETRIED and (match := RETRIED.fullmatch(reason or "")):
            found.fate_note, said = match.groups()
        elif outcome in (Outcome.TRASHED, Outcome.CLEARED, Outcome.RETRIED):
            found.fate_note, said = reason, None
        if said and (match := REVERTED.fullmatch(said)):
            found.author, said = match.group(1), "reverted: " + match.group(2)
        elif said and (match := CLASHED.fullmatch(said)):
            found.wanted_path = match.group(1)
        found.reason = said or None
    return found


def dry(outcome: Optional[str], final_path: Optional[str], reason: Optional[str],
        made: Optional[str] = None) -> Became:
    """The same for a dry run, where nothing was placed: where each file would have gone."""
    return Became(outcome, outcome, made or final_path, None, reason)
