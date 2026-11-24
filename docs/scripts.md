# Writing modules and scripts

A hopper does two kinds of work:

- a **process module** turns raw arrivals into finished files. Its entry
  gets an input and an output and nothing else. What it moves into the
  output goes to the hopper's output folder; what it leaves goes to the
  unprocessed folder (`_unprocessed/movies-0017`), raw.
- **postprocess steps** act *around* the files once they're placed:
  delete the originals, clean up leftovers, notify, refresh a library. They
  never rename or change a placed file.

hopper does the rest: watching, batching, copying, placing without
overwriting, recording, retrying, cleaning up after tool containers.

Every setting named here is in [parameters.md](parameters.md);
[examples.md](examples.md) puts them together.

## A module

A module is a folder, mounted at `/process`. It holds **either** `dir/` or
`file/`, never both:

```
hopper-filebot/              hopper-ffmpeg/
  README.md                    README.md
  dir/                         file/
    filebot.sh   (entry)         ffmpeg.sh   (entry)
    _helpers.sh  (helper)
```

| Folder | The entry runs | |
|---|---|---|
| `dir/` | `ENTRY INPUT OUTPUT [arguments]` | once per job, over everything in the job |
| `file/` | `ENTRY FILE OUTDIR [arguments]` | once per file, by the library's `each` |

A module has one granularity. Something that works one file at a time
(an encode, a rename) is a `file/` module; something that has to see a
whole release at once (FileBot matching a season, beets an album) is a
`dir/` module. Write the simplest: a `file/` entry only handles one file,
and `each` turns it into a whole-job step.

**Entries and helpers.** Every script in the folder is an entry, except
names starting with `_` (helpers, which entries can use), dotfiles, `*~`,
`*.disabled`, `*.md` and `*.txt`. With one entry, the hopper runs it. With
several, `HOPPER_PROCESS` names one (`filebot`, with or without its
extension); two files matching one name (`x.sh` and `x.py`) is an error,
not a guess.

**The library.** `HOPPER_PROCESS` may also name an entry from hopper's own
library (in the image at `/usr/share/hopper/scripts`): then no module is
needed. A module's own entry wins over a library one with the same name.

**Arguments.** What a hopper wants done is its entry's arguments, written
in `HOPPER_PROCESS` as in a shell. So one module serves several hoppers:

```yaml
HOPPER_PROCESS: 'filebot TheMovieDB "{ny} {vf}"'                  # movies
HOPPER_PROCESS: 'filebot TheTVDB "{ny}/{n} - {s00e00} - {t}"'     # tv
```

What a module needs to run at all (an image, a license, a CPU limit) is its
environment, set in compose. Secrets go in the environment, never in
arguments: arguments are written to the job's log.

**Any language.** hopper reads the `#!` line itself and runs that
interpreter, so a script copied over SMB without its execute bit still
runs. No `#!` line means bash. The image has bash and Python 3; for
anything else, run a tool container (below).

**A module can be a repo.** Clone it on the NAS and mount the clone at
`/process`; hopper does no git. A job runs from its own copy of the module
(taken when it starts, kept in the job folder as `.control/dir` or
`.control/file`), so pulling a new version mid-job changes nothing for that
job, and a job cut off by a restart runs again with the copy it started
with. The copy's checksum is recorded with the job (`hopper job`).

## The directory contract (`dir/`)

```
ENTRY INPUT OUTPUT [arguments]
```

The working directory is the job folder (`.hopper/movies/movies-0017`):

```
input/      copies of this job's files, laid out as in the input folder
output/     empty
tmp/        scratch space (also $TMPDIR), emptied with the job
.reasons    yours to write: why a file was left
.progress   yours to write: its last line shows in `hopper status`
```

The copies are reflinks where the filesystem can (btrfs): they share the
originals' blocks, so they cost no space, and changing them never touches
the originals.

