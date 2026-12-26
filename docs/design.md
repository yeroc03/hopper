# hopper: design

## In one paragraph

A hopper is a container that watches one folder. When new files have
arrived and the folder has been quiet for a while, it copies them (as
reflinks, free) into a private job folder and runs its **processor**
with two folders, `input` and `output`. Whatever the processor moves to
`output` is placed in the **output** folder, never overwriting anything;
whatever it leaves is put back raw in the **unprocessed** folder
(`_unprocessed/movies-0017`), with a note saying why. Then **postprocess
steps** act around the result (delete the originals, throw away junk,
notify, refresh a library), and every step is recorded. It's `tee` for
file processing: one stream in, two exits, and a record. Or a harvester's
hopper: what comes in is fed through, the grain goes one way and the chaff
another.

hopper doesn't know what media is. FileBot, beets, ebook-tools and ffmpeg
are the owner's processors; the same image files phone photos by date, packs
arrivals into archives, or anything else a script can do to a folder.

## What it does, in two views

Over time, a loop of three stages:

```
while true; do
    wait          # until the folder is quiet: the clock
    process       # copy in, execute the processor, judge, move out
    postprocess   # delete, execute steps, notify
done              # and log every line of it
```

The job states are this loop: files `waiting`; the job `staging`,
`running`, `publishing`; then `post`, then `done`. A hopper runs one turn
at a time. Process has two halves: the processor owns only the middle
(`running`); hopper copies in before it, then judges and moves out after
it, and the processor never sees either side.

To files, five verbs:

| Verb | What hopper does | Where |
|---|---|---|
| copy/move | stage the batch into the job (reflinks), place results, gather leftovers, put leftovers back on `retry`, take placed files back on `revert` | `stager`, `jobs`, `publisher`, `revert`, `fsops` |
| execute | putting the code in place (cloning repositories), the processor's `process`, the steps, and stopping them and their tool containers | `setup`, `repo`, `runner`, `lifecycle`, `docker` |
| delete | `delete`, `cleanup`, tidying the job folder | `builtins`, `fsops` |
| log | the database, history, job logs, CHANGES, `why.txt`, `.reasons`, and what the CLI and web UI read | `db`, `post`, `view` |
| notify | every message, to the places in `APPRISE_URLS`, through Apprise: hopper's own alerts, the `notify` step, a processor's `notify` | `notify`, `alerts` |

and two things that aren't verbs, and make hopper more than a script
runner: **when** (watching, waiting for quiet, holding off for temp files,
batching releases whole: `inventory`) and **knowing** (after the processor
runs, working out what happened to each file by following inodes and
generations, never by asking the processor: `jobs.trace`, `compare_taken`).
The rest is plumbing: `contract`, `config`, `user`, `checks`, `cli`,
`manager`.

Every file ends in one of three places, and only two are decisions: what
was asked for (placed), what was asked to be thrown away (trashed), and
what nobody decided either way (set aside raw in the unprocessed folder,
with the reason). The default for the undecided is the safe one.

## How a file moves

```
input folder (Syncthing's _download, another hopper's output, an SMB inbox)
   │  scanned every 30 s; new path or new inode = new file
   │  quiet for 120 s, no temp file still growing
   ▼
.hopper/movies/movies-0017/input/   reflink copies, same layout
   │  the processor: process INPUT OUTPUT [arguments]
   │  (which may hand each file to a script of its own: FILE OUTDIR [arguments])
   ▼
.hopper/movies/movies-0017/output/  what it finished, under its new names
   │
   ├── output/*            ──► output folder (compared first, then renamed in, never replacing)
   ├── left in the job     ──► _unprocessed/movies-0017/  raw, original paths, why.txt
   └── deleted by it       ──► recorded as consumed
   │
   ▼
postprocess steps: delete, cleanup (built in); scripts get UNPROCESSED OUTPUT CHANGES
```

## Composing hoppers

One hopper does one thing to one folder, which is what lets hoppers be
combined without any machinery between them:

