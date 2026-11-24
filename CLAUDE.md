# CLAUDE.md

Notes for an AI agent picking up this repository. Read this first, then
`docs/design.md` for the reasoning, `docs/scripts.md` for the two script
contracts, and `docs/edge-cases.md` for what's been decided and what's open.

## What hopper is

A container that watches a folder, batches what arrives once the folder is
quiet, runs a process script over the batch in a private job folder
(`input/`, `output/`), places `output/` in **processed** without ever
overwriting, puts what's left back raw in **`_unprocessed/job-NNNN`**, runs
postprocess scripts, and records everything in SQLite. General purpose; the
owner's media setup (FileBot, beets, ebook-tools) is in `examples/media`.

Owner: Douglas (GitHub `yeroc03`). Repo `github.com/yeroc03/hopper`. It sits
*beside* swatch (`github.com/yeroc03/swatch`), which it was designed from
and will replace share by share; they're separate projects. On the NAS:
code at `/volume1/docker/hopper/repo`, scripts at
`/volume1/docker/hopper/scripts`, data at `/volume1/docker/hopper/data/<name>`.

## Rules that must not be broken

1. The watch folder is read only. Nothing in hopper writes there (it's
   Syncthing's `_download` in the media setup).
2. `processed` is never overwritten. A taken name is a duplicate (same
   bytes) or a clash (goes to unprocessed); nothing is ever replaced.
3. Nothing is lost. Every input ends up processed, duplicate, unprocessed
   (raw), consumed (the script deleted it on purpose), trashed (a
   postprocess script deleted the leftover) or, only when there's no copy
   anywhere, lost. Extras that clash are kept, not dropped.
4. One writer. Only the manager changes files, the database or Docker.
   The CLI and the web UI read through `hopper.view` and write only request
   files (`hopper.inbox`).
5. Files are followed by inode **and generation** (`fsops.generation`):
   ext4 reuses inode numbers immediately. Every move stays inside one
   mount, so it's a rename that keeps both (`fsops.same_mount`).
6. One job at a time per pipeline. Pipelines never wait for each other.
7. Nothing escapes `Manager.tick`: each pipeline's turn is guarded. Under
   Docker's restart policy an escaping exception is a crash loop.
8. Every step can run twice. Record state before acting; check what's done
   before doing it (see `Publisher.finish`).
9. Never create a share: make a pipeline's folders only inside an existing
   folder (`Manager.make_folders`).
10. Secrets only from the environment (`.env`, never committed). Never
    mount the whole `/volume1/docker/hopper` (or swatch's) folder.

## Code map

```
hopper/
  config.py     env + TOML -> Settings, Pipeline; unknown keys are errors
  fsops.py      walk, reflink/stage, publish (link+unlink), identity, tidying
  model.py      row dataclasses and state words
  db.py         every SQL statement; one object per table; migrations
  schema.sql    the schema, commented for SQL beginners
  scripts.py    finding scripts (yours, then the library), run-parts, #! line
  inventory.py  watch folder vs database: arrivals, quiet, temp files, batches
  stager.py     fills a job folder; restage after an interruption
  runner.py     a script as a child process: poll, timeout, stop its group
  docker.py     remove labelled containers; own mounts (for check)
  jobs.py       a job folder: trace by identity, place, raw_source
  publisher.py  outcomes for a finished job; dry-run reports; why.txt
  post.py       CHANGES; trashed detection after each postprocess script
  lifecycle.py  a job from start to finish, step by step; recover; shutdown
  controls.py   carries out requests
  inbox.py      request files: write, read, validate, answer
  alerts.py     Gotify, once per condition
  manager.py    the loop: requests, each pipeline's turn, heartbeat, locks
  view.py       read-only, JSON-ready: the web UI's (and CLI's) side
  checks.py     hopper check
  cli.py        the hopper command
scripts/        the library, in the image at /usr/share/hopper/scripts
examples/media  the owner's media scripts (FileBot, beets, ebook-tools)
                (tool images are other projects': ebook-tools' is the owner's
                fork, github.com/yeroc03/ebook-tools, published to ghcr.io)
tools/          nas-setup.sh, hopper.bash (host-side helpers)
tests/          unittest; tests/bin has stand-ins for docker, FileBot, wrtag, beets
```

## Working on it

```
cd tests && python3 -m unittest              # ~100 tests, a few seconds
TEST_ROOT=/mnt/btr python3 -m unittest # on btrfs: real reflinks
python3 -m pyflakes hopper tests
shellcheck -x scripts/*/*.sh examples/media/*/*.sh tools/*.sh tests/bin/docker
```

- `tests/helpers.py` `Env` builds a share, scripts and data in a temp
  folder and drives the real `Manager` with a fake clock: `drop`, `settle`,
  `process`, `finish`, `run_until`, `tick`, `advance`. Scripts are real
  processes; `run_until` gives them real time between ticks.
- Run the suite on ext4 (inode reuse, real copies) *and* on btrfs
  (reflinks): they catch different things. A loop-mounted btrfs image works
  in the Claude workspace (`apt-get install btrfs-progs`, `mkfs.btrfs`,
  `mount -o loop`).
- Schema changes: bump `SCHEMA_VERSION`, add a function to `MIGRATIONS`,
  update `schema.sql`, and test the upgrade like `tests/test_db.py` does.
  Version 1 was never released before this note was written, so it could
  still change freely; once a NAS runs it, migrate.
- New settings: add to `GLOBAL_KEYS` or `PIPELINE_KEYS` (and `ENV_*`) in
  `config.py`, and document them in `docs/config.md`.
- New request actions: `inbox.ACTIONS`, a handler in `controls.py`, a CLI
  command, `docs/interface.md`.
- `view` results only ever gain keys: the web UI depends on them.

## Things learned the hard way

- ext4 hands a deleted inode number to the next new file at once. Without
  the generation check, an encode that replaced its source looked like the
  source renamed. (Found by `test_moved_left_and_consumed` on ext4.)
- bash's `IFS=$'\t' read` merges empty fields (tab is IFS whitespace). So
  empty CHANGES fields are written as `-`.
- Answers in `requests/answers` are tidied by the files' real age, not the
  manager's clock (the tests' fake clock deleted them at once).
- `hopper` itself runs `docker` (to remove labelled containers), so tests
  put the stand-in on the test process's PATH, not only the scripts'.
- From swatch: Syncthing writes to a temp name and renames, so a
  re-download has a new inode; DSM's `docker` needs `sudo`; Synology ACLs
  override `chown`; containers run as `PUID:PGID` without DSM's
  supplementary groups (hence `group_add: DOCKER_GID`); FileBot's license
  must be mounted as a file at `/data/filebot/license.txt` (a wrong host
  path becomes an empty folder); `sentriz/wrtag` starts `wrtagweb` unless
  `--entrypoint wrtag`; FileBot `--q` values starting with `{` or `@` are
  evaluated, never pass unvalidated text.
- In the Claude workspace Docker Hub is blocked, but `dockerd &` starts and
  Ubuntu's archive is reachable over **https** (plain http through the proxy
  is slow and once served a bad signature; dropped downloads: just rerun
  debootstrap in the same folder). So:
  `debootstrap --variant=minbase --include=python3,bash,ca-certificates noble /tmp/rootfs https://archive.ubuntu.com/ubuntu/`,
  `tar -C /tmp/rootfs -c . | docker import - hopper-base:test`, then
  `tests/container/run.sh --base hopper-base:test /mnt/btr/ctest`: hopper in
  a real container, real tool containers through the socket, label cleanup,
  `docker stop` mid-job. GitHub's CI (`.github/workflows/checks.yml`) runs
  the same test against the image built from the real `Dockerfile`
  (`--image hopper:ci`).
