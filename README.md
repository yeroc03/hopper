# hopper

A hopper is a container that watches one folder. When new files have
arrived and the folder has gone quiet, it hands them to a **processor** in
a private job folder, with two folders: `input` and `output`. What the
processor
moves to `output` is placed in the **output** folder, never overwriting
anything. What it leaves is put back raw in the **unprocessed** folder
(`_unprocessed/movies-0017`), with a note saying why. Then postprocess
steps act around the result: delete the originals, throw away junk,
notify, refresh a library. Every step is recorded.

```
input folder ──► job: input/ ──[ processor ]──► output/ ──► output folder
                                    │
                                    └── left in input/ ──► _unprocessed/movies-0017/  (raw, why.txt)
```

It's `tee` for file processing, or a harvester's hopper: what comes in is
fed through, and the grain and the chaff leave by different exits. In
three stages, one turn at a time:

```
while true; do
    wait          # until the folder is quiet
    process       # copy in, run the processor, work out what it did, move out
    postprocess   # delete, clean up, notify
done              # and log every line of it
```

Every file ends in one of three places: what you asked for is placed, what
you asked to throw away is trashed, and anything nobody decided either way
is set aside raw, with the reason. hopper doesn't guess, and nothing is
lost that you didn't ask to lose.

hopper knows nothing about media. FileBot (movies and TV), beets (music),
ebook-tools (books) and ffmpeg (encodes) are the owner's processors; the same
image files phone photos by date, stamps scans, or does anything a script
can do to a folder. Hoppers combine through folders: one hopper's output is
the next one's input, and a compose file of hoppers is a pipeline.

