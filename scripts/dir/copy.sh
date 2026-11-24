#!/bin/bash
# copy: place the files you name exactly as they arrived; every file, if you name none.
#
#   HOPPER_PROCESS: copy                    everything
#   HOPPER_PROCESS: copy *.mkv *.srt        the video and its subtitles; the rest stays
#
# Moves files from input/ to output/ with the same relative paths, so the
# output folder becomes a mirror of what arrived (files already there with
# the same content count as duplicates; different ones clash and go to
# unprocessed). The simplest useful module: "file what arrives".
#
# The arguments are globs naming what to place, as hopper's built-in steps
# take them: one without a / matches a file's name, in any folder; one with
# a / matches its path; case is ignored. A file none of them names stays in
# input/, so it goes to the unprocessed folder, with the reason, for
# cleanup (or you) to decide on.
#
# hopper dir/ entry: $1 = input folder, $2 = output folder, then globs.
set -euo pipefail
input=$1
output=$2
globs=("${@:3}")
shopt -s nocasematch

# Whether the globs name a file (its path inside input/). No globs: every file.
named() {
    local rel=$1 glob
    if (( ${#globs[@]} == 0 )); then
        return 0
    fi
    for glob in "${globs[@]}"; do
        if [[ $glob == */* ]]; then
            # shellcheck disable=SC2053 # a glob, on purpose
            [[ $rel == $glob ]] && return 0
        else
            # shellcheck disable=SC2053
            [[ ${rel##*/} == $glob ]] && return 0
        fi
    done
    return 1
}

# Why a file stays, for hopper's why.txt: path TAB reason, the path escaped.
reason() {
    local path=${1//\\/\\\\}
    path=${path//$'\t'/\\t}
    path=${path//$'\n'/\\n}
    if [[ -n ${HOPPER_JOB_DIR:-} ]]; then
        printf '%s\t%s\n' "$path" "$2" >> "$HOPPER_JOB_DIR/.reasons"
    fi
}

# mv keeps each file's inode inside the job folder, which is how hopper
# knows which input became which output.
cd "$input"
find . -type f -print0 | while IFS= read -r -d '' file; do
    file=${file#./}
    if ! named "$file"; then
        reason "$file" "not one of: ${globs[*]}"
        continue
    fi
    mkdir -p "$output/$(dirname "$file")"
    mv -- "$file" "$output/$file"
done
