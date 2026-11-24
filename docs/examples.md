# Examples

Hoppers to copy. Each is a compose service; together, the services of a
group are one stack. [parameters.md](parameters.md) explains every setting
used here, and [scripts.md](scripts.md) how to write a module.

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
  TZ: America/New_York
  GOTIFY_URL: ${GOTIFY_URL:-}       # hopper's own alerts, and the gotify step
  GOTIFY_TOKEN: ${GOTIFY_TOKEN:-}
```

And every hopper has the same three kinds of mount: its share, once, at its
own path; its module at `/process` (unless it uses a library entry); and
its own data folder at `/data`, under the group's folder.

Contents:

1. [Smallest: file what arrives](#1-smallest-file-what-arrives)
2. [Date stamps: scans and photos](#2-date-stamps-scans-and-photos)
3. [Movies and TV with FileBot](#3-movies-and-tv-with-filebot)
4. [Music with beets](#4-music-with-beets)
5. [Books with ebook-tools, into Calibre](#5-books-with-ebook-tools-into-calibre)
6. [In series: encode, then date, then the library](#6-in-series-encode-then-date-then-the-library)
7. [A splitter: one folder into two pipelines](#7-a-splitter-one-folder-into-two-pipelines)
8. [Keep, throw away, or set aside](#8-keep-throw-away-or-set-aside)
9. [Postprocess steps](#9-postprocess-steps)
10. [Writing a module](#10-writing-a-module)
11. [A module from a repo](#11-a-module-from-a-repo)
12. [A folder that already has files in it](#12-a-folder-that-already-has-files-in-it)
13. [Trying things: dry runs](#13-trying-things-dry-runs)
14. [Day to day](#14-day-to-day)

---

## 1. Smallest: file what arrives

A shared inbox: whatever is copied into `_inbox` is filed into `filed` as it
arrived, never overwriting; anything whose name is taken by a different
file goes to `_unprocessed`. No module (the library's `copy`), no Docker
socket (nothing runs a tool container).

```yaml
services:
  inbox:
    <<: *hopper
    container_name: hopper-inbox
    environment:
      <<: *env
      HOPPER_NAME: inbox
      HOPPER_INPUT: /volume1/shared/_inbox
      HOPPER_OUTPUT: filed                        # /volume1/shared/filed
      HOPPER_PROCESS: copy                        # from hopper's library
      HOPPER_POSTPROCESS: delete                  # the inbox empties as it goes
    volumes:
      - /volume1/shared:/volume1/shared
      - /volume1/docker/hopper/home/inbox/data:/data
```

What it makes, all inside the share:

```
/volume1/shared/_inbox/              you copy files here
/volume1/shared/filed/               they end up here
/volume1/shared/_unprocessed/        inbox-0001/, inbox-0002/ ... with why.txt
/volume1/shared/.hopper/inbox/       the workspace: job folders while they run
```

Name what to file, and the rest is set aside for you instead:
`HOPPER_PROCESS: copy *.pdf *.jpg`. Swap `copy` for `flatten` to drop the
folders, or `null` to only collect what arrives, job by job, in
`_unprocessed`.

---

## 2. Date stamps: scans and photos

**The scanner's folder**: every scan gets the date it was filed, in front.
`prefix` is a `file/` entry from the library, so it runs once per file.

```yaml
  scans:
    <<: *hopper
    environment:
      <<: *env
      HOPPER_NAME: scans
      HOPPER_INPUT: /volume1/documents/_scanner
      HOPPER_OUTPUT: Scans
      HOPPER_PROCESS: prefix "%Y-%m-%d "          # scan.pdf -> 2026-11-24 scan.pdf
      HOPPER_POSTPROCESS: delete
      HOPPER_QUIET_SECONDS: "30"                  # a scanner writes one file and stops
    volumes:
      - /volume1/documents:/volume1/documents
      - /volume1/docker/hopper/home/scans/data:/data
```

**Photos by the day they were taken**: `--file-date` uses each file's own
modification time (cameras and phones keep it) instead of the job's.

```yaml
      HOPPER_PROCESS: prefix --file-date "%Y-%m-%d_%H%M%S "   # IMG_0042.jpg -> 2024-07-04_153012 IMG_0042.jpg
```

**Photos into month folders**: `by-date` is a `dir/` entry; its argument is
the folders' format.

```yaml
      HOPPER_PROCESS: by-date %Y/%m                # IMG_0042.jpg -> 2024/07/IMG_0042.jpg