- **In series**: one hopper's output folder is the next one's input. The
  hand-off isn't a special case. A hopper fed by another sees what any
  hopper sees, files arriving in a folder, and the quiet time covers it as
  it covers a slow SMB copy. Placing is atomic per file and a job's files
  are placed close together (compared first, then renamed), so the next
  hopper never sees half a file. The upstream hopper can't overwrite
  anything downstream, and with `delete` the downstream hopper empties the
  hand-off folder as it goes.
- **In parallel**: independent hoppers on independent folders, which may
  share an output (an encode chain and FileBot both filing into one
  `sorted`, each never overwriting the other).
- **Never two hoppers on one folder.** To feed two pipelines from one
  folder, a first hopper splits it into two output folders: `move` with a
  rule per kind (`*.jpg pic/{parent}/{name} *.txt text/{parent}/{name}`)
  does it with hopper's own processor.

A **group** is a compose stack of related hoppers (media, documents), their
data folders under `/volume1/docker/hopper/<group>/<name>/data`, and one
[web UI](https://github.com/yeroc03/hopper-stack/blob/main/docs/web.md) that finds them by that folder and draws the group's
pipelines from the folders alone: a hopper whose input is another's output
is the next stage. There's no registry and no UI across groups.

## Parts

Each module does one thing and says so at its top; the database is touched
only through `db.py`.

| Module | Responsible for |
|---|---|
| `spec` | what a hopper and a stack are ([the spec](spec.md)), shared with hopper-yard and hop; no disk, no Docker, nothing else of hopper's. `contract`: a hopper, read from its environment and written back. `settings`: what tunes it, and every default. `folders`: where its folders are. `rules`: globs and templates. `move`: where move's rules can put files. `manifest`: `hopper.toml`. `graph`: how hoppers join. `design`: a stack as it's designed, a `.stack`, and the way from it to `resolved`: one with nothing left to fill in, a `.json` ([stack](stack.md)) |
| `given` | what a hopper is told: its `config.json`, if it has one, under the container's variables; and what's kept of that, with no secret in it |
| `config` | the environment into one `Config`, the spec's hopper as it runs; unknown `HOPPER_` variables are errors |
| `user` | starting as root: the links, the data folder, then becoming PUID:PGID |
| `fsops` | walking, reflinks, placing without overwriting, identity (inode + generation), links |
| `content` | telling files apart by what's in them: fingerprints, the hash a file carries, comparing without reading twice |
| `model`, `db`, `schema.sql` | the records, and every SQL statement |
| `old` | reading what a database from before schema 4 says |
| `setup` | putting the processor and steps in place before anything runs: `data/process`, `data/postprocess`, from hopper's own, repositories or folders |
| `repo` | hopper's clones of repositories, and a token for them |
| `scripts` | what a job runs, from what setup put in place; the `#!` line, checksums |
| `spec.rules` | globs (pathlib's) and templates, read in one place for `move`, `delete` and `cleanup` |
| `inventory` | the input folder against the database: arrivals, changes, gone, quiet, temp files |
| `stager` | filling a job folder, with its copy of the processor; rebuilding one after a restart |
| `runner` | one script as a child process, polled, stoppable with everything it started |
| `docker` | the two things hopper asks Docker: remove a job's labelled containers; its own mounts |
| `jobs` | a job folder: tracing what the processor did, comparing and placing, getting a raw original back |
| `publisher` | deciding each file's outcome and carrying it out; dry-run reports |
| `builtins` | the `delete` and `cleanup` steps |
| `post` | the CHANGES file, and noting leftovers a step deleted |
| `hasher` | hashing files in the hopper's spare time (`HOPPER_HASH=greedy`) |
| `lifecycle` | taking a job from start to finish, one step per call; recovery after a restart |
| `revert` | taking what a finished job placed back out, raw, into its unprocessed folder |
| `controls`, `inbox` | requests from the CLI and the web UI |
| `notify` | every message a hopper sends, to the places in `APPRISE_URLS`, through Apprise (`hopper notify` for scripts); only schemes shown |
| `alerts` | hopper's own warnings, once per condition, through `notify` |
| `manager` | the loop: requests, the hopper's turn, heartbeat, the lock |
| `view` | everything there is to know, as plain data (the web UI's side) |
| `checks`, `cli` | `hopper check`, and the command |

The library (`library/`: `move`, `notify` ...) is outside the core: hopper only knows to ask `move
--check` about its rules in `hopper check`.

## Decisions, and why

**One hopper, one folder.** A container watches one folder, runs one
processor, and has one database, one lock, one workspace. The first version ran
several pipelines per container; every function then had to ask "which
pipeline?", and the TOML file to set them up made a hopper harder to write
than a compose service. Now the only way to combine hoppers is through
folders.

**Watch the disk, not Syncthing.** A scan every 30 seconds sees every
change, whoever made it: Syncthing, an SMB copy, a script, another hopper.
swatch followed Syncthing's event stream and missed things when events were
lost or misread; a walk of the folder can't miss a file that's there.

**A file is its path and inode.** Syncthing (like most copy tools) writes
to a temporary name and renames it into place, so a re-download arrives
with a new inode even under the same name, and counts as new. A file
changed in place keeps its inode and is not processed again (see
[edge cases](edge-cases.md)).

**Quiet, not complete.** hopper can't know a release is complete, only that
nothing has changed for `HOPPER_QUIET_SECONDS` and no temp file is still
growing. A temp file unchanged for `HOPPER_STALLED_MINUTES` stops counting,
so a stalled download doesn't hold everything else forever.

**One job at a time.** Simple to reason about, and the next batch waits for
the last. Hoppers don't wait for each other: an eight-hour encode in one
doesn't hold up downloads in another.

**Releases stay whole.** A job takes the oldest waiting files up to
`HOPPER_MAX_FILES`, but never splits a top-level folder across two jobs.

**Copies are reflinks.** On btrfs a reflink shares the original's blocks:
instant, free, and the original can't be touched through it. On a
filesystem without reflinks hopper makes real copies (and says so), unless
told `HOPPER_STAGING=reflink`.

**A processor sees only two folders**, and the arguments the hopper gives
it. No database, no hopper API. A processor can be written, tested and
reused without hopper, and hopper can't be broken by one: it decides what
happened by looking. So a processor is often ten lines: the guarantees
(never overwrite, nothing lost, every step can run twice) are hopper's.
Testing one is running it: `./process SAMPLES OUTPUT`. When `HOPPER_ENABLED`
isn't 1, the `_simulate.sh` it carries plays hopper, so `process` is the same
file under hopper and by hand.

**One contract: `process INPUT OUTPUT [arguments]`.** A processor is a
folder with one executable, `process`, at its top, and that's all hopper
runs. Drafts had two contracts (one script for the whole job, another run
per file) and named entries inside a processor; hopper had to find the
entry, pick the contract and loop over the files itself. Now that's the
processor's business, done by a file every processor carries (`_simulate.sh`,
from the processor template): `each_file SCRIPT` hands each file to a
single-file script, and the same file plays hopper when there isn't one. hopper gets simpler, a processor reads top to
bottom from the one file hopper runs, and a single-file tool from
elsewhere fits unchanged behind `each_file`.

**A hopper says exactly where its code comes from.** The first word of
`HOPPER_PROCESS`, and of each step in `HOPPER_POSTPROCESS`, is its source:
a bare word is hopper's own (`move`, `delete`, `notify` ...), an address a
repository at a pin, a path a folder or a file. Nothing is searched for,
nothing depends on what happens to be mounted, and two hoppers written
alike run the same code. Earlier versions had `.` (whatever was mounted at
`/process`), a separate `HOPPER_PROCESS_REPO`, `process.*` matched by stem,
steps looked for in three places in turn, and a processor's own steps in a
`postprocess/` folder: each a place where the setting didn't say what ran.
So that this reads the same everywhere, what a hopper is (its name,
folders, processor and steps) is one library, `spec`, which hopper-yard
and hop use too: the board, the compiler and hopper agree on the words.

**Processors and postprocessors are separate repositories.** A process is
one transformation, so a hopper has one processor; postprocess is several
reactions, so a hopper picks steps one by one. A step that once lived in a
processor (books' `calibre-add`) is a postprocessor of its own, named
where it's wanted: there was no cross-talk between the two worth the
coupling. Each kind has its own organization in Gitea (`hopper-processor`,
`hopper-postprocessor`) and the same shape: a folder named for what it
does, with one executable at its top, `process` or `postprocess`. (Until
0.11 a step was one file, named like its repository, from when steps were
to share one folder. Each has had a folder of its own since 0.8, so the
name only said twice what the folder's says once.)

**Setup puts the code in place, then nothing moves.** When the manager
starts, before anything runs, setup makes `data/process` the processor's
folder and `data/postprocess` hold one link per step, afresh each time;
hopper then only ever runs what's there (`/process` and `/postprocess` link
to it). It clones repositories into the data folder, so they survive the
container being recreated, one clone per address and ref, so a changed pin
is a clone of its own and nothing stale is reused; it removes clones no
setting names. Until it all checks out, the hopper waits and says why. A
branch pin moves on a restart and a tag never does. See
[scripts](scripts.md#setup).

**A job runs its own copy of the processor.** Taken when the job starts,
kept in the job folder with its checksum recorded: a new version mid-job
changes nothing, and a job cut off by a restart reruns with what it
started with.

**A processor says what it is.** Its `hopper.toml` (optional) says whether
it consumes its inputs (they become something new, so they're neither
placed nor set aside) and whether it needs Docker. Only the boards use it:
a consuming processor's sleeve is red, the colour of "be aware", like
`delete`'s and `cleanup`'s rings.

**Follow files by inode and generation.** A move or rename inside the job
folder keeps a file's inode, so hopper knows which output came from which
input whatever the processor named it. The generation number is checked too,
because ext4 hands a deleted file's inode number to the next new file at
once (an encode replacing its source would otherwise look like the source,
renamed).

**Never overwrite.** A file is placed with a hard link then an unlink: the
link either succeeds atomically or fails because the name is taken, and the
file keeps its inode. A taken name holding the same bytes makes the new file
a duplicate (nothing to do); different bytes make a clash, and the input
goes to unprocessed raw, "already in the library as ...". Names differing
only in case clash too (SMB clients can't tell them apart). Folders merge.
The finished file is kept too, in `.clash/` beside it, by the name it wanted: it
may be hours of work, like an encode. Every clash is kept that way, whatever the
steps, so placing never looks ahead at them: data and decisions only flow
forward. The folder's name says why its files are there, and is the work the
`clash` step finds waiting.
What to do with a clash is a decision, so it's yours: by hand, or by rule with
the `clash` step, which places it under a free name. There's no step that
overwrites. That always destroys something, by itself, and which of two files
is better is nothing hopper can know.

**Compare first, place after.** Comparing two 50 GB files takes minutes.
All of a job's taken names are compared before anything is placed, so the
placing itself is a quick run of renames and a hopper reading the output
sees the job arrive together. Each answer is kept with the taken file's
inode, size and time, and the link still has the final say if the name
changes hands in between.

**Failure means nothing placed.** A processor that exits non-zero has said
"this went wrong", so none of its output is trusted: every input goes back
raw. A tool that merely matched nothing should exit 0 and leave the files.
(`each_file` decides per file, so a processor that works a file at a time
doesn't fail the job for one bad file.)

**Leftovers are raw, grouped by job, with reasons.** `_unprocessed/movies-0017`
holds the job's leftovers exactly as they arrived, at their original paths,
with `why.txt`: the reason the processor wrote to `.reasons`, else "left in the
job folder". They gather inside the job folder first and move with one
rename, so a folder in the unprocessed folder is always complete. Job names
carry the hopper's name, so hoppers can share an unprocessed folder.

**Sorting by hand is noticed.** The unprocessed folder is yours: you sort
what's there by hand, by moving a file where it belongs or deleting it.
Or another hopper watches it, and tries what this one couldn't do.
Every five minutes the hopper looks for the files its finished jobs left
there, and records each one that's gone as **cleared** (a file the processor
made, `extra-cleared`), rewrites the job's `why.txt` and removes the job's
folder once it's empty. So the list of what's waiting for you (the web UI's
Unprocessed tab) stays true without your telling hopper anything. It doesn't
look while the unprocessed folder itself is missing (a share not mounted):
then every file would look gone. A cleared file is like a trashed one:
gone from where hopper put it, by someone's decision, and recorded; revert
and retry skip it.

**Deleting is hopper's job.** Removing files is done by two built-in steps,
because only hopper knows each file's identity. They're one operation on
two folders, with globs naming what they act on: `delete` removes this
job's originals from the input folder (all, by default), each only if it's
still the file the job took; `cleanup` removes junk among this job's
leftovers, and what's in `.clash/`, recorded as `trashed`. Neither depends on the other. Each alone
loses nothing: after `delete`, every original has its counterpart (placed,
a duplicate, set aside, or consumed by the processor); after `cleanup`, the
originals are still in the input folder. Together they're the one
combination that removes files for good, which is asked for and recorded,
so nothing is lost that wasn't asked to be. There's no special case for
Syncthing folders: `delete` is opt-in, and a deleted download can be
fetched again. Postprocess scripts read and tell, and change no files: whatever
does is one of hopper's own steps, so that hopper knows. Postprocess runs after failed jobs too: it's how
failures are heard about.

**A processor can be sloppy with `input/`, and must be careful with
`output/`.** It works on a throwaway copy: it can leave files, scribble
temp files anywhere outside `output/`, change files in place, or crash,
and the originals are untouched, the leftovers are gathered for it, and
the job folder is thrown away. `output/` is its one promise: everything
there is placed. And it must never tidy up: an input it deletes counts as
consumed (made into something), so `rm -r "$1"/*` at the end would make
every unused file vanish from the record of what's left over.

**Filters name what you want.** The library's `move` (also `copy` and
`rename`) takes globs naming what to place, like `cp *.txt`; what they
don't name is set aside. `cleanup`'s globs name what to throw away. So what
nobody named either way is kept, never placed by accident and never
deleted.

**Moving by name is one mechanism.** Every way of filing a file by its own
path and a time (as it arrived, without folders, by date, a date in front,
a word at the end) is the same thing: work out a new path, then `mv`. So
it's one script with a template (`{parent}`, `{name}`, `{stem}`,
`{suffix}` from pathlib, `{date}` and `{mtime}` with strftime formats),
under three names that say what you mean. Several rules, first match wins,
route files by kind; that's still one decision per file, so it's still one
process step. A chain of decisions is a chain of hoppers, where each stage
stays visible and recoverable.

**Retry puts things back.** `retry` sends a job's leftovers through again:
from their originals if they're still in the input folder, else by putting
the raw copies back where they arrived (never over a file that has since
taken the name), so they arrive again like anything new.

<a id="revert"></a>**Revert takes a job's placing back.** A job that put the wrong thing in
the library (FileBot's *The Thing (2011)* for 1982's) is reverted: each file
it placed leaves the output folder and waits **raw** in the job's folder in
the unprocessed folder, at the path it arrived with, `why.txt` saying where
it had been. It's then a leftover like any other, so `retry` sends it
through again and revert-then-retry is "do it again". What "raw" means is
the same as for any leftover: the placed file if the processor didn't change it
(a rename), else a fresh copy of the original if it's still in the input
folder (beets has written tags into the placed one, which goes), else the
changed file, the only copy left. An input the processor consumed gets a fresh
copy of its original, and a file the processor made goes to `.revert/`, so an
encode and its source end up side by side. Some things it never does:

- *It takes only what's still the job's.* Each placed file is checked by
  identity, inode and generation (recorded for extras too, from 0.3): one
  moved, replaced, or taken by the next hopper since stays where it is, and
  the plan says why. The library may have changed since; revert never
  guesses.
- *It never touches the input folder.* Rule one stands: only `delete`
  removes from it, only `retry` puts back.
- *It runs no postprocess steps.* Reverting changes the library, and the
  steps that delete aren't for that; `post` runs them if wanted.
- *It's a request, checked first.* `revert --check` (and the web UI, always)
  shows what would happen, file by file, before anything moves; a part of a
  job can be reverted (the one wrong episode of twelve).
- *It's recorded.* `reverted` and `reverted_from` on the file's row, its
  reason, the history, the CHANGES file rewritten.

Like every other step, it records before it moves: each file is marked
`reverting`, with where it's going and where it was, then moved, then marked
unprocessed. Cut off part way, it's finished by the request's replay or by
the manager when it starts. Folders a reverted file leaves empty in the
output folder go too, up to the output folder itself.

**Start now.** A `start` request starts the next job at once, without
waiting for a quiet folder, even when paused (asking is explicit; the hopper
stays paused). It's what the web UI's button does; `hopper start` the same.
`start` and `revert` wait for the manager's lock and folders: right after a
restart they're carried out at the end of its first turn, not before.

**Every step can run twice.** Each job records its state before acting, and
each step checks what's already done (a file's destination is noted before
it's moved, so an interrupted move is recognised). After a restart:
staging and running jobs run again from fresh copies (at most
`HOPPER_MAX_ATTEMPTS` in all; a clean `docker stop` doesn't count),
publishing carries on, an interrupted postprocess step runs again.

**Record in batches, not a commit per file.** Every commit waits for the disk
(an fsync: tens of milliseconds on a NAS's disks), so a job's files are
recorded together: every destination in one transaction before anything
moves, the moves, then every outcome in one more. The rule above holds,
since what must be on record before a file moves is committed before it
moves. A job costs the same fifteen or so commits whether it has three files
or five hundred (`tests/test_manager.py`, `CommitTests`).

**Nothing escapes the loop.** The hopper's turn is guarded: an error is
logged, alerted once, shown as its status, and it rests for a scan
interval. A crash would become a restart loop under Docker.

**A file is known by its content, when that's cheap.** Two hashes, each for its own job. The
**fingerprint**, of a file's first and last MiB, is taken whenever a job takes a file: a few
milliseconds, and it shows whether a file has changed since, but never that two are the same.
The **sha256** proves that, and costs reading all of it, so when it's taken is a setting
([hashing](parameters.md#hashing)). It saves work and is never needed: a comparison
without one reads the bytes, as before. The file carries it (an extended attribute), so it
goes from hopper to hopper and outlives any database, and it's believed only while the file's
size, time and fingerprint still fit. Greedy's reading is done in the loop, a slice a turn, in turns
with nothing better to do, not by a second process: there's still one writer, and nothing
to keep in step.

**A duplicate is always proven**, by two hashes or by every byte, because `delete` may take the
original away next. And `delete` checks the original again: its inode and generation, size and
time, and if anything else has touched it (a tag rewritten in place with the time put back), its
fingerprint.

**A hopper keeps no secret.** It's told them in its environment, and what it writes down about
itself (its database, `config.json`) has only their names. It can't tell which of its
variables are secrets, so without a file that says which are references, nothing that isn't
one of its own settings is written down at all.

**One writer.** Only the manager changes files, the database or Docker. The
CLI and the web UI read through `view` and ask through request files. The
database uses SQLite's rollback journal, not WAL, so a reader on a
read-only mount can open it.

**One web UI per group, every pipeline in it side by side.** Pipelines share
folders (two streams filing into one library, a splitter feeding two), so a
UI per pipeline would have to be told which hoppers are whose. A group is
already the unit you run and the folder the UI mounts. Within it the UI draws
each lane (hoppers joined by folders) from the hoppers' own settings, and
follows a file from one hopper to the next by path and inode: a placed file
keeps its inode, and the next hopper records the inode it took. See
[web](https://github.com/yeroc03/hopper-stack/blob/main/docs/web.md).

**The web UI is an image of its own**, `hopper-stack`, from a repository of its own since hopper
0.15.0 (it was `hopper-web`, built from this one). Updating the UI then never restarts a
hopper, which matters because a restart reruns the job it cut off (hours,
for an encode). The UI is the one part on the network, and it has no login,
so it's the small image: no docker CLI, no git, no library, no shares, and it
won't serve as root. And the boundary the tests already kept (the UI reads
through `view` and asks through `inbox`) became the shape of the
deployment. The cost is that the two can run different versions, so each
side says so rather than guess: a hopper refuses a request in a newer format
(requests carry `v`), and the UI draws a hopper whose database is newer than
it knows without reading anything else of it. hopper-stack takes up a new
database after hopper releases it: until then, the UI draws the hoppers that run it.

**One place for every message, through Apprise.** A hopper has three kinds
of thing to say (its own alerts, a job's summary, whatever a processor wants
to say) and they all go to one place, `APPRISE_URLS`: the Apprise URLs of
the services you read (`gotify://...`, `discord://...`). Apprise is the
adapter, because its URLs are already documented for every service, so
setting one up is copying a line from Apprise's page for it. Sending is one
function (`notify.send`), and scripts reach it as one command, `hopper
notify`, so no processor ever knows Apprise is there: by hand, its `notify`
just prints. Apprise is a tool in the image, run as a command from a venv
of its own, so hopper's package stays the standard library alone.
Notifying stayed a step, not a setting of its own: as a step it has a place
in the order, runs after failed jobs, can be run again (`hopper post`) and
is recorded with the rest. And the URLs are an environment variable that
isn't hopper's, not a `HOPPER_` setting or a step's argument, because
hopper keeps its settings in its database and the web UI shows them, and a
URL holds its token: hopper only ever shows schemes. The cost is that every
message goes everywhere: Gotify's priority is the URL's, so a failed job
can no longer be sent higher than the rest (its type says failure). See
[notifications](notifications.md).

**Start as root, run as the user.** Compose alone makes a hopper: it starts
as root, makes its links (`/input`, `/output`, `/unprocessed`,
`/workspace`) and takes over its data folder, then becomes `PUID:PGID` for
good, with the Docker socket's group added. `docker exec ... hopper` starts
as root too, and becomes the user before reading or writing anything. No
`user:`, no `group_add:`, nothing to set up on the NAS first.

**Never create a share.** A hopper's folders are made only inside a folder
that already exists, so a share that isn't mounted shows as "unavailable"
instead of quietly filling the container's own disk.

**Each share one mount, at its own path.** A share is mounted once, whole,
because renames and reflinks don't cross mounts, even two mounts of the
same disk; hopper refuses folders that span mounts rather than let every
job stop at publishing. And it's mounted at the path it has on the NAS,
because processors hand job folder paths to tool containers and Docker reads
those paths on the NAS. The links make the same folders easy to find inside
the container without translating any path.

**Tool containers are throwaway, labelled and named.** A processor runs
FileBot or an encoder as `docker run --rm --label "$HOPPER_LABEL" --name
"$HOPPER_CONTAINER-filebot" ...`. The label (`hopper.job=<id>/<job>`, the id
made once per hopper) is hopper's only handle on a container that runs
beside it: when a job ends, is stopped, times out or was cut off, hopper
removes whatever still carries it. Resource limits are Docker's, set per
processor from the environment.

**A lock per workspace.** Two hoppers given the same name and input would
share a workspace; the second finds the lock held and waits, saying
"locked".

**Dry runs have their own names.** `movies-dry-0003` runs the hopper's
process (or another) over any folder, the output folder included, places
nothing, and writes a report: what each file would become (`process`,
`unchanged`, `duplicate`, `clash`, `unprocessed`, `consumed`, `extra`).

**Starting over.** `reset now` counts everything in the input folder as
seen; `reset all` makes it all new, which is also how a hopper pointed at
a static folder of unsorted files processes it. A new hopper starts as
`reset now` (or `all`, with `HOPPER_FIRST_SCAN=all`).

## What the database keeps

**Each fact is in one place.** What can be worked out isn't stored: how many files a job
placed is counted, and where it placed them is its configuration's output folder.

| Table | One row per | Holds |
|---|---|---|
| `kv` | small fact | schema version, the hopper's id, when it last started |
| `state` | (one row) | paused, status in a word, reset time and mode, the configuration it runs with now |
| `configs` | configuration it has run with | the hopper as JSON ([stack](stack.md)), hopper's version, the checksum of the processor's folder, what setup found (its commits, `consumes`), first used |
| `files` | arrival in the input folder | path, inode and generation, size, times, fingerprint, sha256 once it's known, state (`waiting`, `in_job`, `handled`, `gone`; `dry` for one a dry run read), when `delete` removed it |
| `jobs` | job or dry run | name, kind and number, its configuration, state, attempt, exit code, reason, progress; what it ran, when that isn't its configuration's processor |
| `job_files` | file a job took, or its processor made | the file, the copy's inode and generation, where it was to go, what was decided. Then where it is now: outcome, path, how it came to that, when revert took it back and from where |
| `reasons` | thing said about why a file was set aside | who said it (a job, or whoever reverted it), when, the words. Only ever added to |
| `outcomes` | word for what can become of a file | what it means |
| `post_runs` | postprocess step run | exit code, reason |
| `history` | event | the timeline `hopper history` shows |

`manifest` is a view, not a table: `job_files` with the file each one was. `SELECT * FROM
manifest WHERE job_id = 17` is everything a job did, and CHANGES and `why.txt` are printouts
of it.

**A row per arrival.** A new file under a known path has a row of its own, and the one before
is gone. Once a job takes a file its row doesn't change any more, so what the job worked on stays
on record, however the file is edited or replaced afterwards.

**What was decided, and what has happened since, are apart.** A leftover you've sorted by hand
is still `unprocessed` by decision and `cleared` by now, and the reason it was set aside is still
there. The processor says why, hopper says what happened.

**A job knows what it ran with.** Its configuration's row has its folders, so a job from
before you changed them is reverted, retried and looked for where its files are.

Schema changes: bump `SCHEMA_VERSION`, add a function to `MIGRATIONS` in
`db.py`, update `schema.sql`, and test the upgrade (`tests/test_db.py`
shows how). A live database must upgrade in place, never be recreated:
every schema so far upgrades to the current one (4), and old jobs keep their
names so they match the folders already in the unprocessed folder. The database is kept as it
was first (`hopper.db.v3`): an older hopper can still read that one. What
was never written down isn't made up: a job from before schema 4 has a configuration only if
it ran what the hopper's last one says, and an extra
placed before schema 3 has no identity on record, so revert leaves it and
says so. The web UI reads databases of its own schema; a newer one, or one from before
schema 4, it only draws.

## Open questions

- **Hints.** A web UI action "sort this leftover as *Title (Year)*" needs a
  way to hand a processor a hint per file. Likely a `hints.tsv` in the job
  folder; to be designed with the UI.
- **Long jobs.** A restart reruns an interrupted job from the start. An
  encoding hopper gets `HOPPER_MAX_FILES=1` so a rerun costs one file.
- **Parallel `each_file`.** Running a single-file script on several files at once.
  Not needed yet: Docker's limits and one job at a time are enough.
- **Split albums.** A release whose files arrive in two bursts more than
  the quiet time apart becomes two jobs. Raise `HOPPER_QUIET_SECONDS` for
  music if it happens.
- **Growth.** `history`, `files` rows for gone files, logs and CHANGES
  files grow forever. Small, but a `hopper prune` may be wanted in a year.
- **Reverting along a pipeline.** Revert undoes one hopper's job. A file
  the next hopper has taken is that hopper's to revert; going further back
  (to the first hopper's raw original) is a chain of reverts that isn't
  automated, and with `delete` on the hand-off the middle copy is gone.
- **Revert and postprocess.** Revert runs no steps. A step that tells a
  library server about removals (rather than a scan) would need a `HOPPER_RESULT`
  of its own; Jellyfin notices removals by itself.
