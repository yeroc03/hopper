"""The hopper command.

Inside a hopper container (``docker exec hopper-movies hopper status``):

    hopper run                         the manager: the container's own command
    hopper check                       is everything in place?
    hopper health                      exit 0 if the manager is alive (Docker's healthcheck)
    hopper status                      what each pipeline is doing
    hopper jobs [--dry]                recent jobs (or dry runs)
    hopper job JOB                     one job in full: every file and where it went
    hopper log JOB                     a job's log: its scripts' output
    hopper waiting [PIPELINE]          files waiting for the next job
    hopper unprocessed                 jobs that left files in their unprocessed folder
    hopper history                     the timeline
    hopper scripts                     which scripts run, and what ships with hopper
    hopper pause|resume [PIPELINE]     stop starting jobs, or start again
    hopper stop [PIPELINE|JOB]         stop a running job
    hopper retry JOB                   queue a job's leftovers again
    hopper reset [PIPELINE] now|null   now: what's there counts as seen; null: it's all new
    hopper post JOB                    run a job's postprocess scripts again
    hopper dry-run [PIPELINE] [--source DIR] [--process SCRIPT] [--limit N]
    hopper report DRY                  a dry run's report
    hopper version

Reading commands take --json and print exactly what ``hopper.view`` returns.
Commands that change something leave a request for the manager (see
``hopper.inbox``) and print its answer.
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

from . import __version__, checks, config, inbox, scripts, view
from .model import KIND_DRY, parse_job_name


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 2
    try:
        return args.func(args)
    except config.ConfigError as exc:
        print(f"hopper: config: {exc}", file=sys.stderr)
        return 2
    except (inbox.RequestError, ValueError) as exc:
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
    cmd("check", cmd_check, "check config, folders, scripts and Docker", True)
    p = cmd("health", cmd_health, "exit 0 if the manager is alive")
    p.add_argument("--max-age", type=int, default=view.STALE_SECONDS)
    cmd("status", cmd_status, "what each pipeline is doing", True)
    p = cmd("jobs", cmd_jobs, "recent jobs", True)
    p.add_argument("--dry", action="store_true", help="dry runs instead")
    p.add_argument("--pipeline")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--before", type=int, help="page: the 'next' value from the last page")
    p = cmd("dry-runs", cmd_dry_runs, "recent dry runs", True)
    p.add_argument("--limit", type=int, default=20)
    p = cmd("job", cmd_job, "one job in full", True)
    p.add_argument("job")
    p = cmd("log", cmd_log, "a job's log")
    p.add_argument("job")
    p.add_argument("--tail", type=int, default=0, help="only the last N lines")
    p = cmd("waiting", cmd_waiting, "files waiting for the next job", True)
    p.add_argument("pipeline", nargs="?")
    p = cmd("unprocessed", cmd_unprocessed, "jobs that left files behind", True)
    p.add_argument("--pipeline")
    p.add_argument("--limit", type=int, default=20)
    p = cmd("history", cmd_history, "the timeline", True)
    p.add_argument("--pipeline")
    p.add_argument("--job")
    p.add_argument("--limit", type=int, default=40)
    p.add_argument("--before", type=int)
    cmd("scripts", cmd_scripts, "which scripts run", True)
    p = cmd("report", cmd_report, "a dry run's report", True)
    p.add_argument("job")
    cmd("version", cmd_version, "print the version")

    for name, help in (("pause", "start no new jobs"), ("resume", "start jobs again")):
        p = cmd(name, cmd_request(name), help)
        p.add_argument("pipeline", nargs="?")
    p = cmd("stop", cmd_stop, "stop a running job")
    p.add_argument("target", nargs="?", help="a pipeline or a job (default: the only pipeline)")
    p = cmd("retry", cmd_request("retry"), "queue a job's leftovers again")
    p.add_argument("job")
    p = cmd("reset", cmd_reset, "what's in the watch folder now: seen (now) or new (null)")
    p.add_argument("words", nargs="+", metavar="[PIPELINE] now|null")
    p = cmd("post", cmd_request("post"), "run a job's postprocess scripts again")
    p.add_argument("job")
    p = cmd("dry-run", cmd_dry_run, "run the process script over a folder, publishing nothing")
    p.add_argument("pipeline", nargs="?")
    p.add_argument("--source", help="the folder to read (default: the watch folder)")
    p.add_argument("--process", help='a different process script to try, with any arguments: '
                   '"suffix _%%Y%%m%%d"')
    p.add_argument("--limit", type=int, help="at most this many files (whole releases)")
    p.add_argument("--wait", action="store_true", help="wait for it to finish and show the report")
    for p in sub.choices.values():
        if p.get_default("func") in (cmd_stop, cmd_reset, cmd_dry_run) or \
                getattr(p.get_default("func"), "is_request", False):
            p.add_argument("--no-wait", action="store_true", help="don't wait for the answer")
    return parser


# -- helpers -------------------------------------------------------------------------------------

def data_dir(args) -> Path:
    if args.data:
        return args.data
    try:
        return config.load().settings.data_dir
    except config.ConfigError:
        return Path(os.environ.get("HOPPER_DATA_DIR") or config.DEFAULT_DATA_DIR)


def open_hopper(args) -> view.Hopper:
    return view.Hopper(data_dir(args))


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
        fields = {k: getattr(args, k) for k in ("pipeline", "job") if getattr(args, k, None)}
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
    if not cfg.pipelines:
        print("hopper: no pipelines: set HOPPER_NAME and HOPPER_WATCH_DIR, or HOPPER_CONFIG",
              file=sys.stderr)
        return 2
    data = cfg.settings.data_dir
    try:
        data.mkdir(parents=True, exist_ok=True)
        probe = data / ".hopper-write-test"
        probe.write_text("")
        probe.unlink()
    except OSError as exc:
        print(f"hopper: can't write to {data} as uid {os.getuid()} ({exc.strerror}): mount a "
              f"folder there that this user owns (see tools/nas-setup.sh)", file=sys.stderr)
        return 2
    Manager(cfg).run()
    return 0


def cmd_check(args) -> int:
    cfg = config.load()
    findings = checks.run(cfg)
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
        yield f"hopper {d['instance']} {d['version'] or ''}: {up}" + (
            f" (heartbeat {beat['age_seconds']}s ago)" if beat["at"] else "")
        for p in d["pipelines"]:
            yield ""
            yield f"{p['name']}: {p['status']}" + (f" - {p['detail']}" if p["detail"] else "")
            yield f"  watching  {p['folders']['watch_dir']}"
            yield f"  processed {p['folders']['processed_dir']}"
            yield f"  leftovers {p['folders']['unprocessed_dir']}"
            if p["last_job"]:
                j = p["last_job"]
                yield f"  last job  {j['name']} {j['state']} {j['finished_at'] or ''}: " \
                      f"{_counts(j['counts'])}"
            if not p["in_config"]:
                yield "  (no longer in the config)"
    return emit(args, data, text)


def _jobs_text(d):
    rows = [["job", "pipeline", "state", "finished", "files"]]
    for j in d["jobs"]:
        rows.append([j["name"], j["pipeline"], j["state"] + ("" if j["ok"] in (None, True)
                                                               else " (failed)"),
                     j["finished_at"] or j["progress"] or "", _counts(j["counts"])])
    yield from _table(rows)
    if d.get("next"):
        yield f"(more: --before {d['next']})"


def cmd_jobs(args) -> int:
    with open_hopper(args) as h:
        data = view.jobs(h, kind=KIND_DRY if args.dry else "job", pipeline=args.pipeline,
                         limit=args.limit, before=args.before)
    return emit(args, data, _jobs_text)


def cmd_dry_runs(args) -> int:
    with open_hopper(args) as h:
        data = view.jobs(h, kind=KIND_DRY, limit=args.limit)
    return emit(args, data, _jobs_text)


def cmd_job(args) -> int:
    with open_hopper(args) as h:
        data = view.job(h, args.job)
    if data is None:
        print(f"no {args.job}", file=sys.stderr)
        return 1

    def text(d):
        command = " ".join([d["process_script"], *d["process_args"]]) if d["process_script"] else ""
        yield f"{d['name']} ({d['pipeline']}): {d['state']}, {command}" + (
            f" exited {d['exit_code']}" if d["exit_code"] is not None else "")
        if d["reason"]:
            yield f"  {d['reason']}"
        yield f"  created {d['created_at']}, finished {d['finished_at'] or '-'}"
        yield ""
        rows = [["outcome", "from", "to", "why"]]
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
        data = view.waiting(h, args.pipeline)

    def text(d):
        for p in d["pipelines"]:
            yield f"{p['name']}: {len(p['files'])} files waiting"
            for f in p["files"]:
                yield f"  {f['path']}"
    return emit(args, data, text)


def cmd_unprocessed(args) -> int:
    with open_hopper(args) as h:
        data = view.unprocessed(h, pipeline=args.pipeline, limit=args.limit)

    def text(d):
        if not d["jobs"]:
            yield "nothing unprocessed"
        for j in d["jobs"]:
            yield f"{j['name']} ({j['pipeline']}) {j['finished_at'] or ''}: {j['folder']}"
            for f in j["files"]:
                yield f"  {f['path']}: {f['reason']}"
    return emit(args, data, text)


def cmd_history(args) -> int:
    with open_hopper(args) as h:
        data = view.history(h, pipeline=args.pipeline, job_name=args.job, limit=args.limit,
                            before=args.before)

    def text(d):
        for e in reversed(d["events"]):
            where = "/".join(x for x in (e["pipeline"], e["job"]) if x)
            yield f"{e['at']}  {where:<18} {e['event']}" + (f": {e['detail']}" if e["detail"] else "")
        if d.get("next"):
            yield f"(older: --before {d['next']})"
    return emit(args, data, text)


def cmd_scripts(args) -> int:
    cfg = config.load()
    s = cfg.settings
    data = {"scripts_dir": str(s.scripts_dir), "library_dir": str(s.library_dir),
            "library": scripts.library(s.library_dir), "pipelines": []}
    for p in cfg.pipelines:
        try:
            proc = scripts.process_script(p.name, p.process_script, s.scripts_dir, s.library_dir,
                                          len(cfg.pipelines) == 1)
            process = {"name": proc.name, "args": list(proc.args), "path": str(proc.path),
                       "library": proc.from_library}
        except scripts.ScriptError as exc:
            process = {"error": str(exc)}
        post = []
        for e in scripts.postprocess_scripts(p.postprocess_scripts, s.scripts_dir, s.library_dir):
            post.append({"error": e.message, "name": e.name} if isinstance(e, scripts.Missing)
                        else {"name": e.label, "path": str(e.path), "library": e.from_library})
        data["pipelines"].append({"name": p.name, "process": process, "postprocess": post})

    def text(d):
        for p in d["pipelines"]:
            proc = p["process"]
            yield f"{p['name']}:"
            yield "  process      " + (" ".join([proc["path"], *proc["args"]]) if "path" in proc
                                       else f"NONE: {proc['error']}")
            for e in p["postprocess"] or [{"name": "(none)", "path": ""}]:
                yield "  postprocess  " + (e.get("path") or e["name"]) + (
                    f"  {e['name']}" if e.get("path") and " " in e["name"] else "") + (
                    f"  MISSING: {e['error']}" if "error" in e else "")
        yield ""
        yield f"your scripts:     {d['scripts_dir']}/process, /postprocess"
        yield f"hopper's library: {d['library_dir']}"
        for kind, names in d["library"].items():
            yield f"  {kind:<12} {' '.join(names) or '-'}"
    return emit(args, data, text)


def cmd_report(args) -> int:
    with open_hopper(args) as h:
        data = view.report(h, args.job)
    if data is None:
        print(f"no dry run {args.job}", file=sys.stderr)
        return 1

    def text(d):
        command = " ".join([d["process_script"] or "?", *d["process_args"]])
        yield f"{d['name']} ({d['pipeline']}): {d['state']}, {command} over {d['source']}"
        if d["reason"]:
            yield f"  {d['reason']}"
        rows = [["status", "from", "to", "note"]] + [
            [r["status"], r["from"], r["to"], r["note"]] for r in d["rows"]]
        yield from _table(rows)
        yield f"  {_counts(d['counts'])}"
    return emit(args, data, text)


def cmd_version(args) -> int:
    print(__version__)
    return 0


def cmd_stop(args) -> int:
    target = args.target
    if target:
        try:
            parse_job_name(target)
            return submit(args, "stop", job=target)
        except ValueError:
            return submit(args, "stop", pipeline=target)
    return submit(args, "stop")


def cmd_reset(args) -> int:
    words = args.words
    if len(words) > 2 or words[-1] not in ("now", "null"):
        print("usage: hopper reset [PIPELINE] now|null", file=sys.stderr)
        return 2
    return submit(args, "reset", pipeline=words[0] if len(words) == 2 else None, mode=words[-1])


def cmd_dry_run(args) -> int:
    folder = data_dir(args) / "requests"
    rid = inbox.submit(folder, "dry_run", by="cli", pipeline=args.pipeline, source=args.source,
                       process=args.process, limit=args.limit)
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
            if j.state in ("done", "failed"):
                break
        time.sleep(2)
    args.job, args.json = name, False
    return cmd_report(args)
