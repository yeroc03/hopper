#!/bin/bash
# gotify: tell Gotify what a job did.
#
#   hopper movies: job-0017
#   2 processed, 1 trashed
#   + Some Movie (2020)/Some Movie (2020).mkv
#
# A failed job is sent at a higher priority, with the reason.
#
# Needs GOTIFY_URL (http://gotify.home.lan) and GOTIFY_TOKEN (an application
# token). Optional GOTIFY_PRIORITY (default 5). Give the argument "problems"
# to hear only about jobs that failed or left files unprocessed.
#
# hopper postprocess script: $1 = UNPROCESSED, $2 = PROCESSED, $3 = CHANGES.
set -euo pipefail
unprocessed=$1
changes=$3
shift 3
only_problems=0
for i in "$@"; do
    case $i in
        problems) only_problems=1 ;;
        *)        echo "gotify: unknown argument $i" >&2; exit 2 ;;
    esac
done
: "${GOTIFY_URL:?set GOTIFY_URL, e.g. http://gotify.home.lan}"
: "${GOTIFY_TOKEN:?set GOTIFY_TOKEN to a Gotify application token}"

# Counts by status, and the first few names that reached the library.
summary=$(awk '
BEGIN                                   { FS = "\t"; max = 10 }
$1 == "processed" || $1 == "extra"      { if (listed++ < max) names = names "\n+ " $3 }
$1 == "unprocessed"                     { problems++ }
$1 == "lost"                            { problems++ }
                                        { count[$1]++ }
END                                     { for (s in count) line = line (line ? ", " : "") count[s] " " s
                                          if (listed > max) names = names "\n+ ... " (listed - max) " more"
                                          print (problems ? "problems" : "fine")
                                          print line names }
' "$changes")
verdict=${summary%%$'\n'*}
message=${summary#*$'\n'}

priority=${GOTIFY_PRIORITY:-5}
title="hopper ${HOPPER_PIPELINE:-?}: ${HOPPER_JOB:-?}"
if [[ ${HOPPER_RESULT:-ok} == failed ]]; then
    title="$title failed"
    priority=$((priority + 3))
    message="${HOPPER_REASON:-the process script failed}"$'\n'"$message"
elif [[ $verdict == fine ]]; then
    if (( only_problems )); then
        exit 0
    fi
fi
if [[ $verdict == problems ]]; then
    message="$message"$'\n'"leftovers: $unprocessed"
fi
if [[ -z ${message//[[:space:]]/} ]]; then
    exit 0                               # nothing happened worth a message
fi

curl -fsS --max-time 15 -o /dev/null -X POST "${GOTIFY_URL%/}/message" \
    -H "X-Gotify-Key: $GOTIFY_TOKEN" \
    --form-string "title=$title" \
    --form-string "message=$message" \
    --form-string "priority=$priority"