```

**A suffix instead**: `suffix _%Y%m%d` makes `report_20261124.pdf`;
`suffix " (copy)"` makes `report (copy).pdf`. Text without a `%` stays as
it is; `%%` is a `%`.

---

## 3. Movies and TV with FileBot

One module, two hoppers: movies and TV differ only in the database and the
format, which are the entry's arguments. The license comes from `.env`, as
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
      HOPPER_PROCESS: 'filebot TheMovieDB "{ny} {vf}"'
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
      HOPPER_PROCESS: 'filebot TheTVDB "{ny}/{n} - {s00e00} - {t}"'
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
      HOPPER_PROCESS: 'filebot TheMovieDB "{ny}/{ny} {vf}"'      # a folder per movie
      HOPPER_PROCESS: 'filebot AniDB "{n}/{n} - {absolute} - {t}"'
```

Give FileBot fewer CPUs with `FILEBOT_CPUS: "2"`.

---

## 4. Music with beets

The beets module has one entry, so `HOPPER_PROCESS` isn't needed. Its
settings are beets' own, in `_beets.yaml` beside the entry: the module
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

## 5. Books with ebook-tools, into Calibre

The module's `postprocess/` folder holds `calibre-add`, mounted at
`/postprocess` and named as a step.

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
        cleanup "*.nfo" "*.url" "*.sfv" "*.jpg"
        calibre-add
        gotify
      CALIBRE_LIBRARY: /volume2/books/_calibre
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - /volume2/books:/volume2/books
      - /volume1/docker/hopper/modules/hopper-ebooks:/process:ro
      - /volume1/docker/hopper/modules/hopper-ebooks/postprocess:/postprocess:ro
      - /volume1/docker/hopper/media/books/data:/data
```

---

## 6. In series: encode, then date, then the library

Two streams of video into one library. What Syncthing brings passes
through FileBot (example 3); your own videos pass through two hoppers,
because they're two jobs: an encode, then a date in front of the name.

```
Syncthing ─► _download ─[movies: FileBot]───────────────────────────────► sorted
you (SMB) ─► _personal ─[encode: AV1]─► _encoded ─[dated: date in front]─► sorted
```

Everything is in one share, so every hand-off is a rename or a reflink.
Leftovers from all three land in one `_unsorted`, told apart by job name:
`movies-0017`, `encode-0003`, `dated-0003`.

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
      HOPPER_PROCESS: ffmpeg -c:v libsvtav1 -crf 32 -preset 6 -c:a copy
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
      HOPPER_OUTPUT: sorted                         # the same library as movies
      HOPPER_UNPROCESSED: _unsorted
      HOPPER_PROCESS: prefix --file-date "%Y-%m-%d "
      HOPPER_POSTPROCESS: delete; gotify            # empties _encoded
      HOPPER_QUIET_SECONDS: "30"                    # fed by a hopper, not by a slow copy
    volumes:                                        # no socket: prefix runs inside hopper
      - /volume2/movies:/volume2/movies
      - /volume1/docker/hopper/media/dated/data:/data
```

Why it works without anything between the hoppers:

- `dated` sees `_encoded` the way any hopper sees its input: files
  arriving. `encode` places a job's file with one rename, so `dated` never
  sees half a video, and the quiet time covers the rest.
- `ffmpeg` gives each result its source's modification time, so
  `--file-date` still dates it by when it was filmed, not when it was
  encoded.
- `encode` keeps your originals in `_personal` (no `delete`): add it there
  only if you don't want them. `dated` has `delete`, so `_encoded` is only
  ever a hand-off.
- A video ffmpeg can't read goes to `_unsorted/encode-0004` with ffmpeg's
  last line as the reason; a file that isn't a video, "not a video".

A third stage is a third service: `HOPPER_OUTPUT: _dated` here, and a new
hopper with `HOPPER_INPUT: /volume2/movies/_dated`.

---

## 7. A splitter: one folder into two pipelines

No folder is watched by two hoppers. To send one folder's videos one way
and its photos another, a first hopper splits it, and each half is a
hopper's input. The splitter's module is a folder of its own on the NAS,
`/volume1/docker/hopper/modules/split`, holding `dir/split.sh`:

```bash
#!/bin/bash
# split: videos to video/, photos to photo/, anything else left (with a reason).
set -euo pipefail
cd "$1"
find . -type f -print0 | while IFS= read -r -d '' f; do
    f=${f#./}
    case ${f,,} in
        *.mp4|*.mov|*.mkv|*.avi) kind=video ;;
        *.jpg|*.jpeg|*.heic|*.png) kind=photo ;;
        *) printf '%s\tneither a video nor a photo\n' "$f" >> "$HOPPER_JOB_DIR/.reasons"
           continue ;;
    esac
    mkdir -p "$2/$kind/$(dirname "$f")"
    mv "$f" "$2/$kind/$f"
done
```

