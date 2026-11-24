# hopper-beets

A hopper module: [beets](https://beets.io) tags each album from
MusicBrainz (and audio fingerprints, with the chroma plugin), and its tracks
are filed under the output folder. An album beets won't match confidently
stays as it arrived, and goes to the hopper's unprocessed folder; the job's
log says why (similarity, missing tracks, the MusicBrainz release it tried).

```
dir/beets.sh            the entry (the directory contract): no arguments
dir/_beets_report.py    a beets plugin that reports each album's decision
dir/_beets.yaml         your beets config: plugins, paths, thresholds, plugin settings
```

As shipped, `_beets.yaml` is the owner's config: folders per album artist
and album (`Artist/Album/Artist - Album - 03 - Title.flac`, the disc number
in front of the track on multi-disc albums), cover art fetched and embedded,
genres from Last.fm, old tags replaced, and a looser match threshold (0.25).
Edit it in your copy of the module.

beets' own library is a throwaway in the job folder: every job starts
clean, and hopper alone decides what's a duplicate.

## Using it

```yaml
music:
  image: hopper:latest
  restart: unless-stopped
  init: true
  stop_grace_period: 30s
  environment:
    PUID: ${PUID}
    PGID: ${PGID}
    HOPPER_NAME: music
    HOPPER_INPUT: /volume2/music/_download
    HOPPER_OUTPUT: sorted
    HOPPER_POSTPROCESS: cleanup; gotify
  volumes:
    - /var/run/docker.sock:/var/run/docker.sock
    - /volume2/music:/volume2/music
    - /volume1/docker/hopper/modules/hopper-beets:/process:ro
    - /volume1/docker/hopper/media/music/data:/data
```

The module has one entry, so `HOPPER_PROCESS` isn't needed.

## Your config, and what hopper sets over it

beets reads three layers, each winning over the one before:

1. the entry's defaults: flat names (`BEETS_PATH`), `per_disc_numbering`;
2. your `_beets.yaml` (or the file `BEETS_CONFIG` names): anything beets
   reads;
3. what hopper needs: the output folder, a throwaway library, state file
   and import log, and a quiet import that moves files inside the job
   folder (`move: yes`, `quiet: yes`, `quiet_fallback: skip`, no resume,
   not incremental, albums not singletons). Your `directory`, `library` and
   `import.log` are replaced; everything else of yours stands.

The plugins are your config's `plugins` line (or `BEETS_PLUGINS`), plus
hopper's report plugin. `musicbrainz` is added if it's missing: since beets
2 it's a plugin, and without it nothing matches.

Two things learned checking the owner's config against beets 2.14:

- A YAML value can't start with `%` unquoted, so paths like
  `comp: %title{$album} ...` must be quoted, or beets refuses the whole
  config.
- `fetchart`'s `sources` must be a list (`[coverart, itunes, amazon]`):
  beets 2 reads a plain string as one source's name.

`acoustid.apikey` is only for `beet submit`, never for importing, so it's
left out; a key doesn't belong in a repo anyway.

## Environment

| Variable | Default | |
|---|---|---|
| `BEETS_IMAGE` | `lscr.io/linuxserver/beets:latest` | Run with `--entrypoint beet` (its own start-up is skipped). Pin a version, and check it has what your plugins need (`pylast` for lastgenre, `fpcalc` for chroma). |
| `BEETS_PLUGINS` | your config's `plugins` line, else `musicbrainz chroma` | Instead of the config's line. |
| `BEETS_PATH` | `$albumartist - $album - $disc-$track - $title` | The name under the output folder, when your config has no `paths`. |
| `BEETS_CONFIG` | `_beets.yaml` beside the entry | Another beets config of yours, as hopper sees it. |
