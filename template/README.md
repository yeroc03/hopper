# A hopper module

Copy this folder to start a module. A module is a folder mounted at
`/process` in a hopper; hopper runs one file in it, `process.sh`:

```
process.sh INPUT OUTPUT [arguments]
```

with the arguments from `HOPPER_PROCESS`, after its first word, `.`:

```yaml
HOPPER_PROCESS: . TheMovieDB "{ny} {vf}"      # process.sh gets TheMovieDB and {ny} {vf}
```

| File | |
|---|---|
| `process.sh` | the script hopper runs: yours to change. As it comes, it places every file as it arrived. |
| `test.sh` | stand-ins for hopper's variables, for running by hand; add your module's own settings to it |
| `_hopper.sh` | the adapter: hopper's variables (or `test.sh`'s), the job folder, `in_job` for tool containers, `each_file`, `notify` (a message where the hopper sends its own; printed by hand). Never edit it |
| `_each.py` | runs a script once per file, for `each_file`. Never edit it |

The script can be in any language (`process.py` with a `#!` line works too);
there must be exactly one file called `process` at the module's top.

## The rule

Move what you finished from `INPUT` to `OUTPUT`, and leave the rest. hopper
places `OUTPUT` in its output folder, never overwriting, and sets what's
left aside in its unprocessed folder, raw, with the reason (write
`path<TAB>reason` lines to `$HOPPER_JOB_DIR/.reasons` to say why). Exit 0
when done; anything else means nothing is placed. Move, don't copy: hopper
follows files by inode. Never tidy `INPUT` up: a file you delete counts as
consumed.

## Three ways to do the work

**Right in `process.sh`**, as the template does.

**One file at a time**: a script (any language) that takes `FILE OUTDIR
[arguments]` and leaves what it made in `OUTDIR`. `process.sh` ends with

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

## Testing by hand

```bash
mkdir -p /volume1/tmp/t/input /volume1/tmp/t/output
cp ~/samples/* /volume1/tmp/t/input/
sudo ./process.sh /volume1/tmp/t/input /volume1/tmp/t/output [arguments]
```

`output/` holds what hopper would place; what's left in `input/`, what it
would set aside. `_hopper.sh` sees that `HOPPER_ENABLED` isn't set and reads
`test.sh` for hopper's variables. Give secrets on the command line after
`sudo`, never in `test.sh`.
