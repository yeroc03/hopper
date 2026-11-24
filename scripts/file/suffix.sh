#!/bin/bash
# suffix: add text to the end of a file's name, before its extension.
#
#   holiday.jpg  ->  holiday_20261123-074012.jpg        (the default: when the job ran)
#
# The argument is the text, as a date(1) format: %Y-%m-%d becomes a date,
# %H%M%S a time, text without a % stays as it is, %% is a % sign. The date is
# when the job ran, the same for every file of a job; with --file-date it's
# each file's own modification time.
#
#   HOPPER_PROCESS: suffix _%Y-%m-%d                    holiday_2026-11-23.jpg
#   HOPPER_PROCESS: 'suffix " (copy)"'                  holiday (copy).jpg
#   HOPPER_PROCESS: 'suffix --file-date _%Y%m%d'        holiday_20240704.jpg
#
# Only the last extension counts (archive.tar.gz -> archive.tar_X.gz), and
# names starting with a dot have none. Folders keep their names.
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
text=$(date -d "@$when" +"${1:-_%Y%m%d-%H%M%S}")
name=$(basename -- "$file")
if [[ $name == ?*.* ]]; then
    new="${name%.*}$text.${name##*.}"
else
    new="$name$text"
fi
mv -- "$file" "$out/$new"
