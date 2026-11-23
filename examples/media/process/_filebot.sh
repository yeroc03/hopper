# shellcheck shell=bash
# _filebot.sh: runs FileBot over a job, in FileBot's own container.
# Sourced by movies.sh and tv.sh (the leading _ means hopper never runs it
# by itself). Copy it into your scripts folder beside them.
#
# FileBot moves what it matches from input/ to output/ under its new name.
# What it can't match stays in input/, so it goes to unprocessed, raw.
#
# Settings (environment, e.g. in compose.yaml):
#   FILEBOT_LICENSE  NAS path of your FileBot license file (.psm). Required.
#                    If the path is wrong Docker quietly makes an empty folder
#                    there and FileBot says the license is missing.
#   FILEBOT_IMAGE    default rednoah/filebot:latest. Pin a version you've
#                    tested: a FileBot that changes changes your library.
#
# Usage: filebot_run DATABASE FORMAT DATA_FOLDER

filebot_run() {
    local db=$1 format=$2 data=$3
    local image=${FILEBOT_IMAGE:-rednoah/filebot:latest}
    local license=${FILEBOT_LICENSE:?set FILEBOT_LICENSE to the NAS path of your FileBot .psm license}
    local code=0

    # The job folder is mounted once, at /scratch/job: input/ and output/ on
    # one mount, so FileBot's move is a rename and each file keeps its inode.
    # (Mounting input and output separately would turn every move into a
    # copy, and hopper would see new files instead of renamed ones.)
    # The FileBot image switches to PUID:PGID itself, so no --user here.
    docker run --rm --label "$HOPPER_LABEL" \
        -e PUID="${HOPPER_USER%%:*}" -e PGID="${HOPPER_USER##*:}" \
        -v "$data:/data" \
        -v "$license:/data/filebot/license.txt:ro" \
        -v "$HOPPER_JOB_DIR:/scratch/job" \
        "$image" \
        -rename -r /scratch/job/input \
        --db "$db" --action move --conflict skip \
        --output /scratch/job/output --format "$format" \
        --log info \
        || code=$?

    case $code in
        0)     ;;                       # renamed at least one file
        1|100) echo "filebot: renamed nothing (exit $code): no confident match" ;;
        2)     echo "filebot: license missing or expired" >&2
               return 2 ;;
        *)     echo "filebot: failed with exit code $code" >&2
               return "$code" ;;
    esac
}
