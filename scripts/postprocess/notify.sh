#!/bin/bash
# notify: say what a job did, wherever the hopper sends its messages.
#
#   hopper movies: movies-0017
#   2 processed, 1 trashed
#   + Some Movie (2020)/Some Movie (2020).mkv
#
# Sent with `hopper notify`, so it goes to the places in APPRISE_URLS, like
# hopper's own alerts (docs/notifications.md). A job that failed is sent as a
# failure, with the reason; one that left files unprocessed as a warning,
# with where they wait; the rest as a success. Without APPRISE_URLS it only
# says so in the job's log.
#
# Give the argument "problems" to hear only about jobs that failed or left
# files unprocessed.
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
        *)        echo "notify: unknown argument $i" >&2; exit 2 ;;
    esac
done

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

title=${HOPPER_JOB:-?}
if [[ ${HOPPER_RESULT:-ok} == failed ]]; then
    title="$title failed"
    type=failure
    message="${HOPPER_REASON:-the process script failed}"$'\n'"$message"
elif [[ $verdict == problems ]]; then
    type=warning
elif (( only_problems )); then
    exit 0
else
    type=success
fi
if [[ $verdict == problems ]]; then
    message="$message"$'\n'"leftovers: $unprocessed"
fi
if [[ -z ${message//[[:space:]]/} ]]; then
    exit 0                               # nothing happened worth a message
fi

exec hopper notify --type "$type" "$title" "$message"
