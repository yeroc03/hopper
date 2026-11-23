# The interface: for a web UI, or anything else

Everything outside a hopper container talks to it the same way, through
its **data folder**, and only two Python modules are involved:

- **`hopper.view`** reads. It opens the database read-only, reads a few
  files beside it, and returns plain data (dicts, lists, text, numbers,
  booleans, None), ready for `json.dumps`.
- **`hopper.inbox`** writes a request: a small JSON file the manager picks
  up within a second, carries out, and answers.

The CLI is built on exactly these: `hopper status --json` prints what
`view.status` returns, and `hopper pause` calls `inbox.submit`. A web UI
needs nothing else, no socket, no network port on the hopper side, and no
access to the shares.

## The data folder

```
data/
  hopper.db            SQLite, rollback journal (no WAL), so it opens read-only
  heartbeat            {"at": 1795429563.0, "pid": 7, "version": "0.1.0", "instance": "movies"}
  logs/job-0017.log    everything the job's scripts printed
  changes/job-0017.tsv the job's CHANGES file
  dry-runs/dry-0003.tsv a dry run's report
  requests/            requests waiting; requests/answers/<id>.json answers (kept a day)
```

## Mounting it for a web UI

Each hopper's data folder is `${HOPPER_HOME}/data/<name>`. The UI mounts
the parent once and finds them all:

```yaml
ui:
  user: "${PUID}:${PGID}"
  volumes:
    - ${HOPPER_HOME}/data:/hoppers        # /hoppers/movies/hopper.db, /hoppers/tv/hopper.db ...
```

It needs write access only to each `requests/` folder. (A stricter setup
mounts `data` read-only and each `requests/` read-write on top; the
database is opened read-only either way.)

```python
from pathlib import Path
from hopper import view, inbox

for folder in view.discover(Path("/hoppers")):
    with view.Hopper(folder) as h:
        print(view.status(h))
```

A hopper whose heartbeat is older than `view.STALE_SECONDS` (120) is down
(`status()["heartbeat"]["up"]` is false).

## Reading: `hopper.view`

Open with `view.Hopper(data_dir)` (a context manager). Then:

| Function | Returns |
|---|---|
| `status(h)` | `{instance, version, started_at, heartbeat: {up, at, age_seconds, pid, version}, pipelines: [...]}`; each pipeline: `{name, status, detail, paused, in_config, waiting, reset, folders: {watch_dir, processed_dir, unprocessed_dir, scratch_dir}, process_script, postprocess_scripts, active_job, last_job}` |
| `jobs(h, kind="job"\|"dry"\|None, pipeline=None, limit=20, before=None)` | `{jobs: [summary...], next}`; newest first, pass `next` as `before` for the next page |
| `job(h, "job-0017")` | the summary plus `files: [{path, size, outcome, final_path, location, reason}]`, `extras: [{path, outcome, final_path, reason, location}]`, `post_runs: [{script, position, started_at, finished_at, exit_code, reason}]`, `log`; None if there's no such job |
| `unprocessed(h, pipeline=None, limit=50)` | `{jobs: [summary + {folder, files: [{path, reason, final_path}]}]}`: what's waiting for you in `_unprocessed` |
| `waiting(h, pipeline=None)` | `{pipelines: [{name, files: [{path, size, first_seen, last_change}]}]}` |
| `history(h, pipeline=None, job_name=None, limit=50, before=None)` | `{events: [{id, at, pipeline, job, event, detail}], next}` |
| `report(h, "dry-0003")` | a dry run's summary plus `rows: [{status, from, to, note}]` |
| `log(h, "job-0017", tail=200)` | `{name, path, lines}` |
| `heartbeat(h)` | as in `status` |

A job summary: `{name, id, kind, pipeline, state, finished, ok, attempt,
created_at, started_at, finished_at, exit_code, reason, progress,
process_script, process_args, counts, source, limit, report}`. `counts` is like
`{"processed": 3, "unprocessed": 1, "extra processed": 1}`. `ok` is None
until the job finishes.

Paths: `path` is relative to the folder the job read (the watch folder);
`final_path` is relative to the folder its outcome names (`processed_dir`
for processed and duplicate, `unprocessed_dir` for unprocessed, where it
starts with `job-0017/`); `location` is the absolute path on the NAS.

**Words a UI will show.** Pipeline status: `idle`, `settling` (files
waiting for a quiet folder), `running`, `paused`, `no script`, `locked`,
`unavailable`, `error`. Job states: `queued` (dry runs), `staging`,
`running`, `publishing`, `reporting` (dry runs), `post`, `done`, `failed`.
File outcomes: `processed`, `duplicate`, `unprocessed`, `trashed`,
`consumed`, `lost`, `retried`; extras: `processed`, `duplicate`,
`unprocessed` (kept in the job's folder under `_extras/`), `trashed`.

## Writing: `hopper.inbox`

```python
rid = inbox.submit(Path("/hoppers/movies/requests"), "pause", by="web", pipeline="movies")
answer = inbox.wait(Path("/hoppers/movies/requests"), rid, seconds=10)
# {"id": rid, "ok": True, "message": "movies paused: ...", "at": ...}
```

| Action | Fields | Does |
|---|---|---|
| `pause`, `resume` | `pipeline`? | stop starting jobs, or start again (a running one finishes) |
| `stop` | `pipeline`? or `job`? | stop the running job: it fails, inputs go raw to unprocessed |
| `retry` | `job` | that job's leftovers whose originals are still in the watch folder are queued again (their copies in unprocessed are removed) |
| `reset` | `mode` (`now`/`null`), `pipeline`? | `now`: everything in the watch folder counts as seen; `null`: everything there is new |
| `post` | `job` | run the job's postprocess scripts again |
| `dry_run` | `pipeline`?, `source`?, `process`?, `limit`? | queue a dry run; `process` is a script and its arguments, as in a shell (`"suffix _%Y%m%d"`); the answer's `job` is its name (`dry-0003`) |

`pipeline` may be left out when the hopper has one pipeline. `by` is a free
word saying who asked (`cli`, `web`); it lands in the history. A request
the manager can't carry out is answered `ok: false` with the reason, and
changes nothing. Unknown actions or fields are refused when the request is
made (`inbox.RequestError`), before anything is written.

## Rules the interface keeps

- Only the manager writes the database, the shares and Docker. Nothing in
  `view` writes anything.
- Requests are files, not calls: the UI never waits on the manager to be
  up, and a request made while it's down is carried out when it starts.
- The schema can grow (new tables, new columns), so read through `view`
  rather than with SQL of your own; `view`'s results only ever gain keys.
