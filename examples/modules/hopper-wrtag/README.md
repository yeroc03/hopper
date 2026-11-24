# hopper-wrtag

A hopper module: the [hopper-beets](../hopper-beets) job done with
[wrtag](https://github.com/sentriz/wrtag) instead. wrtag is stricter: it
scores only MusicBrainz's top search hit, needs the exact track count and
95% similarity, and reads only tags. Good for well-tagged rips; too strict
for most downloads, which is why music moved to beets.

```
dir/wrtag.sh    the entry (the directory contract): no arguments
```

Mount it at `/process` in place of hopper-beets. A release it refuses stays
as it arrived and goes to unprocessed; loose files at the top of the input
aren't a release, and go there too.

| Variable | Default | |
|---|---|---|
| `WRTAG_IMAGE` | `sentriz/wrtag:latest` | Run with `--entrypoint wrtag` (the image otherwise starts its web server). Pin a version. |
