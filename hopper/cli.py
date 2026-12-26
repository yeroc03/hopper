"""The hopper command.

Inside a hopper container (``docker exec hopper-movies hopper status``):

    hopper run                         the manager: the container's own command
    hopper links [--root DIR]          make /input, /output, /unprocessed, /workspace
    hopper check                       is everything in place?
    hopper health                      exit 0 if the manager is alive (Docker's healthcheck)
    hopper status                      what the hopper is doing
    hopper jobs [--dry]                recent jobs (or dry runs)
    hopper job JOB                     one job in full: every file and where it went
    hopper log JOB                     a job's log: its scripts' output
    hopper waiting                     files waiting for the next job
    hopper unprocessed                 jobs that left files in the unprocessed folder
    hopper history                     the timeline
    hopper scripts                     the processor and steps: where from, what runs
    hopper pause|resume                stop starting jobs, or start again
    hopper stop [JOB]                  stop the running job
    hopper retry JOB                   queue a job's leftovers again
    hopper revert JOB [PATH...] [--extra PATH] [--check]
                                       take what a job placed back out, raw, into unprocessed
    hopper start                       start the next job now (don't wait for a quiet folder)
    hopper reset now|all               now: what's there counts as seen; all: it's all new
    hopper post JOB                    run a job's postprocess steps again
    hopper dry-run [--source DIR] [--process COMMAND] [--limit N]
    hopper report DRY                  a dry run's report
    hopper notify [--type TYPE] [--urls NAME] TITLE [BODY]
                                       a message to wherever the hopper sends its own
                                       (APPRISE_URLS; a failure to APPRISE_URGENT_URLS when
                                       it's set), or to the URLs in the variable NAME;
                                       BODY - reads it from stdin
    hopper version

A job is named in full (movies-0017), by its number (17), or as dry-3.

Reading commands take --json and print exactly what ``hopper.view`` returns.
Commands that change something leave a request for the manager (see
``hopper.inbox``) and print its answer. The group's web UI is another image's
command, ``hopper-stack`` (github.com/yeroc03/hopper-stack), built on the same two modules.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional

from . import __version__, checks, config, fsops, given, inbox, notify, scripts, user, view
from .publisher import in_folder
from .spec import contract
from .db import DatabaseError
from .model import KIND_DRY


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 2
    try:
        args.told = given.read(os.environ)
        given.apply(args.told)
        if args.command != "links":
            for note in user.start(args.command):
                print(f"hopper: {note}", file=sys.stderr)
        return args.func(args)
    except config.ConfigError as exc:
        print(f"hopper: config: {exc}", file=sys.stderr)
        return 2
    except (inbox.RequestError, user.UserError, DatabaseError, ValueError) as exc:
        print(f"hopper: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hopper", description="hopper: a folder, a script, two exits.")
    parser.add_argument("--data", type=Path, help="the data folder to read (default: from the config)")
    sub = parser.add_subparsers(dest="command", metavar="command")

    def cmd(name, func, help, json_flag=False):
        p = sub.add_parser(name, help=help)
        p.set_defaults(func=func)
        if json_flag:
            p.add_argument("--json", action="store_true", help="print JSON")
        return p

    cmd("run", cmd_run, "run the manager (the container's command)")
    p = cmd("links", cmd_links, "make /input, /output, /unprocessed and /workspace")
    p.add_argument("--root", type=Path, default=Path("/"), help="where to make them (default /)")
    cmd("check", cmd_check, "check config, folders, scripts and Docker", True)
    p = cmd("health", cmd_health, "exit 0 if the manager is alive")
    p.add_argument("--max-age", type=int, default=view.STALE_SECONDS)
    cmd("status", cmd_status, "what the hopper is doing", True)
    p = cmd("jobs", cmd_jobs, "recent jobs", True)
    p.add_argument("--dry", action="store_true", help="dry runs instead")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--before", type=int, help="page: the 'next' value from the last page")
    p = cmd("job", cmd_job, "one job in full", True)
    p.add_argument("job")
    p = cmd("log", cmd_log, "a job's log")
    p.add_argument("job")
    p.add_argument("--tail", type=int, default=0, help="only the last N lines")
    cmd("waiting", cmd_waiting, "files waiting for the next job", True)
    p = cmd("unprocessed", cmd_unprocessed, "jobs that left files behind", True)
    p.add_argument("--limit", type=int, default=20)
    p = cmd("history", cmd_history, "the timeline", True)
    p.add_argument("--job")
    p.add_argument("--limit", type=int, default=40)
    p.add_argument("--before", type=int)
    cmd("scripts", cmd_scripts, "which scripts run", True)
    p = cmd("report", cmd_report, "a dry run's report", True)
    p.add_argument("job")
    p = cmd("notify", cmd_notify, "send a message where the hopper sends its own (APPRISE_URLS)")
    p.add_argument("--type", choices=notify.TYPES, default="info",
                   help="how services that show it mark the message (default: info)")
    p.add_argument("--urls", metavar="NAME",
                   help="send to the Apprise URLs in this variable instead (EMAIL_URLS): "
                        "its name, never the URLs")
    p.add_argument("title", help="the title (after 'hopper NAME: '); alone, it's the message")
    p.add_argument("body", nargs="?", default="", help="the message; - reads it from stdin")
    cmd("version", cmd_version, "print the version")

    for name, help in (("pause", "start no new jobs"), ("resume", "start jobs again")):
        cmd(name, cmd_request(name), help)
    p = cmd("stop", cmd_request("stop"), "stop the running job")
    p.add_argument("job", nargs="?", help="the job (default: whichever is running)")
    p = cmd("retry", cmd_request("retry"), "queue a job's leftovers again")
    p.add_argument("job")
    p = cmd("revert", cmd_revert, "take what a job placed back out, raw, into unprocessed")
    p.add_argument("job")
    p.add_argument("paths", nargs="*", metavar="PATH",
                   help="only these inputs (their paths where they arrived; default: everything)")
    p.add_argument("--extra", action="append", metavar="PATH", default=None,
                   help="only this file the processor made (its path in output/); repeatable")
    p.add_argument("--check", action="store_true", help="say what would happen, change nothing")
    p.add_argument("--json", action="store_true", help="print the answer as JSON")
    cmd("start", cmd_request("start"), "start the next job now, without waiting for quiet")
    p = cmd("reset", cmd_reset, "what's in the input folder now: seen (now) or new (all)")
    p.add_argument("mode", choices=("now", "all"))
    p = cmd("post", cmd_request("post"), "run a job's postprocess steps again")
    p.add_argument("job")
    p = cmd("dry-run", cmd_dry_run, "run the process over a folder, placing nothing")
    p.add_argument("--source", help="the folder to read (default: the input folder)")
    p.add_argument("--process", help='what to run instead: hopper\'s move ("copy *.mkv '
                   '{parent}/{name}") or this hopper\'s processor by its name with other '
                   'arguments ("filebot TheTVDB {n}")')
    p.add_argument("--limit", type=int, help="at most this many files (whole releases)")
    p.add_argument("--wait", action="store_true", help="wait for it to finish and show the report")
    for p in sub.choices.values():
        if p.get_default("func") in (cmd_reset, cmd_dry_run, cmd_revert) or \
                getattr(p.get_default("func"), "is_request", False):
            p.add_argument("--no-wait", action="store_true", help="don't wait for the answer")
    return parser


# -- helpers -------------------------------------------------------------------------------------

def data_dir(args) -> Path:
    if args.data:
        return args.data
    try:
        return config.load().data_dir
    except config.ConfigError:
        return Path(os.environ.get("HOPPER_DATA_DIR") or config.DEFAULTS["data_dir"])


def open_hopper(args) -> view.Hopper:
    h = view.Hopper(data_dir(args))
    try:
        h.check()
    except DatabaseError:
        h.close()
        raise
    return h


def emit(args, data, text) -> int:
    if getattr(args, "json", False):
        print(json.dumps(data, indent=2, sort_keys=True))
    else:
        for line in text(data):
            print(line)
    return 0


def submit(args, action: str, **fields) -> int:
    folder = data_dir(args) / "requests"
    rid = inbox.submit(folder, action, by="cli", **fields)
    if getattr(args, "no_wait", False):
        print(f"request {rid} left for the manager")
        return 0
    answer = inbox.wait(folder, rid)
    if answer is None:
        print(f"no answer yet: is the hopper running? The request ({rid}) stays queued "
              "and runs when it starts.", file=sys.stderr)
        return 1
    print(answer["message"])
    return 0 if answer["ok"] else 1


def cmd_request(action: str):
    def run(args) -> int:
        fields = {k: getattr(args, k) for k in ("job",) if getattr(args, k, None)}
        return submit(args, action, **fields)
    run.is_request = True
    return run


def _table(rows: List[List[str]]) -> List[str]:
    if not rows:
        return []
    widths = [max(len(str(r[i])) for r in rows) for i in range(len(rows[0]))]
    return ["  ".join(str(c).ljust(w) for c, w in zip(r, widths)).rstrip() for r in rows]


def _counts(counts: Dict[str, int]) -> str:
    return ", ".join(f"{n} {k}" for k, n in sorted(counts.items())) or "-"


# -- commands --------------------------------------------------------------------------------------

def cmd_run(args) -> int:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(message)s")
    from .manager import Manager
    cfg = config.load()
    data = cfg.data_dir
    try:
        data.mkdir(parents=True, exist_ok=True)
        probe = data / ".hopper-write-test"
        probe.write_text("")
        probe.unlink()
    except OSError as exc:
        print(f"hopper: can't write to {data} as uid {os.getuid()} ({exc.strerror}): mount a "
              f"folder there this user can write to", file=sys.stderr)
        return 2
    Manager(cfg, told=args.told).run()
    return 0


def cmd_links(args) -> int:
    """Name the hopper's spaces in its container: /input, /output, /unprocessed and
    /workspace, each a link to the real folder in the share. hopper run makes them itself
    when it starts as root (see hopper.user); hopper always works with the real paths."""
    cfg = config.load()
    for line in fsops.make_links(cfg.spaces(), args.root):
        print(line)
    return 0


def cmd_check(args) -> int:
    cfg = config.load()
    findings = checks.run(cfg, told=args.told)
    if args.json:
        print(json.dumps([f.as_dict() for f in findings], indent=2))
    else:
        marks = {checks.OK: "ok  ", checks.WARN: "WARN", checks.ERROR: "FAIL"}
        for f in findings:
            print(f"{marks[f.level]}  {f.subject:<12} {f.message}")
    return 1 if any(f.level == checks.ERROR for f in findings) else 0


def cmd_health(args) -> int:
    try:
        beat = json.loads((data_dir(args) / "heartbeat").read_text())
    except (OSError, ValueError):
        print("no heartbeat", file=sys.stderr)
        return 1
    age = time.time() - beat.get("at", 0)
    if age > args.max_age:
        print(f"heartbeat is {int(age)} seconds old", file=sys.stderr)
        return 1
    return 0


def cmd_status(args) -> int:
    with open_hopper(args) as h:
        data = view.status(h)

    def text(d):
        beat = d["heartbeat"]
        up = "up" if beat["up"] else ("down" if beat["at"] else "not started")
        yield f"hopper {d['name']} {d['version'] or ''}: {up}" + (
            f" (heartbeat {beat['age_seconds']}s ago)" if beat["at"] else "")
        yield f"  {d['status']}" + (f": {d['detail']}" if d["detail"] else "")
        folders = d["folders"]
        for name in ("input", "output", "unprocessed", "workspace"):
            yield f"  {name:<12} {folders.get(name) or '-'}"
        if d["active_job"]:
            j = d["active_job"]
            yield f"  running      {j['name']} {j['state']}" + (
                f": {j['progress']}" if j.get("progress") else "")
        if d["last_job"]:
            j = d["last_job"]
            yield f"  last job     {j['name']} {j['state']} {j['finished_at'] or ''}: " \
                  f"{_counts(j['counts'])}"
    return emit(args, data, text)


def _jobs_text(d):
    rows = [["job", "state", "finished", "files"]]
    for j in d["jobs"]:
        rows.append([j["name"], j["state"] + ("" if j["ok"] in (None, True) else " (failed)"),
                     j["finished_at"] or j["progress"] or "", _counts(j["counts"])])
    yield from _table(rows)
    if d.get("next"):
        yield f"(more: --before {d['next']})"


def cmd_jobs(args) -> int:
    with open_hopper(args) as h:
        data = view.jobs(h, kind=KIND_DRY if args.dry else "job", limit=args.limit,
                         before=args.before)
    return emit(args, data, _jobs_text)


def cmd_job(args) -> int:
    with open_hopper(args) as h:
        data = view.job(h, args.job)
    if data is None:
        print(f"no {args.job}", file=sys.stderr)
        return 1

    def text(d):
        command = " ".join([d["process_script"], *d["process_args"]]) if d["process_script"] else ""
        yield f"{d['name']}: {d['state']}, {command}" + (
            f" exited {d['exit_code']}" if d["exit_code"] is not None else "")
        if d["reason"]:
            yield f"  {d['reason']}"
        yield f"  created {d['created_at']}, finished {d['finished_at'] or '-'}"
        yield ""
        rows = [["outcome", "from", "to", "why"]]      # why it was set aside, and what has happened since
        for f in d["files"]:
            rows.append([f["outcome"] or "-", f["path"], f["final_path"] or "", f["reason"] or ""])
        for x in d["extras"]:
            rows.append(["extra " + x["outcome"], "", x["path"], x["reason"] or ""])
        yield from _table(rows)
        for r in d["post_runs"]:
            yield f"  postprocess {r['script']}: exit {r['exit_code']}" + (
                f" ({r['reason']})" if r["reason"] else "")
        if d["log"]:
            yield f"  log: {d['log']}"
    return emit(args, data, text)


def cmd_log(args) -> int:
    with open_hopper(args) as h:
        data = view.log(h, args.job, tail=args.tail)
    if data is None:
        print(f"no {args.job}", file=sys.stderr)
        return 1
    for line in data["lines"]:
        print(line)
    return 0


def cmd_waiting(args) -> int:
    with open_hopper(args) as h:
        data = view.waiting(h)

    def text(d):
        yield f"{len(d['files'])} files waiting"
        for f in d["files"]:
            yield f"  {f['path']}"
    return emit(args, data, text)


def cmd_unprocessed(args) -> int:
    with open_hopper(args) as h:
        data = view.unprocessed(h, limit=args.limit)

    def text(d):
        if not d["jobs"]:
            yield "nothing unprocessed"
        for j in d["jobs"]:
            yield f"{j['name']} {j['finished_at'] or ''}: {j['folder']}"
            for f in j["files"]:
                yield f"  {f['path']}: {f['reason']}"
            for x in j.get("extras", []):
                yield f"  {in_folder(x['final_path'] or '/' + x['path'])}: made by the processor, not placed: {x['reason']}"
    return emit(args, data, text)


def cmd_history(args) -> int:
    with open_hopper(args) as h:
        data = view.history(h, job_name=args.job, limit=args.limit, before=args.before)

    def text(d):
        for e in reversed(d["events"]):
            yield f"{e['at']}  {e['job'] or '':<18} {e['event']}" + (
                f": {e['detail']}" if e["detail"] else "")
        if d.get("next"):
            yield f"(older: --before {d['next']})"
    return emit(args, data, text)


def cmd_scripts(args) -> int:
    cfg = config.load()
    data: Dict = {"process": {"label": cfg.process.shown, "source": str(cfg.process.source)}}
    try:
        data["process"]["path"] = str(scripts.processor(cfg).path.resolve())
    except scripts.ScriptError as exc:
        data["process"]["error"] = str(exc)
    post = []
    for step in scripts.steps(cfg):
        found = {"label": step.label, "source": str(step.command.source)}
        if isinstance(step, scripts.Missing):
            found["error"] = step.message
        elif isinstance(step, scripts.Builtin):
            found["built_in"] = True
        else:
            found["path"] = str(step.path.resolve())
        post.append(found)
    data["postprocess"] = post
    data["library"] = {"processors": ["move (copy, cp, mv, rename; all is move *, none is move \"\")"],
                       "postprocessors": [*contract.BUILT_IN_STEPS, *contract.LIBRARY_STEPS]}

    def text(d):
        proc = d["process"]
        yield f"process      {proc['label']}"
        yield f"  from       {proc['source']}"
        yield f"  runs       {proc.get('path') or 'NOT IN PLACE: ' + proc['error']}"
        for e in d["postprocess"] or [{"label": "(none)", "source": None}]:
            yield f"postprocess  {e['label']}"
            if e.get("built_in"):
                yield "  runs       (built in)"
            elif e["source"]:
                yield f"  from       {e['source']}"
                yield f"  runs       {e.get('path') or 'NOT IN PLACE: ' + e['error']}"
        yield ""
        yield f"hopper's own processor:      {', '.join(d['library']['processors'])}"
        yield f"hopper's own postprocessors: {', '.join(d['library']['postprocessors'])}"
    return emit(args, data, text)


def cmd_report(args) -> int:
    with open_hopper(args) as h:
        data = view.report(h, args.job)
    if data is None:
        print(f"no dry run {args.job}", file=sys.stderr)
        return 1

    def text(d):
        command = " ".join([d["process_script"] or "?", *d["process_args"]])
        yield f"{d['name']}: {d['state']}, {command} over {d['source']}"
        if d["reason"]:
            yield f"  {d['reason']}"
        rows = [["status", "from", "to", "note"]] + [
            [r["status"], r["from"], r["to"], r["note"]] for r in d["rows"]]
        yield from _table(rows)
        yield f"  {_counts(d['counts'])}"
    return emit(args, data, text)


def cmd_revert(args) -> int:
    folder = data_dir(args) / "requests"
    named = bool(args.paths or args.extra)          # else everything the job placed
    rid = inbox.submit(folder, "revert", by="cli", job=args.job,
                       files=list(args.paths) if named else None,
                       extras=list(args.extra or []) if named else None,
                       check=args.check or None)
    if args.no_wait:
        print(f"request {rid} left for the manager")
        return 0
    answer = inbox.wait(folder, rid, seconds=60)       # a real copy of a big file takes a while
    if answer is None:
        print(f"no answer yet: is the hopper running? The request ({rid}) stays queued "
              "and runs when it starts.", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(answer, indent=2, sort_keys=True))
        return 0 if answer["ok"] else 1
    print(answer["message"])
    rows = [["", "from", "in the output folder", "to unprocessed", "why"]]
    for step in answer.get("plan") or []:
        mark = {"revert": "<-", "stuck": "!!", "skip": "  "}.get(step["action"], "?")
        name = step["path"] if step["kind"] == "file" else f"(made) {step['path']}"
        how = f" ({step['how']})" if step.get("how") and step["how"] != "moved" else ""
        rows.append([mark, name, step.get("library") or "-", (step.get("to") or "-") + how,
                     step.get("why") or ""])
    if len(rows) > 1:
        for line in _table(rows):
            print("  " + line)
    return 0 if answer["ok"] else 1


def cmd_notify(args) -> int:
    """A message to the hopper's places, the same as its own alerts. Works in a script
    (a step's environment has no hopper settings, only HOPPER_NAME): nothing here reads
    the config. Not being set up isn't a failure; a message that couldn't be sent is."""
    body = sys.stdin.read().strip() if args.body == "-" else args.body
    try:
        result = notify.send(args.title, body, args.type, to=args.urls)
    except ValueError as exc:
        print(f"notify: {exc}", file=sys.stderr)
        return 2
    print(f"notify: {result.message}", file=sys.stderr)
    return 0 if result.sent or not result.configured else 1


def cmd_version(args) -> int:
    print(__version__)
    return 0


def cmd_reset(args) -> int:
    return submit(args, "reset", mode=args.mode)


def cmd_dry_run(args) -> int:
    folder = data_dir(args) / "requests"
    rid = inbox.submit(folder, "dry_run", by="cli", source=args.source, process=args.process,
                       limit=args.limit)
    if args.no_wait:
        print(f"request {rid} left for the manager")
        return 0
    answer = inbox.wait(folder, rid)
    if answer is None:
        print("no answer yet: is the hopper running?", file=sys.stderr)
        return 1
    print(answer["message"])
    if not answer["ok"] or not args.wait:
        return 0 if answer["ok"] else 1
    name = answer["job"]
    while True:
        with open_hopper(args) as h:
            j = h.find_job(name)
            if j is None or j.state in ("done", "failed"):
                break
        time.sleep(2)
    args.job, args.json = name, False
    return cmd_report(args)
