# A hopper processor

Copy this folder to start a processor, and make it a repository of its own
(in the `hopper-processor` organization, one word: `filebot`, `beets`). A
hopper names it by its source as the first word of `HOPPER_PROCESS`, and
runs the executable `process` at its top:

```
process INPUT OUTPUT [arguments]
```

with the arguments that follow the source:

```yaml
HOPPER_PROCESS: ${REPO}/hopper-processor/filebot.git@v1.0 TheMovieDB "{ny} {vf}"
#                                                         process gets TheMovieDB and {ny} {vf}
```

A folder works as a source too (`/volume1/docker/hopper/dev/filebot`, mounted
at the same path): hopper runs it as it is, which is how you work on one.

| File | |
|---|---|
| `process` | the executable hopper runs: yours to change. As it comes, it places every file as it arrived. Any language, with a `#!` line |
| `test.sh` | stand-ins for hopper's variables, for running by hand; add your processor's own settings to it |
| `_hopper.sh` | the adapter: hopper's variables (or `test.sh`'s), the job folder, `in_job` for tool containers, `each_file`, `notify` (a message where the hopper sends its own; printed by hand). Never edit it: `tools/adapter` copies it in |
| `_each.py` | runs a script once per file, for `each_file`. Never edit it |
| `hopper.toml` | optional: what the processor says about itself (below) |

## The rule

Move what you finished from `INPUT` to `OUTPUT`, and leave the rest. hopper
places `OUTPUT` in its output folder, never overwriting, and sets what's
left aside in its unprocessed folder, raw, with the reason (write
`path<TAB>reason` lines to `$HOPPER_JOB_DIR/.reasons` to say why). Exit 0
when done; anything else means nothing is placed. Move, don't copy: hopper
follows files by inode. Never tidy `INPUT` up: a file you delete counts as
consumed.

## Three ways to do the work

**Right in `process`**, as the template does.

**One file at a time**: a script (any language) that takes `FILE OUTDIR
[arguments]` and leaves what it made in `OUTDIR`. `process` ends with

```bash
each_file "$here/one-file.sh" "$@"
```

A file the script fails on stays, with its last line as the reason; the
rest of the job carries on. A single-file tool from another repository
fits here as it is.

**With a tool from Docker**, all at once:

```bash
inside=$(in_job "$input")
outside=$(in_job "$output")
docker run --rm --label "$label" --name "$container-tool" --user "$user" \
    -v "$job:/scratch/job" IMAGE tool "$inside" "$outside" "$@"
```

The hopper needs Docker's socket mounted for this.

## hopper.toml

Every part optional; what it doesn't say, nobody assumes:

```toml
consumes = true        # its inputs become something new (an mkv in, an mp4 out): they're
                       # neither placed nor set aside. The board paints its sleeve red.

[needs]
docker = true          # it runs tool containers: the hopper needs Docker's socket
```

hopper-yard's form reads the rest of it (the arguments and options a hopper
can give, its steps): see hopper-yard's documentation.

## Postprocessors are separate

A step in `HOPPER_POSTPROCESS` is a postprocessor, a repository of its own in
the `hopper-postprocessor` organization, with one executable named like the
repository at its top (`print/print`). A processor carries none.

## Testing by hand

```bash
mkdir -p /volume1/tmp/t/input /volume1/tmp/t/output
cp ~/samples/* /volume1/tmp/t/input/
sudo ./process /volume1/tmp/t/input /volume1/tmp/t/output [arguments]
```

`output/` holds what hopper would place; what's left in `input/`, what it
would set aside. `_hopper.sh` sees that `HOPPER_ENABLED` isn't set and reads
`test.sh` for hopper's variables. Give secrets on the command line after
`sudo`, never in `test.sh`.
