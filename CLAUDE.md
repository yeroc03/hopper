# CLAUDE.md

Notes for an AI agent picking up this repository. Read this first, then
`docs/design.md` for the reasoning, `docs/scripts.md` for the module and
postprocess contracts, `docs/builtins.md` for what ships (move/copy/rename,
none, delete, cleanup ...), `docs/parameters.md` for every setting and
mount, `docs/web.md` for the web UI, `docs/notifications.md` for where
messages go (Apprise), `docs/edge-cases.md` for what's been
decided and what's open, and `CHANGELOG.md` for what each version changed.

## What hopper is

A container that watches **one** folder, batches what arrives once the
folder is quiet, runs its process module over the batch in a private job
folder (`input/`, `output/`), places `output/` in the **output** folder
without ever overwriting, puts what's left back raw in the **unprocessed**
folder (`_unprocessed/movies-0017`), runs postprocess steps (built-ins
`delete` and `cleanup`, and scripts), and records everything in SQLite.
Hoppers combine through folders (one's output is another's input); a
compose stack of related hoppers is a group. General purpose; the owner's
media modules (FileBot, beets, ebook-tools, ffmpeg) are in
`examples/modules`.

The process contract is one line: hopper runs the module's `process.sh`
(any `process.*`) as `process.sh INPUT OUTPUT [arguments]`. The first word
of `HOPPER_PROCESS` names what runs: `.` the module at `/process` (the
default when unset), `copy`/`move`/`rename` the library's `move.py`,
`none` nothing; the rest are arguments. Everything else a module does (one
file at a time, tool containers, running by hand) is the module's own
business, through the adapter `_hopper.sh` copied from `template/`.

Two images from one package and one commit (`Dockerfile` targets): `hopper`,
a hopper (`hopper run`, plus git, the docker CLI and the library), and
`hopper-web`, a group's web UI (`hopper-web`, nothing else). They share a
tag in `compose.yaml` (`IMAGE_TAG`); when they differ, requests carry `v`
(`inbox.VERSION`) and `group` marks a newer hopper's database (`newer`) so
neither guesses.

Owner: Douglas (GitHub `yeroc03`). Repo `github.com/yeroc03/hopper`. It was
designed from swatch (`github.com/yeroc03/swatch`), a separate project now
retired from the NAS. On the NAS: code at `/volume1/docker/hopper/repo`,
modules at `/volume1/docker/hopper/modules/<module>` (clones), data at
`/volume1/docker/hopper/<group>/<name>/data`. The design docs also live in
the claude.ai project "hopper" (`claude/hopper/*.md`); the repo's `docs/`
are the current ones.

## Rules that must not be broken

1. The input folder is changed only by the `delete` built-in, which removes
   an original only if it's still the file the job took, and by `retry`,
   which puts a raw leftover back only where no file has its name. No
   special case for Syncthing folders: `delete` is opt-in. (`revert` only
   reads originals from it.)
2. The output folder is never overwritten. A taken name is a duplicate (same
   bytes) or a clash (goes to unprocessed); nothing is ever replaced. Files
   leave it only by `revert`, and only files still the job's own (inode and
   generation), into the job's unprocessed folder.
3. Nothing is lost that wasn't asked to be. Every input ends up processed,
   duplicate, unprocessed (raw), consumed (the module deleted it on purpose),
   trashed (`cleanup` or a postprocess script deleted the leftover),
   cleared (you took it out of the unprocessed folder by hand: the hopper
   notices) or, only when there's no copy anywhere, lost (always a bug).
   `delete` alone or `cleanup` alone loses nothing; `delete` with `cleanup` is the one
   combination that removes a file for good, asked for and recorded. Extras
   that clash are kept, not dropped. Undecided means kept: filters (`copy
   *.mkv`) name what to place, `cleanup` names what to throw away, and what
   nobody named is set aside.
4. One writer. Only the manager changes files, the database or Docker.
   The CLI and the web UI read through `hopper.view` (and `hopper.group`,
   built on it) and write only request files (`hopper.inbox`);
   `test_web.BoundaryTests` checks the web UI imports nothing else (its
   command, `web/cli.py`, also uses `user.wanted` and `user.become`).
5. Files are followed by inode **and generation** (`fsops.generation`):
   ext4 reuses inode numbers immediately. Every move stays inside one
   mount, so it's a rename that keeps both (`fsops.same_mount`).
