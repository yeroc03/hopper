# hopper-archive

A hopper module: packs each arrival (a top-level folder or file) into a
`.tar.gz`, with `tar` borrowed from a throwaway `alpine` container. It's
the smallest module that runs a tool from Docker, so it's the one to copy
for your own.

```
process.sh     the entry hopper runs: process.sh INPUT OUTPUT
test.sh        stand-ins for hopper's variables, for running by hand
_hopper.sh     the adapter (from hopper's template/; never edit it)
```

## Using it

```yaml
  archive:
    image: hopper:latest
    environment:
      PUID: ${PUID}
      PGID: ${PGID}
      HOPPER_NAME: archive
      HOPPER_INPUT: /volume1/shared/_to-archive
      HOPPER_OUTPUT: Archives
      HOPPER_POSTPROCESS: delete
      ARCHIVE_IMAGE: alpine:3.20
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - /volume1/shared:/volume1/shared
      - /volume1/docker/hopper/modules/hopper-archive:/process:ro
      - /volume1/docker/hopper/home/archive/data:/data
```

`HOPPER_PROCESS` isn't needed: unset, it's `.`, the module mounted at
`/process`.

## Testing by hand

```bash
mkdir -p /volume1/tmp/t/input /volume1/tmp/t/output
cp -r ~/samples/* /volume1/tmp/t/input/
sudo ./process.sh /volume1/tmp/t/input /volume1/tmp/t/output
```

The archives are in `output/`; `input/` is empty, because each arrival was
made into its archive (hopper records the originals as consumed).

| Variable | Default | |
|---|---|---|
| `ARCHIVE_IMAGE` | `alpine:3.20` | the image its `tar` runs in; pin a version |
