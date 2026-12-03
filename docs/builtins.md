# What ships with hopper

Everything a hopper can use without a module of yours: the library's
process script, postprocess steps hopper does itself, and the library's
postprocess scripts. Name them in `HOPPER_PROCESS` and
`HOPPER_POSTPROCESS`; [parameters.md](parameters.md) has every setting,
[examples.md](examples.md) puts them together, and
[scripts.md](scripts.md) is for writing your own.

| Name | Type | Invocation | Does |
|---|---|---|---|
| [`move`, `copy`, `rename`](#move-copy-rename) | process | `move [GLOB...] [TEMPLATE] [GLOB... TEMPLATE]...` | puts each file where a template says, choosing files with globs |
| [`none`](#none) | process, postprocess | `none` (or `null`), alone | nothing: every file is set aside raw / no steps |
| [`delete`](#delete-and-cleanup) | postprocess, built in | `delete [GLOB...]` | removes this job's originals from the input folder |
| [`cleanup`](#delete-and-cleanup) | postprocess, built in | `cleanup [GLOB...]` | throws away this job's matching leftovers |
| [`notify`](#notify) | postprocess | `notify [problems]` | a message per job, wherever the hopper sends its messages |
| [`jellyfin`](#jellyfin) | postprocess | `jellyfin` | asks Jellyfin to scan, when something was placed |
| [`webhook`](#webhook) | postprocess | `webhook [URL]` | POSTs a JSON summary of the job |
| [`*`](#every-script-in-postprocess) | postprocess | `*`, alone in its step | every script in `/postprocess`, in name order |

The first word of `HOPPER_PROCESS` names what runs: `.` is the module
mounted at `/process` (its `process.sh`, see [scripts.md](scripts.md)),
and the default when it's unset; `copy`, `move` or `rename` is the
library's script; `none` is nothing. Everything after the first word is
arguments.

Whatever a process module does, it works on the job's own copies of the
files: **your input folder is only ever changed by `delete`** (and by
`hopper retry`, which only puts files back). So `copy`, `move` and
`rename` are the same operation under three names, and the names say what
you mean, not what happens to your originals.

---

## Globs

Every built-in that chooses files takes globs, and they match the same
way everywhere (it's pathlib's rule): against the file's path where it
arrived in the input folder, case ignored, and never expanded by a shell
first, so they need no quotes.

| Glob | Matches | Doesn't match |
|---|---|---|
| `*.jpg` | `a.jpg`, `Album/CD1/a.JPG`: a name, at any depth | `a.jpeg` |
| `CD1/*.jpg` | `Album/CD1/a.jpg`: a folder and a name, at any depth | `Album/CD2/a.jpg` |
| `Album/*.jpg` | `Album/a.jpg` | `Album/CD1/a.jpg`: `*` never crosses a `/` |
| `/*.jpg` | `a.jpg`: a leading `/` means the top only | `Album/a.jpg` |
| `Sample/**` | everything inside any folder called `Sample` | a file called `Sample` |
| `**/*.nfo` | the same as `*.nfo` | |
| `[ab]*.txt`, `?.txt` | the usual: one of a set, one character | |

There's no `!` to leave something out: a glob names what a step acts on,
and what no glob names is left alone. Name the files you want.

---

## move, copy, rename

```
move [GLOB...] [TEMPLATE] [GLOB... TEMPLATE]...
```

One script, three names: write whichever says what you mean. It puts
each file where a **template** says, and **globs** choose which files.
Rules read like `cp` and `mv`: the files, then where they go. Nothing is
ever changed inside a file; only its name and folder.

```yaml
HOPPER_PROCESS: copy                                          # everything, as it arrived
HOPPER_PROCESS: copy *.mkv *.srt                              # those, as they arrived
HOPPER_PROCESS: move {name}                                   # everything, folders dropped
HOPPER_PROCESS: rename "{parent}/{date:%Y-%m-%d} {name}"      # a date in front of every name
HOPPER_PROCESS: move *.jpg *.jpeg "{mtime:%Y/%m}/{name}"      # photos into month folders
```

The three names are one operation because a module works on the job's own
copies: your originals are only ever changed by the [`delete`](#delete-and-cleanup)
step. `copy` then `delete` is, for your folders, a move.

### Fields

A template is a path inside the output folder, with fields in braces. For
a file that arrived as `Taxes/w2.pdf`, modified on 4 July 2024, in a job
that ran on 25 November 2026:

| Field | Is | Here |
|---|---|---|
| `{parent}` | the folder it arrived in (at the top: nothing) | `Taxes` |
| `{name}` | its name | `w2.pdf` |
| `{stem}` | its name without the extension | `w2` |
| `{suffix}` | the extension, with its dot (none: nothing) | `.pdf` |
| `{date}` | when the job ran, the same for every file of the job | `2026-11-25` |
| `{mtime}` | when the file was last modified (cameras, scanners and most copy tools keep it) | `2024-07-04` |

So `{parent}/{name}` is always where the file arrived, and
`{stem}{suffix}` is always `{name}`. The parts are pathlib's: only the
last extension counts (`archive.tar.gz` is `archive.tar` and `.gz`), and a
name starting with a dot has none (`.bashrc`).

A field takes a format after a colon:

- `{date}` and `{mtime}` take strftime codes, the same as `date +FORMAT`:
  `{date:%Y-%m-%d}`, `{mtime:%Y/%m}`, `{date:%H%M%S}`. Alone, they're
  `%Y-%m-%d`. Text between the codes stays: `{date:Scan %d %b}`.
- The others take Python's string formats: `{stem:.40}` cuts a name to 40
  characters.

Outside braces everything is literal, `%` included; `{{` and `}}` are a
brace. A `/` makes folders. Empty folder parts are dropped, so
`{parent}/{name}` at the top level is just the name. A template needs at
least one field: `scripts/{name}`, not `scripts/`.

### Rules

A word with a `{field}` in it is a template; any other word is a glob.
Globs collect until a template closes the **rule**: those globs, to that
template. Each file goes to the **first** rule whose globs name it, and is
moved once.

```yaml
HOPPER_PROCESS: >-
  move
  *.jpeg *.jpg *.heic   pic/{parent}/{name}
  *.txt *.md            text/{parent}/{name}
  other/{parent}/{name}
```

- **A template with no globs takes every file left**, so it can only come
  last: it's the catch-all. Without one, a file no rule names stays, and
  hopper sets it aside in the unprocessed folder with the reason ("no rule
  names it").
- **Globs with no template after them** go to `{parent}/{name}`: those
  files are placed as they arrived. `copy *.mkv` is that rule alone, and
  `move *` places everything.
- **No arguments at all**: every file, as it arrived.
- **`""`, an empty glob**, names no file. It's allowed, with a warning
  ("an empty glob names no file"): `move ""` places nothing, and every file
  is set aside. In compose an empty glob is more often an unset variable
  (`move "${TYPES}" books/{name}`), which the warning shows in the job's log.

A long rule list reads best on lines. `HOPPER_PROCESS` is always one
command, so new lines in it are only spaces: any YAML block (`>-` or `|`)
works.

**Up to 0.6 the template came first** (`move pic/{name} *.jpg`). Written
that way now, a template is followed by globs that belong to the *next*
template, and a template with no globs before it that isn't last is an
error, so `hopper check` refuses an old setting rather than reading it
some other way. Swap each template to the end of its globs.

### What stays, and why

A file stays where it is (so it's set aside, with the reason in
`why.txt`) when:

- no rule names it;
- its new path is taken by an earlier file of the same job (the first, in
  name order, wins: `move {name}` with two `cover.jpg` in different
  folders keeps one);
- the template gives it no path inside the output (nothing left, or a `..`
  made from a name).

A name already taken **in the output folder** is hopper's to decide when
it places the job: the same bytes make a duplicate, different bytes a
clash, which is set aside too. Nothing is ever overwritten.

### Checked before anything moves

The rules are checked first, and a mistake moves nothing: the job fails
and every file goes to unprocessed, raw. `hopper check` runs the same
check at start (`move --check RULES`, which also prints each rule as
`globs -> template`), so you see it before the first job:

| Written | Said |
|---|---|
| `move {nmae}` | no field `{nmae}` (and the list of fields) |
| `move "{name"` | expected `}` before end of string |
| `move *.{jpg,png} pics/{name}` | no field `{jpg,png}`: there are no braces in globs, write `*.jpg *.png` |
| `move x/{name} *.jpg y/{name}` | `x/{name}` has no globs, so it takes every file and the rules after it would never be used |
| `move /x/{name}`, `move ../{name}` | a template is a path inside the output |
| `move "{stem:%Y}"` | a date format on a name |
| `move "{{x}}"` | no field: write `{name}` (or another) |

### Run by hand, and from your own module

`move.py` keeps hopper's one contract, `move.py INPUT OUTPUT RULES...`,
so it runs on any two folders, no hopper needed (Python 3.13 or later; on
an older system Python, `uv run move.py ...` fetches one):

```bash
mkdir -p t/input t/output && cp ~/samples/* t/input/
/volume1/docker/hopper/repo/scripts/process/move.py t/input t/output '*.jpg' "{mtime:%Y/%m}/{name}"
```

What it couldn't move it lists, and writes to `t/.reasons`. Quote the
globs here: by hand, your shell would expand them first.

A module of yours can use it too: hopper gives every script
`HOPPER_LIBRARY_DIR`, so a module's `process.sh` can do its own work and
finish with

```bash
"$HOPPER_LIBRARY_DIR/process/move.py" "$input" "$output" "{parent}/{name}"
```

---

## none

```yaml
HOPPER_PROCESS: none
HOPPER_POSTPROCESS: none
```

One word, the same in both places: nothing. It must stand alone (`none
*.mkv` and `cleanup; none` are errors). `null` means the same, but YAML
reads a bare `null` as "no value" and compose then leaves the variable
unset, which quietly gives you the default instead: write `none`, or
quote `"null"`.

- **Process `none`**: nothing runs and nothing is placed, so every file
  of a job is kept raw in `_unprocessed/<job>/`, with a `why.txt` saying
  so. No module is needed.
- **Postprocess `none`**: no steps at all.

Unset is different from `none`: an unset `HOPPER_PROCESS` means `.`, the
module at `/process`; an unset `HOPPER_POSTPROCESS` every script in
`/postprocess`.

With your input folder only ever changed by `delete`, `none` is useful:

| Process | Postprocess | The input folder | Result |
|---|---|---|---|
| `none` | `none` | untouched | a journal: a raw copy of each batch, one folder per job |
| `none` | `delete` | emptied | an inbox moved into a holding area, batch by batch |
| `none` | `notify` | untouched | the journal, and a message per batch |
| `none` | `cleanup` | untouched | the journal, without the junk |

---

## delete and cleanup

Built into hopper, because only hopper knows each file's identity and
outcome. They're one operation on two folders: remove this job's files
that match the globs.

| Step | Globs | Removes |
|---|---|---|
| `delete` | default `*` (every file of the job) | the **originals** in the input folder, each only if it's still the file the job took (inode, size, modification time): a new download under the same name hasn't been processed, so it stays |
| `cleanup` | default `CLEANUP_PATTERNS`, else the junk list below | the job's **leftovers** in the unprocessed folder, and nothing else: never a placed file, never an original. Each is recorded as `trashed` |

The junk list: `*.nfo *.sfv *.srr *.url *.lnk *.exe *.md5 *.par2
Thumbs.db .DS_Store *sample.* *sample/**`.

```yaml
HOPPER_POSTPROCESS: delete                       # every original of the job
HOPPER_POSTPROCESS: delete *.mkv                 # only the videos' originals
HOPPER_POSTPROCESS: cleanup                      # the junk list
HOPPER_POSTPROCESS: cleanup *.txt *.aae Thumbs.db
HOPPER_POSTPROCESS: cleanup; delete; notify
```

Neither depends on the other, so their order doesn't matter. **Each alone
loses nothing**, because every file still has a copy somewhere:

| Steps | The original | The job's copy |
|---|---|---|
| neither | in the input folder | placed, or in the unprocessed folder |
| `delete` | gone | placed, or in the unprocessed folder |
| `cleanup` | in the input folder | junk copies gone |
| `delete` and `cleanup` | gone | junk copies gone: **gone for good** |

**Together they're the one combination that removes files for good**: a
junk leftover's original and its only copy. That's asked for, and
recorded (the name, the glob it matched, when), and `hopper check` says
so. Name the junk: `cleanup *` with `delete` throws away *everything* that
wasn't placed, including clashes (a changed file whose name was already
taken in the library) and files a module couldn't handle.

`delete` is what makes a hopper consume its input, so a hopper fed by
another hopper usually ends with it: the hand-off folder works like a
queue. A script in `/postprocess` called `delete` or `cleanup` is an
error.

| Variable | Default | |
|---|---|---|
| `CLEANUP_PATTERNS` | the junk list | globs separated by spaces, for a `cleanup` given none |

---

## notify

```
notify [problems]
```

A message for each job: what happened, counted, and the first few names
that reached the library. It goes where every message of the hopper's
goes, the places in `APPRISE_URLS` (Gotify, ntfy, Discord, email ...),
through `hopper notify`. A failed job is sent as a failure, with the
reason; one that left files as a warning, with where they wait; the rest
as a success. With `problems`, only jobs that failed or left files are
sent. Without `APPRISE_URLS` it says so in the job's log, and succeeds.

| Variable | Default | |
|---|---|---|
| `APPRISE_URLS` | (none: nothing sent) | one or more Apprise URLs: `gotify://gotify.home.lan/${GOTIFY_TOKEN}`; hopper's own alerts go there too |

[notifications.md](notifications.md) has setting it up, a URL for each
service, sending from a module, and upgrading from the `gotify` step it
replaced.

## jellyfin

```
jellyfin
```

Asks Jellyfin to scan its libraries, when the job placed something.

| Variable | Default | |
|---|---|---|
| `JELLYFIN_URL` | required | `http://jellyfin.home.lan:8096` |
| `JELLYFIN_TOKEN` | required | an API key (Dashboard > API Keys) |

## webhook

```
webhook [URL]
```

POSTs a JSON summary of the job: `{"hopper", "job", "result", "reason",
"counts", "changes": [{"status", "from", "to"}]}`. Written in Python, to
show that a script can be in any language.

| Variable | Default | |
|---|---|---|
| `WEBHOOK_URL` | the argument | where to POST, when no URL is given |

## Every script in /postprocess

```yaml
HOPPER_POSTPROCESS: "cleanup; *; delete"
```

`*` is every script in the folder mounted at `/postprocess`, in name order
(`10-first.sh` before `90-last.sh`), like `run-parts`. It takes no
arguments. An unset `HOPPER_POSTPROCESS` means `*` alone: a folder you
drop scripts into works without naming them. Alone in YAML, quote it:
`HOPPER_POSTPROCESS: "*"`.

A name in `HOPPER_POSTPROCESS` is looked for as a built-in (`delete`,
`cleanup`), then in `/postprocess`, then in the library, so a `notify.sh`
of yours replaces the library's.
