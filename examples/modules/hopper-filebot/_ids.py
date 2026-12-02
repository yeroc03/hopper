#!/usr/bin/env python3
"""_ids.py: the FileBot module's answers to FileBot's "which one?".

In strict mode FileBot won't choose between shows (or movies) that fit a
file equally well. It says so, one line per file,

    Multiple options for ambiguous file path: /scratch/job/input/Rel/ep13.mkv: [DAN DA DAN, Dandan]

and leaves the file. ids.txt, in FileBot's folder of the hopper's workspace
(/volume2/tv/.hopper/tv/filebot/ids.txt), holds your answers, one line per
question: the ID you chose, then the candidates FileBot offered, in any order.

    353712 | DAN DA DAN | Dandan        # anything after a # is a comment

The module only reads ids.txt; you're its only writer. process.sh runs
FileBot once, then this:

  plan     reads FileBot's output. Each file FileBot couldn't choose for, whose
           candidates have a line in ids.txt, is moved to a folder of its own in
           the job folder, its release folder's name followed by the ID
           ("Rel {tvdb-353712}/ep13.mkv"), for FileBot's second run, which then
           looks it up by ID. The candidates nobody has chosen yet are listed in
           names.txt, for the lookup.
  finish   after the second run and the lookup: puts back in input/ what the
           second run didn't match, writes .reasons for every file left, and
           prints the lines you could add to ids.txt, each with its ID, year
           and a link to the database's page.
  restore  puts back whatever is still waiting for a second run (the exit
           trap's safety net, so a file is never left outside input/).
  show     the lookup's results for names given by hand (lookup.sh).

All of it happens inside the job folder: the input folder is never touched.
Standard library only, Python 3.8 or later (it also runs by hand on DSM).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple

# FileBot's line for a file it couldn't choose for. Older versions wrote
# "Multiple Options: PATH: [A, B]".
AMBIGUOUS = re.compile(r"^\s*Multiple options(?: for ambiguous file path)?: (.+?)\s*$", re.I)

# The databases whose IDs FileBot reads from a path, and what it reads them as.
MARKERS = {"thetvdb": "tvdb", "themoviedb": "tmdb", "themoviedb::tv": "tmdb", "anidb": "anidb"}
PAGES = {"thetvdb": "https://thetvdb.com/dereferrer/series/{id}",
         "themoviedb": "https://www.themoviedb.org/movie/{id}",
         "themoviedb::tv": "https://www.themoviedb.org/tv/{id}",
         "anidb": "https://anidb.net/anime/{id}"}
DEFAULT_MARKER = "{%db-%id}"
ID = re.compile(r"\d{1,12}")
COMMENT = re.compile(r"(^|\s)#(\s|$)")    # "# like this": a name can hold a # ("Show #1")
DATED = re.compile(r"(.+?) \((\d{4})\)")
MAX_REASON = 300                    # hopper keeps this much of a reason

STATE = "state.json"
NAMES = "names.txt"
FOUND = "found.tsv"
SECOND = "second"


Key = Tuple[str, ...]


class Hit(NamedTuple):
    """One search result for a candidate's name: from found.tsv."""
    query: str
    id: str
    name: str
    year: str
    more: str


# -- reading ----------------------------------------------------------------------------------

def key(names: List[str]) -> Key:
    """A question as a key: its candidates, in any order."""
    return tuple(sorted(names))


def show_set(names: List[str]) -> str:
    return " | ".join(names)


def split_candidates(text: str) -> List[str]:
    """FileBot's list, without its brackets: "DAN DA DAN, Dandan". A name with ", " in it
    comes out as two; the line the module suggests for ids.txt is made the same way, so
    it still matches."""
    return [name.strip() for name in text.split(", ") if name.strip()]


def parse_ambiguous(text: str, container_input: str, input_dir: Path) -> List[Tuple[str, List[str]]]:
    """The files FileBot couldn't choose for: (path relative to input/, the candidates), for
    the files still in input/. FileBot prints paths as the tool container sees them."""
    prefix = container_input.rstrip("/") + "/"
    found: Dict[str, List[str]] = {}
    for line in text.splitlines():
        m = AMBIGUOUS.match(line)
        if not m or not m.group(1).endswith("]"):
            continue
        rest = m.group(1)
        # The path and the list are separated by ": [", which a name could hold too:
        # the split is where the path before it is a file of the job.
        start = rest.find(": [")
        while start >= 0:
            path = rest[:start]
            if path.startswith(prefix) and (input_dir / path[len(prefix):]).is_file():
                names = split_candidates(rest[start + 3:-1])
                if len(names) >= 2:
                    found.setdefault(path[len(prefix):], names)
                break
            start = rest.find(": [", start + 1)
    return list(found.items())