6. One job at a time per hopper. Hoppers never wait for each other.
7. Nothing escapes `Manager.tick`: the hopper's turn is guarded. Under
   Docker's restart policy an escaping exception is a crash loop.
8. Every step can run twice. Record state before acting; check what's done
   before doing it (see `Publisher.finish`). Record many files in one
   transaction, not a commit each: a commit is an fsync, and
   `CommitTests` checks a job's commits don't grow with its files.
9. Never create a share: make a hopper's folders (input included) only
   inside an existing folder (`Manager.make_folders`).
10. Secrets only from the environment (`.env`, never committed). Never
    mount the whole `/volume1/docker/hopper` folder.

## Code map

```
hopper/
  config.py     the environment -> Config; unknown HOPPER_ variables are errors
  user.py       started as root: links, data folder, then become PUID:PGID
  fsops.py      walk, reflink/stage, publish (link+unlink), identity, tidying;
                CaseIndex (each library folder listed once per job, for case twins)
  model.py      row dataclasses and state words
  db.py         every SQL statement; one object per table; migrations
  schema.sql    the schema, commented for SQL beginners
  scripts.py    what runs: the module's process.*, the library's, none; steps, #!, checksum
  repo.py       HOPPER_PROCESS_REPO: one repo, hopper's clone in data/process or your
                clone mounted at /process; sync (clone, fetch, fast-forward, dev code),
                module_dir (where the module is), describe (a commit, +dirty)
  globs.py      the one glob rule (pathlib's), for delete, cleanup and move
  inventory.py  input folder vs database: arrivals, quiet, temp files, batches
  stager.py     fills a job folder (and .control/, the module's copy); restage
  runner.py     a script as a child process: poll, timeout, stop its group
  docker.py     remove labelled containers; own mounts (for check)
  jobs.py       a job folder: trace by identity (same_identity), compare_taken, place,
                raw_source
  publisher.py  outcomes for a finished job (compare first); dry runs; why.txt
  builtins.py   the delete and cleanup postprocess steps
  post.py       CHANGES; trashed detection after each postprocess step; cleared: what's
                gone from the unprocessed folder by hand (the manager asks every 5 min)
  lifecycle.py  a job from start to finish, step by step; recover; shutdown
  revert.py     a finished job's placing taken back: plan (check), record, move, resume
  controls.py   carries out requests (start and revert wait for a ready manager)
  inbox.py      request files: write, read, validate, answer
  notify.py     every message: send() runs Apprise's apprise command with APPRISE_URLS
                in its environment; shows only schemes, masks what Apprise says
  alerts.py     hopper's own warnings, once per condition, through notify
  manager.py    the loop: requests, the hopper's turn, heartbeat, the lock, its id
  view.py       read-only, JSON-ready: the web UI's (and CLI's) side; logs read from
                their end (tail_lines)
  group.py      a group's hoppers read together (on view only): lanes from the
                folders, a file's trail between hoppers by path and inode, problems
                (duplicate names, circles, old and newer schemas: Member.newer,
                NewerError), merged history, every unprocessed file (unprocessed,
                unprocessed_count); board reads each database once
  web/          the hopper-web image: cli.py (the hopper-web command: become PUID,
                serve, --health), server.py (stdlib ThreadingHTTPServer, a JSON API,
                App testable without sockets, security headers, SIGTERM; App.title
                from the root folder's name) and
                static/ (index.html, app.css, app.js, shapes.js: the board drawn
                with hopper-yard's shapes, live loops and tallies; no build step; Barlow woff2 +
                OFL.txt in fonts/)
  checks.py     hopper check
  cli.py        the hopper command
scripts/        the library, in the image at /usr/share/hopper/scripts:
                process/ (move.py, with copy and rename as links to it: files
                by template and rules, with its own copy of globs.match,
                tested equal), postprocess/ (notify, jellyfin, webhook)
template/       a module that works as it is (places everything): process.sh,
                test.sh, and the adapter _hopper.sh (hopper's variables, or
                test.sh's stand-ins by hand; in_job; each_file) with _each.py
                (runs a script once per file). Every module carries identical
                copies of _hopper.sh (and _each.py if it uses it), tested.
                Not in the image.
examples/modules  the owner's modules, each a folder that could be a repo:
                hopper-filebot, hopper-beets, hopper-wrtag, hopper-ebooks,
                hopper-ffmpeg (each_file over ffmpeg.sh), hopper-archive (the
                smallest tool container) (not in the image: mounted at
                /process), each with process.sh, README.md and test.sh
                (tool images are other projects': ebook-tools' is the owner's
                fork, github.com/yeroc03/ebook-tools, published to ghcr.io)
tools/          hopper.bash (host-side helper); module-repo (a module's own
                repository from examples/modules, with LICENSE added and the
                adapter refreshed from template/: examples/modules is the
                source)
tests/          unittest; tests/bin has stand-ins for docker, FileBot, wrtag,
                beets, ffmpeg, apprise (logs to APPRISE_LOG, acts as APPRISE_FAKE says)
                and hopper (this repo's package, for scripts that run hopper notify); tests/fixtures/schema_v1.sql and schema_v2.sql for
                the upgrade tests; test_revert.py, test_web.py (group, App, HTTP,
                the hopper-web command); container/ (both images in real Docker)
```

