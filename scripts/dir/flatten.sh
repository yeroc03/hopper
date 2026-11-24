#!/bin/bash
# flatten: place the files you name at the top of the output, without their folders.
#
#   HOPPER_PROCESS: flatten                 everything
#   HOPPER_PROCESS: flatten *.flac          only the audio
#
# input/Album/CD1/01.flac becomes output/01.flac. When two files would get
# the same name, the first one wins and the other stays in input/, so it
# goes to unprocessed with its folders intact.
#
# The arguments are globs naming what to place, as copy takes them; a file
# none of them names stays in input/ too.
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

find "$input" -type f -print0 | sort -z | while IFS= read -r -d '' file; do
    rel=${file#"$input"/}
    name=$(basename "$file")
    if ! named "$rel"; then
        reason "$rel" "not one of: ${globs[*]}"
        continue
    fi
    if [[ -e $output/$name ]]; then
        echo "flatten: $name is taken, leaving $rel"
        reason "$rel" "another file of this job is already $name"
        continue
    fi
    mv -- "$file" "$output/$name"
done