def read_ids(path: Path) -> Tuple[Dict[Key, str], List[str]]:
    """ids.txt: question -> the ID chosen, and what's wrong with the lines that can't be used."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return {}, []
    except OSError as exc:
        return {}, [f"can't read {path}: {exc.strerror}"]
    chosen: Dict[Key, str] = {}
    where: Dict[Key, int] = {}
    conflicts = set()
    problems: List[str] = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        comment = COMMENT.search(line)
        if comment:
            line = line[:comment.start()].strip()
        if not line:
            continue
        fields = [f.strip() for f in line.split("|")]
        ident, names = fields[0], [f for f in fields[1:] if f]
        if not ID.fullmatch(ident):
            problems.append(f"line {n}: {ident!r} isn't an ID (digits only); the line is skipped")
            continue
        if len(names) < 2:
            problems.append(f"line {n}: after the ID come the candidates FileBot listed "
                            "(two or more), separated by |; the line is skipped")
            continue
        k = key(names)
        if k in chosen and chosen[k] != ident:
            conflicts.add(k)
            problems.append(f"line {n}: {show_set(names)} already has {chosen[k]} "
                            f"(line {where[k]}); neither is used until one goes")
            continue
        chosen.setdefault(k, ident)
        where.setdefault(k, n)
    for k in conflicts:
        chosen.pop(k, None)
    return chosen, problems


def read_found(path: Path) -> Optional[List[Hit]]:
    """The lookup's results, or None if there were none (it didn't run, or failed)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    hits = []
    for line in text.splitlines():
        fields = line.split("\t")
        if len(fields) >= 3 and ID.fullmatch(fields[1].strip()):
            fields += [""] * (5 - len(fields))
            hits.append(Hit(*(f.strip() for f in fields[:5])))
    return hits


def hits_for(name: str, hits: List[Hit]) -> List[Hit]:
    """The search results that are this candidate: the same name; else, for a name FileBot
    gave a year ("My Dress-Up Darling (2024)"), the name without it and that year; else the
    same name in another case."""
    mine = [h for h in hits if h.query == name]
    for test in (lambda h: h.name == name,
                 lambda h: bool(DATED.fullmatch(name)) and h.year == DATED.fullmatch(name).group(2)
                 and h.name.casefold() == DATED.fullmatch(name).group(1).casefold(),
                 lambda h: h.name.casefold() == name.casefold()):
        same = [h for h in mine if test(h)]
        if same:
            seen, unique = set(), []
            for h in same:
                if h.id not in seen:
                    seen.add(h.id)
                    unique.append(h)
            return unique
    return []


# -- writing ----------------------------------------------------------------------------------

def escape(text: str) -> str:
    """One tab-separated field, as hopper reads .reasons: \\\\, \\t, \\n."""
    return text.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n")


def add_reasons(job: Path, reasons: List[Tuple[str, str]]) -> None:
    if not reasons:
        return
    with open(job / ".reasons", "a", encoding="utf-8", errors="surrogateescape") as fh:
        for path, why in reasons:
            fh.write(f"{escape(path)}\t{escape(why)}\n")


def say(text: str = "") -> None:
    print(f"filebot: {text}" if text else "", flush=True)


def marker(template: str, tag: str, ident: str) -> str:
    return template.replace("%db", tag).replace("%id", ident)


def marker_problem(template: str) -> Optional[str]:
    if "%id" not in template:
        return f"FILEBOT_ID_MARKER ({template!r}) has no %id"
    if "/" in template or template.strip() in ("", ".", ".."):
        return f"FILEBOT_ID_MARKER ({template!r}) isn't a name a folder can have"
    return None


def staged_path(rel: str, mark: str) -> str:
    """Where a file waits for the second run: its release folder's name followed by the ID
    ("Rel/ep13.mkv" -> "Rel {tvdb-353712}/ep13.mkv"), or a folder of the ID alone for a
    file that came without one."""
    parts = rel.split("/")
    if len(parts) > 1:
        return "/".join([f"{parts[0]} {mark}"] + parts[1:])
    return f"{mark}/{rel}"


def move(src: Path, dst: Path) -> None:
    """A rename inside the job folder: the file keeps its inode, so hopper still knows it."""
    if dst.exists():
        raise FileExistsError(f"{dst} is taken")
    dst.parent.mkdir(parents=True, exist_ok=True)
    os.rename(src, dst)


def tidy_up(folder: Path, stop: Path) -> None:
    """Remove the folders a move left empty, up to (not including) stop."""
    while folder != stop and stop in folder.parents:
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent


def retry_hint() -> str:
    name, job = os.environ.get("HOPPER_NAME"), os.environ.get("HOPPER_JOB")
    if os.environ.get("HOPPER_DRY_RUN") == "1" or not name or not job:
        return "then run the job again"
    return f"then retry the job (hopper {name} retry {job})"


# -- the steps --------------------------------------------------------------------------------

def plan(a) -> int:
    scratch, input_dir, job = Path(a.scratch), Path(a.input), Path(a.job)
    db = a.db.strip().lower()
    tag = MARKERS.get(db)
    text = Path(a.log).read_bytes().decode("utf-8", "surrogateescape")
    ambiguous = parse_ambiguous(text, a.container_input, input_dir)
    chosen, problems = read_ids(Path(a.ids))
    for p in problems:
        say(f"{a.ids}: {p}")
    template = a.marker or DEFAULT_MARKER
    bad_marker = marker_problem(template)
    staged: List[dict] = []
    pending: Dict[str, dict] = {}
    for rel, names in ambiguous:
        k = key(names)
        ident = chosen.get(k)
        why_not = None
        if tag is None:
            why_not = f"ids.txt works with --db TheTVDB, TheMovieDB, TheMovieDB::TV and AniDB, " \
                      f"not {a.db}"
        if ident and tag is None:
            why_not = f"ids.txt has {ident} for it, but the module can't use IDs with --db {a.db}"
        elif ident and bad_marker:
            why_not = f"ids.txt has {ident} for it, but {bad_marker}"
        elif ident:
            mark = marker(template, tag, ident)
            dst = scratch / SECOND / staged_path(rel, mark)
            try:
                move(input_dir / rel, dst)
            except OSError as exc:
                why_not = f"ids.txt has {ident} for it, but it couldn't be set up for " \
                          f"FileBot's second run ({exc})"
            else:
                tidy_up((input_dir / rel).parent, input_dir)
                staged.append({"rel": rel, "staged": dst.relative_to(scratch / SECOND).as_posix(),
                               "id": ident, "mark": mark, "names": names})
                continue
        entry = pending.setdefault(json.dumps(k), {"names": names, "files": [], "why_not": why_not})
        entry["files"].append(rel)
    by_question: Dict[Tuple[str, str], int] = {}
    for s in staged:
        q = (s["mark"], show_set(s["names"]))
        by_question[q] = by_question.get(q, 0) + 1
    for (mark, names), n in by_question.items():
        say(f"ids.txt: {mark} for {names}: {n} file{'s' * (n != 1)} for a second run, by ID")
    lookup = sorted({n for p in pending.values() if not p["why_not"] for n in p["names"]})
    if lookup and tag is not None:
        (scratch / NAMES).write_text("".join(n + "\n" for n in lookup), encoding="utf-8",
                                     errors="surrogateescape")
    (scratch / STATE).write_text(json.dumps({
        "db": a.db, "ids": a.ids, "job": str(job), "input": str(input_dir),
        "staged": staged, "pending": list(pending.values())}), encoding="utf-8")
    return 0


def put_back(scratch: Path, input_dir: Path, staged: List[dict]) -> List[dict]:
    """Move what's still waiting in the second run's folder back to where it was in input/.
    Returns the entries that were moved back."""
    back = []
    for s in staged:
        src = scratch / SECOND / s["staged"]
        if not src.is_file():
            continue                            # matched by the second run, or put back before
        try:
            move(src, input_dir / s["rel"])
        except OSError as exc:
            say(f"couldn't put {s['rel']} back in input/ ({exc}): it stays in {src.parent}")
            continue
        tidy_up(src.parent, scratch / SECOND)
        back.append(s)
    return back


