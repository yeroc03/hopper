# Writing scripts

A hopper does two kinds of work, and each is a script:

- a **process script** turns raw arrivals into finished files. It gets an
  `input` folder and an `output` folder and nothing else. What it moves into
  `output` goes to the library (`processed`); what it leaves in `input` goes
  to `_unprocessed/job-NNNN`, raw.
- **postprocess scripts** act *around* the files once they're placed:
  notify, refresh a library, clean up leftovers. They never rename or change
  a placed file.

hopper does the rest: watching, batching, copying, placing without
overwriting, recording, retrying, cleaning up.

## Where scripts live

| Folder | What's there | Runs by itself? |
|---|---|---|
| `/scripts/process`, `/scripts/postprocess` (yours, mounted) | scripts for your purposes | yes |
| `/usr/share/hopper/scripts/...` (in the image) | general scripts that ship with hopper | only when named |
| `/usr/share/hopper/examples/media` (in the image) | the media examples, to copy into yours | no |

A name is looked up in your folder first, then the library's, with or
without its extension (`movies` finds `movies.sh`). One of yours with the
same name as a library script replaces it. Two files matching one name
(`movies.sh` and `movies.py`) is an error, not a guess.

**Which process script runs.** The one the pipeline names
(`HOPPER_PROCESS`); otherwise `process/<pipeline name>.*`; otherwise, in a
container with a single pipeline, the only script in your `process/`. With
none of those, jobs wait (no job is made, `hopper status` says "no script",
one alert) until a script appears.

**Which postprocess scripts run.** The ones the pipeline names
(`HOPPER_POSTPROCESS="cleanup; gotify"`, or `none`); otherwise every script
in your `postprocess/`, in name order, like `run-parts`: `10-cleanup.sh`
before `90-gotify.sh`.

**Arguments.** A script named in the settings can be given arguments of its
own, written as in a shell: words separated by spaces, quotes around a word
with spaces in it. Several postprocess scripts are separated by `;` (or put
on separate lines):

```yaml
HOPPER_PROCESS: 'suffix " (copy)"'
HOPPER_POSTPROCESS: cleanup "*.nfo" "*.txt"; gotify problems; jellyfin
```

So `cleanup gotify` is *one* script, cleanup, given the argument "gotify".
`hopper check` warns when an argument is itself the name of a script, since
that's usually a forgotten `;`. In a TOML file a script is a name, or a list
of a name and its arguments: `process_script = ["suffix", " (copy)"]`.
Scripts found by name (not named in the settings) get no arguments.

**Never by themselves:** names starting with `_` (helpers, or scripts only
some pipelines should run: name them to run them), dotfiles, `*~`,
`*.disabled`, `*.md`, `*.txt`.

**Any language.** hopper reads the `#!` line itself and runs that
interpreter, so a script copied over SMB without its execute bit still runs.
No `#!` line means bash. The image has bash and Python 3; for anything else,
run a tool container (below).

## The process contract

```
script INPUT OUTPUT [its own arguments]
```

The working directory is the job folder (`.hopper/job-0017`), which holds:

```
input/      copies of this job's files, laid out as in the watch folder
output/     empty
.progress   yours to write, if you like: its last line shows in `hopper status`
```

The copies are reflinks: they share the originals' blocks (no space used),
and changing them never touches the originals in the watch folder.

**The rule: move what you finished from `input/` to `output/`; leave the
rest.** Rename, retag, reorganise into folders, all inside the job folder.
Then:

| What you did with a file | What hopper does |
|---|---|
| moved (or renamed) it into `output/` | places it in `processed` under that relative name |
| left it anywhere outside `output/` | puts it back raw, at its original path, in `_unprocessed/job-NNNN` |
| deleted it after making something from it (an encode from a remux) | records it as `consumed` |
| created a new file in `output/` (artwork, an encode) | places it too, as an `extra`; if its name is taken, keeps it in `_unprocessed/job-NNNN/_extras/` |

