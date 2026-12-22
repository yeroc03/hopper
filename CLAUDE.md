# CLAUDE.md

Notes for an AI agent picking up this repository. Read this first, then
`docs/design.md` for the reasoning, `docs/scripts.md` for sources,
processors and postprocessors, `docs/builtins.md` for hopper's own (move,
all, none, delete, cleanup, notify ...), `docs/parameters.md` for every setting
and mount, `docs/spec.md` for what a hopper and a stack are as data and
`docs/stack.md` for its JSON, `docs/web.md` for the web UI, `docs/notifications.md` for where
messages go (Apprise), `docs/edge-cases.md` for what's been decided and
what's open, and `CHANGELOG.md` for what each version changed.

## What hopper is

A container that watches **one** folder, batches what arrives once the
folder is quiet, runs its **processor** over the batch in a private job
folder (`input/`, `output/`), places `output/` in the **output** folder
without ever overwriting, puts what's left back raw in the **unprocessed**
folder (`_unprocessed/movies-0017`), runs the **steps** (postprocessors:
hopper's own `delete` and `cleanup`, and scripts), and records everything
in SQLite. Hoppers combine through folders (one's output is another's
input); a compose stack of related hoppers is a group. General purpose;
the owner's processors (filebot, beets, ebooks, ffmpeg ...) are
repositories of their own.

What a hopper is lives in `hopper/spec/`, a library shared with hopper-yard
and hop (a hopper: `contract.py`, where `read(env)` and `environment(hopper)`
undo each other; a stack of them as JSON: `stack.py`, `docs/stack.md`). The first word of `HOPPER_PROCESS`,
and of each step of `HOPPER_POSTPROCESS`, is a **source**: a bare word is
hopper's own (`move`, also `copy`/`cp`/`mv`/`rename`, `all` = `move *` and
`none` = `move ""`; steps `delete`, `cleanup`, `clash` built in, `notify` in the library;
`jellyfin` and `webhook` are repositories of their own since 0.9.0), an
address (`https://`, `ssh://`, `file://`, `git@`) a repository `@ref`, a path a folder. Nothing is
searched for. Both kinds are a folder named for what it does, with one
executable at its top: `process INPUT OUTPUT [arguments]`, or
`postprocess UNPROCESSED OUTPUT CHANGES [arguments]` (since 0.11; before, a
step was one file named like its repository, refused now with what to
rename: `scripts.step_problem`). **Setup** (`hopper/setup.py`) puts them in
place before anything runs: `data/process` -> the processor's folder,
`data/postprocess/NAME` -> each step's folder, clones in `data/sources/`;
`/process` and `/postprocess` link there. Everything else a processor
does (a file at a time, tool containers, running by hand) is its own
business, through the adapter `_hopper.sh` from `template/`.

Two images from one package and one commit (`Dockerfile` targets): `hopper`,
a hopper (`hopper run`, plus git, the docker CLI and the library), and
`hopper-web`, a group's web UI (`hopper-web`, nothing else). They share a
tag in `compose.yaml` (`IMAGE_TAG`); when they differ, requests carry `v`
(`inbox.VERSION`) and `group` marks a newer hopper's database (`newer`) so
neither guesses.

Owner: Douglas (GitHub `yeroc03`). Repo `github.com/yeroc03/hopper`. It was
designed from swatch (`github.com/yeroc03/swatch`), a separate project now
retired from the NAS. On the NAS: code at `/volume1/docker/hopper/repo`,
data at `/volume1/docker/hopper/<group>/<name>/data`. Processors live in
Gitea's `hopper-processor` organization and postprocessors in
`hopper-postprocessor` (one-word repositories; on GitHub `hopper-NAME`);
`PROCESSORS` and `POSTPROCESSORS` in a stack's env file name the two
organizations (`${PROCESSORS}/filebot.git@v1`). The design docs also live in
the claude.ai project "hopper" (`claude/hopper/*.md`); the repo's `docs/`
are the current ones.

## Rules that must not be broken

1. The input folder is changed only by the `delete` built-in, which removes
   an original only if it's still the file the job took, and by `retry`,
   which puts a raw leftover back only where no file has its name. No
   special case for Syncthing folders: `delete` is opt-in. (`revert` only
   reads originals from it.)
2. The output folder is never overwritten. A taken name is a duplicate (same
   bytes) or a clash (goes to unprocessed, or under another name when the
   `clash` step says so); nothing is ever replaced, and no step will. Files
   leave it only by `revert`, and only files still the job's own (inode and
   generation), into the job's unprocessed folder.