- Renames, hard links and reflinks fail (EXDEV) between two bind mounts
  even of the same disk, and `st_dev` is identical for both, so
  `same_filesystem` can't tell: `same_mount` reads /proc/self/mountinfo.
  `test_renames_fail_between_two_bind_mounts_of_one_disk` proves it when
  run as root.
- An upstream `.gitignore` of `.*/` silently kept `.github/` out of a commit
  in the ebook-tools fork: check `git status` lists a new hidden folder.
- Script settings are shell command lines (`config.split_commands`):
  `cleanup gotify` is cleanup with an argument, `cleanup; gotify` is two
  scripts. The tests themselves fell for the old space-separated form, so
  `hopper check` warns about arguments that are script names.
- A test variable named `HOPPER_...` is itself an unknown hopper setting
  and makes `config.load` refuse to start: hence `TEST_ROOT`.
- Music moved from wrtag to beets (`music.sh`; wrtag stays as
  `music-wrtag.sh`). wrtag scores only MusicBrainz's top search hit, needs
  the exact track count and 95% similarity, and reads only tags: too strict
  for seedbox downloads. beets weighs several candidates and fingerprints
  (chroma). In quiet mode beets prints only "Skipping.", hence the
  `_beets_report.py` plugin (one line per album: similarity, penalties,
  missing tracks, URL).
- beets 2.x, learned against the real 2.14.1 (`pip install beets` works in
  the workspace; MusicBrainz doesn't, so a fake `MetadataSourcePlugin` in
  the job's `pluginpath` stands in): MusicBrainz is a *plugin*, so any
  `plugins:` list must name `musicbrainz` (linuxserver's default config
  doesn't); a released beet takes only **one** `-c` (several is unreleased),
  so the owner's file is layered with `include:` in `config.yaml`, under
  hopper's `-c`; with `import.move` beets deletes `clutter` files, so
  `clutter: []`; a new library prints a backup line per migration unless
  `create_backup_before_migrations: no`; `name` is taken on `BeetsPlugin`
  (a method called that broke the plugin). A move inside the job folder
  keeps the inode, and tags are written in place: hopper follows the files.
- `lscr.io/linuxserver/beets` starts s6 (`/init`) and a web server: run it
  with `--entrypoint beet`, `HOME` and `BEETSDIR` set (its `/config` is a
  VOLUME, owned by its own user).

## Conventions

- Commit or push only when the owner asks. Work on a branch; open a PR into
  `main`. End commit messages with the attribution lines the session gives.
- Bash: loop over arguments as `for i in "$@"`, never the implicit
  `for i; do`.
- awk: laid out like his `fstab.sh`: a BEGIN block, then one pattern per
  line, patterns in a left column, `{ action }` blocks aligned to the right
  (see `scripts/postprocess/gotify.sh`).
- Explain in plain terms. The owner knows Python and Unix well, SQL and
  testing less. Every module's docstring says what it's responsible for.
- No dependencies beyond Python's standard library.

## Status

- 0.1.0: the core, the library scripts, the media examples, the CLI, the
  read/request interface, docs. CI on every push and PR: lint, tests on
  ext4 and btrfs, the real `Dockerfile` built and run against Docker.
  Nothing publishes an image: the owner builds it on the NAS. Nothing has
  run on the NAS yet.
- To confirm on the NAS: the docker CLI against DSM's Docker
  (`hopper check`), FileBot's exit codes for partial matches, that the
  linuxserver beets image runs as `--user` with `--entrypoint beet` (and
  finds `fpcalc` for chroma), wrtag's exit code for a refused match,
  reflinks on the media shares.
- Next: the web UI (phase 2), built on `hopper.view` and `hopper.inbox`.
  Open questions in `docs/design.md` and `docs/edge-cases.md`.