- [Examples](docs/examples.md): hoppers to copy, from the smallest to pipelines of several
- [Parameters](docs/parameters.md): every setting and mount, and where it's set
- [What ships with hopper](docs/builtins.md): `move` (`copy`, `rename`), `all`, `none`, `delete`, `cleanup`, `clash`, `notify` ...
- [Notifications](docs/notifications.md): every message a hopper sends, to Gotify, ntfy, Discord, email ... through Apprise: one line in `APPRISE_URLS`
- [The spec](docs/spec.md): what a hopper and a stack are as data, and the library (`hopper/spec`) that hopper, hopper-yard and hop share
- [A stack as JSON](docs/stack.md): that data as one program hands it to another, as it's designed (`.stack`) and resolved (`.json`), every field with its type and default, and the folders between a stack's hoppers
- [Processors and postprocessors](docs/scripts.md): where code comes from (a source: hopper's own, a repository, a folder), `process INPUT OUTPUT [arguments]`, the template, steps, tool containers, testing by hand
- [Design](docs/design.md): how it works and why
- [Web UI](https://github.com/yeroc03/hopper-stack/blob/main/docs/web.md): one page per group, hopper-stack, from its own repository: its pipelines side by side, every job's changes, revert
- [Interface](docs/interface.md): reading and controlling a hopper (the web UI's side)
- [Edge cases](docs/edge-cases.md): the odd situations, and how they're handled
- [Changelog](CHANGELOG.md): what changed in each version, and what old settings became

## The smallest hopper

One folder, hopper's own processor, a compose service and nothing else:

```yaml
services:
  photos:
    image: hopper:latest
    restart: unless-stopped
    init: true
    environment:
      PUID: "1026"                     # hopper starts as root, then runs as this user
      PGID: "100"
      HOPPER_NAME: photos
      HOPPER_INPUT: /volume1/photos/incoming
      HOPPER_PROCESS: move "{mtime:%Y/%m}/{name}"    # ships with hopper: YYYY/MM/name
      HOPPER_POSTPROCESS: delete                     # incoming empties as photos are filed
    volumes:
      - /volume1/photos:/volume1/photos
      - /volume1/docker/hopper/home/photos/data:/data
```

Photos dropped in `incoming/` end up in `/volume1/photos/processed/2024/07/`,
by the month each was taken (its modification time); anything already
filed under the same name with different content goes to
`/volume1/photos/_unprocessed/photos-NNNN/`. The same processor, under the
names `copy`, `move` and `rename`, files by any template of a file's
folder, name, extension and dates, and routes files by kind with several
rules.

For your own work, write a processor: a repository with an executable
`process` that hopper runs as `process INPUT OUTPUT [arguments]`. Start
one from [hopper-processor-template](https://github.com/yeroc03/hopper-processor-template)
(it works as it is), push it to your Gitea's `hopper-processor`, and name it as `HOPPER_PROCESS`'s first word, its
arguments after: `${PROCESSORS}/sha256.git@v1.0`. hopper clones
it itself.

## Two images

| Image | Is | Has | From |
|---|---|---|---|
| `hopper` | a hopper: one per folder | the `hopper` command, git (it clones processors), the docker CLI (processors run tool containers through the NAS's Docker), hopper's own processor and steps | this repository |
| `hopper-stack` | a group's web UI: one per group | the `hopper-stack` command and nothing else: no docker CLI, no git, no shares | [hopper-stack](https://github.com/yeroc03/hopper-stack) |

They're separate so the part on the network is the small one, and so that
updating the UI never restarts a hopper (a restart reruns the job it cut
off). When one is newer than the other, each says so rather than guess
([web](https://github.com/yeroc03/hopper-stack/blob/main/docs/web.md#when-the-ui-and-a-hopper-run-different-versions)).

## Installing on the NAS (the media group)

The repository's `compose.yaml` runs four hoppers, movies, tv, music and
books, and the group's web UI. Each hopper watches
`/volume2/<share>/_download` (Syncthing's folder) and files into `sorted`,
leaving what it can't sort in `_unsorted`. Their processors (filebot,
beets, ebooks) and the books' `calibre-add` step come from your Gitea, as
`PROCESSORS` and `POSTPROCESSORS` in `.env` say; each hopper clones what
it names.

1. **Get the code.** On the NAS, as an admin user:

   ```bash
   cd /volume1/docker/hopper
   git clone https://github.com/yeroc03/hopper.git repo
   cd repo
   cp .env.example .env        # then edit it: PUID, PGID, HOPPERS, PROCESSORS, tokens, the license
   ```

   `id <media user>` gives PUID and PGID. Nothing else needs making by
   hand: each hopper makes its own folders when it starts.

2. **FileBot's license** goes in `.env` as one line of base64:
   `base64 -w0 FileBot_License_P1234567.psm`. Never in a repo.
   **Gotify's token** goes there too (`GOTIFY_TOKEN`, an application's):
   `compose.yaml` sends every hopper's messages to Gotify through
   `APPRISE_URLS`, and any other service is a line of its own
   ([notifications](docs/notifications.md)).

3. **Build the images**: `hopper` here, and `hopper-stack` from its own clone the same way:

   ```bash
   sudo docker compose -f build.yaml build
   ```

   `build.yaml` builds the images and nothing else, so it needs no `.env`
   (compose fills in every `${...}` in a file first, and `compose.yaml`
   requires settings an image never uses).

   To pull them from a registry instead (your Gitea's, say), set
   `REGISTRY` and `PULL_POLICY` in `.env` (`.env.example` says how).
   Gitea builds and pushes both itself when it has a runner:
   `.gitea/workflows/image.yml` (its top says what to set up) pushes
   `<registry>/<owner>/hopper` (and hopper-stack's, `.../hopper-stack`), `:latest` from `main`
   and `:v0.9.0` from a tag, each for amd64 and arm64. With the repository in Gitea's `hopper`
   organization, that's `REGISTRY=gitea.home.lan/hopper/` and
   `PULL_POLICY=missing`, then `sudo docker compose pull` instead of building.
   The tools the processors use are other projects' images, pulled the first
   time a job needs one: `rednoah/filebot`, `lscr.io/linuxserver/beets`, and
   `ghcr.io/yeroc03/ebook-tools` for books (a fork of ebook-tools with a
   current calibre, at github.com/yeroc03/ebook-tools).

4. **Check, then start:**

   ```bash
   sudo docker compose run --rm movies check     # repeat for tv, music, books
   sudo docker compose up -d
   ```

   `check` reads the settings, looks at every folder and the code, tests
   reflinks, and asks Docker whether the shares are mounted at their real
   paths. `FAIL` lines must be fixed; `WARN` lines are worth reading.

5. **Watch the first jobs** at `http://<nas>:8380`, the group's web UI
   (the `ui` service, which needs only `PUID` and the group's folder), or
   with `hopper movies status`. A new hopper counts
   what's already in `_download` as seen, and processes only what arrives
   from now on. To process what's there too: `hopper movies reset all`.

**Two rules for the mounts**, which `compose.yaml` already follows: mount
each share **once, whole** (input, output, unprocessed and `.hopper` in one
mount, so files can move by renaming), and **at the path it has on the
NAS** (`/volume2/movies:/volume2/movies`), because processors hand those
paths to tool containers and Docker reads them on the NAS. Why, and what
goes wrong otherwise: [Parameters](docs/parameters.md#3-mounts).

In **Portainer**: Stacks > Add stack > Repository, point it at this repo
and `compose.yaml`, and enter the variables from `.env.example` under
Environment variables.

Coming from an older hopper: the [changelog](CHANGELOG.md) says what each
version changed and what old settings became.

## Everyday use

Load the shell helper once (`source /volume1/docker/hopper/repo/tools/hopper.bash`
in `~/.profile`), then `hopper NAME COMMAND`:

| Command | |
|---|---|
| `hopper movies status` | what the hopper is doing, the running job, the last job |
| `hopper movies jobs` | recent jobs |
| `hopper movies job 17` | every file of movies-0017: where it went, and why |
| `hopper movies log 17` | what the job's processor and steps printed |
| `hopper movies unprocessed` | what's waiting for you in `_unsorted`, and why |
| `hopper movies waiting` | files waiting for the next job |
| `hopper movies history` | the timeline |
| `hopper movies scripts` | what runs (the processor and steps): where each is from, and where it's in place |
| `hopper movies pause` / `resume` | stop starting jobs, start again |
| `hopper movies stop` | stop the running job (its files go to unprocessed) |
| `hopper movies retry 17` | put that job's leftovers through again (back where they arrived, if their originals have gone) |
| `hopper movies revert 17 --check` | what reverting would do: each file it placed, and whether it can be taken back |
| `hopper movies revert 17 [PATH...]` | take what it placed (or the files named) back out of `sorted/`, raw, into `_unsorted/movies-0017/`; then `retry 17` to do it again |
| `hopper movies start` | start the next job now, without waiting for a quiet folder |
| `hopper movies post 17` | run its postprocess steps again |
| `hopper movies reset now` / `all` | what's in the input folder counts as seen / as new |
| `hopper movies dry-run --wait` | run the process over the input folder, place nothing, show what would happen |
| `hopper movies dry-run --source /volume2/movies/sorted --wait` | ... or over the library itself |
| `hopper movies check` | check everything again |
| `hopper movies notify "a test" "hello"` | send a message where the hopper sends its own ([notifications](docs/notifications.md)) |

Add `--json` to any reading command for machine-readable output.

**Where things land.** Finished files: `sorted/`. Leftovers:
`_unsorted/movies-NNNN/`, at their original paths, with `why.txt`. hopper's
job folders: `.hopper/movies/` (hidden; empty between jobs, apart from what
a processor keeps, like FileBot's cache). Its database, logs, dry-run
reports and clones of the processor and steps:
`/volume1/docker/hopper/media/movies/data/`.

**When a job placed the wrong thing** (FileBot picked the 2011 film, not
1982's): `hopper movies revert 17` (or only the file: `hopper movies revert
17 'The.Thing.1982.1080p/The.Thing.1982.1080p.mkv'`). It leaves `sorted/`
and waits raw in `_unsorted/movies-0017/`, why.txt saying where it was. Sort
it by hand (hopper notices within five minutes that it's gone, and records
it as cleared), or fix the processor's arguments and `hopper movies retry 17`.

**The web UI**: `http://<nas>:8380` ([web](https://github.com/yeroc03/hopper-stack/blob/main/docs/web.md)), titled after the
group ("hopper (media)"): the group's pipelines side by side, every hopper
in one table, every job's changes, revert and retry with a click, and an
**Unprocessed** tab listing every file waiting for you across the group, with
its path to copy.

**When a job fails** (the processor exits non-zero), nothing is placed and
everything goes to `_unsorted/movies-NNNN/` raw; `hopper movies job NNNN`
and `hopper movies log NNNN` say why. Fix the cause (the processor, the
license, the network), then `hopper movies retry NNNN`.

**Changing settings**: edit `compose.yaml` or `.env`, then
`sudo docker compose up -d` (it recreates only what changed). A job that's
running is stopped cleanly and runs again when the container is back.
A new pin for a processor is a setting like any other: each job uses the
copy it started with.

**Trying a processor first**: run its `process` by hand, in its folder:
`sudo ./process SAMPLES OUTPUT [arguments]`. Your samples are copied, never
changed; what hopper would place ends up in `OUTPUT`, and it says what became
of each file ([details](docs/scripts.md#testing-a-processor-by-hand)).

**Upgrading**: `git pull`, `sudo docker compose -f build.yaml build`,
`sudo docker compose up -d`. Each database upgrades itself when its hopper
restarts. To update only the web UI (a fix to the page, say),
`sudo docker compose up -d ui`: no hopper restarts, and no job is cut off.

## Removing hopper

```bash
cd /volume1/docker/hopper/repo
sudo docker compose down                       # stops and removes the containers
sudo docker image rm hopper:latest hopper-stack:latest
sudo docker image rm rednoah/filebot lscr.io/linuxserver/beets ghcr.io/yeroc03/ebook-tools   # the tools, if nothing else uses them
```

That leaves your files where they are: `sorted/` and `_unsorted/` are
yours, `_download` is Syncthing's. What hopper made, to delete if you like:

- `/volume2/<share>/.hopper/` in each share (a lock, and FileBot's cache);
- `/volume2/<share>/_unsorted/<name>-*/` leftovers you've finished with;
- `/volume1/docker/hopper/media/` (databases, logs, reports, clones);
- `/volume1/docker/hopper/repo/`.

Any tool container still running (there shouldn't be one) carries a
`hopper.job` label: `sudo docker ps --filter label=hopper.job`.

## Development

```bash
pip install networkx                     # the library's graph needs it; hopper itself doesn't
cd tests && python3 -m unittest          # everything; no Docker, no NAS needed
python3 -m pyflakes hopper tests tests/bin/apprise library/processors/move/process
shellcheck -x library/postprocessors/notify/postprocess tools/* tests/bin/docker tests/bin/hopper
```

The tests drive the real manager loop with a fake clock, real scripts,
real files and real git (against `file://` repositories), with stand-ins
for `docker` and `apprise` in `tests/bin`. Set `TEST_ROOT` to a folder on
btrfs to run them with real reflinks. Processors are tested in their own
repositories.

```bash
docker build -t hopper:test .
sudo tests/container/run.sh --image hopper:test
```

runs the image in a real container against your Docker: a hopper starting
as root with PUID, tool containers, label cleanup, a `docker stop` mid-job,
and Apprise. hopper-stack's own test runs its web UI against this image.

GitHub runs all of this on every push to `main` and every pull request
(`.github/workflows/checks.yml`), including building both images from the
real `Dockerfile`. It publishes nothing. hopper needs only Python's standard
library (3.13 or later).
