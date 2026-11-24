#!/bin/bash
# by-date: file things by when they were made, as YYYY/MM/name.
#
# A general example with nothing to do with media: point a hopper at a
# folder that phone photos, scans or downloads land in, and they're filed
# by month. The date is the file's modification time, which cameras and
# most copy tools keep. A name already taken that month stays in input/
# (so it goes to unprocessed).
#
#   HOPPER_PROCESS: by-date                       2024/03/scan.pdf
#   HOPPER_PROCESS: by-date %Y/%Y-%m-%d           2024/2024-03-01/scan.pdf
#   HOPPER_PROCESS: by-date *.jpg *.heic          only the photos, by month
#
# The folders' format, a date(1) format: the first argument if it has a %
# in it, else BY_DATE_FORMAT, else %Y/%m. The other arguments are globs
# naming what to place, as copy takes them; a file none of them names stays
# in input/.
#
# hopper dir/ entry: $1 = input folder, $2 = output folder, then [FORMAT] [globs].
set -euo pipefail
input=$1
output=$2
shift 2
format=${BY_DATE_FORMAT:-%Y/%m}
if [[ ${1:-} == *%* ]]; then
    format=$1
    shift
fi
globs=("$@")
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
    if ! named "$rel"; then
        reason "$rel" "not one of: ${globs[*]}"
        continue
    fi
    folder=$(date -d "@$(stat -c %Y "$file")" +"$format")
    name=$(basename "$file")
    mkdir -p "$output/$folder"
    if [[ -e $output/$folder/$name ]]; then
        echo "by-date: $folder/$name is taken, leaving $rel"
        reason "$rel" "another file of this job is already $folder/$name"
        continue
    fi
    mv -- "$file" "$output/$folder/$name"
    if [[ -n ${HOPPER_JOB_DIR:-} ]]; then
        echo "$folder/$name" > "$HOPPER_JOB_DIR/.progress"     # shown by hopper status
    fi
done
