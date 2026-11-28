#!/bin/bash
# process.sh: a hopper module's one script. hopper runs it as
#
#   process.sh INPUT OUTPUT [arguments]
#
# with the arguments from HOPPER_PROCESS (HOPPER_PROCESS: . ARGUMENTS).
# INPUT holds copies of a job's files, laid out as they arrived; OUTPUT is
# empty. Move what you finish from INPUT to OUTPUT (move, don't copy: hopper
# follows files by inode) and leave the rest: hopper places OUTPUT in the
# library, never overwriting, and sets what's left aside, raw. Exit 0 when
# done; anything else means "this went wrong", and nothing is placed.
#
# This template works as it is: it places every file as it arrived. Keep
# what fits and replace the work at the bottom with yours. By hand it runs
# the same, on two folders side by side (see test.sh):
#
#   sudo ./process.sh /volume1/tmp/t/input /volume1/tmp/t/output [arguments]
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source-path=SCRIPTDIR source=_hopper.sh
source "$here/_hopper.sh" "$1" "$2"   # input, output, job, user, label, container, workspace,
shift 2                               # in_job, each_file; "$@" is now your arguments

# -- the work ------------------------------------------------------------------
#
# All at once, with a tool from Docker (the job folder mounted once):
#
#   inside=$(in_job "$input")
#   outside=$(in_job "$output")
#   docker run --rm --label "$label" --name "$container-tool" --user "$user" \
#       -v "$job:/scratch/job" IMAGE tool "$inside" "$outside" "$@"
#
# One file at a time, with a script (any language) that takes FILE OUTDIR
# [arguments] and leaves what it made in OUTDIR:
#
#   each_file "$here/one-file.sh" "$@"
#
# Or right here, as this template does: every file, placed as it arrived.
cd "$input"
find . -type f -print0 | while IFS= read -r -d '' file; do
    file=${file#./}
    mkdir -p "$output/$(dirname "$file")"
    mv -- "$file" "$output/$file"
done
