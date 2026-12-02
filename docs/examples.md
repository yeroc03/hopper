# Examples

Hoppers to copy. Each is a compose service; together, the services of a
group are one stack. [parameters.md](parameters.md) explains every
setting, [builtins.md](builtins.md) everything that ships with hopper, and
[scripts.md](scripts.md) how to write a module.

Every example below assumes this at the top of its compose file, and a
`.env` beside it with `PUID`, `PGID` and any secrets:

```yaml
name: hopper-home                   # the group

x-hopper: &hopper
  image: hopper:latest
  restart: unless-stopped
  init: true                        # passes Docker's stop signal on, reaps scripts
  stop_grace_period: 30s            # time to stop a running job cleanly

x-env: &env
  PUID: ${PUID:?set PUID}           # hopper starts as root, then runs as this user
  PGID: ${PGID:?set PGID}
  TZ: America/New_York              # for log times and dates in names
  GOTIFY_URL: ${GOTIFY_URL:-}       # hopper's own alerts, and the gotify step
  GOTIFY_TOKEN: ${GOTIFY_TOKEN:-}
```

And every hopper has the same kinds of mount: its share, once, at its own
path, and its own data folder at `/data`; a module at `/process` if it
uses one, and Docker's socket if that module runs tool containers.

Contents:

