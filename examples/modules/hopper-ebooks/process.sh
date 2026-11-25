#!/bin/bash
# hopper-ebooks: ebook-tools finds each book's ISBN and metadata, and files it flat.
#
#   some_scan_v2.epub  ->  Title - Author, Author [9781234567890].epub
#
# Books it named from guesswork rather than an ISBN, damaged files and
# pamphlets are set aside in review/ inside the job folder, so they go to
# unprocessed, raw; their why.txt says which pile each was put on and the
# name ebook-tools suggested.
#
# The tool comes from ghcr.io/yeroc03/ebook-tools (github.com/yeroc03/ebook-tools,
# a fork of na--/ebook-tools with a current calibre), pulled the first time
# it's used. It's slow: give its hopper HOPPER_MAX_FILES=25.
#
#   EBOOK_TOOLS_IMAGE              default ghcr.io/yeroc03/ebook-tools:latest
#                                  (pin a :sha-... tag once one works for you)
#   ISBN_METADATA_FETCH_ORDER      default Amazon.com,Google
#   ORGANIZE_WITHOUT_ISBN_SOURCES  default Amazon.com,Google
#
# hopper's process.sh: $1 = input folder, $2 = output folder.
# By hand: sudo ./process.sh /volume1/tmp/t/input /volume1/tmp/t/output
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)     # the module's folder: helpers live beside it
# shellcheck source-path=SCRIPTDIR source=_hopper.sh
source "$here/_hopper.sh" "$1" "$2"         # job, user, label, container, workspace, in_job
input=$(in_job "$1")
output=$(in_job "$2")
image=${EBOOK_TOOLS_IMAGE:-ghcr.io/yeroc03/ebook-tools:latest}
review=$job/review
mkdir -p "$review/uncertain" "$review/corrupt" "$review/pamphlets"

# OUTPUT_FILENAME_TEMPLATE is bash that ebook-tools evaluates: single quotes
# keep it as it is until then.
docker run --rm --label "$label" --name "$container-ebooks" --user "$user" \
    -e ISBN_METADATA_FETCH_ORDER="${ISBN_METADATA_FETCH_ORDER:-Amazon.com,Google}" \
    -e ORGANIZE_WITHOUT_ISBN_SOURCES="${ORGANIZE_WITHOUT_ISBN_SOURCES:-Amazon.com,Google}" \
    -e OUTPUT_FILENAME_TEMPLATE='"${d[TITLE]/:/ -} - ${d[AUTHORS]// & /, }${d[ISBN]:+ [${d[ISBN]}]}.${d[EXT]}"' \
    -v "$job:/scratch/job" \
    "$image" \
    organize-ebooks.sh --organize-without-isbn \
        --output-folder="$output" \
        --output-folder-uncertain=/scratch/job/review/uncertain \
        --output-folder-corrupt=/scratch/job/review/corrupt \
        --output-folder-pamphlets=/scratch/job/review/pamphlets \
        "$input"
