# Writing processors and postprocessors

A hopper does two kinds of work:

- a **processor** turns raw arrivals into finished files. hopper runs its
  `process` with an input folder and an output folder, and nothing else.
  What it moves into the output goes to the hopper's output folder; what it
  leaves goes to the unprocessed folder (`_unprocessed/movies-0017`), raw.
- **postprocessors**, the steps, act *around* the files once they're
  placed: delete the originals, clean up leftovers, notify, refresh a
  library. They never rename or change a placed file.

hopper does the rest: watching, batching, copying, placing without
overwriting, recording, retrying, cleaning up after tool containers.

Often you don't need to write anything: hopper's own processor, `move`,
files, renames and sorts by template, and its own steps delete originals,
throw away junk and notify. [builtins.md](builtins.md) has all of it. This
page is for when you do. Every setting named here is in
[parameters.md](parameters.md); [examples.md](examples.md) puts them
together.

## Where code comes from: sources

`HOPPER_PROCESS` is one command: the processor, then its arguments, as in a
shell. `HOPPER_POSTPROCESS` is the steps, each a command, separated by `;`
or new lines. The first word of each command is its **source**, where the
code comes from:

| First word | Is | Example |
|---|---|---|
| a bare word | hopper's own: `move` (also `copy`, `cp`, `mv`, `rename`; `all` is `move *`, `none` is `move ""`), the steps `delete`, `cleanup`, `clash`, `notify` | `copy *.mkv {parent}/{name}` |
| an address | a repository, at `@` a tag, branch or commit (without `@`, its default branch): hopper clones it | `https://gitea.home.lan/hopper-processor/filebot.git@v1.0 TheMovieDB` |
| a path | a folder, mounted into the hopper at its own path: run as it is | `/volume1/docker/hopper/dev/filebot TheMovieDB` |

Any address git clones is a repository: `https://`, `ssh://`, `git@host:`
and `file:///volume1/git/filebot.git` (a mirror on the NAS) alike.

```yaml
HOPPER_PROCESS: ${PROCESSORS}/filebot.git@v1.0 TheMovieDB "{ny} {vf}"   # movies
HOPPER_PROCESS: ${PROCESSORS}/filebot.git@v1.0 TheTVDB "{ny}/{n} - {s00e00} - {t}"
HOPPER_POSTPROCESS: cleanup; ${POSTPROCESSORS}/calibre-add.git@v2; notify
```

What a hopper wants done is the arguments, so one processor serves several
hoppers. What a processor needs to run at all (an image, a license, a CPU
limit) is its environment, set in compose. Secrets go in the environment,
never in arguments: arguments are written to the job's log and shown in the
web UI.

Unset, `HOPPER_PROCESS` is `move`: every file placed as it arrived. Unset
(or `none`), `HOPPER_POSTPROCESS` is no steps.

**Where they're kept.** Gitea's organizations hold one repository each:
`hopper-processor` the processors (`filebot`, `beets`), and
`hopper-postprocessor` the postprocessors (`calibre-add`, `print`). Two
variables in the stack's env file name them,
`PROCESSORS=https://gitea.home.lan/hopper-processor` and
`POSTPROCESSORS=https://gitea.home.lan/hopper-postprocessor`, so a stack
moves to another server by changing two lines.

