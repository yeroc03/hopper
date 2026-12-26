# Changelog

What changed in each version, and what to do when upgrading. The docs
describe the current version only; this is where the older names live.

## 0.20.0: the clash folder

**Every clash leaves its finished file in `.clash/`**, in the job's unprocessed folder, by the name it wanted, beside
the original as it arrived ([clash](docs/builtins.md#clash)). Until now what a processor had made of a file that
clashed was kept only when `clash` was among the steps, in `_finished/`, and otherwise thrown away.
- `clash` empties the folder by its rules. Without it, the files stay. It can be added later: `hopper post` then
  places the clashes of older jobs, those a processor had changed too.
- **`cleanup` empties it by default** (`/.clash/**` is in its list).
- Files the processor made whose names were taken go there too, not to `_extras/`.
- It's hidden, so a hopper watching the unprocessed folder takes each file once.

**What `revert` takes back that the processor made goes to `.revert/`**, not `_extras/`. `cleanup` leaves it unless
your own globs name it.

**`hopper check`** warns when `cleanup` comes before `clash` and would empty the folder first, and says what `cleanup`
with `delete` does to clashes when there's no `clash`.

When upgrading:
- **A `cleanup` with globs of its own, or a `CLEANUP_PATTERNS`, doesn't empty the clash folder.** Add `/.clash/**` to
  it if you want that.
- `cleanup; clash` has to become `clash; cleanup`.
- With a plain `cleanup` and no `clash`, files the processor made whose names were taken are now thrown away. They
  used to stay in `_extras/`.
- What's in `_extras/` already stays there, and `clash` finds it.
- Other clashes of jobs from before have no finished file: `clash` leaves them and says to `hopper retry` the job.
- A hopper watching the unprocessed folder no longer sees files the processor made, which were in `_extras/`.

## 0.19.0: a `.graph` is read too

**`graph.read` opens a [`.graph`](docs/spec.md#a-graphs-file)**, and `graph.to_design` gives the stack it was made from:
nothing was ever lost in one. So another program can change a stack and hand it back.

A `.graph` says some things twice, a splitter's rules and the lines they make among them. **`graph.check`** refuses
one where the two disagree, and says which line or folder, rather than take one of them without a word.

When upgrading: nothing.

## 0.18.0: one graph

**`hopper.spec.old_graph` is gone.** It stayed until nothing was drawn from it: hopper-yard's board moved to
[`hopper.spec.graph`](docs/spec.md#graph) in its 0.13.0, and hopper-stack's lanes do in its 0.2.0. Where to draw something
is the drawer's own to say, so the lanes' columns went there with them.

`graph.filled_by(found, name)` is new: every folder a hopper fills.

When upgrading: nothing, for a hopper. For a program that uses the library, what `old_graph.Graph` told is
[asked of the graph](docs/spec.md#graph).

## 0.17.1: what a compose file can say, a stack can

Two things of a hopper's service had no place in a stack's JSON:

- **More than one env file**: `docker.env_file` can be a list ([stack](docs/stack.md)).
- **A secret of hopper's that's blank by default** (`HOPPER_GIT_TOKEN: ${GIT_TOKEN:-}`). Resolved, it's left out. It
  was refused, as a secret with a value.

When upgrading: nothing.

## 0.17.0: the graph, on networkx

**`hopper.spec.graph` is a new graph** ([the spec](docs/spec.md#graph)). It opens a `.stack` with
[networkx](https://networkx.org), hoppers and folders as its nodes. It can be asked things (who feeds
whom, circles, pipelines), changed, and saved as a `.stack` again. A splitter's lines say which files go
that way. `graph.write` gives the text of a `.graph`, a stack with every line worked out in it.

Only that module needs networkx (`pip install networkx`, or `hopper[graph]`). hopper itself and
its image are as they were.

When upgrading: nothing, for a hopper. For a program that uses the library, the graph there was is
`hopper.spec.old_graph` now, unchanged, until nothing is drawn from it any more.

## 0.16.0: a stack as it's designed

**A stack's JSON comes in two forms** ([stack](docs/stack.md)). The one there was is a `.json`:
resolved, with every folder and every default written in. The new one is a `.stack`: the same
fields, saying only what somebody chose. It can hold variables (`${BOOKS}/sorted`), a hopper that
has no input yet, and folders nothing uses yet. `hopper.spec.design` reads and writes it, and
resolves it with an env file's values.

A hopper runs from a `.json`, as before, and refuses a `.stack` by name.

`docker` can hold any key of a hopper's container (`mem_limit`, `labels`), in both forms. It had
three, and refused the rest.

When upgrading: nothing, for a hopper. For a program that uses the library, `hopper.spec.stack` is
`hopper.spec.resolved` now, and its `Stack` is `Resolved`; what they do hasn't changed.

## 0.15.1: the processor template is a repository

`template/` and `tools/adapter` are gone. A new processor starts from
[hopper-processor-template](https://github.com/yeroc03/hopper-processor-template) (a step from
[hopper-postprocessor-template](https://github.com/yeroc03/hopper-postprocessor-template)), whose
`_simulate.sh` replaces `_hopper.sh` and `test.sh`: `./process SAMPLES OUTPUT` runs one by hand.
hopper itself runs as before.

When upgrading: nothing. A processor of your own that still carries `_hopper.sh` has its own copy and
keeps working. `tools/hopper.bash` stays where it is.

For hopper-stack, whose tests stand on `tests/helpers.py`: `TEMPLATE` and `Env.script`'s `"file"`
kind are gone. It uses neither.

## 0.15.0: the web UI is hopper-stack

**The web UI has a repository of its own**, [hopper-stack](https://github.com/yeroc03/hopper-stack),
and its image and command are called `hopper-stack` (they were `hopper-web`). It's the same page,
built on the same `view` and `inbox`, with hopper as a submodule. This repository builds only the
`hopper` image now.

When upgrading:
- build `hopper-stack` from its clone (`docker compose -f build.yaml build` there), or pull it;
- in your compose file, the UI's `image:` is `hopper-stack:<its tag>`. `compose.yaml` here reads
  `STACK_TAG` for it, since the two are versioned apart now (`.env.example`). A `hopper-web` image
  you already have keeps working until you change it;
- the UI reads its own database schema: take up a hopper with a new one together with a hopper-stack
  that reads it. A UI meeting a newer database still says so, and only draws that hopper.

## 0.14.0: clash, and one reading of the rules

**`clash`, a step of hopper's own** ([clash](docs/builtins.md#clash)), for a file whose name is
already taken in the output folder by a different one. Such a file is set aside; with this step
it's placed under another, free name, by rules like `move`'s:

```yaml
HOPPER_POSTPROCESS: clash *.mkv "{parent}/{stem}{num: - alt%d}{suffix}"; cleanup; notify
```

On its own, `clash` gives `Film (1).mkv`. Nothing is overwritten, and without the step nothing
changes. `{num}` and `{repeat}` are the fields for it: empty at first, then a number, or a text
repeated. `move` takes them too, and there they're always empty.

**A step of yours changes no files.** The rule was that it may delete leftovers. What changes
files is one of hopper's own (`delete`, `cleanup`, `clash`), so that hopper knows. A leftover a
step deletes is still noted as `trashed`.

**Globs and templates are read in one place**, `hopper/spec/rules.py`, by `move`, the steps and,
from its next version, hop.

**Fixed, all three after a power cut or a kill** while a job is finished whose processor changes
files (beets), and one of its files clashes:
- an original copied back could be left half written, or empty;
- what the processor made of the file could be taken for a new one, in `_extras/`;
- the job could be stuck on "Directory not empty" for good.

When upgrading:
- a step of yours called `clash` has to be renamed;
- `move`'s script, run by hand, needs the clone of hopper it's in: copied out alone it no longer
  runs;
- for a job from before 0.14.0, `hopper post` with `clash` places a file as it arrived, also if the
  processor had changed it: hopper kept no note of that until now.

## 0.13.0: each fact in one place, a hopper's own JSON, and hashes

**The database is laid out afresh** (schema 4), so that each fact is in one place
([design](docs/design.md#what-the-database-keeps)):
- every arrival in the input folder has a row of its own, and what a job took stays on record
  whatever happens to the file later;
- why a file was set aside is kept apart from what has happened to it since. Sort a leftover by
  hand, clean it up or send it through again, and the reason is still there;
- every configuration the hopper has run with is kept, and each job knows its own. A job from
  before you changed the hopper's folders is reverted and retried where its files are;
- a job's counts are counted, not stored. After a retry the stored ones were wrong.

**A hopper can be given its settings as a file**, `/config/config.json`
([a file instead of variables](docs/parameters.md#a-file-instead-of-variables)): a stack as JSON,
with secrets as references. Variables still work, and win over it. Either way the hopper writes
what it runs with to `data/config.json`, with no secret's value in it, and `hopper status --json`
has its digest.

**`HOPPER_HASH`** (`greedy`, `lazy`, `none`; [hashing](docs/parameters.md#hashing)). A file that
hopper has read in full keeps its sha256 with it, so the next time it's compared with
another, or another hopper takes it, it needn't be read again. `lazy`, the default,
hashes only what is read anyway; `greedy` hashes every arrival while the hopper waits.

**In the web UI:**
- why a file was set aside, and under it what has happened to it since;
- a file followed from the hopper that set it aside to the one that tried it next, with the
  reason from each.

`delete` checks more before it removes an original: the inode's generation, and the first and last
MiB if anything has touched the file since.

In `view`'s results a file has `why`, `fate`, `decision`, `said`, `sha256` and `placed_sha256` as well,
and `reason` is why and fate in one line.

When upgrading:
- **update the web UI's image with the hoppers'**: an older one can't read the new database. A
  hopper that hasn't restarted yet is only drawn by a newer one;
- each hopper upgrades its database when it starts (a second or two for thousands of jobs), and
  keeps the old one beside it, `data/hopper.db.v3`. Delete that once you're happy; to go back to
  0.12, put it back as `hopper.db` (what happened in between is lost).

## 0.12.1: the spec, written down

**[The spec](docs/spec.md)** explains what a hopper and a stack are as data, and the
library's structures in Python. **[A stack as JSON](docs/stack.md)** has every field now,
with its type, its default and the setting it is, and what's refused. Both are
tested against the code.

In a stack's JSON:
- a folder is written without a slash after it, so `/volume2/movies/sorted/` and
  `/volume2/movies/sorted` are the same text;
- an empty `temp_patterns` is an error. It was taken as hopper's own list.

Nothing to do when upgrading.

## 0.12.0: the spec, a stack as JSON, `.hopperstack`

**`hopper/spec`** is a library: what a hopper and a stack are, in one place, for
hopper, hopper-yard and hop. It touches no disk and needs nothing else of
hopper's. The contract moved into it (`hopper.contract` is
`hopper.spec.contract`), with every setting and default, move's rules, all of
`hopper.toml`, and how a stack's hoppers join.

**A stack can be written as JSON** and read back ([stack](docs/stack.md)). Nothing
uses it yet: a hopper is still set up from its environment.

**`.hopperstack`** is where the folders between a stack's hoppers go,
`<share>/.hopperstack/<stack>/<the hopper fed>`. A hopper that watches one has its
relative and default folders beside `.hopperstack`, not inside it.

**The web UI's lanes:**
- a splitter (`move` with rules) feeds only the hoppers its rules reach. Before,
  every hopper watching a folder inside its output counted;
- a hopper that watches what another sets aside is in its lane.
- a splitter whose output is `.hopperstack/<stack>` has its lines drawn straight to
  the folders it fills.

**Revert** leaves a splitter's branch folders standing when they empty: another
hopper watches each one, and said its input folder was gone.

A folder setting that still has a variable in it (`$MOVIES/sorted`: nobody filled
it in) is an error now. It was a folder of that name, beside the input.

In `status`'s JSON, a source's `kind` is `standard`, `git` or `path` (they were
`hopper`, `git`, `folder`).

Nothing to do when upgrading.

## 0.11.0: a postprocessor's entry point is postprocess

**A postprocessor is a folder with an executable `postprocess` in it**, as a
processor is one with a `process`. Until now it was a single file: in a
repository, the executable named like it (`print/print`); by a path, the
script itself. The call is the same, `postprocess UNPROCESSED OUTPUT CHANGES
[arguments]`, and so is how `HOPPER_POSTPROCESS` names a repository.

- A step named by a path is a **folder** now, called by the folder's name.
- A step can use the files beside it (`$(dirname "$0")`): its whole folder is
  linked into place. Only the script was before, so a helper wasn't found.
- hopper's own `notify` is `postprocessors/notify/postprocess` in the library.

**`.hoppertest`**, in a processor's folder, is left out of the job's copy and
the checksum, as `.git` is. It's where a processor run by hand will keep its
samples.

**Upgrading.** A step from before is refused: the hopper waits, "no script",
and its history, the alert and `hopper check` say what to rename.

| Before | Now |
|---|---|
| a repository's `print/print` | rename it to `print/postprocess` |
| `/volume1/scripts/stash.py` in `HOPPER_POSTPROCESS` | `/volume1/scripts/stash`, the script moved to `/volume1/scripts/stash/postprocess`; the mount names the folder |
| `${POSTPROCESSORS}/jellyfin.git@v1.0`, `webhook`, `calibre-add`, `stash` | `@v2.0`, the first tag with a `postprocess` |

Tag a postprocessor's repository before renaming its executable: a hopper on
0.10 pinned to that tag keeps working until it's upgraded. One that follows
the branch stops at its next restart.

## 0.10.1: all

**`all`** is `move *`: every file placed, as it arrived. It's the other end
of `none` (`move ""`), one word for a whole command, so it takes no
arguments. An unset `HOPPER_PROCESS` already did this; now it can be said.

Nothing to do when upgrading.

## 0.10.0: failures somewhere louder, and notify's own places

**`APPRISE_URGENT_URLS`.** When it's set, every failure goes there instead
of `APPRISE_URLS`: a failed job's `notify`, an alert that's an error, a
script's `hopper notify --type failure`. Gotify's priority is part of its
URL, so this is how failures arrive at a higher one
(`gotify://HOST/TOKEN?priority=high`), or reach email as well. Unset,
nothing changes: failures go to `APPRISE_URLS` as before.

**`--urls NAME`**, on `hopper notify` and the `notify` step (and
`_hopper.sh`'s `notify`): the message goes to the URLs in the variable
`NAME` instead (`notify problems --urls EMAIL_URLS`). Always a variable's
name: URLs given there are refused, since a step's arguments are kept and
shown. `hopper check` checks each variable a step names.

**`notify success`**: only jobs that placed everything, the mirror of
`notify problems`. Both, or neither, is every job.

Nothing to do when upgrading. To use the new pieces, add the variables to
`.env` and the services' environment, and refresh processors' `_hopper.sh`
with `tools/adapter` if they'll pass `--urls`.

## 0.9.1: move's {choose:N}

**A fan-out that shares work.** `move` has a field for spreading files over
several hoppers doing the same job, encoders on several machines, say:

```yaml
HOPPER_PROCESS: move *.mkv *.mp4 "enc{choose:3}/{parent}/{name}"
```

`{choose:N}` is a number from `0` to `N-1`, worked out from the name of the
file's release (what arrived at the top: its folder, or the file itself). A
release's files stay together, and the same release always gets the same
number. It's a hash (SHA-256), so the split is even over many releases and
can be lumpy over a few. `{choose}` without a number is refused.

## 0.9.0: jellyfin and webhook, postprocessors of their own

**hopper's own steps are the ones only hopper can do, and notify.**
`delete` and `cleanup` need hopper's record of each file, and `notify`
sends where hopper's own alerts go, so they stay. `jellyfin` and `webhook`
needed nothing of hopper's: they're repositories of their own now, in the
`hopper-postprocessor` organization (on GitHub, `hopper-jellyfin` and
`hopper-webhook`), as `calibre-add` and `stash` are, each with its README,
`hopper.toml` and `test.sh`. The image no longer carries them.

Upgrading: write each one by its repository.

```yaml
      HOPPER_POSTPROCESS: cleanup; notify; jellyfin
# becomes
      HOPPER_POSTPROCESS: cleanup; notify; ${POSTPROCESSORS}/jellyfin.git@v1.0
```

and `webhook URL` becomes `${POSTPROCESSORS}/webhook.git@v1.0 URL`. They
take the same arguments and variables (`JELLYFIN_URL`, `JELLYFIN_TOKEN`,
`WEBHOOK_URL`). A bare `jellyfin` or `webhook` is refused, and the message
says what to write instead.

## 0.8.0: processors and postprocessors, named by their sources

**A hopper says exactly where its code comes from.** The first word of
`HOPPER_PROCESS`, and of each step in `HOPPER_POSTPROCESS`, is its source:
a bare word is hopper's own (`move`, also `copy`, `cp`, `mv`, `rename`, and
`none`, which is `move ""`; the steps `delete`, `cleanup`, `notify`,
`jellyfin`, `webhook`), an address a repository at `@` a tag, branch or
commit, which hopper clones into its data folder, a path a folder (a
processor) or a file (a step), mounted at its own path. "Module" is now
**processor**; a step's code is a **postprocessor**. Setup puts them in
place before anything runs (`data/process`, `data/postprocess`, linked from
`/process` and `/postprocess`), afresh each time, and the hopper waits ("no
script", with the reason) until it can. What a hopper is lives in one
module, `hopper.contract`, which hopper-yard and hop use too.

Upgrading, for each hopper:

| Was | Now |
|---|---|
| `HOPPER_PROCESS: . ARGS` with a module mounted at `/process` | `HOPPER_PROCESS: ${PROCESSORS}/NAME.git@TAG ARGS`, and no mount; or the folder's path, mounted at its own path, for one you're working on |
| `HOPPER_PROCESS_REPO: URL@TAG` | that, as `HOPPER_PROCESS`'s first word |
| `HOPPER_PROCESS` unset (`.`) | unset is now `move`: every file placed as it arrived |
| a module's `process.sh` (any `process.*`) | an executable `process`, no suffix |
| a module's `postprocess/` steps (`calibre-add`) | a postprocessor of its own: `${POSTPROCESSORS}/calibre-add.git@TAG` |
| your steps mounted at `/postprocess`, named or `*` | each named by its source: a repository, or a file's path |
| `HOPPER_POSTPROCESS` unset (every script in `/postprocess`) | no steps |
| `HOPPER_PROCESS_DIR`, `HOPPER_POSTPROCESS_DIR` | gone |
| `HOPPER_LIBRARY_DIR` `/usr/share/hopper/scripts` | `/usr/share/hopper`: `processors/move`, `postprocessors/` |
| `null`, `gotify`, `.`, `*` | unknown words now: `none`, `notify`, a source, a step named by its source |

`.env` gains `PROCESSORS` and `POSTPROCESSORS` (the Gitea organizations
`hopper-processor` and `hopper-postprocessor`, as their addresses) and
`GIT_TOKEN`, passed as `HOPPER_GIT_TOKEN`.
`hopper check` says what each source will run, and warns about a
repository not cloned yet.

- **A processor says what it is** in an optional `hopper.toml`:
  `consumes = true` (its inputs become something new) and `[needs] docker
  = true`. The web UI paints a consuming processor's sleeve red, and shows
  where the processor comes from and the commit it's at.
- **The web UI's `status`** gives the processor and steps as objects
  (`label`, `written`, `name`, `kind`, `source`; the processor's `consumes`
  and `commit`), not lists of words; `module` is gone.
- **Gone with the old way**: `examples/modules` (the processors are
  repositories of their own, tested there), their stand-ins in
  `tests/bin`, and `tools/module-repo`; `tools/adapter` copies hopper's
  current `_hopper.sh` into processors' clones. The template's entry point
  is `template/process`.
- `tools/hopper.bash` finds a hopper's container as `hopper-NAME` or
  `hopper-STACK-NAME` (hopper-yard's).

### Also in 0.8.0

**The web UI's board**: a paused hopper has a white lid over its funnel's
mouth (was a bar in front of it); an output fills from the moment its job
starts placing, and for a few seconds after, so a quick placing is seen (it
used to fill only while the page caught the job publishing, which a placing
of renames is over long before); the board looks every 2 s while a job runs.
The web UI's image only.

**The images build from their own file**, `build.yaml`: `docker compose -f
build.yaml build` (was `docker compose --profile build build`). It needs no
`.env`: compose fills in every `${...}` in a file before doing anything, so
building from `compose.yaml` stopped at the group's required settings
(PUID, GOTIFY_TOKEN, FILEBOT_LICENSE ...), which an image never uses.

**The Gitea token can sit in the env file** with the group's other secrets:
`HOPPER_GIT_TOKEN`, the token itself, beside `HOPPER_GIT_TOKEN_FILE` (still
read; not both). It's a secret, not a setting: never in the config snapshot,
`hopper check` or the web UI, not given to scripts or to git's environment.
Every hopper of the group gets it from the env file; only one with
`HOPPER_PROCESS_REPO` uses it.

**A hopper comparing big files is no longer called down.** Publishing
compares every name already taken in the output folder byte for byte, which
on a rerun of big files takes minutes inside one turn of the loop; the
heartbeat waited for the turn to end, so after two minutes the web UI showed
the hopper "not running", and `hopper health` failed (Docker marked the
container unhealthy). The comparison now
keeps the heartbeat going. The hopper's image only.

**The web UI's board is drawn with hopper-yard's shapes**, and shows what
each hopper is doing on them. Nothing to change when upgrading: the web UI's
image only.

- A hopper is a funnel, a shaft and a side pipe (steel, or grain); its module
  a green sleeve with its name; its steps as bands where they act (`delete` on
  the funnel's bell, `cleanup` on the side pipe, the rest at the outlet). A
  folder is a bowl or a pipe by what joins it; each hopper's unprocessed
  folder is drawn too, and opens the Unprocessed tab for it.
- Loops for what's happening (files settling, a job staging, running,
  placing), and a tally under each folder's name: waiting, left, the last
  job's change.
- Across or down, steel or grain: two switches, remembered in the browser.
- `view.status` gains `module`: a module from git's repository name, never its
  address (`view.repo_name`), for the sleeve.
- The board's subtitle ("2 hoppers, all running ...") shows again: its
  function had stopped returning it.
- **A link to the group's stack in hopper-yard**, in the bar, when the web UI
  is told where hopper-yard is: `--yard URL`, or `YARD_URL` in its
  environment (the stack's env file). `/api/summary` gains `yard`, the link,
  or null. hopper-yard links to each deployed stack's web UI the other way.

## 0.7.0

**move reads like cp and mv: the files, then where they go.** A rule's globs
now come before its template, the order everyone reads without being told:

```yaml
HOPPER_PROCESS: >-
  move
  *.jpg *.jpeg  pic/{parent}/{name}
  *.txt *.md    text/{parent}/{name}
  other/{parent}/{name}
```

Globs collect until a template closes the rule. Globs with no template after
them are placed as they arrived (`copy *.mkv` and `move *` are unchanged), and
a template with no globs is still the catch-all, last.

- **Globs are pathlib's own rule**, `PurePath.full_match`, in `move`,
  `delete` and `cleanup`, instead of a copy of it. That needs **Python
  3.13**: both images, CI and `requires-python` move to it. By hand on an
  older system Python, `uv run move.py ...` (the script declares 3.13).
- **An empty glob (`""`) is allowed**, with a warning ("an empty glob names
  no file"): `move ""` places nothing, every file set aside. In compose it's
  usually an unset variable, which the warning shows in the job's log.
- `move.py`'s messages begin `move:` under any of its names, and leftovers
  say "no rule names it (...)". `move --check` prints one rule per line:
  `*.jpg -> pic/{name}`.
- `move.py` is shorter: one set of files, each rule taking what its globs
  name from what's left; templates filled by `str.format_map`; each new path
  checked in one place (`path_invalid`).

Upgrading: swap every template in a `move`, `copy` or `rename` setting to the
end of its globs. A setting left in the old order is refused, never read some
other way: `hopper check` says the first template "has no globs, so it takes
every file", and a job using it fails with every file set aside raw.

| Up to 0.6 | From 0.7 |
|---|---|
| `move pic/{name} *.jpg text/{name} *.txt` | `move *.jpg pic/{name} *.txt text/{name}` |
| `move "{mtime:%Y/%m}/{name}" *.jpg` | `move *.jpg "{mtime:%Y/%m}/{name}"` |
| `copy *.mkv`, `move {name}`, `rename "{parent}/x {name}"` | the same: a template alone, or globs alone |

## 0.6.0

**Every message through Apprise.** A hopper's messages (its own alerts, the
message after each job, and now anything a module wants to say) all go to
one place: the services in `APPRISE_URLS`, one or more
[Apprise](https://appriseit.com/services/) URLs, each written as Apprise
documents it for that service. Gotify, ntfy, Discord, Telegram, Pushover,
email and many more are a line each. [docs/notifications.md](docs/notifications.md)
has setting it up.

- `hopper notify [--type info|success|warning|failure] TITLE [BODY]`: a
  message, from you or any script, to the same place. It says where it
  went (`notify: sent to gotify`) or why it didn't.
- The **`notify`** step replaces `gotify`, with the same message and the same
  `problems` argument. It's sent as a success, a warning (files left over)
  or a failure, the type services like Discord show as a color.
- Modules get **`notify`** in `_hopper.sh`: `hopper notify` under hopper,
  printed by hand, and it never stops the script. Refresh the copy in a
  module of your own's repository (`tools/module-repo`) to use it.
- `hopper check` asks Apprise how many of the URLs it understands, and says
  where messages go by scheme only. URLs hold tokens, so nothing hopper
  shows, logs or records has more of them than that, and Apprise gets them
  in its environment, not its command line.
- The image carries Apprise (`APPRISE_VERSION`, 2.3.0) in its own venv; the
  web UI's image doesn't.
- Alert titles lose the doubled name: `hopper movies: no process script`,
  not `hopper movies: movies: no process script`. Their history lines read
  `no process script: ...`.

Upgrading:

| Up to 0.5 | From 0.6 |
|---|---|
| `GOTIFY_URL: http://gotify.home.lan`, `GOTIFY_TOKEN` | `APPRISE_URLS: gotify://gotify.home.lan/${GOTIFY_TOKEN}` (`https://` is `gotifys://`; a port or a path stays) |
| the `gotify` step, `gotify problems` | `notify`, `notify problems` |
| `GOTIFY_PRIORITY: 5` | `?priority=normal` on the URL |
| a failed job sent 3 priorities higher | the URL's priority, like every message; the type is failure, and the title says failed |

A hopper still naming `gotify` is told what to write instead, by `hopper
check` and when a job reaches the step; `GOTIFY_URL` and the rest get a
warning from `hopper check` and are otherwise ignored.

## 0.5.0

**The web UI, refined.**

- Titled **hopper (media)**: the group's name is its folder's name. Mount the
  group at the path it has on the NAS and pass it as `--root` (as
  `compose.yaml` now does); at the default `/hoppers` the title is just
  "hopper". The top right shows only the version (hover: the folder), and
  the browser's tab says what you're looking at first.
- The icon is the hopper bin, in the bar and as the favicon.
- On the board, a hopper is a funnel on its side, the wire from its input
  going into its mouth, then a box with its name, status, the running job
  (and for how long), the last job (and when) and a badge of how many files
  are unprocessed, which opens the Unprocessed tab for that hopper.
- Two new tabs. **Hoppers**: every hopper in one table. **Unprocessed**: every
  file waiting in an unprocessed folder across the group, by hopper and job,
  with why it was left and **Copy path** buttons; its count is on the tab.
- Breadcrumbs on a hopper's and a job's page, and one line per event in
  Activity.
- `GET /api/summary` (the bar along the top) and `GET /api/unprocessed[?hopper=]`;
  the board's answer gains `title`.

**Sorting by hand is noticed.** Every five minutes a hopper looks for what
its finished jobs left in the unprocessed folder, and records each file
that's gone (moved into the library by hand, or deleted) as **cleared**
(`extra-cleared` for a file the module made), rewriting `why.txt` and
removing the job's folder once it's empty. So the Unprocessed tab and every
count stay true. It doesn't look while the unprocessed folder is missing.
Revert and retry skip cleared files.

- `view.status`'s `leftovers` now counts files the module made as well as
  inputs, and real jobs only (a dry run's "would be unprocessed" was
  counted). `view.unprocessed` gives each file's `location` and each job's
  `extras`; `view.leftovers(h)`.
- `group.unprocessed`, `group.unprocessed_count`.

**Upgrading from 0.4:** `git pull`, `docker compose --profile build build`,
`docker compose up -d`. No schema change and no request change, so either
side works with the other. To get the group's name in the title, change the
`ui` service's volume and command as in `compose.yaml`.

## 0.4.0

**Two images.** The web UI is an image of its own, `hopper-web`, built from
the same commit as `hopper` and tagged with it (`docker build --target web`;
`docker compose --profile build build` builds both). Updating the UI no
longer restarts the hoppers, and the image on the network carries no docker
CLI, git or library.

- `hopper web` is gone from the `hopper` command; the UI's command is
  `hopper-web` (`--root`, `--port`, `--bind`, `--read-only`, and `--health`
  for its healthcheck).
- The UI becomes `PUID:PGID` before it serves, and refuses to start without
  `PUID`. `compose.yaml` runs it read-only, with every capability dropped
  but `SETUID` and `SETGID`, and without an init (it handles `docker stop`
  itself).
- `GET /api/health`, which reads no database. Every response carries
  `X-Frame-Options: DENY` and a `Content-Security-Policy` that allows only
  the page's own script.
- Versions can differ, so each side says so: requests carry `v`, their
  format, and a hopper refuses one newer than its own; a hopper whose
  database is newer than the UI is drawn in its lane and nothing else of it
  is read (a `new` problem; 409 for its page and requests).
- `compose.yaml` and `.env.example`: `REGISTRY`, `IMAGE_TAG` and
  `PULL_POLICY` name both images, so pulling them from a registry is a
  change to `.env`.

**Faster on a NAS's disks.** A job's files are recorded in a few
transactions instead of a commit (an fsync) per file and step: about 15
commits a job however many files it has, down from five per file. Placing
lists each destination folder once per job instead of once per file and
path part, the board reads each hopper's database once per refresh, and a
job's log is read from its end.

**Upgrading from 0.3:** `git pull`, `docker compose --profile build build`,
`docker compose up -d`. The `ui` service changed (its own image, no
`command: ["web", ...]`, no `<<: *hopper`): take it from `compose.yaml`. No
schema change. Update the hoppers and the UI together: a 0.3 hopper refuses
0.4's requests (it doesn't know `v`).

Also: the migration hints for 0.1's settings and 0.2's module layouts are
gone from the code (they're listed below), as are swatch's migration notes;
the docs describe 0.4 alone.

## 0.3.0

- `revert`: take what a job placed back out of the output folder, raw, into
  its unprocessed folder (a whole job or named files; `--check` first).
  Schema 3: `reverted`, `reverted_from`, extras' identities, indexes for
  following files between hoppers.
- `start`: a job now, without waiting for a quiet folder, even when paused.
  `start` and `revert` wait until the manager is ready.
- The web UI, one per group (then `hopper web`, in the hopper image): lanes
  drawn from the folders, trails and follow by path and inode, problems
  (circles, duplicate names, old schemas), revert, retry, start and dry runs
  from the page.
- Modules from git: `HOPPER_PROCESS_REPO` (`URL@ref`) and
  `HOPPER_GIT_TOKEN_FILE`; each job's history line names the commit it ran.

## 0.2.0

One folder per container, set up from the environment alone.

- `delete` and `cleanup` are built in and match globs; `retry` puts
  leftovers back where they arrived; one library script, `move` (also
  `copy` and `rename`), with templates and first-match rules; `none` built
  in; `HOPPER_FIRST_SCAN` and `reset` take `now`/`all`.
- One process contract: a module is one `process.sh` at its top, run as
  `process.sh INPUT OUTPUT [arguments]`; `HOPPER_PROCESS` starts with `.`
  for it (the default). The adapter `_hopper.sh` (`each_file`, `in_job`,
  running by hand through `test.sh`) is in `template/`.
- Starting as root with `PUID`/`PGID` (no `user:`, `group_add:` or
  `nas-setup.sh`); job names carry the hopper's (`movies-0017`); tool
  container labels `hopper.job=<id>/<job>`; schema 2, upgraded from 1.

**Upgrading from 0.1:** data folders move from `data/<name>` to
`<group>/<name>/data`
(`mv /volume1/docker/hopper/data/movies /volume1/docker/hopper/media/movies/data`);
the database upgrades itself, and old jobs keep their names (`job-0017`).
A database holding several pipelines is refused: give each hopper its own.
FileBot's cache moved into the hopper's workspace, so the old
`filebot-movies` and `filebot-tv` folders can go.

| 0.1 | Now |
|---|---|
| `HOPPER_WATCH_DIR` | `HOPPER_INPUT` |
| `HOPPER_PROCESSED_DIR` | `HOPPER_OUTPUT` |
| `HOPPER_UNPROCESSED_DIR` | `HOPPER_UNPROCESSED` |
| `HOPPER_SCRATCH_DIR` | `HOPPER_WORKSPACE` (one hopper's: `.hopper/<name>`) |
| `HOPPER_CONFIG` (TOML) | gone: one hopper, set from the environment alone |
| `HOPPER_INSTANCE` | `HOPPER_NAME` |
| `HOPPER_SCRIPTS_DIR` | `HOPPER_PROCESS_DIR` and `HOPPER_POSTPROCESS_DIR` |
| `/scripts` | a module at `/process` |
| `cleanup` (a library script) | the `cleanup` built-in, same arguments |
| `HOPPER_FIRST_SCAN=null`, `hopper reset null` | `all` |
| `HOPPER_POSTPROCESS: -` | `none` |
| `user:`, `group_add:`, `DOCKER_GID`, `nas-setup.sh` | gone: `PUID` and `PGID` |
| `BY_DATE_FORMAT` | `move "{mtime:%Y/%m}/{name}"` |

| A library script, or a module layout, before | Now |
|---|---|
| `copy` | `copy` (the same) |
| `flatten` | `move {name}` |
| `by-date %Y/%m` | `move "{mtime:%Y/%m}/{name}"` |
| `prefix %Y-%m-%d_` | `rename "{parent}/{date:%Y-%m-%d_}{name}"` |
| `prefix --file-date "%Y-%m-%d "` | `rename "{parent}/{mtime:%Y-%m-%d} {name}"` |
| `suffix _%Y%m%d` | `rename "{parent}/{stem}{date:_%Y%m%d}{suffix}"` |
| `null` | `none` |
| `archive` | the module `hopper-archive` in `examples/modules` |
| a module's `dir/` or `file/` entry; `HOPPER_PROCESS: filebot ...` | one `process.sh` at the module's top; `HOPPER_PROCESS: . ...` |
| `each`, for `file/` modules | `each_file` in the template's `_hopper.sh`, called from `process.sh` |
| a module's `_job.sh` | `_hopper.sh`, from `template/` |

## 0.1.0

The first version, designed from swatch (which followed Syncthing's events;
hopper watches the disk): several pipelines per container from a TOML file,
the library scripts, the media examples, the CLI and the read and request
interface. CI on every push and pull request: lint, the tests on ext4 and
btrfs, the real `Dockerfile` built and run against Docker.
