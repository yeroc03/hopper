#!/bin/bash
# books: ebook-tools finds each book's ISBN and metadata, and files it flat.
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
# it's used. It's slow: give this pipeline HOPPER_MAX_FILES=25.
#
#   EBOOK_TOOLS_IMAGE              default ghcr.io/yeroc03/ebook-tools:latest
#                                  (pin a :sha-... tag once one works for you)
#   ISBN_METADATA_FETCH_ORDER      default Amazon.com,Google
#   ORGANIZE_WITHOUT_ISBN_SOURCES  default Amazon.com,Google
#
# hopper process script: $1 = input folder, $2 = output folder.
set -euo pipefail
image=${EBOOK_TOOLS_IMAGE:-ghcr.io/yeroc03/ebook-tools:latest}
review=$HOPPER_JOB_DIR/review
mkdir -p "$review/uncertain" "$review/corrupt" "$review/pamphlets"

# OUTPUT_FILENAME_TEMPLATE is bash that ebook-tools evaluates: single quotes
# keep it as it is until then.
docker run --rm --label "$HOPPER_LABEL" --user "$HOPPER_USER" \
    -e ISBN_METADATA_FETCH_ORDER="${ISBN_METADATA_FETCH_ORDER:-Amazon.com,Google}" \
    -e ORGANIZE_WITHOUT_ISBN_SOURCES="${ORGANIZE_WITHOUT_ISBN_SOURCES:-Amazon.com,Google}" \
    -e OUTPUT_FILENAME_TEMPLATE='"${d[TITLE]/:/ -} - ${d[AUTHORS]// & /, }${d[ISBN]:+ [${d[ISBN]}]}.${d[EXT]}"' \
    -v "$HOPPER_JOB_DIR:/scratch/job" \
    "$image" \
    organize-ebooks.sh --organize-without-isbn \
        --output-folder=/scratch/job/output \
        --output-folder-uncertain=/scratch/job/review/uncertain \
        --output-folder-corrupt=/scratch/job/review/corrupt \
        --output-folder-pamphlets=/scratch/job/review/pamphlets \
        /scratch/job/input
