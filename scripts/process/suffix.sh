#!/bin/bash
# suffix: add text to the end of every file's name, before its extension.
#
#   holiday.jpg  ->  holiday_20261123-074012.jpg        (the default: when the job ran)
#
# The argument is the text, as a date(1) format: %Y-%m-%d becomes the job's
# date, %H%M%S its time, text without a % stays as it is, %% is a % sign.
#
#   HOPPER_PROCESS: suffix _%Y-%m-%d       holiday_2026-11-23.jpg
#   HOPPER_PROCESS: 'suffix " (copy)"'     holiday (copy).jpg
#
# Only the last extension counts (archive.tar.gz -> archive.tar_X.gz), and
# names starting with a dot have none. Folders keep their names. Every file
# in a job gets the same time. A new name that's taken leaves the file in
# input/, so it goes to unprocessed.
#
# hopper process script: $1 = input folder, $2 = output folder, $3 = the text.
set -euo pipefail
input=$1
output=$2
text=$(date +"${3:-_%Y%m%d-%H%M%S}")

cd "$input"
find . -type f -print0 | sort -z | while IFS= read -r -d '' file; do
    rel=${file#./}
    folder=$(dirname "$rel")
    name=$(basename "$rel")
    if [[ $name == ?*.* ]]; then
        new="${name%.*}$text.${name##*.}"
    else
        new="$name$text"
    fi
    target=$output/$folder/$new
    if [[ -e $target ]]; then
        echo "suffix: $folder/$new is taken, leaving $rel"
        continue
    fi
    mkdir -p "$output/$folder"
    mv -- "$rel" "$target"
done
