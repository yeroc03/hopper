#!/bin/bash
# hopper-filebot: FileBot names what it can match, in FileBot's own container.
#
#   HOPPER_PROCESS: '. TheMovieDB "{ny} {vf}"'
#       Some.Movie.2020.1080p.BluRay.x264/some.movie.mkv  ->  Some Movie (2020) 1080p.mkv
#   HOPPER_PROCESS: '. TheTVDB "{ny}/{n} - {s00e00} - {t}"'
#       Bigshow.S01E01.1080p.WEB/bigshow.s01e01.mkv  ->  Bigshow (2020)/Bigshow - S01E01 - The Pilot.mkv
#
# One module serves every FileBot hopper: movies and tv differ only in the
# database and the format they give it. FileBot moves what it matched from
# input/ to output/ under its new name; what it can't match stays in input/,
# so it goes to the unprocessed folder, raw.
#
# Arguments: DATABASE FORMAT (both required).
#
# Settings (environment, from compose and .env):
#   FILEBOT_LICENSE  your license: the .psm file's contents as one line of base64
#                    (base64 -w0 FileBot_License_P1234567.psm), or the NAS path
#                    of the file. Required.
#   FILEBOT_IMAGE    default rednoah/filebot:latest. Pin a version you've tested:
#                    a FileBot that changes changes your library.
#   FILEBOT_CPUS     how many CPUs FileBot may use (docker run --cpus), default: no limit
#
# FileBot keeps its state (cache, logs, the license) in filebot/ in the
# hopper's workspace, so it lasts between jobs.
#
# hopper's process.sh: $1 = input folder, $2 = output folder, then DATABASE FORMAT.
# By hand: sudo ./process.sh /volume1/tmp/t/input /volume1/tmp/t/output TheMovieDB "{ny}"
# (test.sh stands in for hopper).
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)     # the module's folder: helpers live beside it
# shellcheck source-path=SCRIPTDIR source=_hopper.sh
source "$here/_hopper.sh" "$1" "$2"         # job, user, label, container, workspace, in_job
input=$(in_job "$1")
output=$(in_job "$2")
db=${3:?filebot: give the database (TheMovieDB, TheTVDB ...) as the first argument}
format=${4:?filebot: give the naming format as the second argument}
image=${FILEBOT_IMAGE:-rednoah/filebot:latest}
data=$workspace/filebot
mkdir -p "$data"

# The license: a path is used as it is; anything else is base64, written into
# FileBot's own folder on every run, so a renewed license is a new value in .env.
license=${FILEBOT_LICENSE:?filebot: set FILEBOT_LICENSE (base64 -w0 your .psm file)}
if [[ $license != /* ]]; then
    if ! (umask 077; printf '%s' "$license" | base64 -d > "$data/license.psm.new" 2>/dev/null); then
        rm -f "$data/license.psm.new"
        echo "filebot: FILEBOT_LICENSE isn't a path or valid base64" >&2
        exit 2
    fi
    mv "$data/license.psm.new" "$data/license.psm"
    license=$data/license.psm
fi

limits=()
[[ -n ${FILEBOT_CPUS:-} ]] && limits+=(--cpus "$FILEBOT_CPUS")

# The job folder is mounted once, so FileBot's move from input to output is
# a rename and each file keeps its inode: that's how hopper knows which output
# came from which input. Never mount the two separately. (Run by hand, the
# folder holding INPUT and OUTPUT side by side is the job folder: see _hopper.sh.)
# The FileBot image switches to PUID:PGID itself, so no --user here.
code=0
docker run --rm --label "$label" --name "$container-filebot" "${limits[@]}" \
    -e PUID="${user%%:*}" -e PGID="${user##*:}" \
    -v "$data:/data" \
    -v "$license:/data/filebot/license.txt:ro" \
    -v "$job:/scratch/job" \
    "$image" \
    -rename -r "$input" \
    --db "$db" --action move --conflict skip \
    --output "$output" --format "$format" \
    --log info \
    || code=$?

case $code in
    0)     ;;                       # renamed at least one file
    1|100) echo "filebot: renamed nothing (exit $code): no confident match" ;;
    2)     echo "filebot: license missing or expired" >&2
           exit 2 ;;
    *)     echo "filebot: failed with exit code $code" >&2
           exit "$code" ;;
esac
