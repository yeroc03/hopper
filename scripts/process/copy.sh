#!/bin/bash
# copy: place every file in processed exactly as it arrived.
#
# Moves everything from input/ to output/ with the same relative paths, so
# the processed folder becomes a mirror of what arrived (files already there
# with the same content count as duplicates; different ones clash and go to
# unprocessed). The simplest useful pipeline: "file what arrives".
#
# hopper process script: $1 = input folder, $2 = output folder.
set -euo pipefail
input=$1
output=$2

# mv keeps each file's inode inside the job folder, which is how hopper
# knows which input became which output.
cd "$input"
find . -type f -print0 | while IFS= read -r -d '' file; do
    mkdir -p "$output/$(dirname "$file")"
    mv -- "$file" "$output/$file"
done
