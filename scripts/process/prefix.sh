#!/bin/bash
# prefix: add text to the start of every file's name.
#
#   holiday.jpg  ->  20261123-074012_holiday.jpg        (the default: when the job ran)
#
# The argument is the text, as a date(1) format: %Y-%m-%d becomes the job's
# date, %H%M%S its time, text without a % stays as it is, %% is a % sign.
#
#   HOPPER_PROCESS: prefix %Y-%m-%d_       2026-11-23_holiday.jpg
#   HOPPER_PROCESS: 'prefix "Scan - "'     Scan - holiday.jpg
#
# Folders keep their names. Every file in a job gets the same time. A new
# name that's taken leaves the file in input/, so it goes to unprocessed.
#
# hopper process script: $1 = input folder, $2 = output folder, $3 = the text.
set -euo pipefail
input=$1
output=$2
text=$(date +"${3:-%Y%m%d-%H%M%S_}")

cd "$input"
find . -type f -print0 | sort -z | while IFS= read -r -d '' file; do
    rel=${file#./}
    folder=$(dirname "$rel")
    new="$text$(basename "$rel")"
    target=$output/$folder/$new
    if [[ -e $target ]]; then
        echo "prefix: $folder/$new is taken, leaving $rel"
        continue
    fi
    mkdir -p "$output/$folder"
    mv -- "$rel" "$target"
done
