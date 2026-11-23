#!/bin/bash
# cleanup: throw away the leftovers nobody wants.
#
# Deletes files matching any of the patterns from the job's unprocessed
# folder, and from nowhere else. hopper notes each one as "trashed".
#
# A pattern without a / matches a file's name; one with a / matches its path
# inside the folder (*sample/* is anything in a Sample folder). Matching
# ignores case.
#
# The patterns: this script's arguments, else CLEANUP_PATTERNS (separated
# by spaces), else the defaults below. In a config file:
#
#   postprocess_scripts = [["cleanup", "*.nfo", "*.txt", "*sample.*"]]
#
# hopper postprocess script: $1 = UNPROCESSED, $2 = PROCESSED, $3 = CHANGES.
set -euo pipefail
unprocessed=$1
shift 3

defaults=('*.nfo' '*.sfv' '*.srr' '*.url' '*.lnk' '*.exe' '*.md5' '*.par2'
          'Thumbs.db' '.DS_Store' '*sample.*' '*sample/*')
if (( $# > 0 )); then
    patterns=("$@")
elif [[ -n ${CLEANUP_PATTERNS:-} ]]; then
    read -r -a patterns <<< "$CLEANUP_PATTERNS"
else
    patterns=("${defaults[@]}")
fi

[[ -d $unprocessed ]] || exit 0         # the job left nothing behind
cd "$unprocessed"
shopt -s nocasematch

find . -type f -print0 | while IFS= read -r -d '' file; do
    rel=${file#./}
    name=${rel##*/}
    if [[ $rel == why.txt || $rel == why.hopper.txt ]]; then
        continue                        # hopper's own note
    fi
    for pattern in "${patterns[@]}"; do
        if [[ $pattern == */* ]]; then
            subject=$rel
        else
            subject=$name
        fi
        # shellcheck disable=SC2053     # unquoted on purpose: a pattern
        if [[ $subject == $pattern ]]; then
            rm -f -- "$file"
            echo "cleanup: removed $rel ($pattern)"
            break
        fi
    done
done
