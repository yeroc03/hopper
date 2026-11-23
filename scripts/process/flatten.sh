#!/bin/bash
# flatten: place every file at the top of processed, without its folders.
#
# input/Album/CD1/01.flac becomes output/01.flac. When two files would get
# the same name, the first one wins and the other stays in input/, so it
# goes to unprocessed with its folders intact.
#
# hopper process script: $1 = input folder, $2 = output folder.
set -euo pipefail
input=$1
output=$2

find "$input" -type f -print0 | sort -z | while IFS= read -r -d '' file; do
    name=$(basename "$file")
    if [[ -e $output/$name ]]; then
        echo "flatten: $name is taken, leaving ${file#"$input"/}"
        continue
    fi
    mv -- "$file" "$output/$name"
done
