# Writing modules and scripts

A hopper does two kinds of work:

- a **process module** turns raw arrivals into finished files. hopper runs
  its `process.sh` with an input folder and an output folder, and nothing
  else. What it moves into the output goes to the hopper's output folder;
  what it leaves goes to the unprocessed folder (`_unprocessed/movies-0017`),
  raw.
- **postprocess steps** act *around* the files once they're placed:
  delete the originals, clean up leftovers, notify, refresh a library. They
  never rename or change a placed file.

hopper does the rest: watching, batching, copying, placing without
overwriting, recording, retrying, cleaning up after tool containers.

Often you don't need to write anything: hopper's library can file,
rename and sort by template (`copy`, `move`, `rename`), and its built-in
steps delete originals, throw away junk and notify. [builtins.md](builtins.md)
has all of it. This page is for when you do. Every setting named here is
in [parameters.md](parameters.md); [examples.md](examples.md) puts them
together.

## The one contract

```
process.sh INPUT OUTPUT [arguments]
```

A module is a folder, mounted at `/process`, with one `process` file at its
top (`process.sh`, or `process.py`, or any language with a `#!` line).
hopper runs that file and nothing else in the folder; everything beside it
is the module's own business:

```
hopper-filebot/                  hopper-ffmpeg/
  process.sh   (what hopper runs)  process.sh    (what hopper runs)
  test.sh      (stand-ins)         ffmpeg.sh     (one video)
  _hopper.sh   (the adapter)       test.sh
  README.md                        _hopper.sh, _each.py
                                   README.md
```

