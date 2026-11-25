# hopper-ffmpeg

A hopper module: [ffmpeg](https://ffmpeg.org) re-encodes each video, in
ffmpeg's own container. AV1 (SVT-AV1) unless told otherwise.

```
process.sh        the entry hopper runs: process.sh INPUT OUTPUT [--ext EXT] [ffmpeg options]
ffmpeg.sh         the work for one video; process.sh runs it once per file (each_file)
test.sh           stand-ins for hopper's variables, for running by hand
_hopper.sh        the adapter (from hopper's template/; never edit it)
_each.py          runs ffmpeg.sh once per file (from hopper's template/; never edit it)
```

It works one file at a time: `process.sh` hands each file to `ffmpeg.sh`
(through `each_file`). A video that fails goes to the unprocessed folder
with ffmpeg's last line as the reason, and the rest of the job carries on. Files that aren't videos are left as
they are ("not a video") and go to unprocessed too.

Every video, audio and subtitle stream is kept, with the source's metadata,
and the result gets the source's modification time, so a hopper after this
one can still date it by when it was filmed
(`rename "{parent}/{mtime:%Y-%m-%d} {name}"`).

## Using it

```yaml
encode:
  image: hopper:latest
  restart: unless-stopped
  init: true
  stop_grace_period: 30s
  environment:
    PUID: ${PUID}
    PGID: ${PGID}
    HOPPER_NAME: encode
    HOPPER_INPUT: /volume2/movies/_personal
    HOPPER_OUTPUT: _encoded
    HOPPER_PROCESS: . -c:v libsvtav1 -crf 32 -preset 6 -c:a copy
    HOPPER_MAX_FILES: "1"                  # a restart redoes one encode, not a batch
    HOPPER_PROCESS_TIMEOUT_MINUTES: "0"    # encodes take as long as they take
    FFMPEG_CPUS: "6"
  volumes:
    - /var/run/docker.sock:/var/run/docker.sock
    - /volume2/movies:/volume2/movies
    - /volume1/docker/hopper/modules/hopper-ffmpeg:/process:ro
    - /volume1/docker/hopper/media/encode/data:/data
```

## Testing by hand

Run it yourself on a few samples before it goes into a hopper. Put two
folders side by side, copy samples into the first, and run the whole
module over them, or `ffmpeg.sh` on one file:

```bash
mkdir -p /volume1/tmp/t/input /volume1/tmp/t/output
cp ~/samples/* /volume1/tmp/t/input/
sudo ./process.sh /volume1/tmp/t/input /volume1/tmp/t/output -c:v libsvtav1 -crf 32 -preset 6 -c:a copy
sudo ./ffmpeg.sh /volume1/tmp/t/input/clip.mkv /volume1/tmp/t/output      # one file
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
| `--ext EXT` | the result's extension, default `mkv` |
| options | ffmpeg's output options. Default: `-c:v libsvtav1 -crf 32 -preset 6 -c:a copy -c:s copy`. Options that include `-map` replace the default maps (`-map 0:V -map 0:a? -map 0:s?`). |

## Environment

| Variable | Default | |
|---|---|---|
| `FFMPEG_IMAGE` | `lscr.io/linuxserver/ffmpeg:latest` | ffmpeg must be the image's entrypoint, and built with the encoder you name. Pin a version. |
| `FFMPEG_CPUS` | no limit | `docker run --cpus` for ffmpeg. |
| `FFMPEG_EXTENSIONS` | `mkv mp4 m4v mov avi wmv mpg mpeg ts m2ts mts webm flv 3gp` | What counts as a video (case is ignored). |

To confirm on the NAS: that the image runs as `--user` and has SVT-AV1.

## Installing

Clone it on the NAS, check out the version you've tried, and mount the
clone at `/process` (see above):

```bash
cd /volume1/docker/hopper/modules
git clone <this repository's URL> hopper-ffmpeg
git -C hopper-ffmpeg checkout <tag or commit>
```

To upgrade, check out a newer version: the next job uses it, and a job
already running keeps the copy it started with. Needs hopper 0.2 or later.

This repository is made from hopper's `examples/modules/hopper-ffmpeg` by hopper's
`tools/module-repo`, and tested there, against a stand-in for the tool.
