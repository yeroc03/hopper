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

Two rules keep the file operations simple and safe:

- **A pipeline's scratch, processed and unprocessed folders are on one
  filesystem** (one share): placing a file is a rename, so it's instant and
  never half-done. The watch folder should be on it too, for reflinks;
  otherwise every file is copied in full (and `hopper check` says so).
- **Shares are mounted at the same path they have on the NAS**
  (`/volume2/movies:/volume2/movies`), so the job folder paths scripts hand
  to tool containers are real.

`hopper check` verifies both, and more.
