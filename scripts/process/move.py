#!/usr/bin/env python3
# /// script
# requires-python = ">=3.13"
# ///
"""move (also copy and rename, links to it): put each file where a template says,
choosing files with globs. Runs on any two folders: move.py INPUT OUTPUT [GLOB...] [TEMPLATE]...

A module works on the job's own copies, so the three names do the same thing:
your originals are only ever changed by the delete step.

Rules read like cp and mv: the files, then where they go.

    move *.sh scripts/{name}                     the scripts into scripts/, flattened
    move *.txt *.md {parent}/text/{name}         two kinds, one destination
    move *.pdf {parent}/{stem}_{mtime}{suffix}   a date before the extension
    move {mtime:%Y/%m}/{name}                    every file, into month folders
    move                                         every file, as it arrived
    move ""                                      nothing placed: every file left

A token with a {field} in it is a destination; any other token is a glob. Globs collect
until a destination closes the rule. Globs with no destination after them, or no tokens
at all, place files as they arrived ({parent}/{name}). A destination with no globs
takes every file left, so it can only come last. The first rule that names a file
takes it; a file no rule names stays, with the reason.

The fields, for a file that arrived as Taxes/w2.pdf:

    {parent}   the folder it arrived in        Taxes   (at the top: nothing)
    {name}     its name                        w2.pdf
    {stem}     its name without the extension  w2
    {suffix}   the extension, with its dot     .pdf
    {date}     when the job ran                {date:%Y-%m-%d}  -> 2026-11-25
    {mtime}    when the file was modified      {mtime:%Y/%m}    -> 2024/07

A field takes a format after a colon: strftime codes for {date} and {mtime} (alone
they're %Y-%m-%d), Python's string formats for the others ({stem:.40}). {{ and }}
are a brace.

Globs are pathlib's (PurePath.full_match), matched against the file's path where it
arrived, case ignored: *.jpg is a name at any depth, a leading / anchors at the top,
** is any number of folders. Quote them when running this by hand.

What a file couldn't be placed for goes, one line each, into the job's .reasons.
"""
import os
import shutil
import string
import sys
from datetime import datetime
from pathlib import Path, PurePosixPath

ME = "move"                                 # how its messages begin
FIELDS = ("parent", "name", "stem", "suffix", "date", "mtime")
DEFAULT_TEMPLATE = "{parent}/{name}"


class RuleError(Exception):
    """The rules can't be used: nothing is moved."""


class Date:
    """A time in a template: strftime codes as its format, %Y-%m-%d when there's none."""
    def __init__(self, dt):
        self.dt = dt

    def __format__(self, spec):
        return self.dt.strftime(spec or "%Y-%m-%d")


SAMPLE = {"parent": "a", "name": "b.c", "stem": "b", "suffix": ".c",
          "date": Date(datetime(2026, 1, 2)), "mtime": Date(datetime(2026, 1, 2))}


# -- the rules --------------------------------------------------------------------------------

def is_template(token):
    return "{" in token or "}" in token


def is_valid_template(text):
    """Raise RuleError, saying what's wrong, if a destination can't be used."""
    try:
        fields = [f for _, f, _, _ in string.Formatter().parse(text) if f is not None]
    except ValueError as exc:
        raise RuleError(f"{text!r}: {exc}") from None
    for f in fields:
        if f not in FIELDS:
            raise RuleError(f"{text!r}: no field {{{f}}}; the fields are "
                            + " ".join("{%s}" % f for f in FIELDS))
    if not fields:
        raise RuleError(f"{text!r} has no field: write {{name}} (or another) for the file's name")
    if text.startswith("/") or ".." in text.split("/"):
        raise RuleError(f"{text!r}: a destination is a path inside the output (no leading /, no ..)")
    try:
        text.format_map(SAMPLE)
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        raise RuleError(f"{text!r}: {exc}") from None


def parse(tokens):
    """[(template, filter_pattern)], in order, checked."""
    rules, filter_pattern = [], []
    for token in tokens:
        if is_template(token):
            is_valid_template(token)
            rules.append((token, filter_pattern))
            filter_pattern = []
        else:
            if token == "":
                print(f"{ME}: warning: an empty glob names no file", file=sys.stderr)
            filter_pattern.append(token)
    if filter_pattern or not rules:
        rules.append((DEFAULT_TEMPLATE, filter_pattern))
    for text, filter_pattern in rules[:-1]:
        if not filter_pattern:
            raise RuleError(f"{text!r} has no globs, so it takes every file and the rules "
                            "after it would never be used: give it globs, or put it last")
    return rules