1. [The smallest hopper, and its defaults](#1-the-smallest-hopper-and-its-defaults)
2. [Filing by template: dates, folders, names](#2-filing-by-template-dates-folders-names)
3. [Keep, throw away, or set aside](#3-keep-throw-away-or-set-aside)
4. [Sorting by kind: one hopper, several rules](#4-sorting-by-kind-one-hopper-several-rules)
5. [Pipelines](#5-pipelines)
   - [A sorter feeding a hopper per kind](#a-sorter-feeding-a-hopper-per-kind)
   - [Encode, then date, then the library](#encode-then-date-then-the-library)
   - [Two streams into one library](#two-streams-into-one-library)
   - [A journal of everything that arrives](#a-journal-of-everything-that-arrives)
   - [A holding area to look through by hand](#a-holding-area-to-look-through-by-hand)
6. [Movies and TV with FileBot](#6-movies-and-tv-with-filebot)
7. [Music with beets](#7-music-with-beets)
8. [Books with ebook-tools, into Calibre](#8-books-with-ebook-tools-into-calibre)
9. [Postprocess steps](#9-postprocess-steps)
10. [Writing a module](#10-writing-a-module)
11. [Testing a module, and a module from a repo](#11-testing-a-module-and-a-module-from-a-repo)
12. [A folder that already has files in it](#12-a-folder-that-already-has-files-in-it)
13. [Trying things: dry runs](#13-trying-things-dry-runs)
14. [Day to day](#14-day-to-day)

---

## 1. The smallest hopper, and its defaults

A shared inbox: whatever is copied into `_inbox` is filed into `processed`
as it arrived. Three settings, two mounts:

```yaml
services:
  inbox:
    <<: *hopper
    container_name: hopper-inbox
    environment:
      <<: *env
      HOPPER_NAME: inbox
      HOPPER_INPUT: /volume1/shared/_inbox
      HOPPER_PROCESS: copy                        # from hopper's library: no module
    volumes:
      - /volume1/shared:/volume1/shared
      - /volume1/docker/hopper/home/inbox/data:/data
```

Everything else is a default, and the defaults are chosen so that nothing
is lost and nothing is touched that you didn't name:

| Default | So |
|---|---|
| `HOPPER_OUTPUT: processed` | finished files go to `/volume1/shared/processed`, beside the input |
| `HOPPER_UNPROCESSED: _unprocessed` | what can't be placed goes to `/volume1/shared/_unprocessed/inbox-0001/`, raw, with a `why.txt` |
| `HOPPER_WORKSPACE: .hopper/inbox` | job folders live in `/volume1/shared/.hopper/inbox`, in the same share, so every copy is a reflink and every move a rename |
| `HOPPER_POSTPROCESS` unset | every script in `/postprocess`: none is mounted, so nothing runs after a job, and **the inbox keeps its files** |
| `HOPPER_QUIET_SECONDS: 120` | a job starts two minutes after the last change, so a big copy finishes first |
| `HOPPER_FIRST_SCAN: now` | files already in the inbox when the hopper first starts are left alone; only what arrives after is filed |
| `HOPPER_MAX_FILES: 500` | at most 500 files a job, a release folder never split |
| `HOPPER_STAGING: reflink-or-copy` | reflinks where the disk can (btrfs), real copies where it can't |
| `HOPPER_TEMP_PATTERNS` | `.syncthing.*.tmp`, `*.part` and the like hold the folder until they're done |

The output folder is never overwritten: a name already taken by the same
bytes is a duplicate (nothing to do), by different bytes a clash (set
aside, with the reason). So with the defaults, `copy` builds an
append-only archive: the first version of everything that ever arrived,
later versions with a taken name set aside for you, and the inbox itself
untouched.

The two settings most hoppers change next:

```yaml
      HOPPER_OUTPUT: filed                        # /volume1/shared/filed
      HOPPER_POSTPROCESS: delete                  # the inbox empties as it goes
```

`delete` removes each original once its job is done; every file still has
a copy, placed or set aside.

---

## 2. Filing by template: dates, folders, names

`copy`, `move` and `rename` are one script under three names; the template
says where each file goes ([builtins.md](builtins.md#move-copy-rename)).
For a file that arrived as `Taxes/w2.pdf`: `{parent}` is `Taxes`, `{name}`
`w2.pdf`, `{stem}` `w2`, `{suffix}` `.pdf`, `{date}` when the job ran and
`{mtime}` when the file was modified.

**A scanner's folder**: every scan gets the date it was filed, in front.

```yaml
  scans:
    <<: *hopper
    environment:
      <<: *env
      HOPPER_NAME: scans
      HOPPER_INPUT: /volume1/documents/_scanner
      HOPPER_OUTPUT: Scans
      HOPPER_PROCESS: rename "{parent}/{date:%Y-%m-%d} {name}"   # scan.pdf -> 2026-11-25 scan.pdf
      HOPPER_POSTPROCESS: delete
      HOPPER_QUIET_SECONDS: "30"                                 # a scanner writes one file and stops
    volumes:
      - /volume1/documents:/volume1/documents
      - /volume1/docker/hopper/home/scans/data:/data
```

More templates, each a whole `HOPPER_PROCESS`:

```yaml
HOPPER_PROCESS: move "{mtime:%Y/%m}/{name}"                     # 2024/07/IMG_0042.jpg: photos by month
HOPPER_PROCESS: move "{mtime:%Y}/{mtime:%Y-%m-%d} {name}"       # 2024/2024-07-04 IMG_0042.jpg
HOPPER_PROCESS: rename "{parent}/{stem}_{date:%Y%m%d}{suffix}"  # report_20261125.pdf
HOPPER_PROCESS: rename "{parent}/{stem} (copy){suffix}"         # report (copy).pdf
HOPPER_PROCESS: move {name}                                     # every file at the top, folders dropped
HOPPER_PROCESS: move "Scans/{date:%Y}/{name}" *.pdf             # PDFs only; the rest set aside
HOPPER_PROCESS: rename "{parent}/{stem:.40}{suffix}"            # names cut to 40 characters
```

Things worth knowing:

- `{date}` is the job's time, the same for every file of the job;
  `{mtime}` is each file's own, which cameras, scanners and most copy
  tools keep. Alone, either is `%Y-%m-%d`; the time zone is `TZ`.
- Quotes keep a template with spaces in one piece. Inside, `%` is just a
  `%` outside braces, and a `$` must be written `$$` for compose.
- `move {name}` drops folders, so two files with one name collide: the
  first wins and the second is set aside. Cameras reuse names across
  folders, so date photos (`{mtime:%Y%m%d}_{name}`) or keep `{parent}`.
- `hopper check` checks a template before the first job, and a broken
  one moves nothing.

---

## 3. Keep, throw away, or set aside

Every file ends in one of three places, and only two of them are
decisions:

- **what you asked for** goes to the output folder: you named it
  (`copy *.mkv`), or a module recognised it (FileBot matched it);
- **what you asked to throw away** is trashed: you named it
  (`cleanup *.nfo`);
- **everything you didn't say either way** goes to the unprocessed folder,
  raw, with a `why.txt`, for you to look at. hopper doesn't guess.

```yaml
      HOPPER_PROCESS: copy *.mkv *.srt              # place the video and its subtitles
      HOPPER_POSTPROCESS: cleanup *.nfo Sample/**   # throw away the junk; the rest stays for you
```

Globs match the path where a file arrived, case ignored: `*.mkv` is a
name at any depth, `Sample/**` everything in a folder called Sample,
`/*.txt` only at the top ([builtins.md](builtins.md#globs)).

Whether a hopper also empties its input is one more step, `delete`:

| Steps | The originals | The job's copies |
|---|---|---|
| neither | stay in the input folder | placed, or set aside |
| `delete` | gone | placed, or set aside |
| `cleanup` | stay in the input folder | junk thrown away |
| `cleanup; delete` | gone | junk thrown away: **gone for good** |

The last row is the one combination that removes files for good. It's
what you asked for, it's recorded (`hopper job` shows each file, the glob
that matched it and when it went), and `hopper check` mentions it. So name
the junk, rather than `cleanup *`: with `delete`, `*` would also throw
away a changed file whose name was already taken in the library.

```yaml
      HOPPER_POSTPROCESS: delete                    # every original of the job
      HOPPER_POSTPROCESS: delete *.mkv              # only the videos' originals
      HOPPER_POSTPROCESS: cleanup                   # the junk list: *.nfo, *.sfv, samples ...
      CLEANUP_PATTERNS: "*.nfo *.txt *.url"         # your own junk list, for a bare cleanup
```

In a Syncthing folder, `delete` works like anywhere else: in Send &
Receive the deletion travels to the other devices, in Receive Only it
stays a local change. Without `delete`, the folder stays exactly as
Syncthing keeps it.

**Second chances.** `hopper retry 17` puts movies-0017's leftovers through
again. A leftover whose original is still in the input folder is queued
from it; one whose original has gone (after `delete`) is put back where it
arrived, and arrives again like any new file. A file you've since
downloaded under the same name is never overwritten.

---

## 4. Sorting by kind: one hopper, several rules

`move` takes several rules: each template starts one, the globs after it
choose its files, and each file goes to the first rule that names it.

```yaml
  phone:
    <<: *hopper
    environment:
      <<: *env
      HOPPER_NAME: phone
      HOPPER_INPUT: /volume2/phone/_upload
      HOPPER_OUTPUT: Library                      # /volume2/phone/Library
      HOPPER_PROCESS: >-
        move
        "Photos/{mtime:%Y/%m}/{name}"    *.jpg *.jpeg *.heic *.png
        "Videos/{mtime:%Y}/{name}"       *.mp4 *.mov
        "Documents/{name}"               *.pdf *.docx
      HOPPER_POSTPROCESS: cleanup *.aae Thumbs.db; delete
    volumes:
      - /volume2/phone:/volume2/phone
      - /volume1/docker/hopper/phone/phone/data:/data
```

`IMG_0042.HEIC` from July 2024 becomes `Library/Photos/2024/07/IMG_0042.HEIC`,
a clip `Library/Videos/2024/clip.mov`, a PDF `Library/Documents/scan.pdf`.
(The output can't be the share itself: the input would be inside it, and
`hopper check` refuses that.) Anything else
(a `.zip`, say) is set aside with "not named by move's globs", and the
originals of everything placed or set aside are deleted; the `.aae`
sidecars are thrown away for good.

To place everything, add a last rule with no globs, the catch-all:
`"Other/{parent}/{name}"`. `HOPPER_PROCESS` is one command, so the rules
can be laid out on lines; keep them at one indent with `>-`.

---

## 5. Pipelines

Hoppers combine through folders: one's output is another's input, and
nothing else is needed between them. Each stage is visible (its own
folder, its own unprocessed folder, its own record and retry), which is
why a chain of steps is a chain of hoppers, not one long script. Inside a
hopper, a file is decided once; between hoppers, it can be decided again.

The rules that make it work:

- Keep a pipeline in one share, mounted once in each hopper: every
  hand-off is a rename, and staging a reflink.
- A hopper in the middle ends with `delete`, so the hand-off folder works
  like a queue and names free up as files move on.
- A hopper fed by another can use a short `HOPPER_QUIET_SECONDS` ("30"):
  a job's files are placed together, with renames, after they're compared.
- Relative folders sit beside the input. When the input is inside another
  hopper's output, give the output, unprocessed and workspace folders as
  absolute paths, and `depends_on` the hopper that makes the input's
  parent.

### A sorter feeding a hopper per kind

The sorter only routes; each kind then has a hopper of its own, with its
own process, timing and notifications.

```
_upload ─[sort: move by kind]─► _sorted/pic  ─[photos: by month]────► Photos
                              ─► _sorted/text ─[notes: date in front]─► Notes
                              ─► _sorted/video ─[encode: AV1]─────────► Videos
```

```yaml
  sort:
    <<: *hopper
    environment:
      <<: *env
      HOPPER_NAME: sort
      HOPPER_INPUT: /volume2/home/_upload
      HOPPER_OUTPUT: _sorted
      HOPPER_PROCESS: >-
        move
        pic/{parent}/{name}     *.jpg *.jpeg *.heic *.png
        text/{parent}/{name}    *.txt *.md *.pdf
        video/{parent}/{name}   *.mp4 *.mov *.mkv
      HOPPER_POSTPROCESS: delete; gotify problems
    volumes:
      - /volume2/home:/volume2/home
      - /volume1/docker/hopper/home/sort/data:/data

  photos:
    <<: *hopper
    depends_on: [sort]                                   # sort makes _sorted first
    environment:
      <<: *env
      HOPPER_NAME: photos
      HOPPER_INPUT: /volume2/home/_sorted/pic
      HOPPER_OUTPUT: /volume2/home/Photos                # absolute: not beside the input,
      HOPPER_UNPROCESSED: /volume2/home/_unprocessed     # which is inside _sorted
      HOPPER_WORKSPACE: /volume2/home/.hopper/photos
      HOPPER_PROCESS: move "{mtime:%Y/%m}/{mtime:%Y%m%d}_{name}"
      HOPPER_POSTPROCESS: delete
      HOPPER_QUIET_SECONDS: "30"
    volumes:
      - /volume2/home:/volume2/home
      - /volume1/docker/hopper/home/photos/data:/data

  notes:
    <<: *hopper
    depends_on: [sort]
    environment:
      <<: *env
      HOPPER_NAME: notes
      HOPPER_INPUT: /volume2/home/_sorted/text
      HOPPER_OUTPUT: /volume2/home/Notes
      HOPPER_UNPROCESSED: /volume2/home/_unprocessed
      HOPPER_WORKSPACE: /volume2/home/.hopper/notes
      HOPPER_PROCESS: rename "{parent}/{date:%Y-%m-%d} {name}"
      HOPPER_POSTPROCESS: delete
      HOPPER_QUIET_SECONDS: "30"
    volumes:
      - /volume2/home:/volume2/home
      - /volume1/docker/hopper/home/notes/data:/data
```

The video branch is the `encode` hopper of the next example, with
`HOPPER_INPUT: /volume2/home/_sorted/video`. Leftovers from every stage
land in one `_unprocessed`, told apart by job name (`sort-0003`,
`photos-0012`). `hopper check` in each says whether its folders and the
rules are right.

### Encode, then date, then the library

Your own videos pass through two hoppers, because they're two jobs: an
encode (a module, `hopper-ffmpeg`), then a date in front of the name
(hopper's own `rename`).

```
you (SMB) ─► _personal ─[encode: AV1]─► _encoded ─[dated: date in front]─► sorted
```

```yaml
  encode:
    <<: *hopper
    container_name: hopper-encode
    environment:
      <<: *env
      HOPPER_NAME: encode
      HOPPER_INPUT: /volume2/movies/_personal       # copy your videos here
      HOPPER_OUTPUT: _encoded                       # dated's input
      HOPPER_UNPROCESSED: _unsorted
      HOPPER_PROCESS: . -c:v libsvtav1 -crf 32 -preset 6 -c:a copy     # . is the module
      HOPPER_POSTPROCESS: gotify problems           # failures only: dated announces the rest
      HOPPER_MAX_FILES: "1"                         # one video per job: a restart redoes one encode
      HOPPER_PROCESS_TIMEOUT_MINUTES: "0"           # encodes take as long as they take
      FFMPEG_IMAGE: lscr.io/linuxserver/ffmpeg:latest   # pin a version built with SVT-AV1
      FFMPEG_CPUS: "6"
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - /volume2/movies:/volume2/movies
      - /volume1/docker/hopper/modules/hopper-ffmpeg:/process:ro
      - /volume1/docker/hopper/media/encode/data:/data

  dated:
    <<: *hopper
    container_name: hopper-dated
    depends_on: [encode]
    environment:
      <<: *env
      HOPPER_NAME: dated
      HOPPER_INPUT: /volume2/movies/_encoded
      HOPPER_OUTPUT: sorted
      HOPPER_UNPROCESSED: _unsorted
      HOPPER_PROCESS: rename "{parent}/{mtime:%Y-%m-%d} {name}"
      HOPPER_POSTPROCESS: delete; gotify            # empties _encoded
      HOPPER_QUIET_SECONDS: "30"
    volumes:                                        # no socket: rename runs inside hopper
      - /volume2/movies:/volume2/movies
      - /volume1/docker/hopper/media/dated/data:/data
```

- `dated` sees `_encoded` the way any hopper sees its input: files
  arriving. `encode` places a job's file with one rename, so `dated`
  never sees half a video.
- `hopper-ffmpeg` gives each result its source's modification time, so
  `{mtime}` still dates it by when it was filmed, not when it was
  encoded.
- `encode` keeps your originals in `_personal` (no `delete`). `dated` has
  `delete`, so `_encoded` is only ever a hand-off.
- A video ffmpeg can't read goes to `_unsorted/encode-0004` with ffmpeg's
  last line as the reason; a file that isn't a video, "not a video".

A third stage is a third service: `HOPPER_OUTPUT: _dated` here, and a new
hopper with `HOPPER_INPUT: /volume2/movies/_dated`.

### Two streams into one library

Hoppers can share an output folder. The `dated` hopper above writes into
`sorted`, which is also where the FileBot `movies` hopper
([example 6](#6-movies-and-tv-with-filebot)) files what Syncthing brings:

```
Syncthing ─► _download ─[movies: FileBot]──────────────────────────────► sorted
you (SMB) ─► _personal ─[encode]─► _encoded ─[dated: date in front]─────► sorted
```

Neither ever overwrites, so they can't damage each other's files: a name
taken by the other is a clash, set aside with the reason.

### A journal of everything that arrives

`none` processes nothing, so every file of a job is kept raw in the
unprocessed folder; without `delete`, the input folder isn't touched. The
result is a journal: one folder per batch, holding what arrived together.

```yaml
  journal:
    <<: *hopper
    environment:
      <<: *env
      HOPPER_NAME: journal
      HOPPER_INPUT: /volume2/sync/_download         # Syncthing's, left exactly as it is
      HOPPER_UNPROCESSED: _arrivals                 # _arrivals/journal-0001, journal-0002 ...
      HOPPER_PROCESS: none
      HOPPER_POSTPROCESS: gotify                    # a message per batch
    volumes:
      - /volume2/sync:/volume2/sync
      - /volume1/docker/hopper/home/journal/data:/data
```

On btrfs the copies are reflinks and cost almost no space until the
originals change. `hopper history` and `hopper job` say when each batch
came.

### A holding area to look through by hand

The same with `delete`: the inbox empties into the holding area, batch by
batch, and nothing is filed until you decide.

```yaml
      HOPPER_PROCESS: none
      HOPPER_POSTPROCESS: cleanup; delete           # junk thrown away, the rest held raw
```

Move what you want out of `_unprocessed/hold-0007/` by hand, or point
another hopper at a folder you drop it into.

---

## 6. Movies and TV with FileBot

One module, two hoppers: movies and TV differ only in the database and the
format, which are the module's arguments, after the `.` that names it.
The license comes from `.env`, as
one line of base64 (`base64 -w0 FileBot_License_P1234567.psm`).

```yaml
x-filebot: &filebot
  FILEBOT_LICENSE: ${FILEBOT_LICENSE:?set FILEBOT_LICENSE}
  FILEBOT_IMAGE: rednoah/filebot:latest           # pin the version you've tested
  JELLYFIN_URL: ${JELLYFIN_URL:-}
  JELLYFIN_TOKEN: ${JELLYFIN_TOKEN:-}

services:
  movies:
    <<: *hopper
    container_name: hopper-movies
    environment:
      <<: [*env, *filebot]
      HOPPER_NAME: movies
      HOPPER_INPUT: /volume2/movies/_download     # Syncthing's
      HOPPER_OUTPUT: sorted
      HOPPER_UNPROCESSED: _unsorted
      HOPPER_PROCESS: '. TheMovieDB "{ny} {vf}"'
      HOPPER_POSTPROCESS: cleanup; gotify; jellyfin   # no delete: _download stays as Syncthing has it
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - /volume2/movies:/volume2/movies
      - /volume1/docker/hopper/modules/hopper-filebot:/process:ro
      - /volume1/docker/hopper/media/movies/data:/data

  tv:
    <<: *hopper
    container_name: hopper-tv
    environment:
      <<: [*env, *filebot]
      HOPPER_NAME: tv
      HOPPER_INPUT: /volume2/tv/_download
      HOPPER_OUTPUT: sorted
      HOPPER_UNPROCESSED: _unsorted
      HOPPER_PROCESS: '. TheTVDB "{ny}/{n} - {s00e00} - {t}"'
      HOPPER_POSTPROCESS: cleanup; gotify; jellyfin
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - /volume2/tv:/volume2/tv
      - /volume1/docker/hopper/modules/hopper-filebot:/process:ro
      - /volume1/docker/hopper/media/tv/data:/data
```

A movie FileBot can't match, a sample, a stray `.txt`: left in the job, so
they go to `/volume2/movies/_unsorted/movies-0017/` raw, with `why.txt`;
`cleanup` then deletes the junk among them (samples, `.nfo` ...).

Other formats are only other arguments:

```yaml
      HOPPER_PROCESS: '. TheMovieDB "{ny}/{ny} {vf}"'      # a folder per movie
      HOPPER_PROCESS: '. AniDB "{n}/{n} - {absolute} - {t}"'
```

(FileBot's `{ny}` is FileBot's own format, evaluated by FileBot: it has
nothing to do with `move`'s fields.) Give FileBot fewer CPUs with
`FILEBOT_CPUS: "2"`.

When FileBot can't choose between two shows (or movies) for a file, it
leaves the file, and the job's log lists the candidates with their IDs.
You answer once, in `ids.txt` in the hopper's workspace, and retry the job;
from then on the module answers that question itself. The module's README,
"When FileBot can't choose", says how.

---

## 7. Music with beets

The beets module takes no arguments, so `HOPPER_PROCESS` isn't needed:
unset, it's `.`, the module at `/process`. Its settings are beets' own, in
`_beets.yaml` in the module: the module
ships the owner's (folders per artist and album, cover art embedded,
genres from Last.fm, a looser match threshold).

```yaml
  music:
    <<: *hopper
    container_name: hopper-music
    environment:
      <<: *env
      HOPPER_NAME: music
      HOPPER_INPUT: /volume2/music/_download
      HOPPER_OUTPUT: sorted
      HOPPER_UNPROCESSED: _unsorted
      HOPPER_POSTPROCESS: cleanup; gotify problems    # only hear about albums it skipped
      HOPPER_QUIET_SECONDS: "300"                     # albums arrive track by track
      BEETS_IMAGE: lscr.io/linuxserver/beets:latest
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - /volume2/music:/volume2/music
      - /volume1/docker/hopper/modules/hopper-beets:/process:ro
      - /volume1/docker/hopper/media/music/data:/data
```

Change anything in `_beets.yaml` in your copy of the module: plugins,
paths, `match:` thresholds, plugin settings. hopper sets only what it
needs over it (the output folder, a throwaway library and log, a quiet
import that moves files inside the job folder). Without a `_beets.yaml`,
the module files tracks flat with `musicbrainz` and `chroma`; the
environment can stand in for the file:

```yaml
      BEETS_PATH: $$albumartist/$$album ($$year)/$$disc-$$track $$title    # $$: a $ to compose
      BEETS_PLUGINS: musicbrainz chroma fetchart embedart                 # over the file's line
```

To use wrtag instead (stricter), mount `hopper-wrtag` at `/process`.

---

## 8. Books with ebook-tools, into Calibre

The module's `postprocess/` folder holds `calibre-add`: named as a step,
it's found in the module, so there's no `/postprocess` to mount. From git,
there's no `/process` either: `HOPPER_PROCESS_REPO:
https://gitea.home.lan/doug/hopper-ebooks.git@v1.0` in place of the
module's mount.

```yaml
  books:
    <<: *hopper
    container_name: hopper-books
    environment:
      <<: *env
      HOPPER_NAME: books
      HOPPER_INPUT: /volume2/books/_download
      HOPPER_OUTPUT: sorted
      HOPPER_UNPROCESSED: _unsorted
      HOPPER_MAX_FILES: "25"                          # ebook-tools is slow
      HOPPER_POSTPROCESS: |
        cleanup *.nfo *.url *.sfv *.jpg
        calibre-add
        gotify
      CALIBRE_LIBRARY: /volume2/books/_calibre
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - /volume2/books:/volume2/books
      - /volume1/docker/hopper/modules/hopper-ebooks:/process:ro
      - /volume1/docker/hopper/media/books/data:/data
```

---

## 9. Postprocess steps

**From hopper**, nothing to mount:

```yaml
      HOPPER_POSTPROCESS: |
        cleanup
        gotify problems                 # only failures and leftovers
        jellyfin                        # a library scan when something was placed
        webhook https://n8n.home.lan/webhook/hopper
      JELLYFIN_URL: ${JELLYFIN_URL}
      JELLYFIN_TOKEN: ${JELLYFIN_TOKEN}
```

**Your own**: a folder of scripts mounted at `/postprocess`. Postprocess
isn't one thing the way process is, so it's a folder you fill: without
`HOPPER_POSTPROCESS`, every script in it runs, in name order:

```
/volume1/docker/hopper/postprocess/
  10-ntfy.sh
  20-...           (any more, run in name order)
```

```bash
#!/bin/bash
# 10-ntfy.sh: a push through ntfy when a job placed something.
set -euo pipefail
changes=$3
placed=$(grep -c '^processed' "$changes" || true)
if (( placed > 0 )); then
    curl -fsS -d "$HOPPER_NAME: $placed new" "https://ntfy.home.lan/hopper" > /dev/null
fi
```

```yaml
    volumes:
      - /volume1/docker/hopper/postprocess:/postprocess:ro
```

With built-ins too, `*` stands for the whole folder, so you can still just
drop scripts in:

```yaml
      HOPPER_POSTPROCESS: cleanup; *; delete      # cleanup, then the folder, then delete
```

Or name them one by one, mixed with built-ins and library scripts:
`HOPPER_POSTPROCESS: delete; 10-ntfy; gotify problems`. A name matches a
file's whole name, with or without its extension, so `10-ntfy`, not
`ntfy`. And `gotify jellyfin` is gotify with the argument "jellyfin":
two steps need a `;`.

A step may delete leftovers in its first argument (the job's unprocessed
folder) and nothing else; hopper notes them as `trashed`.

---

## 10. Writing a module

Write one when a template isn't enough: when a file has to be looked
inside, looked up, or changed.

**Start from the template.** Copy `template/` from hopper's repository; it
works as it is, placing every file as it arrived:

```bash
cp -r /volume1/docker/hopper/repo/template /volume1/docker/hopper/modules/sha256
```

```
sha256/
  process.sh     what hopper runs: process.sh INPUT OUTPUT [arguments]
  test.sh        stand-ins for hopper, for running by hand
  _hopper.sh     the adapter (never edit it)
  _each.py       for each_file (never edit it)
```

`process.sh` begins by sourcing `_hopper.sh`, which sets `input`, `output`,
`job` and the rest ([scripts.md](scripts.md#the-template)), and shifts the
two folders off, so `"$@"` is the module's own arguments. Replace the work
at the bottom with yours, in one of three shapes.

**One file at a time.** Write a script that handles one file, `FILE OUTDIR
[arguments]`, and end `process.sh` with `each_file`. This one keeps each
file and adds a checksum beside it:

```bash
# the end of process.sh
each_file "$here/sha256.sh" "$@"
```

```bash
#!/bin/bash
# sha256.sh: keep the file, and put NAME.sha256 beside it.
set -euo pipefail
name=$(basename "$1")
(cd "$(dirname "$1")" && sha256sum "$name") > "$2/$name.sha256"
mv "$1" "$2/$name"            # moved, not copied: hopper sees the same file, placed
```

The file is placed (it kept its inode), and the `.sha256` is placed as an
extra. Exit non-zero and that file goes to unprocessed with your last line
of output as the reason; the rest of the job carries on.

**The whole job at once**, right in `process.sh`: what it moves from
`$input` to `$output` is placed, what it leaves goes to unprocessed. Say
why with `.reasons`:

```bash
# the end of process.sh
cd "$input"
find . -type f -print0 | while IFS= read -r -d '' f; do
    f=${f#./}
    if [[ ${f,,} == *.pdf ]]; then
        mkdir -p "$output/$(dirname "$f")"
        mv "$f" "$output/$f"
    else
        printf '%s\t%s\n' "$f" "not a PDF" >> "$job/.reasons"
    fi
done
```

(That one is also `HOPPER_PROCESS: copy *.pdf`, with no module at all.)

**Your work, then hopper's filing.** `process.sh` can finish with the
library's `move`, which every script finds at `$HOPPER_LIBRARY_DIR`:

```bash
# the end of process.sh: spaces in names become dots, then each file is filed by month.
cd "$input"
find . -type f -name '* *' -print0 | while IFS= read -r -d '' f; do
    mv "$f" "$(dirname "$f")/$(basename "$f" | tr ' ' '.')"
done
"${HOPPER_LIBRARY_DIR:?}/process/move.py" "$input" "$output" "{mtime:%Y/%m}/{name}"
```

**A tool container**, for anything the image doesn't have. `_hopper.sh`
supplies the job folder, user and label (hopper's, or `test.sh`'s
stand-ins by hand), and `in_job` says where the container sees a path. An
OCR module, a PDF at a time, with an image whose entrypoint is `ocrmypdf`:
`process.sh` ends with `each_file "$here/ocr.sh" "$@"`, and

```bash
#!/bin/bash
# ocr.sh: make one PDF searchable.
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$here/_hopper.sh" "$1" "$2"     # input is the PDF, output its OUTDIR
inside=$(in_job "$input")               # the PDF, as the container sees it
outdir=$(in_job "$output")
docker run --rm --label "$label" --name "$container-ocr" --user "$user" \
    -v "$job:/scratch/job" \
    "${OCR_IMAGE:?set OCR_IMAGE}" --skip-text "$inside" "$outdir/$(basename "$input")"
touch -r "$input" "$output/$(basename "$input")"     # keep the scan's date
```

with the module's own setting added to its `test.sh`:

```bash
export OCR_IMAGE=${OCR_IMAGE:-jbarlow83/ocrmypdf:latest}
```

(and mount `/var/run/docker.sock` in that hopper). The modules in
`examples/modules` are complete ones to read: `hopper-archive` is the
smallest with a tool container, `hopper-ffmpeg` works a file at a time
like the OCR one, `hopper-filebot` the whole job at once.

Mount it, and it runs with no `HOPPER_PROCESS` at all (unset, it's `.`):

```yaml
    volumes:
      - /volume1/docker/hopper/modules/sha256:/process:ro
```

---

## 11. Testing a module, and a module from a repo

**By hand**, before any hopper sees it: two folders side by side, samples
in the first, the module run on them.

```bash
mkdir -p /volume1/tmp/t/input /volume1/tmp/t/output
cp ~/samples/scans/*.pdf /volume1/tmp/t/input/
sudo ./process.sh /volume1/tmp/t/input /volume1/tmp/t/output
sudo ./ocr.sh /volume1/tmp/t/input/scan.pdf /volume1/tmp/t/output     # or one file
ls -R /volume1/tmp/t        # output/: what hopper would place; input/: what it would set aside
```

`_hopper.sh` sees that `HOPPER_ENABLED` isn't set, and reads the module's
`test.sh` for hopper's variables. Give a real secret on the command line
after `sudo`: `sudo FILEBOT_LICENSE=/path/to.psm ./process.sh ...`.

**From a repo.** A module is a folder, so a repo makes a good one: clone it
on the NAS, check out the version you've tested, mount the clone.

```bash
cd /volume1/docker/hopper/modules
git clone https://gitea.home.lan/yeroc03/hopper-filebot.git
git -C hopper-filebot checkout v1.0
```

```yaml
      - /volume1/docker/hopper/modules/hopper-filebot:/process:ro
```

To upgrade: `git -C hopper-filebot checkout v1.1`. The next job uses it; a
job already running keeps the copy it started with. hopper never runs git
itself, and the job records the module's checksum (`hopper job`), so you
can tell which version handled what.

Settings that are the module's own (an image, a license, a CPU limit) go in
compose's environment; secrets in `.env`; never in the repo.

---

## 12. A folder that already has files in it

By default a new hopper counts what's already in its input as seen, and
processes only what arrives after. To process what's there:

```yaml
      HOPPER_FIRST_SCAN: all               # only the very first start
```

or, on a hopper that's already running, `hopper reset all`. Pointing a
hopper at a static folder of unsorted files and resetting it is how to sort
a backlog: a one-off hopper with `move` rules and no `delete`, say, files
a copy of everything and leaves the backlog as it was. `hopper reset now`
does the opposite: everything there now counts as seen.

---

## 13. Trying things: dry runs

A dry run runs the process over a folder and reports what each file would
become, placing nothing. Inside the container:

```bash
docker exec hopper-movies hopper dry-run --wait                     # the input folder, as set up
docker exec hopper-movies hopper dry-run --limit 20 --wait          # the 20 oldest files (whole releases)
docker exec hopper-movies hopper dry-run \
    --source /volume2/movies/sorted \
    --process '. TheMovieDB "{ny}/{ny} {vf}"' --wait                # a new format, over the library
docker exec hopper-photos hopper dry-run \
    --process 'move "{mtime:%Y}/{name}" *.jpg' --wait               # a different template
docker exec hopper-movies hopper report movies-dry-0003             # the report again
```

Report statuses: `process` (would be placed under the new name),
`unchanged` (already there under that name), `duplicate`, `clash`,
`unprocessed`, `consumed`, `extra`.

---

## 14. Day to day

From the NAS (`source tools/hopper.bash` makes `hopper NAME ...` short for
`sudo docker exec hopper-NAME hopper ...`):

```bash
hopper movies status                 # what it's doing, its folders, the running job
hopper movies jobs                   # recent jobs and their counts (--dry: dry runs)
hopper movies job 17                 # every file of movies-0017: where it went, why
hopper movies log 17 --tail 50       # what its module and steps printed
hopper movies unprocessed            # jobs that left files, and why
hopper movies waiting                # files waiting for the folder to go quiet
hopper movies history --limit 20     # the timeline
hopper movies scripts                # what runs (process, steps), and what's in the library
hopper movies check                  # folders, mounts, the module, the rules, Docker

hopper movies pause                  # start no new jobs (resume to carry on)
hopper movies stop                   # stop the running job: its files go to unprocessed
hopper movies retry 17               # put movies-0017's leftovers through again
hopper movies post 17                # run its postprocess steps again
```

Everything with `--json` prints what the web UI reads.