## Working on it

```
cd tests && python3 -m unittest              # ~240 tests, about thirty seconds
TEST_ROOT=/mnt/btr python3 -m unittest # on btrfs: real reflinks
python3 -m pyflakes hopper tests scripts/process/move.py template/_each.py examples/modules/hopper-beets/_beets_report.py examples/modules/hopper-filebot/_ids.py
shellcheck -x scripts/postprocess/*.sh template/*.sh examples/modules/*/*.sh examples/modules/*/*/*.sh tools/* tests/bin/docker
```

- `tests/helpers.py` `Env` builds a share, a module (`env.module`;
  `env.script("process", "x.sh", body)` writes its `process.sh`,
  `env.script("file", "x.sh", body)` a per-file script plus a `process.sh`
  calling `each_file` and the template's adapter, `"postprocess"` a step),
  a postprocess folder and data in a temp folder, and drives the real
  `Manager` with a fake clock: `drop`, `settle`, `process`, `finish`,
  `run_until`, `tick`, `advance`. Scripts are real processes; `run_until`
  gives them real time between ticks.
- The tests run as root in the workspace: `test_user.py` becomes other
  users only in forked children, and `helpers` drops `PUID` from the test
  process's environment (the CLI tests run `cli.main` in-process).
- Run the suite on ext4 (inode reuse, real copies) *and* on btrfs
  (reflinks): they catch different things. A loop-mounted btrfs image works
  in the Claude workspace (`apt-get install btrfs-progs`, `mkfs.btrfs`,
  `mount -o loop`).
- Schema changes: bump `SCHEMA_VERSION`, add a function to `MIGRATIONS`,
  update `schema.sql`, and test the upgrade like `tests/test_db.py` does
  (`FromVersionOneTests` also checks an upgraded database has exactly a
  fresh one's tables, columns and indexes).
- New settings: add to `SETTINGS` in `config.py` and document them in
  `docs/parameters.md` (`test_every_setting_is_documented` checks).
  Variables hopper sets for scripts go in `SCRIPT_VARIABLES`.
- New request actions: `inbox.ACTIONS`, a handler in `controls.py`, a CLI
  command, `docs/interface.md`.
- `view` results only ever gain keys: the web UI depends on them.
- The web UI: `python3 -m hopper.web --root DIR` (as a user, or root with
  `PUID`) against any group folder. To look at it
  for real, build a group with real managers (a few `Manager`s on a fake
  clock, their data folders side by side) and screenshot it with Playwright
  and `/usr/bin/google-chrome` (both are in the workspace). `node --check`
  parses `app.js` (a test does it when node is there). The page redraws only
  when its HTML changes, so state that must survive a refresh (picked
  files, the filter, the whole-log toggle) lives in `state`, not the DOM.
  Set each Env's clock near `time.time()` before its last tick, or every
  hopper looks down and every "3 h ago" is in the future. The clipboard
  API needs a secure context, so `copy()` falls back to `execCommand` on
  plain http.
- Revert: anything that moves a file records `reverting` first (with
  `final_path` the destination and `reverted_from` the place in the output
  folder) and checks what's done before doing it; see `Reverter._carry_file`.
- Modules must run by hand as well as under hopper: take paths from the two
  arguments (`in_job`), hopper's variables through `_hopper.sh` (which
  sources the module's `test.sh` when `HOPPER_ENABLED` isn't 1), helpers
  from the script's own folder. Every module has `process.sh` and
  `test.sh`, and its `_hopper.sh` (and `_each.py`) are the template's
  (`test_every_module_has_process_sh_test_sh_and_the_template_s_adapter`).
  `tools/module-repo` refreshes them in a module's own repository.
- `HOPPER_PROCESS`'s first word: `scripts.is_module_name` (`.`, `process`,
  `process.<ext>`), else the library, else an error with a hint (old
  `filebot ...` settings are told to write `.`).
