#!/bin/bash
# jellyfin: ask Jellyfin to scan its libraries when something new reached processed.
#
# Needs JELLYFIN_URL (http://jellyfin.home.lan:8096) and JELLYFIN_TOKEN (an
# API key: Dashboard > API Keys). Does nothing when the job placed nothing.
#
# hopper postprocess script: $1 = UNPROCESSED, $2 = PROCESSED, $3 = CHANGES.
set -euo pipefail
changes=$3
: "${JELLYFIN_URL:?set JELLYFIN_URL, e.g. http://jellyfin.home.lan:8096}"
: "${JELLYFIN_TOKEN:?set JELLYFIN_TOKEN to a Jellyfin API key}"

if ! awk -F '\t' '$1 == "processed" || $1 == "extra" { found = 1 } END { exit !found }' "$changes"; then
    exit 0
fi
curl -fsS --max-time 30 -o /dev/null -X POST "${JELLYFIN_URL%/}/Library/Refresh" \
    -H "Authorization: MediaBrowser Token=\"$JELLYFIN_TOKEN\""
echo "jellyfin: library scan requested"