**Start from the template.** `template/` in hopper's repository is a
module that works as it is (it places every file as it arrived): copy it,
then replace the work at the bottom of `process.sh` with yours. Its
`_hopper.sh` is the adapter that lets the same `process.sh` run under
hopper and by hand, run tool containers, and hand files one at a time to a
script that only knows about one file. See [The template](#the-template).

**`HOPPER_PROCESS` names what runs, then its arguments**, as in a shell.
Its first word:

| First word | Runs |
|---|---|
| `.` (or `process`, or the file's own name, `process.sh`) | the module at `/process` |
| `copy`, `move`, `rename` | the library's `move` ([builtins.md](builtins.md#move-copy-rename)); no module needed |
| `none` (or `null`) | nothing: every file is set aside ([builtins.md](builtins.md#none)) |

Unset, it's `.`: a hopper with a module mounted needs no `HOPPER_PROCESS`
at all, unless the module takes arguments. What a hopper wants done is
those arguments, so one module serves several hoppers:

```yaml
HOPPER_PROCESS: '. TheMovieDB "{ny} {vf}"'                  # movies
HOPPER_PROCESS: '. TheTVDB "{ny}/{n} - {s00e00} - {t}"'     # tv
```

What a module needs to run at all (an image, a license, a CPU limit) is its
environment, set in compose. Secrets go in the environment, never in
arguments: arguments are written to the job's log.

**Any language.** hopper reads the `#!` line itself and runs that
interpreter, so a script copied over SMB without its execute bit still
runs. No `#!` line means bash. The image has bash and Python 3; for
anything else, run a tool container (below).

**A module can be a repo.** Clone it on the NAS and mount the clone at
`/process`, or let hopper clone it ([below](#a-module-from-git)).
`tools/module-repo hopper-filebot DEST`
makes (or refreshes) a module's repository from hopper's copy in
`examples/modules`, adding the LICENSE and refreshing the adapter from
`template/`. A job runs from its own copy of the module (taken when it
starts, kept in the job folder as `.control/module`), so pulling a new
version mid-job changes nothing for that job, and a job cut off by a
restart runs again with the copy it started with. The copy's checksum is
recorded with the job (`hopper job`).

## A module from git

`HOPPER_PROCESS_REPO` names the module's repo, then `@` and a tag, branch
or commit (without `@`, the default branch):

```yaml
    environment:
      HOPPER_PROCESS_REPO: https://gitea.home.lan/doug/hopper-filebot.git@v1.3
```

For a private repo, a read-only token in the stack's env file, beside the
group's other secrets (or `HOPPER_GIT_TOKEN_FILE`, a file holding it):

```
HOPPER_GIT_TOKEN=3f9a...          # stack.env
```

There's only ever one repo, the one the setting names, in one of two places:

| `/process` | The repo | Whose |
|---|---|---|
| nothing mounted (or an empty folder) | `/data/process`, with `/process` a link to it | hopper's: it clones it, checks out the pin, and deletes and clones it again if the setting names a different repo |
| a clone mounted there | the clone | yours: never deleted, reset or replaced |

When the hopper starts (and every scan after that until it works), it
fetches the setting's branches and tags (into `refs/hopper/...`, never
your own branches, tags or remotes) and compares:

| Found | What hopper does |
|---|---|
| its own clone: missing, or a different repo | clones it |
| its own clone: the same repo | checks out the pin's commit |
| its own clone, no network | runs what's checked out, if it's the setting's URL; otherwise no module |
| mounted, not a git repo | error: no module |
| mounted, a different repo | error: no module |
| mounted, at the pin, clean | runs it |
| mounted, behind the pin, clean | fast-forwards it (`merge --ff-only`, as `git pull` would), runs it |
| mounted read-only (`:ro`), behind the pin | runs it as it is, and says so (it can't fetch or fast-forward) |
| mounted, ahead, dirty or diverged | runs it as it is: **dev code** |
| mounted, no network | runs it as it is, and says so |

A mounted clone is compared **without writing to it**: hopper reads the
pin's commit from the remote (`git ls-remote`) and checks it against what
the clone already has. So a read-only mount, as the modules have always
been mounted, works: at the pin or ahead of it there's nothing to write.
hopper writes into your clone only to fetch a pin it doesn't have yet, or
to fast-forward it. `/postprocess` is untouched by the setting: mount it
as before, or not at all if all you used it for was the module's own
steps ([below](#postprocess-steps)).

"The same repo" means shared history, not the same URL: Gitea over HTTPS,
an SSH URL and a `file:///volume1/git/...` mirror of it are one repo. A
fork shares the history, so it counts as ahead or diverged: dev code.

- **No module** is the usual "no script": files wait, an alert goes out,
  and the check is tried again every scan. A job cut off by a restart
  doesn't need the module: it reruns from its own copy.
- **Dev code** sends one alert ("running dev code"), and the check is in
  the history (`hopper history`).
- **Every job** names the commit it ran in its "job started" line:
  `process.sh at 3f9c2a1`, or `at 3f9c2a1+dirty` with uncommitted changes
  (untracked files count: they're copied into the job too). This is so for
  any module that's a git clone, with the setting or without it.
- **Updating**: a tag or commit never moves. A branch is followed when the
  hopper starts, so `@main` and a restart run the latest push; pin a tag to
  hold still.
- **The token** is sent as an HTTP header (Gitea takes a token as the
  password of basic authentication), through git's environment: never in
  the URL, which is shown in the web UI, nor on a command line. `file://`
  and public repos need none.

Production is the first row: nothing mounted, a tag pinned. Development is
a mounted clone: edit, `hopper dry-run`, repeat; the alert and the history
say you're on dev code until you commit, push, tag, bump the pin and remove
the mount.

## What process.sh gets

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
module works on a throwaway copy, so it can leave files behind (they're
gathered for it), write temp files anywhere outside `output/` (they're
thrown away with the job folder), change files in place, or crash halfway:
the originals are never touched. Its care goes into two things:

1. `output/` is its one promise. Everything in it is placed, so it holds
   finished files only, moved there, not copied.
2. It never cleans up after itself. An input it deletes counts as consumed
   (made into something), so a module that ends with `rm -rf "$1"/*` makes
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
`hopper job`, as `process.sh: a sample, not the film`.

**Exit code 0** means "done": `output/` is placed, leftovers go to
unprocessed. **Anything else** means "this went wrong": nothing is placed,
and every input goes to unprocessed raw, with the module's last line of
output as the reason. A tool that matched nothing isn't a failure: exit 0
and leave the files (the FileBot module does this).

**Timeouts.** A module running longer than `HOPPER_PROCESS_TIMEOUT_MINUTES`
(default 120; 0 means no limit) is stopped, its tool containers removed,
and the job fails.

**Output.** Everything it prints (and its tool containers print, run in the
foreground) goes to the job's log: `hopper log movies-0017`.

**Its environment.** The container's environment (so `FILEBOT_LICENSE` or
anything else set in compose is there), without hopper's own settings, plus
the job's: `HOPPER_ENABLED` (1), `HOPPER_NAME`, `HOPPER_JOB`,
`HOPPER_JOB_DIR`, `HOPPER_LABEL`, `HOPPER_CONTAINER`, `HOPPER_USER`,
`HOPPER_WORKSPACE`, `HOPPER_LIBRARY_DIR`, `HOPPER_DRY_RUN`,
`HOPPER_SCRIPT_DIR` (the job's copy of the module) and `TMPDIR`.
[parameters.md](parameters.md#5-what-hopper-sets-for-scripts) says what
each is. A module reads them through `_hopper.sh` (next), so it runs by
hand too.

## The template

`template/` holds four files:

| File | |
|---|---|
| `process.sh` | what hopper runs: yours to change. As it comes, it places every file as it arrived |
| `test.sh` | stand-ins for hopper's variables, for running by hand; your module's own settings go here too |
| `_hopper.sh` | the adapter. Never edit it: it's the same file in every module (a test in hopper's repository checks) |
| `_each.py` | runs a script once per file, for `each_file`. Never edit it either |

`process.sh` starts by sourcing the adapter, then shifts INPUT and OUTPUT
away, so `"$@"` is the module's arguments:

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
| `workspace` | `HOPPER_WORKSPACE`: what the module keeps between jobs (FileBot's cache) |
| `in_job PATH` | where a tool container sees `PATH`, with the job folder mounted at `/scratch/job` |
| `each_file SCRIPT [args]` | runs `SCRIPT FILE OUTDIR [args]` once per file (below) |
| `notify [--type TYPE] TITLE [BODY]` | a message, where the hopper sends its own; by hand it's printed (below) |

Under hopper, `HOPPER_ENABLED` is 1 and these come from hopper's variables.
By hand they come from `test.sh` (see [Testing a module by
hand](#testing-a-module-by-hand)). Helpers live beside `process.sh`
(`$here`): under hopper that's the job's copy of the module.

Then the work, in one of three shapes.

### Right in process.sh

As the template does, or anything else in bash. Using `move` from your own
module: `HOPPER_LIBRARY_DIR` is hopper's library, so a module can do its
own work and leave the filing to `move`
([builtins.md](builtins.md#move-copy-rename)), with the same rules a
hopper's `HOPPER_PROCESS` would take:

```bash
# tidy: spaces in names become dots, then each file is filed by month.
cd "$input"
find . -type f -name '* *' -print0 | while IFS= read -r -d '' f; do
    mv "$f" "$(dirname "$f")/$(basename "$f" | tr ' ' '.')"     # a rename keeps the inode
done
"${HOPPER_LIBRARY_DIR:?}/process/move.py" "$input" "$output" "{mtime:%Y/%m}/{name}"
```

(Its `test.sh` sets `HOPPER_LIBRARY_DIR` to a checkout of hopper's
`scripts/` folder for runs by hand.)

### One file at a time: each_file

Something that works one file at a time (an encode, a rename) is easiest
written for one file:

```
SCRIPT FILE OUTDIR [arguments]
```

`FILE` is one file, in the job's `input/`; `OUTDIR` is an empty folder of
its own. `process.sh` hands every file to it, in name order:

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
one, a whole module with the template's `process.sh` ending in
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
a module borrows a tool from Docker for the length of the job.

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
`process.sh` waits for it. A hopper whose module starts tool containers
needs Docker's socket mounted; one that doesn't (`copy`, `move`, `rename`)
doesn't. `hopper-archive` in `examples/modules` is the smallest module of
this shape, the one to copy.

### Saying something: notify

A module that wants to tell you something (two candidates and no way to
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

## Postprocess steps

```
SCRIPT UNPROCESSED OUTPUT CHANGES [arguments]
```

`HOPPER_POSTPROCESS` lists the steps, in order: `cleanup *.nfo; notify
problems; delete`. Each is a built-in, a script in `/postprocess`, one of
the module's own, or one from the library. Process is one transformation,
so it's one module;
postprocess is several reactions, so it's a folder you fill: without the
setting, every script in `/postprocess` runs, in name order, like
`run-parts` (`10-x.sh` before `90-y.sh`), and among named steps `*` stands
for that whole folder (`cleanup; *; delete`). `none` means no steps.

**A module's own steps.** A step that belongs with a module (books'
`calibre-add`, which only makes sense after ebook-tools has run) lives in
the module, in a `postprocess/` folder beside `process.sh`, and is
versioned with it: the same repo, the same pin. A named step is looked for
in this order:

1. `/postprocess`: yours, so yours win (`hopper check` says when one of
   yours hides one of the module's);
2. the module's `postprocess/`;
3. hopper's library.

A module's steps run only when they're named: unset, or `*`, is still
every script in `/postprocess`, so a module never adds a step you didn't
ask for. They run from the job's own copy of the module, kept past
publishing until the job is done (`data/steps/movies-0017/`), so a step is
the same code as the process that ran, even if the module moved on in
between (a new pin, a restart, an edit to a mounted clone). Postprocess run
again later (`hopper post`) uses the module as it is then. Nothing needs
mounting at `/postprocess` for them, so a module from git
([above](#a-module-from-git)) brings its steps with it.

**The built-ins**, `delete [globs]` (this job's originals, from the input
folder) and `cleanup [globs]` (this job's junk leftovers, from the
unprocessed folder), are done by hopper itself, because only hopper knows
each file's identity. With the library's `notify`, `jellyfin` and
`webhook`, they're in [builtins.md](builtins.md). `delete` is what makes a
hopper consume its input: a hopper fed by another hopper usually has it,
so the hand-off folder empties as it goes.

**A script** gets:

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
  earlier step), `cleared` (taken out of `UNPROCESSED` by hand since: only
  when the postprocess runs again later), `retried`, and for files the
  module made: `extra`, `extra-duplicate`, `extra-unprocessed` (its name
  was taken by a different file, so it's kept in `UNPROCESSED/_extras/`),
  `extra-trashed` and `extra-cleared`.

Its environment: as for `process.sh` (without `HOPPER_JOB_DIR` and `TMPDIR`),
plus `HOPPER_RESULT` (`ok` or `failed`) and `HOPPER_REASON` (why it
failed). Don't rely on the working directory.

**The rules.** A script may delete files from `UNPROCESSED` and nothing
else: hopper notes each one as `trashed`, rewrites `why.txt` and `CHANGES`
for the next step, and removes the folder once it's empty. Deleting
anywhere else is hopper's job (`delete`).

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
restart), so make them safe to repeat.

## What ships in the image

[builtins.md](builtins.md): `move` (also `copy` and `rename`) and `none`
for process; `delete`, `cleanup`, `notify`, `jellyfin`, `webhook` and `*`
for postprocess.

**Example modules** (in the repository, `examples/modules`, each with a
README and a `test.sh`): `hopper-filebot` (movies and TV), `hopper-beets`
(music), `hopper-wrtag` (music, stricter), `hopper-ebooks` (books, with a
`calibre-add` postprocess script), `hopper-ffmpeg` (re-encoding, a file at
a time) and `hopper-archive` (a `.tar.gz` per arrival: the smallest tool
container). Each could be a repo of its own.

## Testing a module by hand

A module runs without hopper: give it two folders side by side, and look
at what it did. That's all a test needs, because a module's whole job is to
move what it finished from one folder to the other.

```bash
mkdir -p /volume1/tmp/t/input /volume1/tmp/t/output
cp ~/samples/movies/* /volume1/tmp/t/input/
sudo FILEBOT_LICENSE=/volume1/docker/hopper/filebot.psm \
    ./process.sh /volume1/tmp/t/input /volume1/tmp/t/output TheMovieDB "{ny} {vf}"
ls -R /volume1/tmp/t
```

- What's in `output/` is what hopper would place; what's still in
  `input/` is what hopper would set aside, with any reasons the module gave
  in `/volume1/tmp/t/.reasons`. The module moves your samples, so copy
  them in again for each try.
- A script run by `each_file` can be tried on one file the same way:
  `sudo ./ffmpeg.sh /volume1/tmp/t/input/clip.mkv /volume1/tmp/t/output`.
- The two folders sit side by side because a tool container mounts the
  folder they're both in once (as hopper mounts a job folder), so a move
  between them stays a rename.
- `sudo` because DSM's `docker` needs it. Tool containers still run as
  you: `test.sh` takes the user who ran `sudo`.

**`test.sh`** is how this works. Under hopper, `HOPPER_ENABLED` is 1 and
hopper's variables are set. Run by hand, `_hopper.sh` sources the module's
`test.sh`, which sets the same variables to stand-ins:

```bash
# test.sh (excerpt)
export HOPPER_USER=${HOPPER_USER:-${SUDO_UID:-$(id -u)}:${SUDO_GID:-$(id -g)}}
export HOPPER_LABEL=${HOPPER_LABEL:-hopper.job=test}
export HOPPER_CONTAINER=${HOPPER_CONTAINER:-hopper-test}
export HOPPER_WORKSPACE=${HOPPER_WORKSPACE:-/tmp/hopper-test-workspace}
export FILEBOT_LICENSE=${FILEBOT_LICENSE:-}
```

Every module has one, beside its `process.sh`, with the module's own
settings in it. Each line keeps a value you give on the command line, so a
real license or a test image goes there, after `sudo` (which drops your
environment): `test.sh` is committed, so it never holds a secret. A module
run by hand without a `test.sh` says so and stops.

Then try it through a real hopper without placing anything:
`hopper dry-run --process '. TheMovieDB "{ny} {vf}"' --wait`
([examples.md](examples.md#13-trying-things-dry-runs)).
