# Parameters

Everything a hopper can be told, and where you tell it. A hopper is made
by writing one compose service; nearly everything below is set there.

| Where | What goes there | Section |
|---|---|---|
| the service's `environment:` | hopper's own settings (`HOPPER_...`) | [1](#1-hoppers-settings) |
| the service's `environment:` | `PUID`, `PGID`: the user hopper runs as | [2](#2-starting-as-root-puid-and-pgid) |
| the service's `volumes:` | the share, the module at `/process`, `/postprocess`, `/data`, Docker's socket | [3](#3-mounts) |
| arguments in `HOPPER_PROCESS` and `HOPPER_POSTPROCESS` | a module's options for this hopper | [4](#4-arguments) |
| set by hopper, read by scripts | the job a script is working on | [5](#5-what-hopper-sets-for-scripts) |
| the service's `environment:` | settings of the library's scripts (`GOTIFY_URL` ...) | [6](#6-the-librarys-scripts) |
| the service's `environment:` | settings of the example modules (`FILEBOT_LICENSE` ...) | [7](#7-the-example-modules) |
| other compose keys | restart, stopping, CPU and memory limits | [8](#8-compose-keys) |
| requests, from the CLI (later the web UI) | pause, stop, retry, reset, dry runs | [9](#9-at-run-time-requests) |
| the `hopper` command | which data folder to read, output as JSON | [10](#10-the-hopper-command) |

Secrets (tokens, the FileBot license) go in a `.env` file beside
`compose.yaml` and reach the service through `${...}`; `.env` is never
committed. Values from `.env` reach a container only where the compose
file names them, so a variable used only by compose (a folder on the NAS,
say) never needs a `HOPPER_` prefix, and must not have one: see the note
under [section 1](#unknown-and-old-settings).

[examples.md](examples.md) shows all of this put together.

---

## 1. hopper's settings

Read by hopper when it starts, from the environment. Changing one means
recreating the container (`docker compose up -d` does that for a changed
service).

### What the hopper is, and its four folders

| Variable | Default | Inside the container | Meaning |
|---|---|---|---|
| `HOPPER_NAME` | **required** | | The hopper's name: lower-case letters, digits, `-` and `_`, at most 32 (not `job` or `dry`, nor ending in `-dry`). It names its jobs (`movies-0017`), its workspace (`.hopper/movies`), its tool containers (`hopper-movies-0017-filebot`) and its alerts. Keep it unique within a group: two hoppers with one name would share a workspace (the second is locked out). |
| `HOPPER_INPUT` | **required** | `/input` | The folder it watches, as an absolute path on the NAS. hopper only reads it, except that the `delete` step removes originals and `retry` puts leftovers back. |
| `HOPPER_OUTPUT` | `processed` | `/output` | Where finished files go. Never overwritten: a taken name is a duplicate (same bytes) or a clash (goes to unprocessed). |
| `HOPPER_UNPROCESSED` | `_unprocessed` | `/unprocessed` | Where what a job couldn't place goes, raw, in a folder per job (`_unprocessed/movies-0017`), with a `why.txt`. |
| `HOPPER_WORKSPACE` | `.hopper/<name>` | `/workspace` | Job folders while they run, the lock, and anything a module keeps between jobs (FileBot's cache and license). |

The last three may be relative: they then sit **beside the input folder**,
in its parent. With `HOPPER_INPUT=/volume2/movies/_download` and
`HOPPER_OUTPUT=sorted`, the output is `/volume2/movies/sorted`.

The output, unprocessed and workspace folders must be in **one mount**
(files move between them by rename, which Linux refuses between mounts),
so mount the whole share once. The input may be elsewhere, but then every
file is copied into the job in full instead of reflinked. hopper makes any
of the four folders that isn't there yet, but only inside a folder that
exists: it never makes a share, so a share that isn't mounted shows as
"unavailable" instead of quietly filling the container's own disk.

`/input`, `/output`, `/unprocessed` and `/workspace` are symbolic links
hopper makes to the real folders when it starts, so you can look around inside a
running hopper (`docker exec -it hopper-movies ls /unprocessed`). hopper
itself, its scripts and everything it reports use the real NAS paths,
because the tool containers a script starts are given those paths, and
Docker reads them on the NAS.

### What it runs

| Variable | Default | Meaning |
|---|---|---|
| `HOPPER_PROCESS` | the module's only entry | The process entry, and its arguments: `filebot TheMovieDB "{ny} {vf}"`. Looked for in the module at `/process` (its `dir/` or `file/` folder), then in hopper's library. A name may leave off its extension (`filebot` finds `filebot.sh`). Needed when the module has more than one entry, or to use a library entry. |
| `HOPPER_POSTPROCESS` | every script in `/postprocess` | The steps after each job, in order, separated by `;` or new lines, each with its arguments: `cleanup *.nfo; *; delete`. Each name is a built-in (`delete`, `cleanup`), a script in `/postprocess`, or one in hopper's library; `*` is every script in `/postprocess`, in name order, so a folder you drop scripts into still works beside the built-ins. `none` (or `-`) means no steps. Unset, it's every script in `/postprocess` (no built-ins), so a hopper without that mount and without this setting runs nothing after a job. |

Both are written as in a shell: spaces separate a script's arguments,
quotes keep spaces inside one, `;` separates steps. `gotify jellyfin` is
the gotify script with the argument "jellyfin"; `gotify; jellyfin` is two
steps (`hopper check` warns about the first). In compose, a YAML block
reads well:

```yaml
HOPPER_POSTPROCESS: |
  cleanup *.nfo *sample*
  gotify problems
  delete
```

(`*` alone as a YAML value must be quoted: `HOPPER_POSTPROCESS: "*"`.)

The built-ins are one operation on two folders, done by hopper itself
because only hopper knows each file's identity: remove this job's files
that match some globs. A step's globs name what it acts on, as a shell
command's arguments do (`rm *.nfo`): a glob without a `/` matches a file's
name, in any folder; one with a `/` matches its path; case is ignored.
Nothing to quote: no shell expands them first.

| Step | Globs | What it does |
|---|---|---|
| `delete` | default `*` | Removes the **originals** of this job's inputs from the input folder. Each only if it's still the file the job took (inode, size, modification time): a new download under the same name hasn't been processed, so it stays. Every original still has its counterpart afterwards: placed, a duplicate of something placed, left raw in the unprocessed folder, or consumed by the module. In a Syncthing folder, a deletion travels to the other devices in Send & Receive, and stays a local change in Receive Only. |
| `cleanup` | default `CLEANUP_PATTERNS`, else the list below | Deletes this job's **leftovers** in the unprocessed folder that match, and nothing else: never a placed file, never an original. Each one is recorded as `trashed`. Default: `*.nfo *.sfv *.srr *.url *.lnk *.exe *.md5 *.par2 Thumbs.db .DS_Store *sample.* *sample/*`. |

Neither depends on the other, so their order doesn't matter. Each alone
loses nothing. **Together they're the one combination that removes files
for good**: a junk leftover's original and its only copy both go. That's
what you asked for, and it's recorded (the name, the glob it matched,
when), so the file is gone but never unaccounted for. `hopper check` says
so when both are set.

| Steps | The original | The job's copy |
|---|---|---|
| neither | in the input folder | placed, or in the unprocessed folder |
| `delete` | gone | placed, or in the unprocessed folder |
| `cleanup` | in the input folder | junk copies gone |
| `delete` and `cleanup` | gone | junk copies gone: **for good** |

The names `delete` and `cleanup` are reserved: a script by either name in
`/postprocess` is an error (`hopper check` says so).

### When, and how much

| Variable | Default | Meaning |
|---|---|---|
| `HOPPER_QUIET_SECONDS` | `120` | How long the input folder must be unchanged before a job starts. A hopper fed by another hopper can use less (`30`): its input arrives all at once. |
| `HOPPER_MAX_FILES` | `500` | Files per job, at most. A release folder is never split, so a job may hold more when one folder does. With a `file/` module this is also how much a restart redoes: `1` for long encodes. |
| `HOPPER_PROCESS_TIMEOUT_MINUTES` | `120` | How long a process entry may run before it's stopped (and its tool containers removed). `0` means no limit. |
| `HOPPER_POSTPROCESS_TIMEOUT_SECONDS` | `300` | The same for each postprocess step. `0` means no limit. |
| `HOPPER_FIRST_SCAN` | `now` | What's already in the input folder the very first time the hopper starts: `now` counts it as seen (only what arrives after is processed), `null` counts it as new. Later starts carry on from the database; `hopper reset` changes it afterwards. |
| `HOPPER_SCAN_SECONDS` | `30` | How often the input folder is walked. |
| `HOPPER_STALLED_MINUTES` | `30` | A file that's still being written (see below) and hasn't changed in this long stops holding the folder up. |
| `HOPPER_MAX_ATTEMPTS` | `2` | How many times a job may be started in all when restarts keep cutting it off. A clean stop (`docker stop`) doesn't count. After the last, its files go to unprocessed. |
| `HOPPER_STAGING` | `reflink-or-copy` | How a job gets its own copy of the inputs: `reflink` (refuse to make real copies), `reflink-or-copy` (reflink when the filesystem can, as btrfs does, else copy), `copy`. |
| `HOPPER_TEMP_PATTERNS` | Syncthing's, browsers', torrent clients' | Names of files still being written, separated by spaces. Default: `.syncthing.*.tmp ~syncthing~*.tmp *.part *.partial *.crdownload *.!qB *.!ut`. A folder holding one isn't quiet; the file itself is never processed. |

### Where its own things are, inside the container

Rarely changed: these are the mount points of section 3.

| Variable | Default | Meaning |
|---|---|---|
| `HOPPER_DATA_DIR` | `/data` | The database, job logs, CHANGES files, dry-run reports, requests and the heartbeat. |
| `HOPPER_PROCESS_DIR` | `/process` | The process module: a folder holding `dir/` or `file/` (never both). |
| `HOPPER_POSTPROCESS_DIR` | `/postprocess` | Your postprocess scripts. |
| `HOPPER_LIBRARY_DIR` | `/usr/share/hopper/scripts` | hopper's own library, in the image: `dir/`, `file/`, `postprocess/`. |

### Unknown and old settings

Any other variable starting with `HOPPER_` stops the container with an
error and a "did you mean" hint, so a typo can't be silently ignored. (The
variables of section 5 are the exception: hopper sets them for its scripts,
and a script that runs `hopper` itself mustn't trip over them.) Variables
without the prefix are passed to scripts untouched.

So a variable meant only for compose (the NAS folder the hoppers keep
their data in, say) mustn't start with `HOPPER_` if a service also loads
`.env` with `env_file:`. `.env.example` calls that one `HOPPERS`.

0.2 renamed and removed some settings. The old names are refused with the
new one in the message:

| 0.1 | 0.2 |
|---|---|
| `HOPPER_WATCH_DIR` | `HOPPER_INPUT` |
| `HOPPER_PROCESSED_DIR` | `HOPPER_OUTPUT` |
| `HOPPER_UNPROCESSED_DIR` | `HOPPER_UNPROCESSED` |
| `HOPPER_SCRATCH_DIR` | `HOPPER_WORKSPACE` (now one hopper's: `.hopper/<name>`) |
| `HOPPER_CONFIG` (TOML) | gone: one hopper, set from the environment alone |
| `HOPPER_INSTANCE` | gone: `HOPPER_NAME` |
| `HOPPER_SCRIPTS_DIR` | gone: `HOPPER_PROCESS_DIR` and `HOPPER_POSTPROCESS_DIR` |
| `cleanup` (a library script) | the `cleanup` built-in, same arguments |
| `delete` with outcome words (0.2 drafts) | `delete [globs]`, default `*` |

---

## 2. Starting as root: PUID and PGID

The container starts as root, so `hopper run` can set up what a plain user
can't, and then becomes your user for good. Nothing needs doing on the NAS
first, and compose needs no `user:` or `group_add:`.

| Variable | Default | Meaning |
|---|---|---|
| `PUID` | (none: hopper runs as root, and warns) | The user hopper runs as, and so the owner of everything it makes. On the NAS: `id <user>`. |
| `PGID` | `PUID`'s value | That user's group. |
| `TZ` | UTC | The time zone, for log times and for date-stamping entries (`prefix %Y-%m-%d`). |

What `hopper run` does as root, in order:

1. makes `/input`, `/output`, `/unprocessed` and `/workspace` (the same as
   `hopper links`); something else already at one of those names is left
   alone, and said;
2. makes the data folder if it isn't there, and gives anything in it that
   isn't `PUID:PGID`'s to `PUID:PGID` (a data folder from a hopper that once
   ran as root);
3. becomes `PUID:PGID` for good, with the Docker socket's group added if
   the socket is mounted, so modules can run tool containers (on DSM that
   group is root's, 0); `HOME` becomes `/tmp`;
4. runs the hopper. Everything it starts (entries, steps) runs as that user.

Every other `hopper` command run as root (`docker exec hopper-movies hopper
pause`, the healthcheck) does only step 3 first, so nothing in the data
folder ends up root's. A service started with compose's `user:` key skips
all of this and runs as that user directly, the way 0.1 did; then
`group_add:` is needed again for the socket, and the links aren't made.
`hopper check` says which user it's running as.

---

## 3. Mounts

| Inside the container | From the NAS | Needed | Notes |
|---|---|---|---|
| the share's own path (`/volume2/movies`) | the whole share | always | Once, whole, read-write, **at the same path**: the input, output, unprocessed and workspace folders are all inside it. |
| `/process` | a module: a folder with `dir/` or `file/` (a clone of its repo) | unless `HOPPER_PROCESS` names a library entry | Read-only (`:ro`). |
| `/postprocess` | your postprocess scripts | only for your own | Read-only. Library scripts and built-ins need no mount. |
| `/data` | `.../hopper/<group>/<name>/data` | always | hopper's own: lose it and the hopper starts over. One per hopper. |
| `/var/run/docker.sock` | `/var/run/docker.sock` | only for modules that run tool containers | FileBot, beets, ffmpeg do; `prefix` and `copy` don't. |

Two hoppers can share a share (that's how one feeds another), a module
folder, and `/postprocess`; never a data folder.

**Why the share is mounted once.** The input, output, unprocessed and
workspace folders all go in through one mount, never one mount per folder.
hopper places a file by renaming it and stages a copy by reflinking it,
and Linux refuses both between two mounts, even when the two mounts are
folders on the same disk (`_download` and `sorted` mounted separately, say).
The rename isn't slow or partial; it just fails. hopper checks this: a
hopper whose workspace, output and unprocessed folders aren't in one mount
shows as "unavailable" and starts no jobs. An input folder in a different
mount still works, but every file is copied in full instead of reflinked
(`hopper check` warns).

**Why at its own path.** hopper itself doesn't need this; the tools it
hands paths to do. A module running a tool container gives Docker the job
folder's path (`docker run -v "$HOPPER_JOB_DIR:/scratch/job"`), and Docker
reads that path *on the NAS*, not inside hopper's container. Mounted
elsewhere (`/volume2/movies:/media/movies`), hopper would hand Docker
`/media/movies/.hopper/movies/movies-0017`, which doesn't exist on the NAS.
Docker doesn't complain: it creates an empty folder there and mounts that,
the tool finds nothing to do, and the job ends with every file in
unprocessed and no clear error. The same goes for anything outside hopper
given a path from it: CHANGES files, `why.txt`, `hopper job` and the web UI
all show real NAS paths, ready to paste into a shell or find in File
Station. `hopper check` compares the container's mounts with their sources
(it asks Docker) and fails if a share's path inside differs from its path
outside. `/process`, `/postprocess` and `/data` are the exception: hopper
never hands their paths to anything outside its container.

Never mount the whole `/volume1/docker/hopper` folder: a hopper sees only
its own data folder and the modules it runs.

---

## 4. Arguments

A module's options are its arguments, written after its name in
`HOPPER_PROCESS` or a step of `HOPPER_POSTPROCESS`. hopper puts its own
arguments first:

| Kind | Runs as | |
|---|---|---|
| a `dir/` entry | `ENTRY INPUT OUTPUT [arguments]` | once per job, over the job's whole `input/` |
| a `file/` entry | `ENTRY FILE OUTDIR [arguments]` | once per file, through the library's `each` |
| a postprocess script | `SCRIPT UNPROCESSED OUTPUT CHANGES [arguments]` | once per job, after it's placed |

So one module can serve several hoppers that differ only in arguments:

```yaml
HOPPER_PROCESS: 'filebot TheMovieDB "{ny} {vf}"'                  # movies
HOPPER_PROCESS: 'filebot TheTVDB "{ny}/{n} - {s00e00} - {t}"'     # tv
```

Arguments are written to the job's log, so a secret never goes in one: it
goes in the environment (sections 6 and 7), from `.env`.

A module's settings are its arguments (what this hopper wants done) and
its environment variables (what the module needs to run at all: images,
licenses, CPU limits). Its README lists both.

---

## 5. What hopper sets for scripts

A script gets the container's environment, minus hopper's own `HOPPER_`
settings, plus:

| Variable | Process entries | Postprocess | Meaning |
|---|---|---|---|
| `HOPPER_NAME` | ✓ | ✓ | the hopper's name |
| `HOPPER_JOB` | ✓ | ✓ | the job: `movies-0017` (a dry run: `movies-dry-0003`) |
| `HOPPER_JOB_DIR` | ✓ | | the job folder, as a NAS path: give this to `docker run -v` |
| `HOPPER_LABEL` | ✓ | ✓ | `hopper.job=<id>/<job>`: put it on every container the script starts (`--label "$HOPPER_LABEL"`), so hopper can remove them when a job is stopped, times out or is cut off |
| `HOPPER_CONTAINER` | ✓ | ✓ | a name for a tool container: `hopper-movies-0017` (add a suffix if there are several: `"$HOPPER_CONTAINER-filebot"`) |
| `HOPPER_USER` | ✓ | ✓ | `uid:gid` hopper runs as: give it to `docker run --user`, so what a tool makes is yours |
| `HOPPER_WORKSPACE` | ✓ | ✓ | the workspace, as a NAS path: for what a module keeps between jobs |
| `HOPPER_DRY_RUN` | ✓ | ✓ | `1` in a dry run (nothing will be placed), else `0` |
| `HOPPER_SCRIPT_DIR` | ✓ | ✓ | the folder the script runs from: for an entry, the job's own copy of the module (`.control/dir` in the job folder), so helpers beside it are found even if the module changes mid-job |
| `TMPDIR` | ✓ | | the job's `tmp/`, emptied with the job |
| `HOPPER_RESULT` | | ✓ | `ok` or `failed` |
| `HOPPER_REASON` | | ✓ | why the job failed (empty if it didn't) |
| `EACH_STARTED` | `file/` entries | | when the job's run began, in seconds since the epoch, set by `each`: entries that stamp a time give every file of a job the same one |

The `<id>` in the label is the hopper's own, made once and kept in its
database, so two hoppers named alike in different groups never remove each
other's containers.

A process entry runs with the job folder as its working directory, and may
write two files there:

- `.reasons`: `path<TAB>reason` per line (backslash, tab and newline
  escaped as `\\`, `\t`, `\n`), saying why a file was left; the reason goes
  into `why.txt` and the database. `each` writes it for `file/` entries.
- `.progress`: one line saying how far it has got (`3 of 12: name`), shown
  by `hopper status` and `hopper jobs`.

---

## 6. The library's scripts

Read from the container's environment, so set them in the service's
`environment:`.

| Variable | Read by | Default | Meaning |
|---|---|---|---|
| `GOTIFY_URL`, `GOTIFY_TOKEN` | `gotify`, and hopper's own alerts | (none: alerts only logged) | Gotify's address (`http://gotify.home.lan`) and an application token. |
| `GOTIFY_PRIORITY` | `gotify` | `5` | A failed job is sent at 8. |
| `JELLYFIN_URL`, `JELLYFIN_TOKEN` | `jellyfin` | (required by it) | Jellyfin's address and an API key (Dashboard > API Keys). |
| `WEBHOOK_URL` | `webhook` | (its argument) | Where to POST the job's summary, if not given as the argument. |
| `CLEANUP_PATTERNS` | the `cleanup` built-in | the list in section 1 | Patterns separated by spaces, when the step has no arguments. |
| `BY_DATE_FORMAT` | `by-date` | `%Y/%m` | The folders' `date` format, when the entry has no argument. |
| `ARCHIVE_IMAGE` | `archive` | `alpine:3.20` | The image its `tar` runs in. |

And their arguments:

| Entry or step | Kind | Arguments |
|---|---|---|
| `copy`, `flatten` | `dir/` | `[globs]`: only the files they name are placed (default: all); the rest stay, with the reason |
| `null` | `dir/` | none |
| `by-date` | `dir/` | `[FORMAT] [globs]`: the folders' `date` format (the first argument, if it has a `%`), then globs as for `copy` |
| `archive` | `dir/` | none |
| `prefix`, `suffix` | `file/` | `[--file-date] [TEXT]`: TEXT is a `date` format (default `%Y%m%d-%H%M%S_` / `_%Y%m%d-%H%M%S`); the time is the job's, or with `--file-date` each file's modification time |
| `each` | `dir/` | `ENTRY [arguments]`: hopper puts it in front of `file/` entries itself; you never name it |
| `gotify` | postprocess | `[problems]`: only jobs that failed or left files |
| `jellyfin` | postprocess | none |
| `webhook` | postprocess | `[URL]` |
| `null` | postprocess | none |

---

## 7. The example modules

In `examples/modules`, each a folder you could make a repo of. Mount one
at `/process`; its README has the details.

| Module | Variable | Default | Meaning |
|---|---|---|---|
| `hopper-filebot` | `FILEBOT_LICENSE` | **required** | Your license: the `.psm` file's contents as one line of base64 (`base64 -w0 FileBot_License_P1234567.psm`), or the file's NAS path. Written to `filebot/license.psm` in the workspace, readable only by you. |
| | `FILEBOT_IMAGE` | `rednoah/filebot:latest` | Pin a version you've tested. |
| | `FILEBOT_CPUS` | no limit | `docker run --cpus` for FileBot. |
| | arguments | | `DATABASE FORMAT`, both required: `TheMovieDB "{ny} {vf}"` |
| `hopper-beets` | `_beets.yaml` | the owner's, in the module | Your beets config: plugins, paths, match thresholds, plugin settings. hopper's own needs (output folder, a throwaway library and log, a quiet moving import) win over it; everything else stands. |
| | `BEETS_IMAGE` | `lscr.io/linuxserver/beets:latest` | |
| | `BEETS_PLUGINS` | your config's plugins, else `musicbrainz chroma` | Instead of the config's plugins line. `musicbrainz` is added if missing: since beets 2 it's a plugin. |
| | `BEETS_PATH` | `$albumartist - $album - $disc-$track - $title` | The name under the output folder, when your config has no paths. |
| | `BEETS_CONFIG` | `_beets.yaml` beside the entry | Another beets config of yours, as hopper sees it. |
| `hopper-wrtag` | `WRTAG_IMAGE` | `sentriz/wrtag:latest` | |
| `hopper-ebooks` | `EBOOK_TOOLS_IMAGE` | `ghcr.io/yeroc03/ebook-tools:latest` | Also used by its `calibre-add` postprocess script. |
| | `ISBN_METADATA_FETCH_ORDER` | `Amazon.com,Google` | |
| | `ORGANIZE_WITHOUT_ISBN_SOURCES` | `Amazon.com,Google` | |
| | `CALIBRE_LIBRARY` | `_calibre` beside the output | For `calibre-add` (mount the module's `postprocess/` at `/postprocess`). |
| `hopper-ffmpeg` | `FFMPEG_IMAGE` | `lscr.io/linuxserver/ffmpeg:latest` | Needs an ffmpeg built with the encoder you name. |
| | `FFMPEG_CPUS` | no limit | `docker run --cpus` for ffmpeg. |
| | `FFMPEG_EXTENSIONS` | common video extensions | Which files are videos; others are left (they go to unprocessed). |
| | arguments | AV1 (SVT-AV1, CRF 32, preset 6), audio and subtitles copied | `[--ext EXT] [ffmpeg output options]`: the result's extension (default `mkv`) and the options for it |

---

## 8. Compose keys

Docker's own settings, not hopper's, but a hopper expects them:

| Key | Value | Why |
|---|---|---|
| `restart` | `unless-stopped` | a hopper is a service |
| `init` | `true` | passes Docker's stop signal to hopper and reaps finished scripts |
| `stop_grace_period` | `30s` | time to stop a running job cleanly, so the stop isn't counted as an attempt |
| `container_name` | `hopper-<name>` | so `docker exec hopper-movies hopper status` reads naturally |
| `cpus`, `mem_limit` | as you like | limits for hopper and its scripts; tool containers have their own (`FILEBOT_CPUS`, `FFMPEG_CPUS`) |

---

## 9. At run time: requests

Changed while the hopper runs, without recreating it, with the `hopper`
command inside the container (`docker exec hopper-movies hopper pause`) and
later the web UI. They're kept in the database, so they last across
restarts.

| Command | Does |
|---|---|
| `pause`, `resume` | start no new jobs / start them again (a running job carries on) |
| `stop [JOB]` | stop the running job (or cancel a queued dry run); its files go to unprocessed |
| `retry JOB` | put a job's leftovers through again: a leftover whose original is still in the input folder is queued from it; one whose original has gone (`delete`, Syncthing) is put back where it arrived; one whose name a new file has taken since stays put |
| `post JOB` | run a job's postprocess steps again |
| `reset now\|null` | count what's in the input folder now as seen (`now`) or as new (`null`) |
| `dry-run [--source DIR] [--process "ENTRY ARGS"] [--limit N] [--wait]` | run an entry over a folder (default: the input folder) and report what it would do, placing nothing; `--process` tries a different entry or arguments |

Each waits for the hopper's answer unless given `--no-wait`.

---

## 10. The `hopper` command

| Option | Default | Meaning |
|---|---|---|
| `--data DIR` | `HOPPER_DATA_DIR`, else `/data` | the data folder to read: run `hopper` on the NAS against `.../movies/data` without a container |
| `--json` | | on reading commands: print JSON (what the web UI reads) |

Reading commands: `status`, `jobs [--dry] [--limit N] [--before ID]`,
`dry-runs`, `job JOB`, `log JOB [--tail N]`, `waiting`,
`unprocessed [--limit N]`, `history [--job JOB] [--limit N] [--before ID]`,
`scripts`, `report JOB`, `check`, `health [--max-age SECONDS]`, `version`.
A job is named in full (`movies-0017`) or by number (`17`, `dry-3`).

The container's own: `run` (the manager; the default command) and
`links [--root DIR]` (section 2).
