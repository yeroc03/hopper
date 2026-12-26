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
access to the shares. The CLI stays as capable as the web UI: anything one
can do, the other can.

## The data folder

```
data/
  hopper.db                    SQLite, rollback journal (no WAL), so it opens read-only
  hopper.db.v3                 the database as it was before an upgrade changed it
  config.json                  what the hopper runs with, as JSON (docs/stack.md); no secret's value is in it
  heartbeat                    {"at": 1795429563.0, "pid": 7, "version": "0.5.0", "name": "movies", "id": "3f9c0a1e"}
  logs/movies-0017.log         everything the job's processor and steps printed
  changes/movies-0017.tsv      the job's CHANGES file
  dry-runs/movies-dry-0003.tsv a dry run's report
  requests/                    requests waiting; requests/answers/<id>.json answers (kept a day)
```

## A group, and its web UI

A group's hoppers keep their data folders side by side:
`/volume1/docker/hopper/media/movies/data`, `.../media/tv/data` ... The
group's UI mounts the group folder once and finds them all:

```yaml
ui:
  image: hopper-stack:latest                # its own image (hopper-stack's docs/web.md has the whole service)
  environment:
    PUID: ${PUID}
    PGID: ${PGID}
  command: ["--root", "${HOPPERS}/media"]   # the folder's name names the group: "hopper (media)"
  volumes:
    - ${HOPPERS}/media:${HOPPERS}/media     # .../media/movies/data/hopper.db ...
```

It needs write access only to each `requests/` folder. (A stricter setup
mounts the group read-only and each `requests/` read-write on top; the
database is opened read-only either way.) There's one UI per group, and no
UI across groups. The UI that ships is the `hopper-stack` image ([web](https://github.com/yeroc03/hopper-stack/blob/main/docs/web.md)); its
reading of the whole group (lanes, trails, problems) is its `group` module,
built on `view` and `spec` alone, for anything else that wants it:

```python
from hopper_stack import group, lanes
g = group.load(Path("/hoppers"))
g.problems                  # [{"kind": "circle"|"duplicate"|"old"|"new"|"unreadable", "hoppers", "message"}]
lanes.lanes_of(g.graph)     # [{id, name, hoppers, nodes: [{id, type, depth, ...}], edges: [{from, to, kind}]}]
group.trail(g, g.get("tv"), view_job_result)   # each file's one step up ("from") and down ("to")
group.follow(g, "tv", "tv-0004", "Show/e1.mkv") # its whole way through the group, step by step
group.activity(g, limit=60) # every hopper's history, merged
group.unprocessed(g, hopper=None)  # {hoppers: [{name, folder, jobs, leftovers} | {name, error}]}
group.unprocessed_count(g)  # {files, hoppers}: every file waiting in an unprocessed folder
g.name                      # the group's folder's name ("media")
```

```python
from pathlib import Path
from hopper import view, inbox

for folder in view.discover(Path("/hoppers")):
    with view.Hopper(folder) as h:
        print(view.status(h))
```

`discover(root)` finds `root` itself if it holds `hopper.db`, a folder in it
that does, or the `data/` folder of one. A hopper whose heartbeat is older
than `view.STALE_SECONDS` (120) is down (`status()["heartbeat"]["up"]` is
false). The heartbeat is written every 10 s by the loop, and by the byte
comparison while a job publishes (a rerun can spend minutes comparing big
files inside one turn of the loop), so a busy hopper isn't taken for a down
one. Each hopper has an `id`, made once and kept in its database: two
hoppers with one name in different groups have different ids, and a UI
registering hoppers can refuse a second with a name it already has.

## Reading: `hopper.view`

Open with `view.Hopper(data_dir)` (a context manager). Then:

| Function | Returns |
|---|---|
| `status(h)` | `{name, id, version, started_at, heartbeat: {up, at, age_seconds, pid, version}, status, detail, paused, waiting, reset, folders: {input, output, unprocessed, workspace, data}, process: {label, written, name, kind, source, consumes, commit}, postprocess: [{label, written, name, kind, source}], config: {digest, format, first_used}, active_job, last_job, leftovers: {files, jobs}, schema}`. `process` is the processor: `label` as a person reads it (`filebot TheMovieDB`), `written` as the setting has it, `kind` its source's (`standard`: hopper's own, `git`, `path`), `consumes` what its `hopper.toml` says, `commit` what setup checked out. `config` says which settings it runs with: their `digest` (`hopper.spec.stack.digest`, to compare with what was deployed) and since when. `leftovers` counts what real jobs left in the unprocessed folder and is still there: inputs and files the processor made |
| `jobs(h, kind="job"\|"dry"\|None, limit=20, before=None)` | `{jobs: [summary...], next}`; newest first, pass `next` as `before` for the next page |
| `job(h, "movies-0017")` | the summary plus `folders: {input, output, unprocessed}` (as they were when it ran), `files: [{path, size, decision, outcome, final_path, location, reason, why, fate, said: [{by, at, text}], removed, reverted, reverted_from, inode, staged_inode, sha256, placed_sha256}]`, `extras: [{path, decision, outcome, final_path, reason, why, fate, location, reverted, reverted_from, inode, placed_sha256}]`, `post_runs: [{script, position, started_at, finished_at, exit_code, reason}]`, `log`; None if there's no such job |
| `unprocessed(h, limit=50)` | `{jobs: [summary + {folder, files: [{path, decision, outcome, reason, why, fate, final_path, location, reverted, reverted_from}], extras: [the same]}]}`: what's waiting for you in the unprocessed folder (the web UI's Unprocessed tab), newest job first; `location` is each file's absolute path |
| `leftovers(h)` | `{files, jobs}`, as in `status` |
| `taken_by(h, path, inode)` | `[{job, kind, path, outcome, final_path, reverted, reason, location}]`: this hopper's jobs that took that file from its input folder (following a file downstream) |
| `placed_as(h, final_path, inode)` | `[{job, kind, path, outcome, final_path, reverted, reason}]`: this hopper's jobs that placed that file in its output folder, an input (`kind` file) or one its script made (extra) (following a file upstream) |
| `set_aside_as(h, final_path, inode)` | the same for a file it set aside, in its unprocessed folder: upstream from a hopper that takes what this one couldn't do |
| `waiting(h)` | `{files: [{path, size, first_seen, last_change}]}` |
| `history(h, job_name=None, limit=50, before=None)` | `{events: [{id, at, job, event, detail}], next}` |
| `report(h, "movies-dry-0003")` | a dry run's summary plus `rows: [{status, from, to, note}]` |
| `log(h, "movies-0017", tail=200)` | `{name, path, lines}` |
| `heartbeat(h)` | as in `status` |