**Putting them in place.** Before anything runs, when the manager starts
(and every scan until it works), hopper puts the code where it always runs
it from, made afresh each time ([setup](#setup)):

```
data/process            -> the processor's folder
data/postprocess/NAME   -> each step that's a script, by its name
```

In the container, `/process` and `/postprocess` link there, so `ls
/process` shows what runs. A job runs from its own copy of the processor
(taken when it starts, kept in the job folder as `.control/processor`), so
a new version mid-job changes nothing for that job, and a job cut off by a
restart runs again with the copy it started with. The copy's checksum is
recorded with the job (`hopper job`).

## A processor

```
process INPUT OUTPUT [arguments]
```

A processor is a folder (a repository of its own) with one executable,
`process`, at its top. hopper runs that file and nothing else in the
folder; everything beside it is the processor's own business:

```
filebot/                         ffmpeg/
  process      (what hopper runs)  process       (what hopper runs)
  test.sh      (stand-ins)         ffmpeg.sh     (one video)
  _hopper.sh   (the adapter)       test.sh
  hopper.toml  (what it is)        _hopper.sh, _each.py
  README.md                        README.md
```

**Start from the template.** `template/` in hopper's repository is a
processor that works as it is (it places every file as it arrived): copy
it, make it a repository in `hopper-processor`, then replace the work at
the bottom of `process` with yours. Its `_hopper.sh` is the adapter that
lets the same `process` run under hopper and by hand, run tool containers,
and hand files one at a time to a script that only knows about one file.
See [The template](#the-template). `tools/adapter PROCESSOR...` copies
hopper's current adapter into your processors' clones.

**Any language.** hopper reads the `#!` line itself and runs that
interpreter, so a script copied over SMB without its execute bit still
runs. No `#!` line means bash. The image has bash and Python 3; for
anything else, run a tool container (below).

**`hopper.toml`**, optional, says what the processor is, for the boards
that draw it (hopper's web UI and hopper-yard's):

```toml
consumes = true        # its inputs become something new (an mkv in, an mp4 out):
                       # the board paints its sleeve red
[needs]
docker = true          # it runs tool containers: the hopper needs Docker's socket
```

What it doesn't say, nobody assumes. hopper-yard's form reads the rest of
the file (the arguments and options it takes).

## Setup

What setup does with each source:

| Source | Processor | Step |
|---|---|---|
| hopper's own | `move`, in the image's library | `delete`, `cleanup` and `clash` are done by hopper itself; `notify` is in the library |
| a repository | hopper's clone, `data/sources/NAME-ID`: the folder | the same |
| a path | the folder | the folder |

One clone per address and ref: a changed setting is a new clone, and
clones no setting names any more are removed. A repository is fetched each
time the hopper starts, its branches and tags into `refs/hopper/...`, and
the pin's commit checked out: a tag or commit never moves, a branch is
followed when the hopper restarts (`@main` and a restart run the latest
push; pin a tag to hold still). Without the network, the commit already
checked out runs, and the history says so; without a clone, setup fails.

Then setup checks what's in place: the processor has its `process`, every
step its `postprocess`. Until all of it is there, the hopper waits ("no script",
with the reason, and one alert), and tries again every scan. Nothing it
made before is ever run in the meantime: a job cut off by a restart reruns
from its own copy.

- **Every job** names the commit it ran in its "job started" line:
  `filebot TheMovieDB at 3f9c2a1`, or, for a folder of yours that's a git
  checkout with uncommitted changes, `at 3f9c2a1+dirty` (untracked files
  count: they're copied into the job too). The web UI shows the commit
  beside the processor.
- **The token**, for private repositories: `HOPPER_GIT_TOKEN` in the
  stack's env file, beside the group's other secrets (or
  `HOPPER_GIT_TOKEN_FILE`, a file holding it), a Gitea token that can read
  them. It's sent as an HTTP header (Gitea takes a token as the password of
  basic authentication), through git's environment: never in the address,
  which is shown in the web UI, nor on a command line. Public and `file://`
  repositories need none.

Production is a tag pinned. Development is a folder: clone the processor
somewhere on the NAS, mount it at its own path, name the folder in
`HOPPER_PROCESS`, then edit, `hopper dry-run`, repeat; commit, push, tag
and name the repository again when it's done.

## What process gets

The working directory is the job folder (`.hopper/movies/movies-0017`):

```
input/      INPUT: copies of this job's files, laid out as in the input folder
output/     OUTPUT: empty
tmp/        scratch space (also $TMPDIR), emptied with the job
.reasons    yours to write: why a file was left
.progress   yours to write: its last line shows in `hopper status`
```

The copies are reflinks where the filesystem can (btrfs): they share the
originals' blocks, so they cost no space, and changing them never touches
the originals.

**The rule: move what you finished from `INPUT` to `OUTPUT`; leave the
rest.** Rename, retag, reorganise into folders, all inside the job folder.
Then:

| What you did with a file | What hopper does |
|---|---|
| moved (or renamed) it into `output/` | places it in the output folder under that relative name |
| left it anywhere outside `output/` | puts it back raw, at its original path, in `_unprocessed/movies-0017` |
| deleted it after making something from it (an encode from a remux) | records it as `consumed` |
| created a new file in `output/` (artwork, an encode) | places it too, as an `extra`; if its name is taken, keeps it in `_unprocessed/movies-0017/_extras/` |

hopper follows each file by its inode (and the inode's generation number),
which a move or rename inside the job folder keeps. That's why:

- **Move, don't copy.** `cp input/a output/a` makes a new file: the copy is
  placed as an extra *and* the original goes to unprocessed. Use `mv`.
- **Mount the job folder once** when a tool container works on it
  (`-v "$job:/scratch/job"`), never `input/` and `output/` as two
  mounts: a move between two mounts is a copy and a delete, and hopper would
  see new files instead of renamed ones.
- Changing a file in place (tagging) is fine. If the job fails, hopper
  restores the untouched original from the input folder, not your change.
- Don't move files out of the job folder yourself: hopper can't record what
  it never sees.

**Be sloppy with `input/`, careful with `output/`, and never tidy up.** A
processor works on a throwaway copy, so it can leave files behind (they're
gathered for it), write temp files anywhere outside `output/` (they're
thrown away with the job folder), change files in place, or crash halfway:
the originals are never touched. Its care goes into two things:

1. `output/` is its one promise. Everything in it is placed, so it holds
   finished files only, moved there, not copied.
2. It never cleans up after itself. An input it deletes counts as consumed
   (made into something), so a processor that ends with `rm -rf "$1"/*` makes
   every file it didn't use look used: nothing goes to unprocessed, and with
   `delete` set, those originals are gone. Leave what you didn't use; the
   `cleanup` step decides what's junk. Good scripts usually tidy; here it's
   the one habit that hurts.

**Saying why.** A file left in `input/` goes to unprocessed with the reason
"left in the job folder". To say more, add a line to `.reasons`:

```bash
printf '%s\t%s\n' "Some.Release/sample.mkv" "a sample, not the film" >> "$job/.reasons"
```

The path is relative to `input/`; a backslash, tab or newline in it is
written `\\`, `\t`, `\n`. The reason goes into `why.txt`, the database and
`hopper job`, as `filebot: a sample, not the film`.

**Exit code 0** means "done": `output/` is placed, leftovers go to
unprocessed. **Anything else** means "this went wrong": nothing is placed,
and every input goes to unprocessed raw, with the processor's last line of
output as the reason. A tool that matched nothing isn't a failure: exit 0
and leave the files (the FileBot processor does this).

**Timeouts.** A processor running longer than `HOPPER_PROCESS_TIMEOUT_MINUTES`
(default 120; 0 means no limit) is stopped, its tool containers removed,
and the job fails.

**Output.** Everything it prints (and its tool containers print, run in the
foreground) goes to the job's log: `hopper log movies-0017`.

**Its environment.** The container's environment (so `FILEBOT_LICENSE` or
anything else set in compose is there), without hopper's own settings, plus
the job's: `HOPPER_ENABLED` (1), `HOPPER_NAME`, `HOPPER_JOB`,
`HOPPER_JOB_DIR`, `HOPPER_LABEL`, `HOPPER_CONTAINER`, `HOPPER_USER`,
`HOPPER_WORKSPACE`, `HOPPER_LIBRARY_DIR`, `HOPPER_DRY_RUN`,
`HOPPER_SCRIPT_DIR` (the job's copy of the processor) and `TMPDIR`.
[parameters.md](parameters.md#5-what-hopper-sets-for-scripts) says what
each is. A processor reads them through `_hopper.sh` (next), so it runs by
hand too.

## The template

`template/` holds five files:

| File | |
|---|---|
| `process` | what hopper runs: yours to change. As it comes, it places every file as it arrived |
| `test.sh` | stand-ins for hopper's variables, for running by hand; your processor's own settings go here too |
| `_hopper.sh` | the adapter. Never edit it: it's the same file in every processor (`tools/adapter` copies it in) |
| `_each.py` | runs a script once per file, for `each_file`. Never edit it either |
| `README.md` | what a processor is and does; replace it with yours |

`process` starts by sourcing the adapter, then shifts INPUT and OUTPUT
away, so `"$@"` is the processor's arguments:

```bash
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$here/_hopper.sh" "$1" "$2"
shift 2
```

`_hopper.sh` gives it:

| Name | |
|---|---|
| `input`, `output` | the two folders, as absolute paths |
| `job` | the job folder: `HOPPER_JOB_DIR`, or by hand the folder `input` and `output` sit in |
| `user`, `label`, `container` | for `docker run --user`, `--label`, `--name` |
| `workspace` | `HOPPER_WORKSPACE`: what the processor keeps between jobs (FileBot's cache) |
| `in_job PATH` | where a tool container sees `PATH`, with the job folder mounted at `/scratch/job` |
| `each_file SCRIPT [args]` | runs `SCRIPT FILE OUTDIR [args]` once per file (below) |
| `notify [--type TYPE] TITLE [BODY]` | a message, where the hopper sends its own; by hand it's printed (below) |

Under hopper, `HOPPER_ENABLED` is 1 and these come from hopper's variables.
By hand they come from `test.sh` (see [Testing a processor by
hand](#testing-a-processor-by-hand)). Helpers live beside `process`
(`$here`): under hopper that's the job's copy of the processor.

Then the work, in one of three shapes.

### Right in process

As the template does, or anything else in bash. Using `move` from your own
processor: `HOPPER_LIBRARY_DIR` is hopper's library, so a processor can do
its own work and leave the filing to `move`
([builtins.md](builtins.md#move-copy-rename)), with the same rules a
hopper's `HOPPER_PROCESS` would take:

```bash
# tidy: spaces in names become dots, then each file is filed by month.
cd "$input"
find . -type f -name '* *' -print0 | while IFS= read -r -d '' f; do
    mv "$f" "$(dirname "$f")/$(basename "$f" | tr ' ' '.')"     # a rename keeps the inode
done
"${HOPPER_LIBRARY_DIR:?}/processors/move/process" "$input" "$output" "{mtime:%Y/%m}/{name}"
```

(Its `test.sh` sets `HOPPER_LIBRARY_DIR` to a checkout of hopper's
`library/` folder for runs by hand.)

### One file at a time: each_file

Something that works one file at a time (an encode, a rename) is easiest
written for one file:

```
SCRIPT FILE OUTDIR [arguments]
```

`FILE` is one file, in the job's `input/`; `OUTDIR` is an empty folder of
its own. `process` hands every file to it, in name order:

```bash
each_file "$here/ffmpeg.sh" "$@"
```

Per file:

| What the script did | What happens |
|---|---|
| exit 0, made something in `OUTDIR` | the results go to `output/`, in the folder `FILE` was in; `FILE` counts as consumed (made into something new) |
| exit 0, moved `FILE` itself into `OUTDIR` | a rename: hopper places it under its new name, as `processed` |
| exit 0, made nothing | declined: `FILE` stays, and goes to unprocessed with the script's last line as the reason ("not a video") |
| any other exit code | `OUTDIR` is thrown away, `FILE` is put back if the script had moved it, and it goes to unprocessed with the reason; **the rest of the job carries on** |
| a result whose name another file of the job already took | treated as a failure: nothing is overwritten |

`each_file` writes `.reasons` and `.progress` (`3 of 12: holiday.mov`)
itself, and gives every run `EACH_STARTED`, when the job's run began, so
scripts that stamp a time give every file of a job the same one. It
returns 0 unless something went wrong beyond a single file.

A single-file tool from another repository fits here as it is. A minimal
one, a whole processor with the template's `process` ending in
`each_file "$here/upper.sh"`:

```bash
#!/bin/bash
# upper.sh: the file's name in capitals.
set -euo pipefail
name=$(basename "$1")
mv "$1" "$2/${name^^}"
```

The timeout covers the whole job, all its files: an encoding hopper wants
`HOPPER_PROCESS_TIMEOUT_MINUTES=0`, and `HOPPER_MAX_FILES=1` so a restart
redoes one file rather than a batch.

### With a tool from Docker

hopper's image has no FileBot, no encoder, no tagger, and doesn't need them:
a processor borrows a tool from Docker for the length of the job.

```bash
inside=$(in_job "$input")               # where the container sees INPUT and OUTPUT
outside=$(in_job "$output")
docker run --rm --label "$label" --name "$container-tool" --user "$user" \
    -v "$job:/scratch/job" \
    IMAGE tool "$inside" "$outside" "$@"
```

- `--rm`: gone when it's done.
- `--label "$label"`: when a job is stopped, times out, or is cut off by a
  restart, hopper removes the containers carrying it. The container runs
  beside hopper, not inside it, so this label is hopper's only handle on it.
- `--name "$container-tool"`: so `docker ps` shows which hopper's job it
  belongs to (`hopper-movies-0017-filebot`).
- `--user "$user"`: what it creates belongs to the hopper's user. A
  container that writes as root leaves files hopper may not be able to
  move. (Images that switch users themselves, like FileBot's, take
  `-e PUID=... -e PGID=...` instead.)
- `-v "$job:/scratch/job"`: the job folder, once, and the two folders as
  the container sees them (`in_job`), never assumed. Docker reads the job
  folder's path on the NAS, which is why the share is mounted into hopper
  at the path it has on the NAS.
- **Pin the image version.** A tool that changes under you changes your
  library.
- Limits are Docker's: read one from the environment
  (`--cpus "$FFMPEG_CPUS"`), so each hopper can set its own.

Run it in the foreground (no `-d`) so its output lands in the job's log and
`process` waits for it. A hopper whose processor starts tool containers
needs Docker's socket mounted (its `hopper.toml` says `docker = true`); one
that doesn't (`move`) doesn't. `archive` is the smallest processor of this
shape, the one to copy.

### Saying something: notify

A processor that wants to tell you something (two candidates and no way to
choose, a license about to run out) uses `notify`, from `_hopper.sh`:

```bash
notify --type warning "$release" "two TVDB matches: put the right one in choices and retry"
```

Under hopper it's `hopper notify`: the message goes where the hopper's own
alerts and the notify step's go (`APPRISE_URLS`), titled `hopper movies:
<title>`. By hand it's printed instead (`notify (warning): ...`). A message
that can't be sent never stops the script. `TYPE` is `info` (the default),
`success`, `warning` or `failure`; with one argument, that's the whole
message. [notifications.md](notifications.md) has the rest.

## Postprocessors: the steps

```
postprocess UNPROCESSED OUTPUT CHANGES [arguments]
```

`HOPPER_POSTPROCESS` lists the steps, in the order they run: `cleanup
*.nfo; notify problems; delete`. Each is hopper's own (a bare word), a
repository, or a folder, named by its source like a processor
([above](#where-code-comes-from-sources)); `none` (or unset) means no
steps. A process is one transformation, so it's one processor; postprocess
is several reactions, each its own postprocessor, so a hopper picks the
ones it wants.

**A postprocessor** is a folder (a repository of its own in
`hopper-postprocessor`) named for what it does, with one executable,
`postprocess`, at its top, as a processor has its `process`:

```
print/
  postprocess   (what hopper runs)
  hopper.toml   (what it is)
  README.md
```

hopper runs that file and nothing else in the folder; what's beside it is
the postprocessor's own business, found from the script's own folder. The
step is called by the folder's name: `${POSTPROCESSORS}/print.git@v1` and
`/volume1/docker/hopper/dev/print` are both `print`. Two steps can't share
a name, and a step can't take the name of one of hopper's own. A processor
carries no steps: what belongs after it is a postprocessor of its own,
named where it's wanted.

**hopper's own**, `delete [globs]` (this job's originals, from the input
folder), `cleanup [globs]` (this job's junk leftovers, from the
unprocessed folder) and `clash [rules]` (places a file whose name was
taken, under another), are done by hopper itself, because only hopper knows
each file's identity. With the library's `notify`, they're in
[builtins.md](builtins.md). `delete` is what makes a
hopper consume its input: a hopper fed by another hopper usually has it,
so the hand-off folder empties as it goes.

**A step** gets:

- `UNPROCESSED`: this job's folder in the unprocessed folder
  (`_unprocessed/movies-0017`). It may not exist: a job that left nothing
  behind has none.
- `OUTPUT`: the output folder.
- `CHANGES`: a file with a line per file the job handled. Three fields,
  separated by tabs:

  ```
  processed     Some.Movie.2020/movie.mkv     Some Movie (2020).mkv
  unprocessed   Some.Movie.2020/sample.mkv    Some.Movie.2020/sample.mkv
  consumed      Some.Movie.2020/movie.m2ts    -
  extra         -                             Some Movie (2020)/poster.jpg
  ```

  `from` is the path in the input folder; `to` the path inside `OUTPUT` or
  `UNPROCESSED` (whichever the status names). A field with nothing to say
  is `-`, so `while IFS=$'\t' read -r status from to` works (bash merges
  empty tab-separated fields). A backslash, tab or newline in a name is
  written `\\`, `\t`, `\n`.

  Statuses: `processed`, `duplicate` (an identical file was already in the
  output folder), `unprocessed`, `consumed`, `lost` (couldn't be put back:
  the original had left the input folder), `trashed` (deleted by an
  earlier step), `cleared` (taken out of `UNPROCESSED` since: only
  when the postprocess runs again later), `retried`, and for files the
  processor made: `extra`, `extra-duplicate`, `extra-unprocessed` (its name
  was taken by a different file, so it's kept in `UNPROCESSED/_extras/`),
  `extra-trashed` and `extra-cleared`.

Its environment: as for `process` (without `HOPPER_JOB_DIR` and `TMPDIR`),
plus `HOPPER_RESULT` (`ok` or `failed`) and `HOPPER_REASON` (why it
failed). Don't rely on the working directory.

**A step of yours changes no files.** It reads the two folders and `CHANGES`,
and tells something else about them. Whatever changes a file after a job is
one of hopper's own steps, so that hopper knows about it: that's what `retry`
and `revert` go by. More work on a leftover is a processor's, or another
hopper's, watching the unprocessed folder. hopper sees only part of what a step
does by itself: a leftover it deletes, moves or renames is noted as `trashed`,
one it edits isn't noticed.

**Sending a message**: `hopper notify [--type TYPE] TITLE [BODY]` goes where
all the hopper's messages go (`APPRISE_URLS`); `TYPE` is `info`, `success`,
`warning` or `failure`. A step only ever runs under hopper, so it calls the
command itself: `hopper notify --type warning "$HOPPER_JOB" "calibre didn't
take 2 books"` ([notifications.md](notifications.md)).

Steps run after **every** job, failed ones too (that's how you hear about
failures), one after another, each limited to
`HOPPER_POSTPROCESS_TIMEOUT_SECONDS` (default 300). One failing doesn't
stop the next or undo anything. They may run twice (`hopper post
movies-0017` runs them again, and an interrupted one runs again after a
restart), so make them safe to repeat. A step whose `postprocess` has gone since
setup is noted and skipped, with an alert.

## What ships in the image

[builtins.md](builtins.md): the processor `move` (also `copy`, `cp`, `mv`,
`rename`, `all` and `none`), and the steps `delete`, `cleanup`, `clash` and `notify`.

**The owner's processors** are repositories of their own, in
`hopper-processor` (and on GitHub as `hopper-NAME`), each with a README, a
`test.sh` and a `hopper.toml`: `filebot` (movies and TV), `beets` (music),
`wrtag` (music, stricter), `ebooks` (books), `ffmpeg` (re-encoding, a file
at a time) and `archive` (a `.tar.gz` per arrival: the smallest tool
container). Postprocessors, in `hopper-postprocessor`: `calibre-add` (books
into a Calibre library), `stash`, `jellyfin` (a library scan) and
`webhook` (a JSON summary POSTed), the last two hopper's own until 0.9.0.
Each is tested in its own repository.

## Testing a processor by hand

A processor runs without hopper: give it two folders side by side, and look
at what it did. That's all a test needs, because a processor's whole job is
to move what it finished from one folder to the other.

```bash
mkdir -p /volume1/tmp/t/input /volume1/tmp/t/output
cp ~/samples/movies/* /volume1/tmp/t/input/
sudo FILEBOT_LICENSE=/volume1/docker/hopper/filebot.psm \
    ./process /volume1/tmp/t/input /volume1/tmp/t/output TheMovieDB "{ny} {vf}"
ls -R /volume1/tmp/t
```

- What's in `output/` is what hopper would place; what's still in
  `input/` is what hopper would set aside, with any reasons the processor
  gave in `/volume1/tmp/t/.reasons`. The processor moves your samples, so
  copy them in again for each try.
- A script run by `each_file` can be tried on one file the same way:
  `sudo ./ffmpeg.sh /volume1/tmp/t/input/clip.mkv /volume1/tmp/t/output`.
- The two folders sit side by side because a tool container mounts the
  folder they're both in once (as hopper mounts a job folder), so a move
  between them stays a rename.
- `sudo` because DSM's `docker` needs it. Tool containers still run as
  you: `test.sh` takes the user who ran `sudo`.

**`test.sh`** is how this works. Under hopper, `HOPPER_ENABLED` is 1 and
hopper's variables are set. Run by hand, `_hopper.sh` sources the
processor's `test.sh`, which sets the same variables to stand-ins:

```bash
# test.sh (excerpt)
export HOPPER_USER=${HOPPER_USER:-${SUDO_UID:-$(id -u)}:${SUDO_GID:-$(id -g)}}
export HOPPER_LABEL=${HOPPER_LABEL:-hopper.job=test}
export HOPPER_CONTAINER=${HOPPER_CONTAINER:-hopper-test}
export HOPPER_WORKSPACE=${HOPPER_WORKSPACE:-/tmp/hopper-test-workspace}
export FILEBOT_LICENSE=${FILEBOT_LICENSE:-}
```

Every processor has one, beside its `process`, with the processor's own
settings in it. Each line keeps a value you give on the command line, so a
real license or a test image goes there, after `sudo` (which drops your
environment): `test.sh` is committed, so it never holds a secret. A
processor run by hand without a `test.sh` says so and stops.

Then try it through a real hopper without placing anything: `hopper dry-run
--process 'filebot TheMovieDB "{ny} {vf}"' --wait` (the hopper's processor,
by its name, with other arguments;
[examples.md](examples.md#13-trying-things-dry-runs)).