- One glob rule: pathlib's `PurePath.full_match` (Python 3.13), case ignored,
  an unanchored pattern allowed to start in any folder. `hopper/globs.py` and
  `move.py`'s copy (it runs without hopper) must agree (`tests/test_globs.py`).
- `none` is `Config.process == ()` and `scripts.NOTHING` (a Script with no
  path): no module, no snapshot, exit 0, every file set aside.

## Things learned the hard way

- FileBot in strict mode won't choose between two shows that fit a file
  ("Multiple options for ambiguous file path: PATH: [A, B]") and exits 3
  when it renamed nothing. hopper-filebot answers from `ids.txt` (yours to
  write, in the workspace): a second run over the answered files, moved
  inside the job folder into a release folder named with the ID, which
  FileBot reads. The question is the set of candidates, in any order; the
  candidates' IDs are looked up by `_lookup.groovy` (names passed in a file,
  never as code). `tests/test_filebot_module.py`; the stand-in FileBot
  (`tests/bin/fake-filebot`) does all of it.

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
  supplementary groups (0.1 needed `group_add`; 0.2 joins the socket's group itself); FileBot's license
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
  `docker stop` mid-job, then the web UI's image hardened as compose runs it
  (as PUID, read-only, capabilities dropped). GitHub's CI
  (`.github/workflows/checks.yml`) runs the same test against both images
  built from the real `Dockerfile` (`--image hopper:ci --web-image
  hopper-web:ci`).
- Renames, hard links and reflinks fail (EXDEV) between two bind mounts
  even of the same disk, and `st_dev` is identical for both, so
  `same_filesystem` can't tell: `same_mount` reads /proc/self/mountinfo.
  `test_renames_fail_between_two_bind_mounts_of_one_disk` proves it when
  run as root.
- An upstream `.gitignore` of `.*/` silently kept `.github/` out of a commit
  in the ebook-tools fork: check `git status` lists a new hidden folder.
- With every capability dropped, compose's `init: true` (tini, as root) can't
  forward `docker stop`'s signal to a process that has become another user
  ("Operation not permitted"), and the container is killed after the grace
  period. The web UI starts no processes, so it runs without an init, as PID
  1, with its own SIGTERM handler.
- Step settings are shell command lines (`config.split_commands`):
  `notify jellyfin` is notify with an argument, `notify; jellyfin` is two
  steps. The tests themselves fell for the old space-separated form, so
  `hopper check` warns about arguments that are step names.
- A test variable named `HOPPER_...` is itself an unknown hopper setting
  and makes `config.load` refuse to start: hence `TEST_ROOT`.
- Music moved from wrtag to beets (`hopper-beets`; wrtag stays as
  `hopper-wrtag`). wrtag scores only MusicBrainz's top search hit, needs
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
  (see `scripts/postprocess/notify.sh`).
- Explain in plain terms. The owner knows Python and Unix well, SQL and
  testing less. Every module's docstring says what it's responsible for.
- No dependencies beyond Python's standard library. Tools the image carries
  (git, the docker CLI, Apprise in its own venv at /opt/apprise) are run as
  commands, never imported.
- Messages: everything goes through `notify.send` (scripts: `hopper notify`),
  to APPRISE_URLS. Never print, log or record a URL from it, only its schemes
  (`notify.schemes`), and run anything Apprise says through `notify.mask`.
  The URLs must never be a `HOPPER_` setting or a step's argument: the config
  snapshot and the web UI show those. Alert titles say what happened without
  the hopper's name (`send` adds `hopper NAME: `).

## Status

- 0.7.0 (branch `move-rules`): `move`'s rules are globs then template (like
  `cp`); globs are `PurePath.full_match` in `globs.py` and `move.py` (Python
  3.13 everywhere); `""` allowed with a warning; `move.py` rewritten around a
  set of remaining files and `path_invalid`. Next, from the plan in the Claude
  project (`claude/hopper/refactor.md`): one path for `/process` (hopper
  resolves `copy`, `cp`, `mv`, `rename`, `none` in one case switch; the
  built-in becomes a module), schema 4, thin Job and Manifest wrappers.