hopper follows each file by its inode (and the inode's generation number),
which a move or rename inside the job folder keeps. That's why:

- **Move, don't copy.** `cp input/a output/a` makes a new file: the copy is
  placed as an extra *and* the original goes to unprocessed. Use `mv`.
- **Mount the job folder once** when a tool container works on it
  (`-v "$HOPPER_JOB_DIR:/scratch/job"`), never `input/` and `output/` as two
  mounts: a move between two mounts is a copy and a delete, and hopper would
  see new files instead of renamed ones.
- Changing a file in place (tagging) is fine. If the job fails, hopper
  restores the untouched original from the watch folder, not your change.
- Don't delete inputs you simply didn't want: leave them, and let a
  postprocess cleanup script decide. A deleted input is recorded as consumed.
- Don't move files out of the job folder yourself: hopper can't record what
  it never sees.

**Exit code 0** means "done": `output/` is placed, leftovers go to
unprocessed. **Anything else** means "this went wrong": nothing is placed,
and every input goes to `_unprocessed/job-NNNN` raw, with the script's last
line of output as the reason. A tool that matched nothing isn't a failure:
exit 0 and leave the files (the FileBot example does this).

**Timeouts.** A script running longer than `HOPPER_PROCESS_TIMEOUT_MINUTES`
(default 120; 0 means no limit) is stopped, and the job fails. Set it high
for encodes.

**Output.** Everything a script prints (and its tool containers print, if
run in the foreground) goes to the job's log: `hopper log job-0017`.

### What a process script gets in its environment

The container's environment (so `GOTIFY_URL`, `FILEBOT_LICENSE` or anything
else you set in compose is there), without hopper's own `HOPPER_` settings,
plus:

| Variable | Example | For |
|---|---|---|
| `HOPPER_JOB_DIR` | `/volume2/movies/.hopper/job-0017` | the real path of the job folder, for `docker run -v` |
| `HOPPER_LABEL` | `hopper.job=movies/job-0017` | `docker run --label`, so hopper can remove the container |
| `HOPPER_USER` | `1026:100` | `docker run --user`, so files belong to your media user |
| `HOPPER_PIPELINE`, `HOPPER_JOB`, `HOPPER_INSTANCE` | `movies`, `job-0017`, `movies` | messages, logs |
| `HOPPER_DRY_RUN` | `0` or `1` | a script that talks to the outside world can stay quiet in a dry run |
| `HOPPER_SCRIPT_DIR` | `/scripts/process` | where the script's siblings are (it runs from a copy): `source "$HOPPER_SCRIPT_DIR/_lib.sh"` |

The script runs from a copy hopper took when the job started, so editing
it mid-job changes nothing (bash reads scripts as it goes, and an edit
under a running script can break it).

### Tool containers

hopper's image has no FileBot, no encoder, no tagger, and doesn't need them:
a script borrows a tool from Docker for the length of the job. The pattern:

```bash
docker run --rm --label "$HOPPER_LABEL" --user "$HOPPER_USER" \
    -v "$HOPPER_JOB_DIR:/scratch/job" -w /scratch/job \
    IMAGE ARGS...
```

- `--rm`: gone when it's done.
- `--label "$HOPPER_LABEL"`: when a job is stopped, times out, or is cut
  off by a restart, hopper removes the containers carrying it. The
  container runs beside hopper, not inside it, so this label is hopper's
  only handle on it.
- `--user "$HOPPER_USER"`: what it creates belongs to your media user. A
  container that writes as root leaves files hopper may not be able to
  move. (Images that switch users themselves, like FileBot's, take
  `-e PUID=... -e PGID=...` instead.)
- `-v "$HOPPER_JOB_DIR:/scratch/job"`: the job folder, once. Docker reads
  this path on the NAS, which is why hopper's shares are mounted at the
  same path they have on the NAS.
- **Pin the image version.** A tool that changes under you changes your
  library.
- For long jobs, `--cpus 2` keeps the NAS responsive.

Run it in the foreground (no `-d`) so its output lands in the job's log and
the script waits for it. `scripts/process/archive.sh` in the library is a
complete small example.

## The postprocess contract

```
script UNPROCESSED PROCESSED CHANGES [its own arguments]
```

- `UNPROCESSED`: this job's folder, `_unprocessed/job-0017`. It may not
  exist: a job that left nothing behind has none.
