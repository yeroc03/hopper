#!/usr/bin/env python3
"""move (also copy and rename): put each file where a template says, choosing files with globs.

    HOPPER_PROCESS: copy                                     everything, as it arrived
    HOPPER_PROCESS: copy *.mkv *.srt                         those, as they arrived
    HOPPER_PROCESS: rename "{parent}/{date:%Y-%m-%d} {name}"  a date in front of every name
    HOPPER_PROCESS: move "{mtime:%Y/%m}/{name}" *.jpg *.jpeg  photos into month folders
    HOPPER_PROCESS: move pic/{parent}/{name} *.jpg  text/{parent}/{name} *.txt *.md

copy, move and rename are three names for this one script. Whichever you
write, it works on the job's own copies: your input folder isn't touched
(only the postprocess step delete removes originals).

The arguments are rules. A word with a {field} in it is a template and
starts a rule; the words after it are its globs, naming the files it takes.
Globs before the first template belong to {parent}/{name}: each file where
it arrived. Each file goes to the first rule that names it; a rule with no
globs takes every file left, so it can only come last. A file no rule names
stays, and hopper sets it aside in the unprocessed folder with the reason.

The fields, for a file that arrived as Taxes/w2.pdf:

    {parent}   the folder it arrived in       Taxes    (at the top: nothing)
    {name}     its name                       w2.pdf
    {stem}     its name without the extension w2
    {suffix}   the extension, with its dot    .pdf     (none: nothing)
    {date}     when the job ran               {date:%Y-%m-%d} -> 2026-11-25
    {mtime}    when the file was modified     {mtime:%Y/%m}   -> 2024/07

A field takes a format after a colon: strftime codes for {date} and {mtime}
(alone they're %Y-%m-%d), Python's string formats for the others ({stem:.40}
cuts a name to 40 characters). {{ and }} are a brace. The parts of a name
are pathlib's: only the last extension counts (archive.tar.gz is archive.tar
and .gz), and a name starting with a dot has none (.bashrc).

Globs match the file's path where it arrived, case ignored: *.jpg is a name
at any depth, Album/*.jpg a folder and a name, /*.jpg only at the top,
Sample/** everything in a Sample folder (the same rule as hopper's built-in
delete and cleanup).

A file whose new path is taken (by an earlier file of the job, or something
already in the output) stays, as does one whose template gives no path.

hopper process script: $1 = the input folder, $2 = the output folder, then
the rules. Run by hand, it moves between any two folders. --check RULES only
checks the rules (hopper check runs it): exit 0 if they're fine.
"""
import fnmatch
import os
import shutil
import string
import sys
from datetime import datetime
from pathlib import Path, PurePosixPath

FIELDS = ("parent", "name", "stem", "suffix", "date", "mtime")
TIMES = ("date", "mtime")
DEFAULT_TEMPLATE = "{parent}/{name}"
DEFAULT_TIME_FORMAT = "%Y-%m-%d"


class RuleError(Exception):
    """The rules can't be used: nothing is moved."""


# -- globs: the same as hopper.globs (a test keeps the two the same) --------------------------

def match(rel, pattern):
    """Whether a relative path (with /) matches one glob."""
    parts = [p.lower() for p in pattern.split("/") if p]
    if not parts:
        return False
    if not pattern.startswith("/"):
        parts = ["**"] + parts              # not anchored: it may start in any folder
    return _match([n.lower() for n in rel.split("/") if n], parts)


def _match(names, parts):
    if not parts:
        return not names
    head, rest = parts[0], parts[1:]
    if head == "**":
        if not rest:                        # at the end: one or more parts
            return len(names) > 0
        return any(_match(names[i:], rest) for i in range(len(names) + 1))
    return bool(names) and fnmatch.fnmatchcase(names[0], head) and _match(names[1:], rest)


# -- rules ------------------------------------------------------------------------------------

def parse_template(text):
    """A template as [(literal, field or None, format)], checked."""
    try:
        pieces = list(string.Formatter().parse(text))
    except ValueError as exc:
        raise RuleError(f"{text!r}: {exc}") from None
    found = []
    for literal, field, spec, conversion in pieces:
        if field is not None:
            if field not in FIELDS:
                raise RuleError(f"{text!r}: no field {{{field}}}; the fields are "
                                + " ".join("{%s}" % f for f in FIELDS))
            if conversion or "{" in (spec or ""):
                raise RuleError(f"{text!r}: {{{field}}} takes only a format after a colon")
        found.append((literal, field, spec or ""))
    if not any(field for _, field, _ in found):
        raise RuleError(f"{text!r} has no field: write {{name}} (or another) for the file's name")
    if text.startswith("/") or ".." in text.split("/"):
        raise RuleError(f"{text!r}: a template is a path inside the output (no leading /, no ..)")
    sample = {f: datetime(2026, 1, 2, 3, 4, 5) if f in TIMES else "x" for f in FIELDS}
    try:
        fill(found, sample)
    except (ValueError, TypeError) as exc:
        raise RuleError(f"{text!r}: {exc}") from None
    return found