3. Nothing is lost that wasn't asked to be. Every input ends up processed,
   duplicate, unprocessed (raw), consumed (the processor deleted it on purpose),
   trashed (`cleanup` or a postprocess script deleted the leftover),
   cleared (you took it out of the unprocessed folder by hand: the hopper
   notices; or the next hopper took it) or, only when there's no copy anywhere, lost (always a bug).
   `delete` alone or `cleanup` alone loses nothing; `delete` with `cleanup` is the one
   combination that removes a file for good, asked for and recorded. Extras
   that clash are kept, not dropped. Undecided means kept: filters (`copy
   *.mkv`) name what to place, `cleanup` names what to throw away, and what
   nobody named is set aside.
4. One writer. Only the manager changes files, the database or Docker.
   The CLI and the web UI read through `hopper.view` (and the web UI's `group`,
   built on it) and write only request files (`hopper.inbox`);
   `test_web.BoundaryTests` checks the web UI imports nothing else (its
   command, `hopper_stack/cli.py`, also uses `user.wanted` and `user.become`).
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
  spec/         what hopper, hopper-yard and hop share; standard library only, no disk,
                nothing else of hopper's (test_spec.BoundaryTests):
    contract.py   a hopper: Hopper, Source (STANDARD: hopper's own, GIT: a repository @ref,
                  PATH: a folder), Command (a source and its arguments; label as written,
                  shown as read); read(env) <-> environment(hopper); name_problem
    settings.py   SETTINGS, the one table: variable, Config's field, default, how it's
                  read, its place and key in the JSON, its option in hop's ^base; SECRETS
    folders.py    resolve(hopper): its four folders; base(input): what they're beside;
                  chain_folder, chain: .hopperstack/<stack>/<the hopper fed>
    rules.py      globs and templates: Rule, split (forgives), parse (checks: RuleError),
                  match, matching, destination(..., number), Numbered (reads numbers off
                  names). move, delete, cleanup, clash and hop read here
    move.py       move's rules without running it: rules, write, branches (folders they
                  name), reaches(arguments, folder): can a file land there
    manifest.py   hopper.toml: read -> (what it says, what's wrong with it)
    graph.py      Graph(nodes): folders, edges (output, unprocessed), circles, lanes
    stack.py      Stack <-> JSON: write (canonical), read (strict, says where); item <-> hopper
                  (one hopper), digest (what two programs compare)
  given.py      what a hopper is told, once, before anything else looks: read (config.json,
                references filled in, under the container's variables), apply (to
                os.environ), record (the hopper as kept: no secret's value)
  config.py     the environment -> Config: the spec's hopper as it runs; unknown HOPPER_
                variables are errors; as_of (with the folders an old job had)
  setup.py      the code put in place before anything runs: data/process,
                data/postprocess/NAME (made afresh), clones pruned; Done (processor,
                commits, notes); SetupError until everything checks out
  repo.py       hopper's clone of one repository at one pin (sync: clone, fetch,
                checkout, offline); describe (a commit, +dirty); the token header
  scripts.py    what a job runs from what setup put in place: processor (a dry run's
                words: move, or this hopper's processor by name), steps (Builtin,
                Script, Missing), step_problem (why a folder can't run as a step),
                argv (#! read), checksum; NOT_CODE (.git, .hoppertest: never copied
                into a job or checksummed)
  user.py       started as root: links (/input ..., /process, /postprocess), the data
                folder, then become PUID:PGID
  fsops.py      walk, reflink/stage, publish (link+unlink), identity, tidying;
                CaseIndex (each library folder listed once per job, for case twins)
  content.py    fingerprint (first and last MiB), known and mark (the sha256 a file carries,
                user.hopper.sha256, believed while size, time and fingerprint fit), compare,
                copy, stage, Reading (a hash in slices)
  model.py      row dataclasses and state words: Pass (a file a job took, or made: one row of
                manifest), Job (hopper, ran: from its configuration), Ran (a configs row)
  db.py         every SQL statement; one object per table (passes is job_files); migrations,
                the old database kept as hopper.db.v3
  old.py        what a database from before schema 4 says: its snapshot as a hopper, a row's
                reason taken apart from its fate (the upgrade, and a UI meeting one)
  schema.sql    the schema, commented for SQL beginners
  inventory.py  input folder vs database: arrivals, quiet, temp files, batches
  stager.py     fills a job folder (and .control/processor, the processor's copy); restage
  runner.py     a script as a child process: poll, timeout, stop its group
  docker.py     remove labelled containers; own mounts (for check)
  jobs.py       a job folder: trace by identity (same_identity), compare_taken, place,
                raw_source
  hasher.py     greedy's work, a slice at the end of each turn: arrivals, then what greedy jobs
                placed unhashed
  publisher.py  outcomes for a finished job (compare first); dry runs; why.txt
  builtins.py   the delete and cleanup postprocess steps; runs clash
  clash.py      the clash step: a job's clashes under another name, by move's rules (link,
                record, let go). publisher keeps what the processor made in _finished/ for it
  post.py       CHANGES; trashed detection after each postprocess step; cleared: what's
                gone from the unprocessed folder by hand (the manager asks every 5 min)
  lifecycle.py  a job from start to finish, step by step; recover (again: a job's own
                copy of its processor); shutdown
  revert.py     a finished job's placing taken back: plan (check), record, move, resume
  controls.py   carries out requests (start and revert wait for a ready manager)
  inbox.py      request files: write, read, validate, answer
  notify.py     every message: send() picks the variable (variable_for: --urls NAME,
                else APPRISE_URGENT_URLS for a failure when set, else APPRISE_URLS)
                and runs Apprise's apprise command with its URLs in its environment;
                shows only schemes, masks what Apprise says
  alerts.py     hopper's own warnings, once per condition, through notify
  manager.py    the loop: prepare (folders, the lock, setup, recover), requests, the
                hopper's turn, the hasher's, heartbeat; start records what it runs with
                (configs, data/config.json), setup its code
  view.py       read-only, JSON-ready: the web UI's (and CLI's) side: h.hopper (what it is),
                h.is_old (before schema 4: nothing else is read); logs read
                from their end (tail_lines)
  checks.py     hopper check (each source: hopper's own, cloned yet, a folder's
                process or postprocess; move --check; interpreters)
  cli.py        the hopper command
hopper_stack/   the web UI, a package of its own (on its way to yeroc03/hopper-stack): of hopper it
                uses only spec, view, inbox and user (test_web.BoundaryTests)
  group.py      a group's hoppers read together (on view and spec only): lanes from
                the spec's graph, a file's trail between hoppers by path and inode, problems
                (duplicate names, circles, old and newer schemas: Member.check,
                NewerError, OlderError), fallbacks (who takes what one sets aside), merged history, every unprocessed file (unprocessed,
                unprocessed_count); board reads each database once
  cli.py, server.py, static/   the hopper-web image: cli.py (the hopper-web command: become PUID,
                serve, --health), server.py (stdlib ThreadingHTTPServer, a JSON API,
                App testable without sockets, security headers, SIGTERM; App.title
                from the root folder's name) and
                static/ (index.html, app.css, app.js, shapes.js: the board drawn
                with hopper-yard's shapes, the processor's sleeve green or red
                (consumes), live loops and tallies; no build step; Barlow woff2 +
                OFL.txt in fonts/)
library/        hopper's own, in the image at /usr/share/hopper (HOPPER_LIBRARY_DIR):
                processors/move/process (move, copy, cp, mv, rename, all, none; reads its rules
                with hopper.spec.rules), postprocessors/notify/postprocess
template/       a processor that works as it is (places everything): process,
                test.sh, README.md, and the adapter _hopper.sh (hopper's variables, or
                test.sh's stand-ins by hand; in_job; each_file; notify) with _each.py
                (runs a script once per file). Not in the image.
tools/          hopper.bash (host-side helper: hopper-NAME or hopper-STACK-NAME);
                adapter (copies the template's _hopper.sh, and _each.py where used,
                into processors' clones)
tests/          unittest; tests/bin has stand-ins for docker and apprise (logs to
                APPRISE_LOG, acts as APPRISE_FAKE says) and hopper (this repo's
                package, for scripts that run hopper notify); tests/fixtures/schema_v1.sql
                and schema_v2.sql for the upgrade tests; test_contract.py,
                test_repo.py (repo, setup and the manager against file:// repositories),
                test_revert.py, test_web.py (group, App, HTTP, the hopper-web command);
                container/ (both images in real Docker, with an archiving processor
                written inline)
```

## Working on it

```
cd tests && python3 -m unittest              # ~440 tests, under a minute
TEST_ROOT=/mnt/btr python3 -m unittest # on btrfs: real reflinks
python3 -m pyflakes hopper tests tests/bin/apprise library/processors/move/process template/_each.py
shellcheck -x library/postprocessors/notify/postprocess template/*.sh template/process tools/* tests/bin/docker tests/bin/hopper tests/container/run.sh
```

- `tests/helpers.py` `Env` builds a share, a processor folder
  (`env.processor`, a folder source: `HOPPER_PROCESS` unless a test names
  another; `env.script("process", "process", body)` writes its `process`,
  `env.script("file", "x.sh", body)` a per-file script plus a `process`
  calling `each_file` and the template's adapter, `"postprocess"` a step,
  `env.steps/NAME/postprocess`, named in `HOPPER_POSTPROCESS` by
  `env.postprocess("@NAME; notify")`), and data in a temp folder, and drives the real `Manager` with
  a fake clock: `drop`, `settle`, `process`, `finish`, `run_until`, `tick`,
  `advance`. Scripts are real processes; `run_until` gives them real time
  between ticks. A job's processor is named for its folder: `processor`.
- The tests run as root in the workspace: `test_user.py` becomes other
  users only in forked children, and `helpers` drops `PUID` from the test
  process's environment (the CLI tests run `cli.main` in-process).
- Run the suite on ext4 (inode reuse, real copies) *and* on btrfs
  (reflinks): they catch different things. A loop-mounted btrfs image works
  in the Claude workspace (`apt-get install btrfs-progs`, `mkfs.btrfs`,
  `mount -o loop`).
- Schema changes: bump `SCHEMA_VERSION`, add a function to `MIGRATIONS`,
  update `schema.sql`, and test the upgrade like `tests/test_db.py` does: an
  upgraded database is exactly a fresh one, and `fixtures/made_by_0_12.sql` is one a real
  0.12.1 made, with files ended every way there is. `_from_v3` runs schema.sql itself:
  a schema 5 has to keep version 4's for it.
- Each fact once: before adding a column, see whether it can be worked out. A pass's first half
  (`decide`, `because`) is written once; `moved` changes only where it is now.
- A job's folders are `cfg.as_of(job.hopper)`'s, never `cfg`'s: the settings may have changed.
- `test_cut_off.py` cuts the hopper off at every write while it publishes and reverts, and
  checks it ends where it would have. Anything new that moves files belongs in it.
- Tests that care whether a file was read stand in for a reflink (`test_hashing`'s
  `reflinks`): on ext4 staging makes real copies, which lazy hashes on the way.
- New settings: add to `SETTINGS` in `spec/settings.py` (a hopper's shape, its
  name, folders and code, is the contract's `SHAPE`), with a place and a key in the
  stack's JSON, a field in `Config`, and document them in
  `docs/parameters.md` (`test_every_setting_is_documented` checks both) and
  `docs/stack.md`. `test_docs.py` holds `docs/stack.md` and `docs/spec.md` to the
  code: every field, default, error and example in them.
  Variables hopper sets for scripts go in `SCRIPT_VARIABLES`.
- New request actions: `inbox.ACTIONS`, a handler in `controls.py`, a CLI
  command, `docs/interface.md`.
- `view` results are what the web UI reads: change both together
  (`status`'s `process` and `postprocess` are objects since 0.8).
- The web UI: `python3 -m hopper_stack --root DIR` (as a user, or root with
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
- Processors must run by hand as well as under hopper: take paths from the
  two arguments (`in_job`), hopper's variables through `_hopper.sh` (which
  sources the processor's `test.sh` when `HOPPER_ENABLED` isn't 1), helpers
  from the script's own folder. They're tested in their own repositories;
  `tools/adapter` refreshes their `_hopper.sh` (and `_each.py`).
- A source's kind is decided in one place, `contract.source`: a path is a
  folder, an address a repository, a bare word hopper's own. `read_process`
  and `read_postprocess` say which bare words are hopper's; a step can't
  take one of hopper's names, nor two steps one name.
- Setup runs in `Manager.prepare`, after the folders and the lock and
  before recover: until it succeeds the manager isn't ready (status "no
  script", the "setup" alert) and retries every scan. Repositories are
  cloned one per address and ref (`setup.clone_folder`), so `repo.sync`
  never has to tell two repositories apart.
- One glob rule: pathlib's `PurePath.full_match` (Python 3.13), case ignored,
  an unanchored pattern allowed to start in any folder. It's in
  `hopper/spec/rules.py` with the templates, and nowhere else: `move` imports
  it. In the image hopper is installed; by hand `move` finds the clone it's in;
  a job runs its own copy of `move`, so the tests put the clone on the jobs'
  `PYTHONPATH` (`helpers.Env`).
- `all` and `none` are whole commands in a word (`contract.WHOLE`): `move *`
  and `move ""`. Like `none`, `all` is recorded as itself, with no arguments.
- `none` is `move ""` (`Command(Source(hopper, move), ("",), "none")`): move
  runs, places nothing, every file set aside, and says nothing about an
  empty glob that stands alone. A job records it as `none` with no arguments.

## Things learned the hard way

- FileBot in strict mode won't choose between two shows that fit a file
  ("Multiple options for ambiguous file path: PATH: [A, B]") and exits 3
  when it renamed nothing. hopper-filebot answers from `ids.txt` (yours to
  write, in the workspace): a second run over the answered files, moved
  inside the job folder into a release folder named with the ID, which
  FileBot reads. The question is the set of candidates, in any order; the
  candidates' IDs are looked up by `_lookup.groovy` (names passed in a file,
  never as code). Tested in hopper-filebot's own repository.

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
- Step settings are shell command lines (`contract.split_commands`):
  `notify cleanup` is notify with an argument, `notify; cleanup` is two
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
  (see `library/postprocessors/notify/postprocess`).
- Explain in plain terms. The owner knows Python and Unix well, SQL and
  testing less. Every module's docstring says what it's responsible for.
- No dependencies beyond Python's standard library. Tools the image carries
  (git, the docker CLI, Apprise in its own venv at /opt/apprise) are run as
  commands, never imported.
- Messages: everything goes through `notify.send` (scripts: `hopper notify`),
  to APPRISE_URLS (failures to APPRISE_URGENT_URLS when it's set; a sender's
  `--urls NAME` to the variable NAME, a name and never URLs). Never print, log or record a URL from it, only its schemes
  (`notify.schemes`), and run anything Apprise says through `notify.mask`.
  The URLs must never be a `HOPPER_` setting or a step's argument: the config
  snapshot and the web UI show those. Alert titles say what happened without
  the hopper's name (`send` adds `hopper NAME: `).

## Status

- 0.8.0 (#20, merged 2026-12-10): processors and postprocessors named by
  their sources, from the organizations `PROCESSORS` and `POSTPROCESSORS`
  name; `contract.py`, `setup.py`; `library/`; `examples/modules`,
  `tools/module-repo` and the module stand-ins removed; the web UI's red
  sleeve for a consuming processor. hopper-yard and hop move to the
  contract in the same change (hopper is a submodule of hopper-yard).
- 0.11.0: a postprocessor is a folder with a `postprocess` in it. Part of a
  larger plan (the project's `claude/hopper/repositories.md`): next, the two
  template repositories, which replace `template/` and `tools/adapter`
  (`simulate.md`).
- 0.12.0: `hopper/spec`, the stack's JSON, `.hopperstack`. hopper-yard uses it
  since 0.10.0.
- 0.13.0: schema 4, a hopper's `config.json`, `HOPPER_HASH`. Recorded and not used yet: the
  fingerprint, for a breaker that stops a file going round for ever, and "seen before"
  (the project's `claude/hopper/refactor.md`, "Content identity").
- 0.14.0: `hopper/spec/rules.py`, `{num:}` and `{repeat:}`, and the `clash` step (the
  project's `claude/hopper/clash.md`). A step of the owner's changes no files: what does is
  hopper's own. Next: hop in a repository of its own, then the
  web UI as `hopper-stack`; hopper-yard writing each hopper's config.json and comparing digests.
- Then: hints for
  leftovers (design.md's open questions); building and publishing both
  images from Gitea (`REGISTRY`, `PULL_POLICY` in `.env` are ready for it).
- To confirm on the NAS: the docker CLI against DSM's Docker (`hopper
  check`), that `hopper run` as root can chown its data folder on DSM
  (Synology ACLs), the Docker socket's group there, that DSM's Docker takes
  the web UI's `cap_drop`, `read_only` and `no-new-privileges`, and that
  the UI's container reads the data folders as PUID. The processors' own
  open questions are in their repositories.
- Earlier versions: `CHANGELOG.md`.