`job`, `report` and `log` take a job's full name (`movies-0017`) or the
CLI's short forms (`17`, `dry-3`).

A job summary: `{name, id, kind, number, state, finished, ok, attempt,
created_at, started_at, finished_at, exit_code, reason, progress,
process_script, process_args, counts, source, limit, report}`. `counts` is
like `{"processed": 3, "unprocessed": 1, "extra processed": 1}`. `ok` is
None until the job finishes. `progress` is the last line the processor (or
its `each_file`) wrote to `.progress`.

**Why a file is where it is** has two halves. `why` is why it was set aside, by its job or by
whoever reverted it: once said it never changes. `fate` is what has happened to it since
(`deleted by cleanup (*.nfo)`, `queued again by retry`). `reason` is both in one line.
`decision` is what the job decided and `outcome` where things stand, so a leftover you've
sorted is `unprocessed` and `cleared`. `said` is everything ever said about that file,
by each job that has taken it. `sha256` is the original's and `placed_sha256` the file's as
it was placed, each None unless it's known ([hashing](parameters.md#hashing)).

`reverted` is when `revert` took a file back out of the output folder
(None if it hasn't), and `reverted_from` where it was there; such a file is
`unprocessed` now. `inode` is the original's (where it arrived) and
`staged_inode` the job's copy's, which is the placed file's: the next
hopper's `inode` for the same file.

Paths: `path` is relative to the folder the job read (the input folder);
`final_path` is relative to the folder its outcome names (the output folder
for processed and duplicate, the unprocessed folder for unprocessed, where
it starts with the job's name); `location` is the absolute path on the NAS.
`removed` is when `delete` removed the original, or None.

**Words a UI will show.** Status: `idle`, `settling` (files waiting for a
quiet folder), `running`, `paused`, `no script` (no process script to run),
`locked`, `unavailable`, `error`. Job states: `queued` (dry runs),
`staging`, `running`, `publishing`, `reporting` (dry runs), `post`, `done`,
`failed`. File outcomes: `processed`, `duplicate`, `unprocessed`,
`trashed`, `cleared` (taken out of the unprocessed folder since: moved or
deleted by you, or taken by the next hopper; noticed within five minutes), `consumed`, `lost`,
`retried`, and `reverting` (only while a revert is moving it); extras:
`processed`, `duplicate`, `unprocessed` (kept in the job's folder under
`.clash/`, or `.revert/` after a revert), `trashed`, `cleared`, `reverting`.

## Writing: `hopper.inbox`

```python
rid = inbox.submit(Path("/hoppers/movies/data/requests"), "pause", by="web")
answer = inbox.wait(Path("/hoppers/movies/data/requests"), rid, seconds=10)
# {"id": rid, "ok": True, "message": "movies paused: ...", "at": ...}
```

| Action | Fields | Does |
|---|---|---|
| `pause`, `resume` | | stop starting jobs, or start again (a running one finishes) |
| `stop` | `job`? | stop the running job (it fails, inputs go raw to unprocessed), or cancel a queued dry run |
| `retry` | `job` | that job's leftovers go through again: queued from their originals if those are still in the input folder (the copies in unprocessed are removed), else put back where they arrived; never over a file that has since taken the name. The answer's `queued`, `put_back` and `stuck` list them |
| `reset` | `mode` (`now`/`all`) | `now`: everything in the input folder counts as seen; `all`: everything there is new |
| `post` | `job` | run the job's postprocess steps again |
| `dry_run` | `source`?, `process`?, `limit`? | queue a dry run; `process` is what runs and its arguments, as in `HOPPER_PROCESS` (`". TheTVDB {n}"`, `"rename {parent}/{date} {name}"`); the answer's `job` is its name (`movies-dry-0003`) |
| `start` | | start the next job now with what's waiting, without waiting for a quiet folder, even when paused (it stays paused); the answer's `job` is its name |
| `revert` | `job`, `files`?, `extras`?, `check`? | take what the job placed back out of the output folder, raw, into its unprocessed folder ([design](design.md#revert)): everything, or the inputs named in `files` (paths where they arrived) and the files the processor made named in `extras` (paths in `output/`). `check`: only say what would happen. The answer's `plan` has one `{kind, path, action, library, to, how, why}` per file: `action` is `revert`, `stuck` (can't be: `why`) or `skip` (nothing placed); `how` is `moved`, `fresh` (a fresh copy of the original) or `changed` (the processor's changed copy) |

`by` is a free word saying who asked (`cli`, `web`); it lands in the
history. `submit` also writes `v`, the request format (`inbox.VERSION`): a
hopper refuses a request in a newer format than its own, saying to update
it, and reads one without `v` as format 1. `start` and `revert` wait for the manager to have its lock and its
folders: made while it's starting, they're carried out after its first turn,
or refused with its status ("isn't ready: locked"). A request the manager can't carry out is answered `ok: false` with
the reason, and changes nothing. Unknown actions or fields are refused when
the request is made (`inbox.RequestError`), before anything is written, and
again by the hopper if it's older than whatever wrote the file.

## Rules the interface keeps

- Only the manager writes the database, the shares and Docker. Nothing in
  `view` writes anything.
- Requests are files, not calls: the UI never waits on the manager to be
  up, and a request made while it's down is carried out when it starts.
- The schema can grow (new tables, new columns), so read through `view`
  rather than with SQL of your own.
- `view`'s results only ever gain keys: the web UI depends on them, and it
  may be a version behind the hoppers.
- A UI reads its own `SCHEMA_VERSION`. A hopper's that's newer (`group.Member.newer`), or from
  before schema 4 (`old`), only says what the hopper is: `group` draws it and reads nothing
  else.
