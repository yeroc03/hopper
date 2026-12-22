# Parameters

Everything a hopper can be told, and where you tell it. A hopper is made
by writing one compose service; nearly everything below is set there.

| Where | What goes there | Section |
|---|---|---|
| the service's `environment:` | hopper's own settings (`HOPPER_...`) | [1](#1-hoppers-settings) |
| the service's `environment:` | `PUID`, `PGID`: the user hopper runs as | [2](#2-starting-as-root-puid-and-pgid) |
| the service's `volumes:` | the share, `/data`, Docker's socket, folders of code you're working on | [3](#3-mounts) |
| arguments in `HOPPER_PROCESS` and `HOPPER_POSTPROCESS` | a processor's or step's options for this hopper | [4](#4-arguments) |
| set by hopper, read by scripts | the job a script is working on | [5](#5-what-hopper-sets-for-scripts) |
| the service's `environment:` | where messages go (`APPRISE_URLS`), and settings of what ships with hopper (`CLEANUP_PATTERNS` ...) | [6](#6-what-ships-with-hopper) |
| the service's `environment:` | settings of the owner's processors (`FILEBOT_LICENSE` ...) | [7](#7-the-owners-processors) |
| other compose keys | restart, stopping, CPU and memory limits | [8](#8-compose-keys) |
| requests, from the CLI or the web UI | start, pause, stop, retry, revert, reset, dry runs | [9](#9-at-run-time-requests) |
| the `hopper` command | which data folder to read, output as JSON | [10](#10-the-hopper-command) |
| the web UI's service | its own image, `PUID`, the group's folder, its options | [11](#11-the-web-ui) |

Secrets (tokens, the FileBot license) go in a `.env` file beside
`compose.yaml` and reach the service through `${...}`; `.env` is never
committed. Values from `.env` reach a container only where the compose
file names them, so a variable used only by compose (a folder on the NAS,
say) never needs a `HOPPER_` prefix, and must not have one: see the note
under [section 1](#unknown-settings).

[builtins.md](builtins.md) describes what ships with hopper (`move`,
`delete`, `cleanup`, `clash`, `notify` ...), [notifications.md](notifications.md)
where a hopper's messages go, and [examples.md](examples.md) puts it all
together.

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
| `HOPPER_OUTPUT` | `processed` | `/output` | Where finished files go. Never overwritten: a taken name is a duplicate (same bytes) or a clash (goes to unprocessed, or under another name with the [`clash`](builtins.md#clash) step). |
| `HOPPER_UNPROCESSED` | `_unprocessed` | `/unprocessed` | Where what a job couldn't place goes, raw, in a folder per job (`_unprocessed/movies-0017`), with a `why.txt`. |
| `HOPPER_WORKSPACE` | `.hopper/<name>` | `/workspace` | Job folders while they run, the lock, and anything a processor keeps between jobs (FileBot's cache and license). |

The last three may be relative: they then sit **beside the input folder**,
in its parent. With `HOPPER_INPUT=/volume2/movies/_download` and
`HOPPER_OUTPUT=sorted`, the output is `/volume2/movies/sorted`. A hopper fed
from a stack's own folder, `/volume2/movies/.hopperstack/media/movies`
([stack](stack.md#the-folders-between-hoppers)), has them beside
`.hopperstack`: the same places.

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
| `HOPPER_PROCESS` | `move` | The processor, by its source, then its arguments: `${PROCESSORS}/filebot.git@v1.0 TheMovieDB "{ny} {vf}"`, `copy *.mkv`, `/volume1/docker/hopper/dev/tv TheTVDB`. The first word is hopper's own `move` (also `copy`, `cp`, `mv`, `rename`; `all` is `move *`, which places every file as it arrived; `none` is `move ""`, which places nothing, so every file is kept raw in the unprocessed folder), a repository's address and `@` a tag, branch or commit, which hopper clones, or the path of a folder mounted at its own path ([scripts.md](scripts.md#where-code-comes-from-sources)). Unset, every file is placed as it arrived. One command: new lines in it are only spaces, so a long one can be laid out on lines. |
| `HOPPER_POSTPROCESS` | no steps | The steps after each job, in order, separated by `;` or new lines, each by its source with its arguments: `cleanup *.nfo; ${POSTPROCESSORS}/print.git@v1; delete`. A bare word is one of hopper's own steps (`delete`, `cleanup`, `clash`, `notify`), an address a repository, a path a folder: the executable `postprocess` at its top runs. `none`, alone, is no steps. |
| `HOPPER_GIT_TOKEN` | (none) | A read-only token for private repositories, the token itself: put it in the stack's env file with the group's other secrets. Every hopper of the group gets it; only one with a repository uses it, so it's never an error elsewhere. A secret, not a setting: it's not in the hopper's config snapshot, `hopper check` or the web UI, and scripts don't get it. Sent as an HTTP header, never in the address. |
| `HOPPER_GIT_TOKEN_FILE` | (none) | Or a file holding the token (a compose secret: `/run/secrets/gitea_ro`). Not with `HOPPER_GIT_TOKEN`. |

Both are written as in a shell: spaces separate a script's arguments,
quotes keep spaces inside one, `;` separates steps. `notify cleanup` is
the notify script with the argument "cleanup"; `notify; cleanup` is two
steps (`hopper check` warns about the first). In compose, a YAML block
reads well:

```yaml
HOPPER_PROCESS: >-
  move
  *.jpg *.jpeg  pic/{parent}/{name}
  *.txt *.md    text/{parent}/{name}
HOPPER_POSTPROCESS: |
  cleanup *.nfo Sample/**
  notify problems
  delete
```

Two YAML traps: a bare `null` is YAML's null, which compose turns into
"unset"; and compose reads `$` as its own variable (write `$$` for a `$`,
and `${PROCESSORS}` for where the stack's processors are).

What each of hopper's own does, with its arguments and settings, is in
[builtins.md](builtins.md). In short:

| Name | In | Does |
|---|---|---|
| `move`, `copy`, `cp`, `mv`, `rename` | process | each file where a template says, chosen by globs: `copy *.mkv`, `move *.jpg "{mtime:%Y/%m}/{name}"` |
| `all` | process | `move *`: every file placed, as it arrived |
| `none` | either | process: `move ""`, every file kept raw; postprocess: no steps |
| `delete [globs]` | postprocess | removes this job's originals from the input folder (default: all) |
| `cleanup [globs]` | postprocess | throws away this job's matching leftovers (default: the junk list) |
| `notify` | postprocess | a message |

`delete` and `cleanup` together are the one combination that removes
files for good (a junk leftover's original and its only copy): asked for,
recorded, and mentioned by `hopper check`. Their names are hopper's: a step
from a repository or a file can't be called by one of them.

### When, and how much

| Variable | Default | Meaning |
|---|---|---|
| `HOPPER_QUIET_SECONDS` | `120` | How long the input folder must be unchanged before a job starts. A hopper fed by another hopper can use less (`30`): its input arrives all at once. |
| `HOPPER_MAX_FILES` | `500` | Files per job, at most. A release folder is never split, so a job may hold more when one folder does. With a processor that works a file at a time (`each_file`) this is also how much a restart redoes: `1` for long encodes. |
| `HOPPER_PROCESS_TIMEOUT_MINUTES` | `120` | How long the processor may run before it's stopped (and its tool containers removed). `0` means no limit. |
| `HOPPER_POSTPROCESS_TIMEOUT_SECONDS` | `300` | The same for each postprocess step. `0` means no limit. |
| `HOPPER_FIRST_SCAN` | `now` | What's already in the input folder the very first time the hopper starts: `now` counts it as seen (only what arrives after is processed), `all` counts it as new. Later starts carry on from the database; `hopper reset now\|all` changes it afterwards. |
| `HOPPER_SCAN_SECONDS` | `30` | How often the input folder is walked. |
| `HOPPER_STALLED_MINUTES` | `30` | A file that's still being written (see below) and hasn't changed in this long stops holding the folder up. |
| `HOPPER_MAX_ATTEMPTS` | `2` | How many times a job may be started in all when restarts keep cutting it off. A clean stop (`docker stop`) doesn't count. After the last, its files go to unprocessed. |
| `HOPPER_STAGING` | `reflink-or-copy` | How a job gets its own copy of the inputs: `reflink` (refuse to make real copies), `reflink-or-copy` (reflink when the filesystem can, as btrfs does, else copy), `copy`. |
| `HOPPER_TEMP_PATTERNS` | Syncthing's, browsers', torrent clients' | Names of files still being written, separated by spaces. Default: `.syncthing.*.tmp ~syncthing~*.tmp *.part *.partial *.crdownload *.!qB *.!ut`. A folder holding one isn't quiet; the file itself is never processed. |
| `HOPPER_HASH` | `lazy` | When files are hashed ([below](#hashing)): `greedy`, each one as it arrives; `lazy`, only when hopper reads a whole file anyway; `none`, never. |

### Hashing

hopper finds out whether a file is a duplicate by comparing it, byte for byte, with the
one that has its name in the output folder. For two 50 GB files that's 100 GB of
reading, while the job waits. A sha256 of each, kept from the last time it was read, makes
it none.

| `HOPPER_HASH` | A file is hashed | Good for |
|---|---|---|
| `greedy` | as it arrives, in the time hopper spends waiting: for the folder to be quiet, or for the processor | the first hopper after Syncthing, where files trickle in; a hopper whose files often come round again |
| `lazy` | whenever hopper has to read all of it anyway: a real copy into a job, a comparison | a library: most files are new, so hashing them all would cost more than it saves |
| `none` | never | a filesystem or a disk you want left alone |

- **No job waits for a hash.** One that isn't ready yet is only a comparison done the
  slow way.
- **The hash goes with the file**, in an extended attribute of the placed file
  (`user.hopper.sha256`, which `getfattr -d` shows), so the next hopper in a chain, or the
  same one next year, needn't read it again. It's never written on the originals in the
  input folder. Along with it are the file's size, its modification time and a
  hash of its first and last MiB: if any of them no longer fits, the file has changed, and the
  hash is ignored.
- `reset all` on a big folder with `greedy` reads all of it.

### Where its own things are, inside the container

Rarely changed: these are the mount points of section 3.

| Variable | Default | Meaning |
|---|---|---|
| `HOPPER_DATA_DIR` | `/data` | The database, job logs, CHANGES files, dry-run reports, requests and the heartbeat; the code setup puts in place (`process`, `postprocess/`) and hopper's clones of repositories (`sources/`). |
| `HOPPER_CONFIG_DIR` | `/config` | Where the hopper's `config.json` is, if it's given one ([a file instead of variables](#a-file-instead-of-variables)). |
| `HOPPER_LIBRARY_DIR` | `/usr/share/hopper` | hopper's own code, in the image: `processors/move` and `postprocessors/`. Scripts get it too, to use `move` themselves. |

### A file instead of variables

Everything above can come from a file: a [stack as JSON](stack.md) with this
hopper in it, at `/config/config.json`. Mount a folder that holds it:

```yaml
    volumes:
      - /volume2/movies:/volume2/movies
      - /volume1/docker/hopper/media/movies/data:/data
      - /volume1/docker/hopper/media/movies/config:/config:ro      # config.json is in here
    env_file: stack.env                                            # the secrets it names
```

- **The file is read once, when the container starts.** Mount the folder, not the file: an
  editor saves a new file under the old name, and a mounted file would go on being the old
  one.
- **A whole stack's file will do.** With several hoppers in it, `HOPPER_NAME` says which of
  them this is.
- **A variable wins over the file**, any variable, and the hopper's history says so
  (`HOPPER_QUIET_SECONDS is 60 in the environment, over the file's 300`). A blank one doesn't
  count.
- **Secrets stay out of it.** `"FILEBOT_LICENSE": "${FILEBOT_LICENSE}"` in the file's
  `environment` is filled in from the container's own variables, which is what the `env_file` is
  for. One that nobody fills in is left unset, and said so, there and by `hopper check`.
- `PUID`, `PGID` and `TZ` can be in the file's `environment` too.

**What it runs with now** is always in its data folder, `data/config.json`, in the same form,
whether it was given a file or not. A secret is there only by its name. Without a file, so
is nothing else that isn't one of hopper's settings, since a hopper can't tell which of its
variables are secrets.

### Unknown settings

Any other variable starting with `HOPPER_` stops the container with an
error and a "did you mean" hint, so a typo can't be silently ignored. (The
variables of section 5 are the exception: hopper sets them for its scripts,
and a script that runs `hopper` itself mustn't trip over them.) Variables
without the prefix are passed to scripts untouched.

So a variable meant only for compose (the NAS folder the hoppers keep
their data in, say) mustn't start with `HOPPER_` if a service also loads
`.env` with `env_file:`. `.env.example` calls that one `HOPPERS`, and the
images' tag `IMAGE_TAG`. Settings that older versions had and this one
doesn't are in the [changelog](../CHANGELOG.md).

---

## 2. Starting as root: PUID and PGID

The container starts as root, so `hopper run` can set up what a plain user
can't, and then becomes your user for good. Nothing needs doing on the NAS
first, and compose needs no `user:` or `group_add:`.

| Variable | Default | Meaning |
|---|---|---|
| `PUID` | (none: hopper runs as root, and warns) | The user hopper runs as, and so the owner of everything it makes. On the NAS: `id <user>`. |
| `PGID` | `PUID`'s value | That user's group. |
| `TZ` | UTC | The time zone, for log times and for dates in names (`{date:%Y-%m-%d}`, `{mtime}`). |

What `hopper run` does as root, in order:

1. makes `/input`, `/output`, `/unprocessed` and `/workspace` (the same as
   `hopper links`), and `/process` and `/postprocess`, linked to where setup
   puts the code; something else already at one of those names is left
   alone, and said;
2. makes the data folder if it isn't there, and gives anything in it that
   isn't `PUID:PGID`'s to `PUID:PGID` (a data folder from a hopper that once
   ran as root);
3. becomes `PUID:PGID` for good, with the Docker socket's group added if
   the socket is mounted, so processors can run tool containers (on DSM that
   group is root's, 0); `HOME` becomes `/tmp`;
4. runs the hopper. Everything it starts (the processor, steps) runs as that user.

Every other `hopper` command run as root (`docker exec hopper-movies hopper
pause`, the healthcheck) does only step 3 first, so nothing in the data
folder ends up root's. A service started with compose's `user:` key skips
all of this and runs as that user directly; then it needs `group_add:` with
the socket's group, and the links aren't made.
`hopper check` says which user it's running as.

---

## 3. Mounts

| Inside the container | From the NAS | Needed | Notes |
|---|---|---|---|
| the share's own path (`/volume2/movies`) | the whole share | always | Once, whole, read-write, **at the same path**: the input, output, unprocessed and workspace folders are all inside it. |
| `/data` | `.../hopper/<group>/<name>/data` | always | hopper's own: the database, logs, requests, its clones of repositories and the code setup puts in place. Lose it and the hopper starts over. One per hopper. |
| a folder of code, at its own path | a processor's or a postprocessor's folder that you're working on | only when `HOPPER_PROCESS` or a step names a path | Read-only (`:ro`). A repository needs no mount: hopper clones it into `/data`. |
| `/var/run/docker.sock` | `/var/run/docker.sock` | only for processors that run tool containers (`[needs] docker = true` in their `hopper.toml`) | filebot, beets, wrtag, ebooks, ffmpeg and archive do; `move` doesn't. |

The smallest working hopper needs two mounts, the share and `/data`:

```yaml
  inbox:
    image: hopper:latest
    environment:
      PUID: "1026"
      PGID: "100"
      HOPPER_NAME: inbox
      HOPPER_INPUT: /volume1/shared/_inbox
      HOPPER_PROCESS: copy
    volumes:
      - /volume1/shared:/volume1/shared                       # the share, once, at its own path
      - /volume1/docker/hopper/home/inbox/data:/data          # this hopper's own
```

A processor with tool containers adds the socket; a folder you're working
on adds itself, at its own path:

```yaml
    environment:
      HOPPER_PROCESS: /volume1/docker/hopper/dev/filebot TheMovieDB "{ny} {vf}"
    volumes:
      - /volume2/movies:/volume2/movies
      - /volume1/docker/hopper/media/movies/data:/data
      - /volume1/docker/hopper/dev/filebot:/volume1/docker/hopper/dev/filebot:ro
      - /var/run/docker.sock:/var/run/docker.sock
```

Two hoppers can share a share (that's how one feeds another) and a folder
of code; never a data folder.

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
hands paths to do. A processor running a tool container gives Docker the job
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
outside. `/data` is the exception: hopper never hands its path to anything
outside its container.

Never mount the whole `/volume1/docker/hopper` folder: a hopper sees only
its own data folder and the code it runs.

---

## 4. Arguments

A processor's or a step's options are its arguments, written after its
source in `HOPPER_PROCESS` or a step of `HOPPER_POSTPROCESS`. hopper puts
its own arguments first:

| Kind | Runs as | |
|---|---|---|
| the processor | `process INPUT OUTPUT [arguments]` | once per job, over the job's whole `input/` (hopper's `move` the same) |
| a script given to `each_file` | `SCRIPT FILE OUTDIR [arguments]` | once per file, by the processor's `process` |
| a postprocessor | `postprocess UNPROCESSED OUTPUT CHANGES [arguments]` | once per job, after it's placed |
| one of hopper's own steps | (hopper itself) | `delete`, `cleanup`: globs |

So one processor can serve several hoppers that differ only in arguments:

```yaml
HOPPER_PROCESS: ${PROCESSORS}/filebot.git@v1.0 TheMovieDB "{ny} {vf}"          # movies
HOPPER_PROCESS: ${PROCESSORS}/filebot.git@v1.0 TheTVDB "{ny}/{n} - {s00e00} - {t}"   # tv
```

Arguments are written to the job's log, so a secret never goes in one: it
goes in the environment (sections 6 and 7), from `.env`.

A processor's settings are its arguments (what this hopper wants done) and
its environment variables (what it needs to run at all: images, licenses,
CPU limits). Its README lists both, and its `hopper.toml` the arguments.

---

## 5. What hopper sets for scripts

A script gets the container's environment, minus hopper's own `HOPPER_`
settings, plus:

| Variable | Process | Postprocess | Meaning |
|---|---|---|---|
| `HOPPER_ENABLED` | ✓ | ✓ | `1`: the script is running under hopper (by hand it isn't set, and a processor's `_hopper.sh` reads its `test.sh` instead) |
| `HOPPER_NAME` | ✓ | ✓ | the hopper's name |
| `HOPPER_JOB` | ✓ | ✓ | the job: `movies-0017` (a dry run: `movies-dry-0003`) |
| `HOPPER_JOB_DIR` | ✓ | | the job folder, as a NAS path: give this to `docker run -v` |
| `HOPPER_LABEL` | ✓ | ✓ | `hopper.job=<id>/<job>`: put it on every container the script starts (`--label "$HOPPER_LABEL"`), so hopper can remove them when a job is stopped, times out or is cut off |
| `HOPPER_CONTAINER` | ✓ | ✓ | a name for a tool container: `hopper-movies-0017` (add a suffix if there are several: `"$HOPPER_CONTAINER-filebot"`) |
| `HOPPER_USER` | ✓ | ✓ | `uid:gid` hopper runs as: give it to `docker run --user`, so what a tool makes is yours |
| `HOPPER_WORKSPACE` | ✓ | ✓ | the workspace, as a NAS path: for what a processor keeps between jobs |
| `HOPPER_LIBRARY_DIR` | ✓ | ✓ | hopper's library, so a processor can use `move` itself: `"$HOPPER_LIBRARY_DIR/processors/move/process" "$input" "$output" "{parent}/{name}"` |
| `HOPPER_DRY_RUN` | ✓ | ✓ | `1` in a dry run (nothing will be placed), else `0` |
| `HOPPER_SCRIPT_DIR` | ✓ | ✓ | the folder the script runs from: for a processor, the job's own copy of it (`.control/processor` in the job folder), so helpers beside it are found even if the processor changes mid-job |
| `TMPDIR` | ✓ | | the job's `tmp/`, emptied with the job |
| `HOPPER_RESULT` | | ✓ | `ok` or `failed` |
| `HOPPER_REASON` | | ✓ | why the job failed (empty if it didn't) |
| `EACH_STARTED` | scripts run by `each_file` | | when the job's run began, in seconds since the epoch: scripts that stamp a time give every file of a job the same one (set by `each_file`, not hopper) |

**By hand.** A `process` that sources the template's `_hopper.sh` (every
one of the owner's processors does) runs without hopper too: when
`HOPPER_ENABLED` isn't 1, `_hopper.sh` sources the processor's `test.sh`
(beside it), which sets `HOPPER_USER`, `HOPPER_LABEL`, `HOPPER_CONTAINER`,
`HOPPER_WORKSPACE` and the processor's own settings to stand-ins, and takes
the job folder to be the one both arguments are in. [scripts.md](scripts.md#testing-a-processor-by-hand)
shows how.

The `<id>` in the label is the hopper's own, made once and kept in its
database, so two hoppers named alike in different groups never remove each
other's containers.

The processor runs with the job folder as its working directory, and may
write two files there:

- `.reasons`: `path<TAB>reason` per line (backslash, tab and newline
  escaped as `\\`, `\t`, `\n`), saying why a file was left; the reason goes
  into `why.txt` and the database. `each_file` writes it for its scripts.
- `.progress`: one line saying how far it has got (`3 of 12: name`), shown
  by `hopper status` and `hopper jobs`.

---

## 6. What ships with hopper

Read from the container's environment, so set them in the service's
`environment:`. [builtins.md](builtins.md) describes each script and step.

| Variable | Read by | Default | Meaning |
|---|---|---|---|
| `APPRISE_URLS` | every message: hopper's own alerts, `notify`, `hopper notify`, a processor's `notify` | (none: alerts only logged, nothing sent) | One or more [Apprise URLs](https://appriseit.com/services/), separated by spaces, commas or new lines: `gotify://gotify.home.lan/${GOTIFY_TOKEN}`. Secrets come from `.env`; never put one in a `HOPPER_` setting, which the web UI shows. See [notifications.md](notifications.md). |
| `APPRISE_URGENT_URLS` | every failure: a failed job's `notify`, an alert that's an error, `hopper notify --type failure` | (none: failures go to `APPRISE_URLS`) | Where failures go instead of `APPRISE_URLS`, in the same form: the same places at a higher priority (`gotify://gotify.home.lan/${GOTIFY_TOKEN}?priority=high`), or others. See [notifications.md](notifications.md#failures-somewhere-louder). |
| `APPRISE_STORAGE_PATH` | Apprise | (none: it keeps nothing) | A folder for Apprise's cache, which a few services use to stay logged in: `/data/apprise`. |
| `CLEANUP_PATTERNS` | the `cleanup` built-in | `*.nfo *.sfv *.srr *.url *.lnk *.exe *.md5 *.par2 Thumbs.db .DS_Store *sample.* *sample/**` | Globs separated by spaces, when the step is given none. |

And their arguments:

| Name | Kind | Arguments |
|---|---|---|
| `move`, `copy`, `cp`, `mv`, `rename` | processor | `[GLOB...] [TEMPLATE] [GLOB... TEMPLATE]...`: rules, the files then where they go; each file goes to the first whose globs name it ([builtins.md](builtins.md#move-copy-rename)) |
| `all` | processor | none |
| `none` | either | none, and alone |
| `delete` | step, built in | `[GLOB...]`, default `*` |
| `cleanup` | step, built in | `[GLOB...]`, default `CLEANUP_PATTERNS`, else the junk list |
| `notify` | step | `[problems]`: only jobs that failed or left files |

---

## 7. The owner's processors

Each is a repository of its own (in Gitea's `hopper-processor` and
`hopper-postprocessor`, and on GitHub as `hopper-NAME`); its README lists
its environment variables and arguments, its `hopper.toml` what it is, and
its `test.sh` the stand-ins for running it by hand.

| Name | Does | Reads |
|---|---|---|
| `filebot` | movies and TV, named by FileBot | `FILEBOT_LICENSE` (required), `FILEBOT_IMAGE`, `FILEBOT_CPUS`, `FILEBOT_ID_MARKER`; arguments `DATABASE FORMAT [FILEBOT ARGUMENTS...]` |
| `beets` | music, matched and tagged by beets | `BEETS_IMAGE`, `BEETS_PLUGINS`, `BEETS_PATH`, `BEETS_CONFIG` |
| `wrtag` | music, stricter | `WRTAG_IMAGE` |
| `ebooks` | books, by ebook-tools | `EBOOK_TOOLS_IMAGE`, `ISBN_METADATA_FETCH_ORDER`, `ORGANIZE_WITHOUT_ISBN_SOURCES` |
| `ffmpeg` | re-encoding, a file at a time (consumes) | `FFMPEG_IMAGE`, `FFMPEG_CPUS`, `FFMPEG_EXTENSIONS`; arguments `[--ext EXT] [ffmpeg output options]` |
| `archive` | a `.tar.gz` per arrival (consumes) | `ARCHIVE_IMAGE` |
| `calibre-add` (a step) | books into a Calibre library | `EBOOK_TOOLS_IMAGE`, `CALIBRE_LIBRARY` |

---

## 8. Compose keys

Docker's own settings, not hopper's, but a hopper expects them:

| Key | Value | Why |
|---|---|---|
| `restart` | `unless-stopped` | a hopper is a service |
| `init` | `true` | passes Docker's stop signal to hopper and reaps finished scripts |
| `stop_grace_period` | `30s` | time to stop a running job cleanly, so the stop isn't counted as an attempt |
| `container_name` | `hopper-<name>` (hopper-yard writes `hopper-<stack>-<name>`) | so `docker exec hopper-movies hopper status` reads naturally |
| `cpus`, `mem_limit` | as you like | limits for hopper and its scripts; tool containers have their own (`FILEBOT_CPUS`, `FFMPEG_CPUS`) |

---

## 9. At run time: requests

Changed while the hopper runs, without recreating it, with the `hopper`
command inside the container (`docker exec hopper-movies hopper pause`) or
the [web UI](https://github.com/yeroc03/hopper-stack/blob/main/docs/web.md). They're kept in the database, so they last across
restarts.

| Command | Does |
|---|---|
| `start` | start the next job now with what's waiting, without waiting for a quiet folder (even when paused) |
| `pause`, `resume` | start no new jobs / start them again (a running job carries on) |
| `stop [JOB]` | stop the running job (or cancel a queued dry run); its files go to unprocessed |
| `retry JOB` | put a job's leftovers through again: a leftover whose original is still in the input folder is queued from it; one whose original has gone (`delete`, Syncthing) is put back where it arrived; one whose name a new file has taken since stays put |
| `revert JOB [PATH...] [--extra PATH] [--check]` | take what a job placed back out of the output folder, raw, into its unprocessed folder: all of it, or the inputs named (their paths where they arrived) and the files its processor made (`--extra`, their paths in `output/`); `--check` says what would happen. Then `retry JOB` sends them through again |
| `post JOB` | run a job's postprocess steps again |
| `reset now\|all` | count what's in the input folder now as seen (`now`) or as new (`all`) |
| `dry-run [--source DIR] [--process "WHAT ARGS"] [--limit N] [--wait]` | run the process over a folder (default: the input folder) and report what it would do, placing nothing; `--process` tries the hopper's processor, by its name, with other arguments (`'filebot TheTVDB "{n}"'`), or hopper's `move` (`'copy *.mkv'`) |

Each waits for the hopper's answer unless given `--no-wait`.

---

## 10. The `hopper` command

| Option | Default | Meaning |
|---|---|---|
| `--data DIR` | `HOPPER_DATA_DIR`, else `/data` | the data folder to read: run `hopper` on the NAS against `.../movies/data` without a container |
| `--json` | | on reading commands: print JSON (what the web UI reads) |

Reading commands: `status`, `jobs [--dry] [--limit N] [--before ID]`,
`job JOB`, `log JOB [--tail N]`, `waiting`,
`unprocessed [--limit N]`, `history [--job JOB] [--limit N] [--before ID]`,
`scripts`, `report JOB`, `check`, `health [--max-age SECONDS]`, `version`.
A job is named in full (`movies-0017`) or by number (`17`, `dry-3`).

Sending: `notify [--type info|success|warning|failure] [--urls NAME] TITLE [BODY]`, a
message to the places in `APPRISE_URLS` (a failure to `APPRISE_URGENT_URLS`
when it's set; with `--urls`, the URLs in the variable `NAME`; `BODY` `-` reads standard input;
[notifications.md](notifications.md#hopper-notify)).

The container's own: `run` (the manager; the default command) and
`links [--root DIR]` (section 2). The web UI is another image's command
(section 11).

---

## 11. The web UI

The group's web UI is its own image, `hopper-stack`, from its own repository
([web](https://github.com/yeroc03/hopper-stack/blob/main/docs/web.md) has the whole service).

| Where | What | |
|---|---|---|
| `image:` | `hopper-stack:<its tag>` | built from [hopper-stack](https://github.com/yeroc03/hopper-stack) (`docker compose -f build.yaml build` there). It reads its own database schema: take up a new one with the hopper that brings it |
| `environment:` | `PUID`, `PGID` | required: the hoppers' user, so its requests are theirs. It won't serve as root |
| `volumes:` | the group's folder, at the path it has on the NAS | `${HOPPERS}/media:${HOPPERS}/media`: each hopper's data folder is `<name>/data` inside. The same path in and out means the paths the page shows (and copies) are the NAS's |
| `ports:` | `"8380:8380"` | another port outside: `"9000:8380"`; the port inside stays 8380 (the healthcheck asks it) |
| `command:` | `["--root", "${HOPPERS}/media"]` | where the group's folder is mounted; its name names the group, so the page is titled "hopper (media)" (at the default `/hoppers`, just "hopper"). Add `"--read-only"` to look and never change anything; `--port`, `--bind` as in [web](https://github.com/yeroc03/hopper-stack/blob/main/docs/web.md) |
| `read_only`, `tmpfs`, `cap_drop`, `cap_add`, `security_opt` | as in `compose.yaml` | it writes nothing in its own container, and needs only `SETUID` and `SETGID`, once |

It needs no Docker socket, no share and no processor.