- `PROCESSED`: the library.
- `CHANGES`: a file with a line per file the job handled. Three fields,
  separated by tabs:

  ```
  processed     Some.Movie.2020/movie.mkv     Some Movie (2020).mkv
  unprocessed   Some.Movie.2020/sample.mkv    Some.Movie.2020/sample.mkv
  consumed      Some.Movie.2020/movie.m2ts    -
  extra         -                             Some Movie (2020)/poster.jpg
  ```

  `from` is the path in the watch folder; `to` the path inside `PROCESSED`
  or `UNPROCESSED` (whichever the status names). A field with nothing to say
  is `-`, so `while IFS=$'\t' read -r status from to` works (bash merges
  empty tab-separated fields). A backslash, tab or newline in a name is
  written `\\`, `\t`, `\n`.

  Statuses: `processed`, `duplicate` (an identical file was already in the
  library), `unprocessed`, `consumed`, `lost` (couldn't be put back: the
  original had left the watch folder), `trashed` (deleted by an earlier
  postprocess script), `retried`, and for files the script made: `extra`,
  `extra-duplicate`, `extra-unprocessed` (its name was taken by a different
  file, so it's kept in `UNPROCESSED/_extras/`) and `extra-trashed`.

Environment: as for process scripts (without `HOPPER_JOB_DIR`), plus
`HOPPER_RESULT` (`ok` or `failed`) and `HOPPER_REASON` (why it failed).
Don't rely on the working directory.

**The rules.** A postprocess script may **delete files from `UNPROCESSED`**
and nothing else. hopper notes each deleted leftover as `trashed`, rewrites
`why.txt` and `CHANGES` for the next script, and removes the folder once
it's empty. It never touches `PROCESSED`.

Postprocess scripts run after **every** job, failed ones too (that's how
you hear about failures), one after another, each limited to
`HOPPER_POSTPROCESS_TIMEOUT_SECONDS` (default 300). One failing doesn't stop
the next or undo anything. They may run twice (`hopper post job-0017` runs
them again, and an interrupted one runs again after a restart), so make
them safe to repeat.

## What ships in the image

**Process** (`/usr/share/hopper/scripts/process`):

| Script | Does |
|---|---|
| `null` | nothing: the whole batch goes to unprocessed, grouped by job. Collect without touching. |
| `copy` | moves everything to `output/` as it is: "file what arrives". |
| `flatten` | everything to the top of `output/`, folders dropped; a name taken twice leaves the second in place. |
| `by-date` | files things as `YYYY/MM/name` by modification time. An example unrelated to media: phone photos, scans, downloads. Argument: the folders' format (`by-date %Y/%Y-%m-%d`). |
| `prefix` | adds text to the start of every file name. Argument: the text, as a `date` format, so `prefix %Y-%m-%d_` stamps the job's date; the default is a date and time. |
| `suffix` | the same at the end of the name, before the extension: `suffix " (copy)"`, `suffix _%Y%m%d`. |
| `archive` | packs each arrival into a `.tar.gz` in a throwaway `alpine` container. The tool-container example. |

**Postprocess** (`/usr/share/hopper/scripts/postprocess`):

| Script | Does | Settings |
|---|---|---|
| `null` | nothing | |
| `cleanup` | deletes leftovers matching patterns: arguments, else `CLEANUP_PATTERNS`, else `*.nfo *.sfv *.srr *.url *.lnk *.exe *.md5 *.par2 Thumbs.db .DS_Store *sample.* *sample/*`. A pattern with a `/` matches the path; case is ignored. | `CLEANUP_PATTERNS` |
| `gotify` | a message per job: counts, the first names placed, the reason if it failed (at a higher priority). Argument `problems`: only for failures and leftovers. | `GOTIFY_URL`, `GOTIFY_TOKEN`, `GOTIFY_PRIORITY` |
| `jellyfin` | asks Jellyfin to scan its libraries, when something was placed | `JELLYFIN_URL`, `JELLYFIN_TOKEN` |
| `webhook` | POSTs a JSON summary to a URL (in Python, to show any language works) | argument or `WEBHOOK_URL` |

**Media examples** (`/usr/share/hopper/examples/media`, also in the
repository): `movies.sh` and `tv.sh` (FileBot, sharing `_filebot.sh`),
`music.sh` (beets, with its helper `_beets_report.py`; `music-wrtag.sh` does
the same with wrtag, which is stricter), `books.sh` (ebook-tools, from the image
`ghcr.io/yeroc03/ebook-tools`, a fork with a current calibre), and the postprocess
`_calibre-add.sh`. Copy them into your `scripts/` folder; see the README for
the media setup.

## Testing a script without hopper

A process script is just a program with two folders:

```bash
mkdir -p /tmp/t/input /tmp/t/output
cp -r some-release /tmp/t/input/
HOPPER_JOB_DIR=/tmp/t HOPPER_LABEL=test HOPPER_USER="$(id -u):$(id -g)" \
    bash movies.sh /tmp/t/input /tmp/t/output
find /tmp/t
```

Then try it through hopper without placing anything: `hopper dry-run`
(see the README).
