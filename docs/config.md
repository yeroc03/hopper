# Settings

A hopper container is set up with environment variables, a TOML file, or
both. Environment variables are enough for most containers, and they're
what makes a hopper easy to set up from a compose file or Portainer.

## One pipeline, from the environment

| Variable | Default | Meaning |
|---|---|---|
| `HOPPER_NAME` | (required) | the pipeline's name: lower case, digits, `-`, `_` |
| `HOPPER_WATCH_DIR` | (required) | the folder to watch, as an absolute path |
| `HOPPER_PROCESSED_DIR` | `processed` | where finished files go |
| `HOPPER_UNPROCESSED_DIR` | `_unprocessed` | where leftovers go, in `job-NNNN` folders |
| `HOPPER_SCRATCH_DIR` | `.hopper` | job folders and the lock |
| `HOPPER_PROCESS` | found by name | the process script, and any arguments: `suffix _%Y%m%d` (see [scripts](scripts.md)) |
| `HOPPER_POSTPROCESS` | every script in `postprocess/` | scripts separated by `;` (or new lines), each with any arguments: `cleanup "*.nfo"; gotify`; or `none` |
| `HOPPER_QUIET_SECONDS` | `120` | how long the watch folder must be unchanged before a job starts |
| `HOPPER_MAX_FILES` | `500` | files per job at most (a release folder is never split) |
| `HOPPER_PROCESS_TIMEOUT_MINUTES` | `120` | `0` means no limit |
| `HOPPER_POSTPROCESS_TIMEOUT_SECONDS` | `300` | per postprocess script; `0` means no limit |
| `HOPPER_FIRST_SCAN` | `now` | what's already in the folder the first time: `now` counts it as seen, `null` processes it |

Script settings are written as in a shell: spaces separate a script's
arguments, quotes keep spaces inside one, and `;` separates scripts. So
`cleanup gotify` is the cleanup script with the argument "gotify";
`cleanup; gotify` is two scripts. In compose, a list reads well as a block:

```yaml
HOPPER_POSTPROCESS: |
  cleanup "*.nfo" "*sample.*"
  gotify problems
  jellyfin
```

A relative folder sits **beside the watch folder**, in the same share:
with `HOPPER_WATCH_DIR=/volume2/movies/_download` and
`HOPPER_PROCESSED_DIR=sorted`, the library is `/volume2/movies/sorted`.

## The container's own settings

| Variable | Default | Meaning |
|---|---|---|
| `HOPPER_INSTANCE` | the pipeline's name, if there's one | this hopper's name in labels, alerts and the web UI |
| `HOPPER_DATA_DIR` | `/data` | database, logs, requests, dry-run reports |
| `HOPPER_SCRIPTS_DIR` | `/scripts` | your scripts: `process/` and `postprocess/` |
| `HOPPER_LIBRARY_DIR` | `/usr/share/hopper/scripts` | the scripts in the image |
| `HOPPER_SCAN_SECONDS` | `30` | how often the watch folder is walked |
| `HOPPER_STALLED_MINUTES` | `30` | a temp file unchanged this long stops holding the folder |
| `HOPPER_MAX_ATTEMPTS` | `2` | runs of a job in all, when restarts interrupt it |
| `HOPPER_STAGING` | `reflink-or-copy` | `reflink` (refuse real copies), `reflink-or-copy`, or `copy` |
| `HOPPER_TEMP_PATTERNS` | Syncthing's, browsers', torrent clients' | files that are still being written, separated by spaces |
| `HOPPER_CONFIG` | | a TOML file, below |
| `GOTIFY_URL`, `GOTIFY_TOKEN` | | hopper's own alerts (also read by the gotify script) |

Any other variable starting with `HOPPER_` is an error, with a "did you
mean" hint, so a typo stops the container at once instead of being ignored.
Variables without that prefix are passed to scripts untouched.

## A TOML file, for several pipelines in one container

```toml
# Settings at the top are defaults for every pipeline in the file.
processed_dir = "sorted"
unprocessed_dir = "_unsorted"
postprocess_scripts = ["cleanup", "gotify"]

[[pipeline]]
name = "encode"
watch_dir = "/volume2/rips/_incoming"
processed_dir = "/volume2/movies/_download"   # feeds the movies pipeline
process_script = "encode"
process_timeout_minutes = 0                    # encodes take as long as they take

[[pipeline]]
name = "movies"
watch_dir = "/volume2/movies/_download"
postprocess_scripts = ["cleanup", ["gotify", "problems"], "jellyfin"]
```

Keys are the variable names without `HOPPER_`, in lower case. A script is
a name, or a list of a name and its arguments (`process_script = ["suffix",
"_%Y%m%d"]`); `postprocess_scripts` is a list of those.
Point `HOPPER_CONFIG` at the file. The environment wins for container
settings; a pipeline set in the environment is added to the file's.

## One container per share

The usual layout is one container for each share: movies, tv, music, books.
Each has its own database, lock and log, and they can't hold each other up.
One container may run several pipelines, though, when they belong together
(a chain on one share, as above): each pipeline runs one job at a time, and
pipelines never wait for each other.

## Mounting a share: two rules

```yaml
volumes:
  - /volume2/movies:/volume2/movies     # the whole share, once, at its own path
```

**1. Mount the share once, whole.** A pipeline's watch, processed and
unprocessed folders and `.hopper` all go in through one mount, never one
mount per folder. hopper places a file by renaming it and stages a copy
by reflinking it, and Linux refuses both between two mounts, even when the
two mounts are folders on the same disk (`_download` and `sorted` mounted
separately, say). The rename isn't slow or partial; it just fails.

hopper checks this. A pipeline whose scratch, processed and unprocessed
folders aren't in one mount shows as "unavailable" and starts no jobs,
because every job would stop at publishing. A watch folder in a different
mount still works, but every file is copied in full instead of reflinked
(`hopper check` warns).

**2. Mount it at the path it has on the NAS.** hopper itself doesn't need
this; the tools it hands paths to do. A script running a tool container
gives Docker the job folder's path (`docker run -v
"$HOPPER_JOB_DIR:/scratch/job"`), and Docker reads that path *on the NAS*,
not inside hopper's container. Mounted elsewhere
(`/volume2/movies:/media/movies`), hopper would hand Docker
`/media/movies/.hopper/job-0017`, which doesn't exist on the NAS. Docker
doesn't complain: it creates an empty folder there and mounts that, the
tool finds nothing to do, and the job ends with every file in unprocessed
and no clear error. The same goes for anything outside hopper given a path
from it: CHANGES files, `why.txt`, `hopper job` and the web UI all show
real NAS paths, ready to paste into a shell or find in File Station.

`hopper check` compares the container's mounts with their sources (it asks
Docker) and fails if a share's path inside differs from its path outside.

`/scripts` and `/data` are the exception: hopper never hands their paths to
anything outside its container, so they get short names.
