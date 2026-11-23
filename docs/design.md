# hopper: design

## In one paragraph

hopper watches a folder. When new files have arrived and the folder has
been quiet for a while, it copies them (as reflinks, free) into a private
job folder and runs a **process script** with two folders, `input` and
`output`. Whatever the script moves to `output` is placed in the
**processed** folder, never overwriting anything; whatever it leaves is put
back raw in **`_unprocessed/job-NNNN`**, with a note saying why. Then
**postprocess scripts** act around the result (notify, refresh a library,
throw away junk leftovers), and every step is recorded. It's `tee` for
file processing: one stream in, two exits, and a record. Or a harvester's
hopper: what comes in is fed through, the grain goes one way and the chaff
another.

hopper doesn't know what media is. The media setup (FileBot, wrtag,
ebook-tools) is a set of example scripts; the same container files phone
photos by date, packs arrivals into archives, or anything else a script
can do to a folder.

## How a file moves

```
watch folder (Syncthing's _download, read only)
   │  scanned every 30 s; new path or new inode = new file
   │  quiet for 120 s, no temp file still growing
   ▼
.hopper/job-0017/input/   reflink copies, same layout
   │  process script: INPUT OUTPUT [its own arguments]
   ▼
.hopper/job-0017/output/  what the script finished, under its new names
   │
   ├── output/*            ──► processed/   (renamed into place, never replacing)
   ├── left in the job     ──► _unprocessed/job-0017/  raw, original paths, why.txt
   └── deleted by script   ──► recorded as consumed
   │
   ▼
postprocess scripts: UNPROCESSED PROCESSED CHANGES
   (notify, refresh, clean up leftovers)
```

## Parts

Each module does one thing and says so at its top; the database is touched
only through `db.py`.