**The rule: move what you finished from `input/` to `output/`; leave the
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
  (`-v "$HOPPER_JOB_DIR:/scratch/job"`), never `input/` and `output/` as two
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
printf '%s\t%s\n' "Some.Release/sample.mkv" "a sample, not the film" >> "$HOPPER_JOB_DIR/.reasons"
```

The path is relative to `input/`; a backslash, tab or newline in it is
written `\\`, `\t`, `\n`. The reason goes into `why.txt`, the database and
`hopper job`, as `filebot.sh: a sample, not the film`.

**Exit code 0** means "done": `output/` is placed, leftovers go to
unprocessed. **Anything else** means "this went wrong": nothing is placed,
and every input goes to unprocessed raw, with the entry's last line of
output as the reason. A tool that matched nothing isn't a failure: exit 0
and leave the files (the FileBot module does this).

**Timeouts.** An entry running longer than `HOPPER_PROCESS_TIMEOUT_MINUTES`
(default 120; 0 means no limit) is stopped, its tool containers removed,
and the job fails.

**Output.** Everything an entry prints (and its tool containers print, run
in the foreground) goes to the job's log: `hopper log movies-0017`.

## The file contract (`file/`)

```
ENTRY FILE OUTDIR [arguments]
```

`FILE` is one file, in the job's `input/`; `OUTDIR` is an empty folder of
its own. hopper runs it through the library's `each`, once for every file of
the job in name order. Per file:

| What the entry did | What happens |
|---|---|
| exit 0, made something in `OUTDIR` | the results go to `output/`, in the folder `FILE` was in; `FILE` counts as consumed (made into something new) |
| exit 0, moved `FILE` itself into `OUTDIR` | a rename: hopper places it under its new name, as `processed` |
| exit 0, made nothing | declined: `FILE` stays, and goes to unprocessed with the entry's last line as the reason ("not a video") |
| any other exit code | `OUTDIR` is thrown away, `FILE` is put back if the entry had moved it, and it goes to unprocessed with the reason; **the rest of the job carries on** |
| a result whose name another file of the job already took | treated as a failure: nothing is overwritten |

`each` writes `.reasons` and `.progress` (`3 of 12: holiday.mov`) itself,
and gives every entry `EACH_STARTED`, when the job's run began, so entries
that stamp a time give every file of a job the same one. The job's exit
code is 0 unless something went wrong beyond a single file.

A minimal entry, a whole module:

```bash
#!/bin/bash
# upper: the file's name in capitals.
set -euo pipefail
name=$(basename "$1")
mv "$1" "$2/${name^^}"
```

The timeout covers the whole job, all its files: an encoding hopper wants
`HOPPER_PROCESS_TIMEOUT_MINUTES=0`, and `HOPPER_MAX_FILES=1` so a restart
redoes one file rather than a batch.

## What an entry gets in its environment

The container's environment (so `FILEBOT_LICENSE` or anything else set in
compose is there), without hopper's own settings, plus the job's:
`HOPPER_NAME`, `HOPPER_JOB`, `HOPPER_JOB_DIR`, `HOPPER_LABEL`,
`HOPPER_CONTAINER`, `HOPPER_USER`, `HOPPER_WORKSPACE`, `HOPPER_DRY_RUN`,
`HOPPER_SCRIPT_DIR` and `TMPDIR`. [parameters.md](parameters.md#5-what-hopper-sets-for-scripts)
says what each is.

`HOPPER_SCRIPT_DIR` is the job's copy of the module's folder, so an entry
finds its helpers with `source "$HOPPER_SCRIPT_DIR/_lib.sh"`.
`HOPPER_WORKSPACE` is for what a module keeps between jobs (FileBot's
cache: `$HOPPER_WORKSPACE/filebot`); each hopper has its own.

## Tool containers

hopper's image has no FileBot, no encoder, no tagger, and doesn't need them:
an entry borrows a tool from Docker for the length of the job. The pattern:

```bash
docker run --rm --label "$HOPPER_LABEL" --name "$HOPPER_CONTAINER-tool" \
    --user "$HOPPER_USER" \
    -v "$HOPPER_JOB_DIR:/scratch/job" -w /scratch/job \
    IMAGE ARGS...