```yaml
  split:
    <<: *hopper
    environment:
      <<: *env
      HOPPER_NAME: split
      HOPPER_INPUT: /volume2/phone/_upload
      HOPPER_OUTPUT: _split                         # _split/video, _split/photo
      HOPPER_POSTPROCESS: delete
    volumes:
      - /volume2/phone:/volume2/phone
      - /volume1/docker/hopper/modules/split:/process:ro
      - /volume1/docker/hopper/phone/split/data:/data

  videos:
    <<: *hopper
    depends_on: [split]                             # split makes _split first
    environment:
      <<: *env
      HOPPER_NAME: videos
      HOPPER_INPUT: /volume2/phone/_split/video
      HOPPER_OUTPUT: /volume2/phone/Videos               # absolute: not beside the input,
      HOPPER_UNPROCESSED: /volume2/phone/_unprocessed    # which is inside _split
      HOPPER_WORKSPACE: /volume2/phone/.hopper/videos
      HOPPER_PROCESS: by-date %Y/%m
      HOPPER_POSTPROCESS: delete
      HOPPER_QUIET_SECONDS: "30"
    volumes:
      - /volume2/phone:/volume2/phone
      - /volume1/docker/hopper/phone/videos/data:/data

  photos:
    <<: *hopper
    depends_on: [split]
    environment:
      <<: *env
      HOPPER_NAME: photos
      HOPPER_INPUT: /volume2/phone/_split/photo
      HOPPER_OUTPUT: /volume2/phone/Photos
      HOPPER_UNPROCESSED: /volume2/phone/_unprocessed
      HOPPER_WORKSPACE: /volume2/phone/.hopper/photos
      HOPPER_PROCESS: prefix --file-date "%Y-%m-%d "
      HOPPER_POSTPROCESS: delete
      HOPPER_QUIET_SECONDS: "30"
    volumes:
      - /volume2/phone:/volume2/phone
      - /volume1/docker/hopper/phone/photos/data:/data
```

The relative folders sit beside the input, which here is inside `_split`;
so `videos` and `photos` give theirs as absolute paths. A hopper makes its
input folder if it isn't there yet (`_split/video` appears with the first
video), but only inside a folder that exists: hence `depends_on`, so
`split` has made `_split` first.

---

## 8. Keep, throw away, or set aside

Every file ends in one of three places, and only two of them are
decisions:

- **what you asked for** goes to the output folder: you named it
  (`copy *.mkv`), or the module recognised it (FileBot matched it);
- **what you asked to throw away** is trashed: you named it
  (`cleanup *.nfo`);
- **everything you didn't say either way** goes to the unprocessed folder,
  raw, with a `why.txt`, for you to look at. hopper doesn't guess.

```yaml
      HOPPER_PROCESS: copy *.mkv *.srt            # place the video and its subtitles
      HOPPER_POSTPROCESS: cleanup *.nfo *sample*  # throw away the junk; the rest stays for you
```

Whether a hopper also empties its input is one more step, `delete`, which
removes the originals of what the job took (all of them, or the ones its
globs name). Each original then still has a counterpart: placed, a
duplicate of something placed, set aside raw, or consumed by the module.
A new download that has since taken a name is never touched.

| Steps | The originals | The job's copies |
|---|---|---|
| neither | stay in the input folder | placed, or set aside |
| `delete` | gone | placed, or set aside |
| `cleanup` | stay in the input folder | junk thrown away |
| `cleanup; delete` | gone | junk thrown away: **gone for good** |

The last row is the one combination that removes files for good. It's
what you asked for, it's recorded (`hopper job` shows each file, the glob
that matched it and when it went), and `hopper check` mentions it. The two
steps don't depend on each other, so their order doesn't matter.

```yaml
      HOPPER_POSTPROCESS: delete                    # the inbox empties as it goes
      HOPPER_POSTPROCESS: delete *.mkv              # only the videos' originals
      HOPPER_POSTPROCESS: cleanup */Extras/*        # a glob with a / matches the path
      CLEANUP_PATTERNS: "*.nfo *.txt *.url"         # for a bare `cleanup`
```

In a Syncthing folder, `delete` works like anywhere else: in Send &
Receive the deletion travels to the other devices, in Receive Only it
stays a local change. A deleted download usually just comes back if you
fetch it again from the source.

**Second chances.** `hopper retry 17` puts movies-0017's leftovers through
again. A leftover whose original is still in the input folder is queued
from it; one whose original has gone (after `delete`) is put back where it
arrived, and arrives again like any new file. A file you've since
downloaded under the same name is never overwritten.

