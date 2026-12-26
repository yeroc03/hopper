# What ships with hopper

hopper's own: the processor `move`, the steps hopper does itself, and the
steps in its library. Each is named by a bare word, as the first word of
`HOPPER_PROCESS` or of a step in `HOPPER_POSTPROCESS`, where any other
processor or step is named by its source ([scripts.md](scripts.md)).
[parameters.md](parameters.md) has every setting, and
[examples.md](examples.md) puts them together.

| Name | Type | Invocation | Does |
|---|---|---|---|
| [`move`, `copy`, `cp`, `mv`, `rename`](#move-copy-rename) | processor | `move [GLOB...] [TEMPLATE] [GLOB... TEMPLATE]...` | puts each file where a template says, choosing files with globs |
| [`all`](#all-and-none) | processor | `all` | `move *`: every file placed, as it arrived |
| [`none`](#all-and-none) | processor, postprocess | `none`, alone | process: `move ""`, every file set aside raw; postprocess: no steps |
| [`delete`](#delete-and-cleanup) | step, built in | `delete [GLOB...]` | removes this job's originals from the input folder |
| [`cleanup`](#delete-and-cleanup) | step, built in | `cleanup [GLOB...]` | throws away this job's matching leftovers |
| [`clash`](#clash) | step, built in | `clash [GLOB...] [TEMPLATE] [GLOB... TEMPLATE]...` | places a file whose name was taken, under another |
| [`notify`](#notify) | step | `notify [problems] [success] [--urls NAME]` | a message per job, wherever the hopper sends its messages |

In the image they're the library, `/usr/share/hopper` (`HOPPER_LIBRARY_DIR`):
`processors/move/process` and `postprocessors/notify/postprocess`. `delete`,
`cleanup` and `clash` are hopper's code: they change files, and only hopper
knows each file's identity.

`jellyfin` and `webhook` were here until 0.9.0: they're postprocessors of
their own now, in `hopper-postprocessor` (on GitHub, `hopper-jellyfin` and
`hopper-webhook`), named like any other:
`${POSTPROCESSORS}/jellyfin.git@v2.0`. A bare `jellyfin` or `webhook` is
refused, saying so.

Whatever a processor does, it works on the job's own copies of the files:
**your input folder is only ever changed by `delete`** (and by `hopper
retry`, which only puts files back). So `copy`, `move` and `rename` are the
same operation under several names, and the names say what you mean, not
what happens to your originals.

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

The names are one operation because a processor works on the job's own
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
| `{choose:N}` | one of `0` to `N-1`, the same every time for the same release | `{choose:3}`: `0`, `1` or `2` |
| `{num}`, `{repeat}` | for a name that's taken: [`clash`](#clash) fills them in. In `move` they're always empty | |

So `{parent}/{name}` is always where the file arrived, and
`{stem}{suffix}` is always `{name}`. The parts are pathlib's: only the
last extension counts (`archive.tar.gz` is `archive.tar` and `.gz`), and a
name starting with a dot has none (`.bashrc`).

A field takes a format after a colon:

- `{date}` and `{mtime}` take strftime codes, the same as `date +FORMAT`:
  `{date:%Y-%m-%d}`, `{mtime:%Y/%m}`, `{date:%H%M%S}`. Alone, they're
  `%Y-%m-%d`. Text between the codes stays: `{date:Scan %d %b}`.
- `{choose}` takes how many to choose from, and needs it: `{choose:3}`.
- The others take Python's string formats: `{stem:.40}` cuts a name to 40
  characters.

`{choose:N}` spreads files over `N` folders, so `N` hoppers can share the
work (a fan-out for parallel encoding, say):

```yaml
HOPPER_PROCESS: move *.mkv *.mp4 "enc{choose:3}/{parent}/{name}"
```

with one hopper watching each of `enc0`, `enc1` and `enc2`. The number comes
from the name of the file's release, what arrived at the top of the job (its
folder, or the file itself), so a film and its subtitles stay together, and
the same release always gets the same number, run after run. It's a hash
(SHA-256), not a count, so the split is even over many releases but can be
lumpy over a few: nine releases may well land 5, 3, 1.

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

### Run by hand, and from your own processor

`move` keeps a processor's one contract, `process INPUT OUTPUT RULES...`,
so it runs on any two folders from a clone of hopper's repository, with no
hopper running or installed (Python 3.13 or later; on an older system Python,
`uv run process ...` fetches one). The file alone isn't enough: it reads its
rules with the clone's `hopper/spec/rules.py`.

```bash
mkdir -p t/input t/output && cp ~/samples/* t/input/
/volume1/docker/hopper/repo/library/processors/move/process t/input t/output '*.jpg' "{mtime:%Y/%m}/{name}"
```

What it couldn't move it lists, and writes to `t/.reasons`. Quote the
globs here: by hand, your shell would expand them first.

A processor of yours can use it too: hopper gives every script
`HOPPER_LIBRARY_DIR`, so a processor's `process` can do its own work and
finish with

```bash
"$HOPPER_LIBRARY_DIR/processors/move/process" "$input" "$output" "{parent}/{name}"
```

---

## all and none

```yaml
HOPPER_PROCESS: all            # move *
HOPPER_PROCESS: none           # move ""
HOPPER_POSTPROCESS: none
```

The two ends of `move`: everything, or nothing. Each is a whole command in
one word, so it takes no arguments (`all *.mkv` is an error: that's `move
*.mkv`).

- **`all`** is `move *`: one rule, a glob that names every file, so every
  file is placed as it arrived. An unset `HOPPER_PROCESS` does the same;
  `all` says so. It's only for the process: there's no "every step".

`none` is the same word in both places: nothing. It must stand alone
(`cleanup; none` is an error).

- **Process `none`** is `move ""`: one rule, a glob that names no file, so
  nothing is placed and every file of a job is kept raw in
  `_unprocessed/<job>/`, with a `why.txt` saying so.
- **Postprocess `none`**: no steps at all, the same as leaving it unset.

Unset is different from `none` for the process: an unset `HOPPER_PROCESS`
places every file, as `all` does.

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
| `cleanup` | default `CLEANUP_PATTERNS`, else the junk list below | the job's **leftovers** in the unprocessed folder, and nothing else: never a placed file, never an original. Each is recorded as `trashed`. Its globs match a file's path in the job's folder there |

The junk list: `*.nfo *.sfv *.srr *.url *.lnk *.exe *.md5 *.par2
Thumbs.db .DS_Store *sample.* *sample/** /.clash/**`.

The last one empties the [clash folder](#clash): the finished files whose names
were taken. Globs of your own replace the whole list, so a `cleanup *.nfo`, or a
`CLEANUP_PATTERNS`, leaves the clashes unless you add `/.clash/**`. Files that
`hopper revert` took back (`.revert/`) go only when your own globs name them.

```yaml
HOPPER_POSTPROCESS: delete                       # every original of the job
HOPPER_POSTPROCESS: delete *.mkv                 # only the videos' originals
HOPPER_POSTPROCESS: cleanup                      # the junk list
HOPPER_POSTPROCESS: cleanup *.txt *.aae Thumbs.db
HOPPER_POSTPROCESS: cleanup; delete; notify
```

Neither depends on the other, so their order doesn't matter (but put
[`clash`](#clash) before `cleanup`, or there's nothing left for it). **Each alone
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
taken in the library) and files a processor couldn't handle. The default list
does it to one kind of file that isn't junk: something the processor *made*, whose
name was taken, when there's no `clash` step before it. An encode goes, and `delete`
takes its source.

`delete` is what makes a hopper consume its input, so a hopper fed by
another hopper usually ends with it: the hand-off folder works like a
queue. A step from a repository or a folder can't be called `delete`,
`cleanup` or `clash`.

| Variable | Default | |
|---|---|---|
| `CLEANUP_PATTERNS` | the junk list | globs separated by spaces, for a `cleanup` given none |

---

## clash

```
clash [GLOB...] [TEMPLATE] [GLOB... TEMPLATE]...
```

A clash is a file whose name is already taken in the output folder, by a
different file. hopper can't know which of the two you want, so it sets the new
one aside and leaves the choice to you:

```
_unprocessed/music-0017/
├── why.txt
├── Some Album/01.mp3                 as it arrived
└── .clash/
    ├── Artist/Album/First Song.mp3   as the processor finished it, by the name it wanted
    └── Artist/Album/cover.jpg        made by the processor: it has no original
```

That's so for every clash, whatever the steps. When the processor only renamed a
file, the two are one file with two names, and take no more space than one. The
folder's name is hidden, so a hopper that watches the unprocessed folder takes the
file once, as it arrived; `why.txt` lists what's in it.

`clash` makes the choice: keep both. It walks through `.clash/`, and each
new file is placed under another, free name; the file that has the name isn't
touched. There's no way to overwrite: that always destroys something, and which
file is better can't be known by rule.

```yaml
HOPPER_POSTPROCESS: |
  clash *.mkv *.mp4 "{parent}/{stem}{num: - alt%d}{suffix}"
  cleanup
  notify
```

Its rules are [`move`'s](#rules), with the same [fields](#fields), and two
differences:

- **The fields describe the name the file wanted** in the output folder, not the
  one it arrived with.
- **Without a template** it's `{parent}/{stem}{num}{suffix}`: `Film (1).mkv`.

A clash no rule names stays in `.clash/`, as without the step. One that's placed
leaves the unprocessed folder, and so does its original.

### The number

Two fields are for this. They're empty at first, since the rest of the template
may be enough (`{stem} {date}{suffix}`), and count up when the name is taken:

| Field | Is | A second and a third `Film.mkv` |
|---|---|---|
| `{num}` | a number: `{num: (%d)}` | `Film (1).mkv`, `Film (2).mkv` |
| `{num:TEXT}` | your text, the number where `%d` is | `{num: - alt%d}`: `Film - alt1.mkv`, `Film - alt2.mkv`. `{num: v%02d}`: `Film v01.mkv` |
| `{repeat}` | `{repeat: (copy)}` | `Film (copy).mkv`, `Film (copy) (copy).mkv` |
| `{repeat:TEXT}` | your text, that many times | `{repeat:_}`: `Film_.mkv`, `Film__.mkv` |

- **It's one more than the highest there**, so a higher number is always a newer
  file, also when you've deleted one in between.
- **Text that belongs to the number goes inside its braces**, so that it comes
  and goes with it: `({num:%d})` would first give `Film ().mkv`. There's always
  one space around it, never two: `{stem}{num}` and `{stem} {num}` are the same.
- **It can be in a folder's name**, and counts as taken only when the whole path
  is. With `dupes{num}/{name}`, `a.jpg` goes to `dupes/`, `b.jpg` too, and the
  next `a.jpg` to `dupes (1)/`.
- One of the two, once, in a template. With neither, a name that's taken as well
  leaves the file set aside.

### When, and which file

- **Put it first.** The steps after it (`notify`, `jellyfin`) see the file as
  placed, and `cleanup` would empty `.clash/` before it. It runs right after
  the job is placed, so a hopper that watches the unprocessed folder, and waits for
  `HOPPER_QUIET_SECONDS` of quiet, never sees the original. After slow steps, give
  that hopper more.
- **What's placed is what the processor made of the file**: with its tags, from
  beets.
- **On a job from before you used it**, `hopper post movies-0017` places its
  clashes too. When there's no finished file any more (`cleanup` threw it away, or
  the job is from before 0.20) the original stays, and the log says to
  `hopper retry` the job.
- `hopper revert` takes what it placed back, as anything else. Running the steps
  again doesn't undo that.

---

## notify

```
notify [problems] [success] [--urls NAME]
```

A message for each job: what happened, counted, and the first few names
that reached the library. It goes where every message of the hopper's
goes, the places in `APPRISE_URLS` (Gotify, ntfy, Discord, email ...),
through `hopper notify`. A failed job is sent as a failure, with the
reason; one that left files as a warning, with where they wait; the rest
as a success; a failure goes to `APPRISE_URGENT_URLS` instead when it's
set. With `problems`, only jobs that failed or left files are sent; with
`success`, only the rest (both, or neither: every job). `--urls NAME` sends
to the URLs in the variable `NAME` instead (`--urls EMAIL_URLS`): a
variable's name, never the URLs, which the step's arguments would show.
Without the URLs it says so in the job's log, and succeeds.

| Variable | Default | |
|---|---|---|
| `APPRISE_URLS` | (none: nothing sent) | one or more Apprise URLs: `gotify://gotify.home.lan/${GOTIFY_TOKEN}`; hopper's own alerts go there too |
| `APPRISE_URGENT_URLS` | (none: failures go to `APPRISE_URLS`) | where failures go instead: `gotify://gotify.home.lan/${GOTIFY_TOKEN}?priority=high` |

[notifications.md](notifications.md) has setting it up, a URL for each
service, and sending from a processor.
