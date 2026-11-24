# hopper-ebooks

A hopper module: [ebook-tools](https://github.com/yeroc03/ebook-tools) finds
each book's ISBN and metadata and names it
`Title - Author, Author [ISBN].epub`. Books it could only name from
guesswork, damaged files and pamphlets are set aside, and go to the
hopper's unprocessed folder raw; `why.txt` says which pile each was put on.

```
dir/ebooks.sh               the entry (the directory contract): no arguments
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

## Environment

| Variable | Default | |
|---|---|---|
| `EBOOK_TOOLS_IMAGE` | `ghcr.io/yeroc03/ebook-tools:latest` | Used by both scripts. Pin a `:sha-...` tag once one works for you. |
| `ISBN_METADATA_FETCH_ORDER` | `Amazon.com,Google` | |
| `ORGANIZE_WITHOUT_ISBN_SOURCES` | `Amazon.com,Google` | |
| `CALIBRE_LIBRARY` | `_calibre` beside the output folder | For `calibre-add`. calibredb copies the books into its own library; the ones in the output folder stay. |
