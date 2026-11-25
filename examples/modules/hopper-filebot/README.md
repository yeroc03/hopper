# hopper-filebot

A hopper module: [FileBot](https://www.filebot.net) names movies and TV
episodes it can match, in FileBot's own container. What it can't match is
left as it arrived, so it goes to the hopper's unprocessed folder.

One module serves every FileBot hopper: movies and TV differ only in the
database and the naming format, which are the entry's two arguments.

```
process.sh          the entry hopper runs: process.sh INPUT OUTPUT DATABASE FORMAT
test.sh             stand-ins for hopper's variables, for running by hand
_hopper.sh          the adapter (from hopper's template/; never edit it)
```

## Using it

```yaml
movies:
  image: hopper:latest
  restart: unless-stopped
  init: true
  stop_grace_period: 30s
  container_name: hopper-movies
  environment:
    PUID: ${PUID}
    PGID: ${PGID}
    HOPPER_NAME: movies
    HOPPER_INPUT: /volume2/movies/_download
    HOPPER_OUTPUT: sorted
    HOPPER_PROCESS: '. TheMovieDB "{ny} {vf}"'      # . is this module, then its arguments
    HOPPER_POSTPROCESS: cleanup; gotify
    FILEBOT_LICENSE: ${FILEBOT_LICENSE}
  volumes:
    - /var/run/docker.sock:/var/run/docker.sock
    - /volume2/movies:/volume2/movies
    - /volume1/docker/hopper/modules/hopper-filebot:/process:ro
    - /volume1/docker/hopper/media/movies/data:/data
```

For TV, the same with `HOPPER_PROCESS: '. TheTVDB "{ny}/{n} - {s00e00} - {t}"'`.

## Testing by hand

Run it yourself on a few samples before it goes into a hopper. Put
two folders side by side, copy samples into the first, and run it,
once over the whole folder, as hopper does:

```bash
mkdir -p /volume1/tmp/t/input /volume1/tmp/t/output
cp ~/samples/* /volume1/tmp/t/input/
sudo FILEBOT_LICENSE=/volume1/docker/hopper/filebot.psm \
    ./process.sh /volume1/tmp/t/input /volume1/tmp/t/output TheMovieDB "{ny} {vf}"
```

`output/` then holds what hopper would place; what's still in `input/` is
what hopper would set aside (with any reasons it gave in
`/volume1/tmp/t/.reasons`).
Copy the samples in again for each try: the module moves them.

Outside hopper, `_hopper.sh` reads `test.sh` (beside it),
which stands in for hopper's variables. Give real values, like a license,
on the command line after `sudo` rather than in `test.sh`: it's committed.

## Arguments

| | |
|---|---|
| `DATABASE` | FileBot's `--db`: `TheMovieDB`, `TheTVDB`, `AniDB` ... |
| `FORMAT` | FileBot's `--format`, relative to the output folder: `{ny} {vf}`, `{ny}/{n} - {s00e00} - {t}` |

Both are required. FileBot evaluates the format as code, so it comes from
your compose file and never from anything that arrives.

## Environment

| Variable | Default | |
|---|---|---|
| `FILEBOT_LICENSE` | **required** | Your license: the `.psm` file's contents as one line of base64 (`base64 -w0 FileBot_License_P1234567.psm`), or the file's NAS path. Put it in `.env`, never in a repo or an argument. |
| `FILEBOT_IMAGE` | `rednoah/filebot:latest` | Pin a version you've tested: a FileBot that changes changes your library. |
| `FILEBOT_CPUS` | no limit | `docker run --cpus` for FileBot. |

FileBot keeps its state (cache, logs, the license) in `filebot/` in the
hopper's workspace (`.hopper/movies/filebot`), so it lasts between jobs and
each hopper has its own.

## Exit codes

FileBot exits 0 when it renamed something, and 1 or 100 when it matched
nothing; both are a finished job (whatever wasn't matched goes to
unprocessed). 2 (license) and anything else fail the job: everything goes
back raw.

## Installing

Clone it on the NAS, check out the version you've tried, and mount the
clone at `/process` (see above):

```bash
cd /volume1/docker/hopper/modules
git clone <this repository's URL> hopper-filebot
git -C hopper-filebot checkout <tag or commit>
```

To upgrade, check out a newer version: the next job uses it, and a job
already running keeps the copy it started with. Needs hopper 0.2 or later.

This repository is made from hopper's `examples/modules/hopper-filebot` by hopper's
`tools/module-repo`, and tested there, against a stand-in for the tool.
