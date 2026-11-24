# hopper

hopper watches a folder. When new files have arrived and the folder has
gone quiet, it hands them to a script in a private job folder, with two
folders: `input` and `output`. What the script moves to `output` is placed
in **processed**, never overwriting anything. What it leaves is put back
raw in **`_unprocessed/job-NNNN`**, with a note saying why. Then
postprocess scripts act around the result: notify, refresh a library,
throw away junk. Every step is recorded.

```
watch folder ──► job: input/ ──[ your script ]──► output/ ──► processed/
                                      │
                                      └── left in input/ ──► _unprocessed/job-0017/  (raw, why.txt)
```

It's `tee` for file processing, or a harvester's hopper: what comes in is
fed through, and the grain and the chaff leave by different exits.

hopper knows nothing about media. The media setup here (FileBot for movies
and TV, beets for music, ebook-tools for books) is a set of example
scripts; the same container can file phone photos by date, pack arrivals
into archives, or do anything a script can do to a folder.

- [Writing scripts](docs/scripts.md): the two contracts, tool containers, what ships in the image
- [Settings](docs/config.md): every setting, environment or TOML
- [Design](docs/design.md): how it works and why
- [Interface](docs/interface.md): reading and controlling a hopper (the web UI's side)
- [Edge cases](docs/edge-cases.md): the odd situations, and how they're handled

## The smallest hopper

One folder, one script, no config file:

```yaml
services:
  photos:
    image: hopper:latest
    restart: unless-stopped
    init: true
    user: "1026:100"
    environment:
      HOPPER_NAME: photos
      HOPPER_WATCH_DIR: /volume1/photos/incoming
      HOPPER_PROCESS: by-date          # ships with hopper: YYYY/MM/name
      HOPPER_POSTPROCESS: none
    volumes:
      - /volume1/photos:/volume1/photos
      - /volume1/docker/hopper/data/photos:/data
```

Photos dropped in `incoming/` end up in `/volume1/photos/processed/2026/11/`;
anything already filed under the same name goes to
`/volume1/photos/_unprocessed/job-NNNN/`. To use your own script instead,
mount a folder at `/scripts` and put it in `/scripts/process/`: with one
pipeline and one script, hopper finds it by itself.

## Installing on the NAS (the media setup)

The repository's `compose.yaml` runs four hoppers, one per share: movies,
tv, music, books. Each watches `/volume2/<share>/_download` (Syncthing's
folder) and keeps swatch's folder names, `sorted` and `_unsorted`.

1. **Get the code.** On the NAS, as an admin user:

   ```bash
   cd /volume1/docker/hopper
   git clone https://github.com/yeroc03/hopper.git repo
   cd repo
   cp .env.example .env        # then edit it: PUID, PGID, DOCKER_GID, tokens
   ```

   `id <media user>` gives PUID and PGID; `stat -c %g /var/run/docker.sock`
   gives DOCKER_GID.

2. **Make hopper's folders**, and copy the media examples into your scripts
   folder:

   ```bash
   sudo tools/nas-setup.sh /volume1/docker/hopper 1026:100 movies tv music books
   ```

   This makes `/volume1/docker/hopper/scripts/{process,postprocess}` and
   `/volume1/docker/hopper/data/<name>`. Only those are mounted into the
   containers, never the whole `/volume1/docker/hopper` folder.

3. **FileBot's license.** Copy your `.psm` to the path `FILEBOT_LICENSE`
   names in `.env`. (If the path is wrong, Docker quietly makes an empty
   folder there and FileBot says the license is missing.)

4. **Build the hopper image:**

   ```bash
   sudo docker compose --profile build build
   ```

   The tools the media scripts use are other projects' images, pulled the
   first time a job needs one: `rednoah/filebot`, `lscr.io/linuxserver/beets`, and
   `ghcr.io/yeroc03/ebook-tools` for books (a fork of ebook-tools with a
   current calibre, at github.com/yeroc03/ebook-tools).

5. **Check, then start:**

   ```bash
   sudo docker compose run --rm movies check     # repeat for tv, music, books
   sudo docker compose up -d
   ```

   `check` reads the settings, looks at every folder and script, tests
   reflinks, and asks Docker whether the shares are mounted at their real
   paths. `FAIL` lines must be fixed; `WARN` lines are worth reading.

6. **Watch the first jobs.** A new hopper counts what's already in
   `_download` as seen, and processes only what arrives from now on. To
   process what's there too: `hopper movies reset null`.

**Two rules for the mounts**, which `compose.yaml` already follows: mount
each share **once, whole** (watch, processed, unprocessed and `.hopper` in
one mount, so files can move by renaming), and **at the path it has on the
NAS** (`/volume2/movies:/volume2/movies`), because scripts hand those
paths to tool containers and Docker reads them on the NAS. Why, and what
goes wrong otherwise: [Settings](docs/config.md#mounting-a-share-two-rules).

In **Portainer**: Stacks > Add stack > Repository, point it at this repo
and `compose.yaml`, and enter the variables from `.env.example` under
Environment variables. Every hopper is set up in `compose.yaml` itself;
there's no config file to place.

## Everyday use

Load the shell helper once (`source /volume1/docker/hopper/repo/tools/hopper.bash`
in `~/.profile`), then `hopper NAME COMMAND`:

| Command | |
|---|---|
| `hopper movies status` | what each pipeline is doing, and the last job |
| `hopper movies jobs` | recent jobs |
| `hopper movies job job-0017` | every file of a job: where it went, and why |
| `hopper movies log job-0017` | what the job's scripts printed |
| `hopper movies unprocessed` | what's waiting for you in `_unsorted`, and why |
| `hopper movies waiting` | files waiting for the next job |
| `hopper movies history` | the timeline |
| `hopper movies scripts` | which scripts run, and what's in the library |
| `hopper movies pause` / `resume` | stop starting jobs, start again |
| `hopper movies stop` | stop the running job (its files go to unprocessed) |
| `hopper movies retry job-0017` | queue that job's leftovers again, after fixing what failed |
| `hopper movies post job-0017` | run its postprocess scripts again |
| `hopper movies reset now` / `null` | what's in the watch folder counts as seen / as new |
| `hopper movies dry-run --wait` | run the script over the watch folder, place nothing, show what would happen |
| `hopper movies dry-run --source /volume2/movies/sorted --wait` | ... or over the library itself |
| `hopper movies check` | check everything again |

Add `--json` to any reading command for machine-readable output.

**Where things land.** Finished files: `sorted/`. Leftovers:
`_unsorted/job-NNNN/`, at their original paths, with `why.txt`. hopper's
job folders: `.hopper/` (hidden; empty between jobs). Its database, logs
and dry-run reports: `/volume1/docker/hopper/data/<name>/`.

**When a job fails** (the script exits non-zero), nothing is placed and
everything goes to `_unsorted/job-NNNN/` raw; `hopper NAME job job-NNNN`
and `hopper NAME log job-NNNN` say why. Fix the script (or the license, or
the network), then `hopper NAME retry job-NNNN`.

**Changing settings**: edit `compose.yaml` or `.env`, then
`sudo docker compose up -d` (it recreates only what changed). A job that's
running is stopped cleanly and runs again when the container is back.
Scripts can be edited any time: each job uses the version it started with.

**Upgrading**: `git pull`, `sudo docker compose --profile build build`,
`sudo docker compose up -d`. The database upgrades itself.

## Moving from swatch

hopper sits beside swatch rather than replacing it in place. Move one share
at a time, so nothing is processed twice:

1. Take the type out of swatch (remove it from `swatch.toml` and restart
   swatch), or stop swatch altogether.
2. Start that share's hopper. It counts what's already in `_download` as
   seen.
3. Watch a few jobs; then the next share.

Both use `sorted/` and `_unsorted/`; hopper's leftovers are in `job-NNNN`
folders, so they don't mix with swatch's.

## Removing hopper

```bash
cd /volume1/docker/hopper/repo
sudo docker compose down                       # stops and removes the containers
sudo docker image rm hopper:latest
sudo docker image rm rednoah/filebot lscr.io/linuxserver/beets ghcr.io/yeroc03/ebook-tools   # the tools, if nothing else uses them
```

That leaves your files where they are: `sorted/` and `_unsorted/` are
yours, `_download` is Syncthing's. What hopper made, to delete if you like:

- `/volume2/<share>/.hopper/` in each share (empty apart from `lock`
  between jobs);
- `/volume2/<share>/_unsorted/job-*/` leftovers you've finished with;
- `/volume1/docker/hopper/data/` (databases, logs, reports) and
  `/volume1/docker/hopper/scripts/` (your scripts: keep them if they're
  useful);
- `/volume1/docker/hopper/repo/` and the FileBot data folders
  (`filebot-movies`, `filebot-tv`).

Any tool container still running (there shouldn't be one) carries a
`hopper.job` label: `sudo docker ps --filter label=hopper.job`.

## Development

```bash
cd tests && python3 -m unittest          # everything; no Docker, no NAS needed
python3 -m pyflakes hopper tests          # lint (pip install pyflakes)
shellcheck -x scripts/*/*.sh examples/media/*/*.sh tools/*.sh
```

The tests drive the real manager loop with a fake clock, real scripts and
real files, with stand-ins for `docker`, FileBot, wrtag and beets in `tests/bin`.
Set `TEST_ROOT` to a folder on btrfs to run them with real reflinks.
`sudo tests/container/run.sh --image hopper:latest` runs a built image in a
real container against your Docker: tool containers, label cleanup, a
`docker stop` mid-job.

GitHub runs all of this on every push to `main` and every pull request
(`.github/workflows/checks.yml`), including building the real `Dockerfile`.
It publishes nothing.
hopper needs only Python's standard library (3.11 or later).