- 0.6.0 (branch `apprise-notify`): every message through Apprise, to
  `APPRISE_URLS`: `hopper/notify.py`, `hopper notify`, alerts through it,
  the `notify` step (was `gotify`; `scripts.RETIRED` gives the hint),
  `notify` in `_hopper.sh`, `hopper check`'s dry run, Apprise in the image;
  `docs/notifications.md`. `tests/test_notify.py` runs against the real
  Apprise too when it's installed (`pip install apprise`): the workspace has
  PyPI.
- 0.5.0 (branch `web-refinements`): the web UI titled after its group's
  folder (mounted at its NAS path), the hopper icon, a sideways funnel with
  the name in the box, Hoppers and Unprocessed tabs, breadcrumbs,
  copy-path buttons; hoppers record files
  taken out of the unprocessed folder by hand as `cleared`. 0.4.0 made the
  web UI its own image. Every version's changes: `CHANGELOG.md`.
- To confirm on the NAS: the docker CLI against DSM's Docker
  (`hopper check`), FileBot's exit codes for partial matches (no match is
  exit 3 with "Failed to identify or process any files": seen on the NAS),
  that FileBot reads `{tvdb-ID}` in a folder's name in strict mode (else
  `FILEBOT_ID_MARKER=%dbid-%id`), the Groovy calls in hopper-filebot's
  `_lookup.groovy` (`WebServices.TheTVDB.search`, `getSeriesInfo`; try
  `lookup.sh`), that the
  linuxserver beets image runs as `--user` with `--entrypoint beet` (and
  finds `fpcalc` for chroma), wrtag's exit code for a refused match,
  reflinks on the media shares, an ffmpeg image with SVT-AV1 that runs as
  `--user`, that `hopper run` as root can chown its data folder on DSM
  (Synology ACLs), and the Docker socket's group there.
- 0.3.0 (branch `revert-and-web`): `revert` (whole job or named files,
  `--check`; raw into the job's unprocessed folder; schema 3: `reverted`,
  `reverted_from`, extras' identities, indexes for trails); `start` (a job
  now, even when paused); `start`/`revert` deferred until the manager is
  ready; `hopper web`, one per group: lanes drawn from the folders, trails
  and follow by path and inode, problems (circle, duplicate name, old
  schema), revert/retry/start/dry run from the page; `docs/web.md`.
- Branch `process-repo`: modules from git. `HOPPER_PROCESS_REPO`
  (`URL@ref`) and `HOPPER_GIT_TOKEN_FILE` (or `HOPPER_GIT_TOKEN`, the token
  itself: `config.SECRETS`, read from the environment, never in Config, so
  never in the snapshot or the web UI); `hopper/repo.py`; the manager
  syncs on its first turn and every scan until it works (alerts `module`,
  `dev`); `/process` a link to `data/process` when nothing's mounted
  (`user.process_link`); each job's "job started" history line names the
  commit (`at 3f9c2a1+dirty`) for any module that's a git clone; git in the
  image. No schema change: the commit is in the history, not a column yet.
  A mounted clone is compared read-only (`ls-remote`), so `:ro` works.
  A module's own steps: a named step is looked for in `/postprocess`, the
  module's `postprocess/`, then the library (`scripts.step_folders`); the
  job's copy of the module's `postprocess/` is kept past publishing in
  `data/steps/<job>` (`Lifecycle.keep_steps`) until the job is done. No
  `HOPPER_POSTPROCESS_REPO`: decided against (library, module and a
  mounted `/postprocess` cover every kind of step).
  Design: the Claude project doc `claude/hopper/module-git.md`.
- Next: hints for leftovers (design.md's open questions), and confirming on
  the NAS that the UI's container reads the data folders as PUID.
  (Synology ACLs), the Docker socket's group there, and that DSM's Docker
  takes the web UI's `cap_drop`, `read_only` and `no-new-privileges`.
- Next: hints for leftovers (design.md's open questions); building and
  publishing both images from Gitea (the owner wants to pull them from its
  registry: `REGISTRY`, `PULL_POLICY` in `.env` are ready for it).