def finish(a) -> int:
    scratch = Path(a.scratch)
    state = json.loads((scratch / STATE).read_text(encoding="utf-8"))
    input_dir, job = Path(state["input"]), Path(state["job"])
    db = state["db"].strip().lower()
    reasons: List[Tuple[str, str]] = []

    # What the second run didn't match goes back where it was, and says why.
    back = put_back(scratch, input_dir, state["staged"])
    left = {s["rel"] for s in back}
    totals: Dict[Tuple[str, str], List[int]] = {}
    for s in state["staged"]:
        t = totals.setdefault((s["mark"], show_set(s["names"])), [0, 0])
        t[0] += 1
        t[1] += s["rel"] not in left
    for (mark, names), (n, done) in totals.items():
        say(f"second run: {mark} for {names}: {done} of {n} matched")
    second = a.second or "skipped"
    for s in back:
        if second.startswith("failed"):
            code = second.partition(":")[2] or "?"
            why = f"FileBot's second run, by ID ({s['mark']} from ids.txt), failed " \
                  f"(exit {code}): retry the job"
        else:
            why = f"FileBot didn't match it by ID either ({s['mark']} from ids.txt): check " \
                  f"the ID, and that this FileBot reads the ID from the folder's name " \
                  f"(FILEBOT_ID_MARKER)"
        reasons.append((s["rel"], why))

    # The questions nobody has answered yet: what to add to ids.txt.
    found = read_found(scratch / FOUND) if (scratch / NAMES).exists() else None
    page = PAGES.get(db)
    hint = retry_hint()
    for p in state["pending"]:
        names, files = p["names"], p["files"]
        question = show_set(names)
        if p["why_not"]:
            reasons += [(f, f"FileBot couldn't choose: {question}. {p['why_not']}") for f in files]
            say(f"couldn't choose: {question} ({len(files)} file{'s' * (len(files) != 1)}): "
                f"{p['why_not']}")
            continue
        choices = []                    # (ID or None, the candidate, in short, in full)
        for name in names:
            hits = hits_for(name, found or [])
            if not hits:
                why = "not found by the lookup" if found is not None else "the lookup didn't work"
                choices.append((None, name, name, why))
            for h in hits:
                short = ", ".join(x for x in (h.name, h.year) if x)
                note = ", ".join(x for x in (short, h.more) if x)
                if page:
                    note += f", {page.format(id=h.id)}"
                choices.append((h.id, name, short, note))
        say()
        say(f"FileBot couldn't choose: {question} ({len(files)} file{'s' * (len(files) != 1)}, "
            f"e.g. {files[0]}).")
        say(f"To choose, add one of these lines to {state['ids']}, {hint}:")
        width = max(len(i or "ID") for i, _, _, _ in choices)
        for ident, name, _, note in choices:
            line = f"{(ident or 'ID').ljust(width)} | {question}"
            say(f"    {line}    # {note if ident else name + ': ' + note + ', find its ID by hand'}")
        if found is None:
            say("(the lookup of the candidates' IDs didn't work: see above, or look them up "
                "with lookup.sh or on the database's site)")
        say()
        offers = [f'"{i} | {question}" ({short})' for i, _, short, _ in choices if i]
        why = f"FileBot couldn't choose: {question}. Add one line to {state['ids']} and " \
              f"retry: " + " or ".join(offers)
        if not offers or len(why) > MAX_REASON:
            why = f"FileBot couldn't choose: {question}. The job's log has the line to add " \
                  f"to {state['ids']}; then retry the job"
        reasons += [(f, why) for f in files]
    add_reasons(job, reasons)
    return 0


def restore(a) -> int:
    scratch = Path(a.scratch)
    try:
        state = json.loads((scratch / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    back = put_back(scratch, Path(state["input"]), state["staged"])
    if back:
        say(f"put {len(back)} file{'s' * (len(back) != 1)} back in input/, unmatched")
    return 0


def show(a) -> int:
    """lookup.sh: each name's results, with what ids.txt would need."""
    found = read_found(Path(a.found))
    if found is None:
        print("lookup: no results: the lookup didn't work (see FileBot's output above)",
              file=sys.stderr)
        return 1
    page = PAGES.get(a.db.strip().lower())
    status = 0
    for name in a.names:
        hits = hits_for(name, found) or [h for h in found if h.query == name]
        if not hits:
            print(f"{name}: nothing found")
            status = 1
        for h in hits:
            link = f"  {page.format(id=h.id)}" if page else ""
            print(f"{h.id:>9}  {h.name}" + "".join(f", {x}" for x in (h.year, h.more) if x) + link)
    return status


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")    # type: ignore[attr-defined]
        except AttributeError:
            pass
    parser = argparse.ArgumentParser(prog="_ids.py", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="step", required=True)
    p = sub.add_parser("plan")
    for opt in ("--log", "--scratch", "--input", "--container-input", "--job", "--db", "--ids"):
        p.add_argument(opt, required=True)
    p.add_argument("--marker", default="")
    p = sub.add_parser("finish")
    p.add_argument("--scratch", required=True)
    p.add_argument("--second", default="skipped", help="renamed, nothing, failed:CODE or skipped")
    p = sub.add_parser("restore")
    p.add_argument("--scratch", required=True)
    p = sub.add_parser("show")
    p.add_argument("--found", required=True)
    p.add_argument("--db", required=True)
    p.add_argument("names", nargs="+")
    a = parser.parse_args(argv)
    return {"plan": plan, "finish": finish, "restore": restore, "show": show}[a.step](a)


if __name__ == "__main__":
    sys.exit(main())