```

- `--rm`: gone when it's done.
- `--label "$HOPPER_LABEL"`: when a job is stopped, times out, or is cut
  off by a restart, hopper removes the containers carrying it. The
  container runs beside hopper, not inside it, so this label is hopper's
  only handle on it.
- `--name "$HOPPER_CONTAINER-tool"`: so `docker ps` shows which hopper's
  job it belongs to (`hopper-movies-0017-filebot`).
- `--user "$HOPPER_USER"`: what it creates belongs to the hopper's user. A
  container that writes as root leaves files hopper may not be able to
  move. (Images that switch users themselves, like FileBot's, take
  `-e PUID=... -e PGID=...` instead.)
- `-v "$HOPPER_JOB_DIR:/scratch/job"`: the job folder, once. Docker reads
  this path on the NAS, which is why the share is mounted into hopper at
  the path it has on the NAS.
- **Pin the image version.** A tool that changes under you changes your
  library.
- Limits are Docker's: read one from the environment
  (`--cpus "$FFMPEG_CPUS"`), so each hopper can set its own.

Run it in the foreground (no `-d`) so its output lands in the job's log and
the entry waits for it. A hopper whose module starts tool containers needs
Docker's socket mounted; one that doesn't (`prefix`, `copy`) doesn't.

## Postprocess steps

```
SCRIPT UNPROCESSED OUTPUT CHANGES [arguments]
```

`HOPPER_POSTPROCESS` lists the steps, in order: `cleanup *.nfo; gotify
problems; delete`. Each is a built-in, a script in `/postprocess`, or one
from the library. Process is one transformation, so it's one module;
postprocess is several reactions, so it's a folder you fill: without the
setting, every script in `/postprocess` runs, in name order, like
`run-parts` (`10-x.sh` before `90-y.sh`), and among named steps `*` stands
for that whole folder (`cleanup; *; delete`). `none` means no steps.

**The built-ins** are done by hopper itself, because only hopper knows each
file's identity. They're one operation on two folders, remove this job's
files that match some globs, and the globs name what they act on, as a
shell command's arguments do:

- `delete [globs]` removes the **originals** of this job's inputs from the
  input folder: all of them by default (`*`). Each only if it's still the
  file the job took (inode, size, modification time): a new download under
  the same name hasn't been processed, so it stays.
- `cleanup [globs]` deletes this job's **leftovers** in the unprocessed
  folder that match (samples, `.nfo` files ...), and nothing else. Each is
  recorded as `trashed`.

A glob without a `/` matches a file's name, in any folder; one with a `/`
its path; case is ignored. Neither step depends on the other. Each alone
loses nothing, and together they're the one combination that removes files
for good (a junk leftover's original and its only copy): asked for, and
recorded.

`delete` is what makes a hopper consume its input. A hopper fed by another
hopper usually has it, so the hand-off folder empties as it goes.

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
  earlier step), `retried`, and for files the entry made: `extra`,
  `extra-duplicate`, `extra-unprocessed` (its name was taken by a different
  file, so it's kept in `UNPROCESSED/_extras/`) and `extra-trashed`.

Its environment: as for entries (without `HOPPER_JOB_DIR` and `TMPDIR`),
plus `HOPPER_RESULT` (`ok` or `failed`) and `HOPPER_REASON` (why it
failed). Don't rely on the working directory.

**The rules.** A script may delete files from `UNPROCESSED` and nothing
else: hopper notes each one as `trashed`, rewrites `why.txt` and `CHANGES`
for the next step, and removes the folder once it's empty. Deleting
anywhere else is hopper's job (`delete`).

Steps run after **every** job, failed ones too (that's how you hear about
failures), one after another, each limited to
`HOPPER_POSTPROCESS_TIMEOUT_SECONDS` (default 300). One failing doesn't
stop the next or undo anything. They may run twice (`hopper post
movies-0017` runs them again, and an interrupted one runs again after a
restart), so make them safe to repeat.

## What ships in the image

**`dir/` entries** (`/usr/share/hopper/scripts/dir`):

| Entry | Does |
|---|---|
| `null` | nothing: the whole batch goes to unprocessed, grouped by job. Collect without touching. |
| `copy` | moves files to `output/` as they are: "file what arrives". Arguments: globs naming what to place (`copy *.mkv *.srt`); the rest is set aside, with the reason. None: everything. |
| `flatten` | the same, to the top of `output/`, folders dropped; a name taken twice leaves the second in place. Same globs. |
| `by-date` | files things as `YYYY/MM/name` by modification time. Arguments: the folders' format, if it has a `%` (`by-date %Y/%Y-%m-%d`), then globs as for `copy`. |
| `archive` | packs each arrival into a `.tar.gz` in a throwaway `alpine` container. The tool-container example. |
| `each` | runs a `file/` entry once per file. hopper puts it in front of `file/` entries itself. |

**`file/` entries** (`/usr/share/hopper/scripts/file`):

| Entry | Does |
|---|---|
| `prefix` | adds text to the start of the file's name. Argument: `[--file-date] TEXT`, a `date` format: `prefix %Y-%m-%d_` stamps the job's date, `prefix --file-date "%Y-%m-%d "` each file's own modification date. Default: the job's date and time. |
| `suffix` | the same at the end of the name, before the extension: `suffix " (copy)"`, `suffix --file-date _%Y%m%d`. |

**Postprocess** (`/usr/share/hopper/scripts/postprocess`), besides the
built-ins:

| Script | Does | Settings |
|---|---|---|
| `null` | nothing | |
| `gotify` | a message per job: counts, the first names placed, the reason if it failed (at a higher priority). Argument `problems`: only for failures and leftovers. | `GOTIFY_URL`, `GOTIFY_TOKEN`, `GOTIFY_PRIORITY` |
| `jellyfin` | asks Jellyfin to scan its libraries, when something was placed | `JELLYFIN_URL`, `JELLYFIN_TOKEN` |
| `webhook` | POSTs a JSON summary to a URL (in Python, to show any language works) | argument or `WEBHOOK_URL` |

**Example modules** (in the repository, `examples/modules`, each with a
README): `hopper-filebot` (movies and TV), `hopper-beets` (music),
`hopper-wrtag` (music, stricter), `hopper-ebooks` (books, with a
`calibre-add` postprocess script) and `hopper-ffmpeg` (re-encoding, a
`file/` module). Each could be a repo of its own.

## Testing an entry without hopper

An entry is just a program with two folders (or a file and a folder):

```bash
mkdir -p /tmp/t/input /tmp/t/output
cp -r some-release /tmp/t/input/
HOPPER_JOB_DIR=/tmp/t HOPPER_LABEL=hopper.job=test HOPPER_CONTAINER=test \
HOPPER_USER="$(id -u):$(id -g)" HOPPER_WORKSPACE=/tmp/t-workspace \
    bash dir/filebot.sh /tmp/t/input /tmp/t/output TheMovieDB "{ny}"
find /tmp/t
```

Then try it through hopper without placing anything:
`hopper dry-run --process 'filebot TheMovieDB "{ny} {vf}"' --wait`.
