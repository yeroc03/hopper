#!/bin/bash
# by-date: file things by when they were made, as YYYY/MM/name.
#
# A general example with nothing to do with media: point a hopper at a
# folder that phone photos, scans or downloads land in, and they're filed
# by month. The date is the file's modification time, which cameras and
# most copy tools keep. A name already taken that month stays in input/
# (so it goes to unprocessed).
#
# The folders' format, a date(1) format: this script's argument, else
# BY_DATE_FORMAT, else %Y/%m.
#
#   HOPPER_PROCESS: by-date %Y/%Y-%m-%d       2024/2024-03-01/scan.pdf
#
# hopper process script: $1 = input folder, $2 = output folder, $3 = the format.
set -euo pipefail
input=$1
output=$2
format=${3:-${BY_DATE_FORMAT:-%Y/%m}}

find "$input" -type f -print0 | sort -z | while IFS= read -r -d '' file; do
    folder=$(date -d "@$(stat -c %Y "$file")" +"$format")
    name=$(basename "$file")
    mkdir -p "$output/$folder"
    if [[ -e $output/$folder/$name ]]; then
        echo "by-date: $folder/$name is taken, leaving ${file#"$input"/}"
        continue
    fi
    mv -- "$file" "$output/$folder/$name"
    if [[ -n ${HOPPER_JOB_DIR:-} ]]; then
        echo "$folder/$name" > "$HOPPER_JOB_DIR/.progress"     # shown by hopper status
    fi
done
