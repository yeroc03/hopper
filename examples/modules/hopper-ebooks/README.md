# hopper-ebooks

A hopper module: [ebook-tools](https://github.com/yeroc03/ebook-tools) finds
each book's ISBN and metadata and names it
`Title - Author, Author [ISBN].epub`. Books it could only name from
guesswork, damaged files and pamphlets are set aside, and go to the
hopper's unprocessed folder raw; `why.txt` says which pile each was put on.

```
process.sh                  the entry hopper runs: process.sh INPUT OUTPUT (no arguments)
test.sh                     stand-ins for hopper's variables, for running by hand
_hopper.sh                  the adapter (from hopper's template/; never edit it)
postprocess/calibre-add.sh  a postprocess step: add what was placed to a Calibre library
```

The image is the owner's fork of na--/ebook-tools with a current calibre,
published to `ghcr.io/yeroc03/ebook-tools`. It's slow: give its hopper
`HOPPER_MAX_FILES=25`.

## Using it

```yaml
books:
  image: hopper:latest
  restart: unless-stopped
  init: true
  stop_grace_period: 30s
  environment:
    PUID: ${PUID}
    PGID: ${PGID}
    HOPPER_NAME: books
    HOPPER_INPUT: /volume2/books/_download
    HOPPER_OUTPUT: sorted
    HOPPER_MAX_FILES: "25"
    HOPPER_POSTPROCESS: cleanup; calibre-add; gotify
  volumes:
    - /var/run/docker.sock:/var/run/docker.sock
    - /volume2/books:/volume2/books
    - /volume1/docker/hopper/modules/hopper-ebooks:/process:ro
    - /volume1/docker/hopper/modules/hopper-ebooks/postprocess:/postprocess:ro
    - /volume1/docker/hopper/media/books/data:/data
```

## Testing by hand

Run it yourself on a few samples before it goes into a hopper. Put
two folders side by side, copy samples into the first, and run it,
once over the whole folder, as hopper does:

```bash
mkdir -p /volume1/tmp/t/input /volume1/tmp/t/output
cp ~/samples/* /volume1/tmp/t/input/
sudo ./process.sh /volume1/tmp/t/input /volume1/tmp/t/output
```

`output/` then holds what hopper would place; what's still in `input/` is
what hopper would set aside (with any reasons it gave in
`/volume1/tmp/t/.reasons`).
Copy the samples in again for each try: the module moves them.

Outside hopper, `_hopper.sh` reads `test.sh` (beside it),
which stands in for hopper's variables. Give real values, like a license,
on the command line after `sudo` rather than in `test.sh`: it's committed.

## Environment

| Variable | Default | |
|---|---|---|
| `EBOOK_TOOLS_IMAGE` | `ghcr.io/yeroc03/ebook-tools:latest` | Used by both scripts. Pin a `:sha-...` tag once one works for you. |
| `ISBN_METADATA_FETCH_ORDER` | `Amazon.com,Google` | |
| `ORGANIZE_WITHOUT_ISBN_SOURCES` | `Amazon.com,Google` | |
| `CALIBRE_LIBRARY` | `_calibre` beside the output folder | For `calibre-add`. calibredb copies the books into its own library; the ones in the output folder stay. |

## Installing

Clone it on the NAS, check out the version you've tried, and mount the
clone at `/process` (see above):

```bash
cd /volume1/docker/hopper/modules
git clone <this repository's URL> hopper-ebooks
git -C hopper-ebooks checkout <tag or commit>
```

To upgrade, check out a newer version: the next job uses it, and a job
already running keeps the copy it started with. Needs hopper 0.2 or later.

This repository is made from hopper's `examples/modules/hopper-ebooks` by hopper's
`tools/module-repo`, and tested there, against a stand-in for the tool.
