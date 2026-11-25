# hopper-wrtag

A hopper module: the [hopper-beets](../hopper-beets) job done with
[wrtag](https://github.com/sentriz/wrtag) instead. wrtag is stricter: it
scores only MusicBrainz's top search hit, needs the exact track count and
95% similarity, and reads only tags. Good for well-tagged rips; too strict
for most downloads, which is why music moved to beets.

```
process.sh      the entry hopper runs: process.sh INPUT OUTPUT (no arguments)
test.sh         stand-ins for hopper's variables, for running by hand
_hopper.sh      the adapter (from hopper's template/; never edit it)
```

Mount it at `/process` in place of hopper-beets. A release it refuses stays
as it arrived and goes to unprocessed; loose files at the top of the input
aren't a release, and go there too.

| Variable | Default | |
|---|---|---|
| `WRTAG_IMAGE` | `sentriz/wrtag:latest` | Run with `--entrypoint wrtag` (the image otherwise starts its web server). Pin a version. |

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

## Installing

Clone it on the NAS, check out the version you've tried, and mount the
clone at `/process` (see above):

```bash
cd /volume1/docker/hopper/modules
git clone <this repository's URL> hopper-wrtag
git -C hopper-wrtag checkout <tag or commit>
```

To upgrade, check out a newer version: the next job uses it, and a job
already running keeps the copy it started with. Needs hopper 0.2 or later.

This repository is made from hopper's `examples/modules/hopper-wrtag` by hopper's
`tools/module-repo`, and tested there, against a stand-in for the tool.
