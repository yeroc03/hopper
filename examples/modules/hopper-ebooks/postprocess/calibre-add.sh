#!/bin/bash
# calibre-add: add the books a job placed to a Calibre library (Calibre-Web's).
#
# An action around files, so a postprocess script: the books in processed
# stay as they are; calibredb copies them into its own library. It's this
# module's own step: hopper finds it here when it's named (no mount needed):
#
#   HOPPER_POSTPROCESS: cleanup; calibre-add; gotify
#
#   CALIBRE_LIBRARY    the library folder, default _calibre beside processed
#   EBOOK_TOOLS_IMAGE  default ghcr.io/yeroc03/ebook-tools:latest (it has calibredb)
#
# hopper postprocess script: $1 = UNPROCESSED, $2 = PROCESSED, $3 = CHANGES.
set -euo pipefail
processed=$2
changes=$3
share=$(dirname "$processed")
library=${CALIBRE_LIBRARY:-$share/_calibre}
image=${EBOOK_TOOLS_IMAGE:-ghcr.io/yeroc03/ebook-tools:latest}

mapfile -t books < <(awk -F '\t' -v root="$processed" '
$1 == "processed" || $1 == "extra"      { print root "/" $3 }
' "$changes")
if (( ${#books[@]} == 0 )); then
    exit 0
fi

# The share is mounted at the same path it has on the NAS, as in hopper.
docker run --rm --label "${HOPPER_LABEL:-hopper.job=test}" \
    --user "${HOPPER_USER:-${SUDO_UID:-$(id -u)}:${SUDO_GID:-$(id -g)}}" \
    -v "$share:$share" -e HOME=/tmp \
    "$image" calibredb add --with-library="$library" "${books[@]}"