---

## 9. Postprocess steps

**From the library**, nothing to mount:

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
`ntfy`.

A step may delete leftovers in its first argument (the job's unprocessed
folder) and nothing else; hopper notes them as `trashed`.

---

## 10. Writing a module

**A `file/` module** handles one file. This one keeps each file and adds a
checksum beside it:

```
sha256/
  file/
    sha256.sh
```

```bash
#!/bin/bash
# sha256: keep the file, and put NAME.sha256 beside it.
set -euo pipefail
name=$(basename "$1")
(cd "$(dirname "$1")" && sha256sum "$name") > "$2/$name.sha256"
mv "$1" "$2/$name"            # moved, not copied: hopper sees the same file, placed
```

The file is placed (it kept its inode), and the `.sha256` is placed as an
extra. Exit non-zero and that file goes to unprocessed with your last line
of output as the reason; the rest of the job carries on.

**A `dir/` module** sees the whole job: what it moves from `$1` to `$2` is
placed, what it leaves goes to unprocessed. Say why with `.reasons`:

```bash
#!/bin/bash
# only-pdf: PDFs through, anything else back with a reason.
set -euo pipefail
cd "$1"
find . -type f -print0 | while IFS= read -r -d '' f; do
    f=${f#./}
    if [[ ${f,,} == *.pdf ]]; then
        mkdir -p "$2/$(dirname "$f")"
        mv "$f" "$2/$f"
    else
        printf '%s\t%s\n' "$f" "not a PDF" >> "$HOPPER_JOB_DIR/.reasons"
    fi
done
```

**A tool container**, for anything the image doesn't have. Mount the job
folder once, at its NAS path; both of a `file/` entry's paths are inside
it. An OCR entry, with an image whose entrypoint is `ocrmypdf`:

```bash
#!/bin/bash
# ocr: make each PDF searchable.
set -euo pipefail
file=${1#"$HOPPER_JOB_DIR"/}            # the PDF, inside the job folder
outdir=${2#"$HOPPER_JOB_DIR"/}          # its empty folder for the result
docker run --rm --label "$HOPPER_LABEL" --name "$HOPPER_CONTAINER-ocr" \
    --user "$HOPPER_USER" -v "$HOPPER_JOB_DIR:/scratch/job" \
    "${OCR_IMAGE:?set OCR_IMAGE}" --skip-text \
    "/scratch/job/$file" "/scratch/job/$outdir/$(basename "$1")"
touch -r "$1" "$2/$(basename "$1")"     # keep the scan's date
```

(and mount `/var/run/docker.sock` in that hopper). The modules in
`examples/modules` are complete ones to read: `hopper-ffmpeg` is a `file/`
module with a tool container, `hopper-filebot` a `dir/` one.

---

## 11. A module from a repo

A module is a folder, so a repo makes a good one: clone it on the NAS,
check out the version you've tested, mount the clone.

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
      HOPPER_FIRST_SCAN: "null"            # only the very first start
```

or, on a hopper that's already running, `hopper reset null`. Pointing a
hopper at a static folder of unsorted files and resetting it is how to sort
a backlog. `hopper reset now` does the opposite: everything there now
counts as seen.

---

## 13. Trying things: dry runs

A dry run runs an entry over a folder and reports what each file would
become, placing nothing. Inside the container:

```bash
docker exec hopper-movies hopper dry-run --wait                     # the input folder, as set up
docker exec hopper-movies hopper dry-run --limit 20 --wait          # the 20 oldest files (whole releases)
docker exec hopper-movies hopper dry-run \
    --source /volume2/movies/sorted \
    --process 'filebot TheMovieDB "{ny}/{ny} {vf}"' --wait          # a new format, over the library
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
hopper movies jobs                   # recent jobs and their counts
hopper movies job 17                 # every file of movies-0017: where it went, why
hopper movies log 17 --tail 50       # what its entry and steps printed
hopper movies unprocessed            # jobs that left files, and why
hopper movies waiting                # files waiting for the folder to go quiet
hopper movies history --limit 20     # the timeline
hopper movies scripts                # which entry and steps run, and what's in the library
hopper movies check                  # folders, mounts, the module, Docker

hopper movies pause                  # start no new jobs (resume to carry on)
hopper movies stop                   # stop the running job: its files go to unprocessed
hopper movies retry 17               # put movies-0017's leftovers through again (back where they arrived)
hopper movies post 17                # run its postprocess steps again
```

Everything with `--json` prints what the web UI will read.
