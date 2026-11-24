#!/bin/bash
# prefix: add text to the start of a file's name.
#
#   holiday.jpg  ->  20261123-074012_holiday.jpg        (the default: when the job ran)
#
# The argument is the text, as a date(1) format: %Y-%m-%d becomes a date,
# %H%M%S a time, text without a % stays as it is, %% is a % sign. The date is
# when the job ran, the same for every file of a job; with --file-date it's
# each file's own modification time, which cameras, scanners and most copy
# tools keep.
#
#   HOPPER_PROCESS: prefix %Y-%m-%d_                    2026-11-23_holiday.jpg
#   HOPPER_PROCESS: 'prefix --file-date "%Y-%m-%d "'    2024-07-04 holiday.jpg
#   HOPPER_PROCESS: 'prefix "Scan - "'                  Scan - holiday.jpg
#
# Folders keep their names. A new name that's taken in the library makes the
# file a clash, so it goes to the unprocessed folder.
#
# hopper file/ entry: $1 = the file, $2 = an empty folder for the result,
# then [--file-date] TEXT. hopper runs it once per file.
set -euo pipefail
file=$1
out=$2
shift 2
when=${EACH_STARTED:-$(date +%s)}
if [[ ${1:-} == --file-date ]]; then
    when=$(stat -c %Y -- "$file")
    shift
fi
text=$(date -d "@$when" +"${1:-%Y%m%d-%H%M%S_}")
mv -- "$file" "$out/$text$(basename -- "$file")"