# -- one file ---------------------------------------------------------------------------------

def match(rel, pattern):
    """Whether a relative path (with /) matches one glob: pathlib's full_match, case
    ignored, with a pattern that doesn't start with / allowed to start in any folder.
    The same as hopper.globs.match (a test keeps the two the same)."""
    if not pattern.strip("/"):
        return False                        # "" and "/" name nothing
    anchored = pattern if pattern.startswith("/") else "/**/" + pattern
    return PurePosixPath("/" + rel).full_match(anchored, case_sensitive=False)


def destination(text, rel, mtime, started):
    """The template filled in for one file, as a path inside the output, or None."""
    p = PurePosixPath(rel)
    values = {"parent": "" if p.parent == PurePosixPath(".") else str(p.parent),
              "name": p.name, "stem": p.stem, "suffix": p.suffix,
              "date": Date(started), "mtime": Date(datetime.fromtimestamp(mtime))}
    parts = [x for x in text.format_map(values).split("/") if x not in ("", ".")]
    return PurePosixPath(*parts) if parts else None


def path_invalid(dst, output_dir):
    """Why a file can't go to dst in output_dir, or None if it can."""
    if dst is None:
        return "the destination gives it no path"
    if ".." in dst.parts:
        return f"{dst} isn't inside the output"
    if (output_dir / dst).exists(follow_symlinks=False):
        return f"{dst} is taken by an earlier file"
    return None


# -- doing it ---------------------------------------------------------------------------------

def shown(filter_pattern):
    """Globs as a message shows them: an empty one as ''."""
    return " ".join(repr(g) if g == "" else g for g in filter_pattern)


def files_under(root):
    return {PurePosixPath(os.path.relpath(os.path.join(d, n), root)).as_posix()
            for d, _dirs, names in os.walk(root) for n in names}


def run(input_dir, output_dir, rules):
    started = datetime.now()                    # once: every file of the job gets one {date}
    remaining = files_under(input_dir)
    leftovers, moved = {}, 0
    for text, filter_pattern in rules:
        chosen = {f for f in remaining
                  if not filter_pattern or any(match(f, g) for g in filter_pattern)}
        for f in sorted(chosen):
            dst = destination(text, f, (input_dir / f).lstat().st_mtime, started)
            if reason := path_invalid(dst, output_dir):
                leftovers[f] = reason
                continue
            (output_dir / dst).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(input_dir / f, output_dir / dst)         # a rename: the file keeps its inode
            moved += 1
        remaining -= chosen
    named = shown(g for _, fp in rules for g in fp)
    for f in remaining:
        leftovers[f] = f"no rule names it ({named})"
    write_reasons(input_dir, leftovers)
    print(f"{ME}: {moved} moved, {len(leftovers)} left")


def write_reasons(input_dir, leftovers):
    if not leftovers:
        return
    job = Path(os.environ.get("HOPPER_JOB_DIR") or input_dir.parent)
    with open(job / ".reasons", "a") as fh:
        for f, why in sorted(leftovers.items()):
            fh.write(f"{escape(f)}\t{escape(why)}\n")
            print(f"{ME}: left {f}: {why}")


def escape(text):
    return text.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n")


def main(argv):
    args = argv[1:]
    check = args[:1] == ["--check"]
    if check:
        args.pop(0)
    try:
        if check:
            rules = parse(args)
            rest = "(every file)" if len(rules) == 1 else "(every file left)"
            for text, filter_pattern in rules:
                print(f"{ME}: {shown(filter_pattern) if filter_pattern else rest} -> {text}")
            return 0
        if len(args) < 2:
            print(f"usage: {ME} INPUT OUTPUT [GLOB...] [TEMPLATE]...", file=sys.stderr)
            return 2
        input_dir, output_dir, *tokens = args
        rules = parse(tokens)
    except RuleError as exc:
        print(f"{ME}: {exc}", file=sys.stderr)
        return 2
    input_dir, output_dir = Path(input_dir), Path(output_dir)
    if not input_dir.is_dir():
        print(f"{ME}: {input_dir} isn't a folder", file=sys.stderr)
        return 2
    output_dir.mkdir(parents=True, exist_ok=True)
    run(input_dir, output_dir, rules)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
