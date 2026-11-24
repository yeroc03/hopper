# hopper-ffmpeg

A hopper module: [ffmpeg](https://ffmpeg.org) re-encodes each video, in
ffmpeg's own container. AV1 (SVT-AV1) unless told otherwise.

```
file/ffmpeg.sh    the entry (the file contract): ffmpeg [--ext EXT] [ffmpeg output options]
```

It's a `file/` module: hopper runs the entry once per file. A video that
fails goes to the unprocessed folder with ffmpeg's last line as the reason,
and the rest of the job carries on. Files that aren't videos are left as
they are ("not a video") and go to unprocessed too.

Every video, audio and subtitle stream is kept, with the source's metadata,
and the result gets the source's modification time, so a hopper after this
one can still date it (`prefix --file-date`).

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
    HOPPER_PROCESS: ffmpeg -c:v libsvtav1 -crf 32 -preset 6 -c:a copy
    HOPPER_MAX_FILES: "1"                  # a restart redoes one encode, not a batch
    HOPPER_PROCESS_TIMEOUT_MINUTES: "0"    # encodes take as long as they take
    FFMPEG_CPUS: "6"
  volumes:
    - /var/run/docker.sock:/var/run/docker.sock
    - /volume2/movies:/volume2/movies
    - /volume1/docker/hopper/modules/hopper-ffmpeg:/process:ro
    - /volume1/docker/hopper/media/encode/data:/data
```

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