| Module | Responsible for |
|---|---|
| `config` | environment variables and TOML into `Settings` and `Pipeline`s; unknown keys are errors |
| `fsops` | walking, reflinks, placing without overwriting, identity (inode + generation) |
| `model`, `db`, `schema.sql` | the records, and every SQL statement |
| `scripts` | finding scripts (yours, then the library), run-parts, the `#!` line |
| `inventory` | the watch folder against the database: arrivals, changes, gone, quiet, temp files |
| `stager` | filling a job folder; rebuilding one after a restart |
| `runner` | one script as a child process, polled, stoppable with everything it started |
| `docker` | the two things hopper asks Docker: remove a job's labelled containers; its own mounts |
| `jobs` | a job folder: tracing what the script did, placing a file, getting a raw original back |
| `publisher` | deciding each file's outcome and carrying it out; dry-run reports |
| `post` | the CHANGES file, and noting leftovers a postprocess script deleted |
| `lifecycle` | taking a job from start to finish, one step per call; recovery after a restart |
| `controls`, `inbox` | requests from the CLI and the web UI |
| `alerts` | hopper's own warnings, to Gotify, once per condition |
| `manager` | the loop: requests, each pipeline's turn, heartbeat, locks |
| `view` | everything there is to know, as plain data (the web UI's side) |
| `checks`, `cli` | `hopper check`, and the command |

## Decisions, and why

**Watch the disk, not Syncthing.** A scan every 30 seconds sees every
change, whoever made it: Syncthing, an SMB copy, a script. swatch followed
Syncthing's event stream and missed things when events were lost or
misread; a walk of the folder can't miss a file that's there. The cost is a
few seconds' delay, and a walk of a few thousand files is cheap.

**A file is its path and inode.** Syncthing (like most copy tools) writes
to a temporary name and renames it into place, so a re-download arrives
with a new inode even under the same name, and counts as new. A file
changed in place keeps its inode and is not processed again (see
[edge cases](edge-cases.md)).

**Quiet, not complete.** hopper can't know a release is complete, only that
nothing has changed for `quiet_seconds` and no temp file is still growing.
A temp file unchanged for `stalled_minutes` stops counting, so a stalled
download doesn't hold everything else forever.

**One job at a time per pipeline.** Simple to reason about, and a pipeline's
next batch waits for its last. Pipelines don't wait for each other: an
eight-hour encode in one doesn't hold up downloads in another.

**Releases stay whole.** A job takes the oldest waiting files up to
`max_files`, but never splits a top-level folder across two jobs.

**Copies are reflinks.** On btrfs a reflink shares the original's blocks:
instant, free, and the original can't be touched through it. On a
filesystem without reflinks hopper makes real copies (and says so), unless
told `staging = "reflink"`.

**The script sees only two folders**, and any arguments the pipeline gives
it. No paths to the library, no database, no hopper API. A script can be
written, tested and reused without hopper, and hopper can't be broken by
one: it decides what happened by looking. Process and postprocess scripts
take their own arguments the same way (after the ones hopper gives), so a
small general script like `suffix " (copy)"` serves many pipelines.

**Follow files by inode and generation.** A move or rename inside the job
folder keeps a file's inode, so hopper knows which output came from which
input whatever the script named it. The generation number is checked too,
because ext4 hands a deleted file's inode number to the next new file at
once (an encode replacing its source would otherwise look like the source,
renamed).

**Never overwrite.** A file is placed with a hard link then an unlink: the
link either succeeds atomically or fails because the name is taken, and the
file keeps its inode. A taken name holding the same bytes makes the new file
a duplicate (nothing to do); different bytes make a clash, and the input
goes to unprocessed raw, "already in the library as ...". Names differing
only in case clash too (SMB clients can't tell them apart). Folders merge.
A file the script made (an extra) that clashes is kept in the job's
unprocessed folder under `_extras/`, never dropped: it may be an encode.

**Failure means nothing placed.** A script that exits non-zero has said
"this went wrong", so none of its output is trusted: every input goes back
raw. A tool that merely matched nothing should exit 0 and leave the files.

**Leftovers are raw, grouped by job.** `_unprocessed/job-0017` holds the
job's leftovers exactly as they arrived, at their original paths, with
`why.txt`. They gather inside the job folder first and move with one
rename, so a folder in `_unprocessed` is always complete. Raw means the
job's own copy if the script left it unchanged, else a fresh copy of the
original, else (if the original has left the watch folder) the script's
changed copy, noted as such.

**Postprocess acts around files, never on them.** Notifying, refreshing,
adding to another library. The one change allowed is deleting leftovers,
which is how filtering junk works: hopper notes them as `trashed`.
Postprocess runs after failed jobs too: it's how failures are heard about.

**Every step can run twice.** Each job records its state before acting, and
each step checks what's already done (a file's destination is noted before
it's moved, so an interrupted move is recognised). After a restart:
staging and running jobs run again from fresh copies (at most
`max_attempts` in all; a clean `docker stop` doesn't count), publishing
carries on, an interrupted postprocess script runs again.

**Nothing escapes the loop.** Each pipeline's turn is guarded: an error is
logged, alerted once, shown as the pipeline's status, and that pipeline
rests for a scan interval. A crash would become a restart loop under Docker.

**One writer.** Only the manager changes files, the database or Docker. The
CLI and the web UI read through `view` and ask through request files. The
database uses SQLite's rollback journal, not WAL, so a reader on a
read-only mount can open it.

**Never create a share.** A pipeline's folders are made only inside a
folder that already exists, so a share that isn't mounted shows as
"unavailable" instead of quietly filling the container's own disk.

**One container per share; each share one mount, at its own path.** Each
share gets its own hopper (own database, lock and log). A share is mounted
once, whole, because renames and reflinks don't cross mounts, even two
mounts of the same disk; hopper refuses a pipeline whose folders span
mounts rather than let every job stop at publishing. And it's mounted at
the path it has on the NAS, because scripts hand job folder paths to tool
containers and Docker reads those paths on the NAS.

**Tool containers are throwaway, and labelled.** A script runs FileBot or
an encoder as `docker run --rm --label "$HOPPER_LABEL" ...`. The label
(instance and job) is hopper's only handle on a container that runs beside
it: when a job ends, is stopped, times out or was cut off, hopper removes
whatever still carries it.

**A lock per scratch folder.** Two hoppers pointed at the same folders
would trip over each other's job numbers; the second finds the lock held
and waits, saying "locked".

**Dry runs have their own numbers.** `dry-0003` runs a pipeline's script
(or another) over any folder, the library included, places nothing, and
writes a report: what each file would become (`process`, `unchanged`,
`duplicate`, `clash`, `unprocessed`, `consumed`, `extra`).

**Starting over.** `reset now` counts everything in the watch folder as
seen; `reset null` makes it all new, which is also how a hopper pointed at
a static folder of unsorted files processes it. A new pipeline starts as
`reset now` (or `null`, with `first_scan = "null"`).

**Chaining.** A pipeline's processed folder can be another's watch folder:
placing is atomic, so the next pipeline never sees half a file. An encoder
pipeline feeding the movies pipeline works this way. Never place into a
folder Syncthing owns, and never in a circle (`hopper check` refuses both
a loop and a processed folder inside its own watch folder).

## What the database keeps

| Table | One row per | Holds |
|---|---|---|
| `pipelines` | pipeline | paused, status in a word, reset time and mode |
| `files` | file ever seen in a watch folder | path, inode, size, mtime, state (`waiting`, `in_job`, `handled`, `gone`) |
| `jobs` | job or dry run | kind and number, state, attempt, script and its checksum, exit code, reason, progress, counts |
| `job_files` | input of a job | original inode, the copy's inode and generation, outcome, where it ended up, why |
| `job_extras` | file a script made | outcome, where it ended up, why |
| `post_runs` | postprocess script run | exit code, reason |
| `history` | event | the timeline `hopper history` shows |
| `kv` | small fact | schema version, the config snapshot for the web UI |

Schema changes: bump `SCHEMA_VERSION`, add a function to `MIGRATIONS` in
`db.py`, update `schema.sql`, and test the upgrade (`tests/test_db.py`
shows how). A live database must upgrade in place.

## Beside swatch

hopper is adjacent to swatch, not its successor: a new repository, built
from what swatch taught. swatch keeps running until a hopper has handled
each media type for a while. Running both on one share at once would
process everything twice, so move one share at a time: stop swatch's type,
start its hopper with `HOPPER_FIRST_SCAN=now` (what's there counts as
seen), and watch a few jobs.

| swatch | hopper |
|---|---|
| Syncthing's event API | a walk of the folder |
| steps, promote rules, per-type config | one script with two folders |
| `sorted/`, `_unsorted/` | `processed/`, `_unprocessed/job-NNNN` (names configurable: the media setup keeps `sorted` and `_unsorted`) |
| one manager for every type | one container per share |
| Gotify built in for everything | hopper's own alerts built in; job reports are a postprocess script |

## Open questions

- **`copy`** is the name of the library script that places files as they
  arrived. It *moves* inside the job folder (the originals are never
  touched either way). `file`, `place` or `as-is` might say it better.
- **Hints.** A web UI action "sort this leftover as *Title (Year)*" needs a
  way to hand a script a hint per file. Likely a third, optional folder or
  a `hints.tsv` in the job folder; to be designed with the UI.
- **Long jobs.** A restart reruns an interrupted job from the start. An
  encoder pipeline might want to resume instead; for now, give it
  `max_files = 1` so a rerun costs one file.
- **Split albums.** A release whose files arrive in two bursts more than
  `quiet_seconds` apart becomes two jobs. Raise `quiet_seconds` for music if
  it happens.
- **Growth.** `history`, `files` rows for gone files, logs and CHANGES
  files grow forever. Small, but a `hopper prune` may be wanted in a year.
- **The web UI's scope**: phase 2. The surface it builds on is in
  [interface](interface.md).