def parse(words):
    """The rules, from the words after INPUT and OUTPUT: [(template text, parsed, [globs])]."""
    rules = [[DEFAULT_TEMPLATE, parse_template(DEFAULT_TEMPLATE), []]]
    for word in words:
        if "{" in word or "}" in word:
            rules.append([word, parse_template(word), []])
        elif word == "":
            raise RuleError("an empty glob names nothing")
        else:
            rules[-1][2].append(word)
    if len(rules) > 1 and not rules[0][2]:
        rules.pop(0)                        # no globs before the first template
    for text, _parsed, globs in rules[:-1]:
        if not globs:
            raise RuleError(f"{text!r} has no globs, so it takes every file and the rules "
                            "after it would never be used: give it globs, or put it last")
    return rules


def fill(parsed, values):
    out = []
    for literal, field, spec in parsed:
        out.append(literal)
        if field is not None:
            value = values[field]
            if field in TIMES and not spec:
                spec = DEFAULT_TIME_FORMAT
            out.append(format(value, spec))
    return "".join(out)


def destination(parsed, rel, mtime, started):
    """Where a file goes in the output, or None if the template gives no usable path."""
    path = PurePosixPath(rel)
    parent = str(path.parent)
    values = {"parent": "" if parent == "." else parent, "name": path.name, "stem": path.stem,
              "suffix": path.suffix, "date": started, "mtime": datetime.fromtimestamp(mtime)}
    parts = [p for p in fill(parsed, values).split("/") if p not in ("", ".")]
    if not parts or ".." in parts:
        return None
    return "/".join(parts)


# -- doing it ---------------------------------------------------------------------------------

def files_under(root):
    found = []
    for folder, dirs, names in os.walk(root):
        dirs.sort()
        for name in names:
            found.append(os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/"))
    return sorted(found)


def escape(text):
    return text.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n")


def run(me, inp, out, rules, started):
    job = Path(os.environ.get("HOPPER_JOB_DIR") or inp.parent)
    taken = {}                              # new path -> the file that took it
    moved, stayed = 0, []
    for rel in files_under(inp):
        rule = next((r for r in rules if not r[2] or any(match(rel, g) for g in r[2])), None)
        if rule is None:
            globs = " ".join(g for r in rules for g in r[2])
            stayed.append((rel, f"not named by {me}'s globs ({globs})"))
            continue
        src = inp / rel
        dst = destination(rule[1], rel, src.lstat().st_mtime, started)
        if dst is None:
            stayed.append((rel, f"{rule[0]} gives it no path"))
        elif dst in taken:
            stayed.append((rel, f"{dst} is taken by {taken[dst]}"))
        elif os.path.lexists(out / dst):
            stayed.append((rel, f"{dst} is already taken in the output"))
        else:
            try:
                (out / dst).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(out / dst))
            except OSError as exc:
                stayed.append((rel, f"can't move it to {dst}: {exc.strerror or exc}"))
                continue
            taken[dst] = rel
            moved += 1
    if stayed:
        with open(job / ".reasons", "a") as fh:
            for rel, why in stayed:
                fh.write(f"{escape(rel)}\t{escape(why)}\n")
                print(f"{me}: left {rel}: {why}")
    print(f"{me}: {moved} moved, {len(stayed)} left")


def main(argv):
    me = Path(argv[0]).stem
    try:
        if argv[1:2] == ["--check"]:
            rules = parse(argv[2:])
            rest = "(every file)" if len(rules) == 1 else "(every file left)"
            print(f"{me}: " + "; ".join(f"{t} " + (" ".join(g) or rest) for t, _p, g in rules))
            return 0
        if len(argv) < 3:
            print(f"usage: {me} INPUT OUTPUT [TEMPLATE] [GLOB...] [TEMPLATE GLOB...]...",
                  file=sys.stderr)
            return 2
        rules = parse(argv[3:])
    except RuleError as exc:
        print(f"{me}: {exc}", file=sys.stderr)
        return 2
    inp, out = Path(argv[1]), Path(argv[2])
    if not inp.is_dir():
        print(f"{me}: {inp} isn't a folder", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    run(me, inp, out, rules, datetime.now())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
