#!/bin/bash
# archive: pack each arrival into a .tar.gz, in a throwaway container.
#
# An example of a step that runs a tool container: hopper itself has no tar
# with gzip tuning, no encoder, no tagger, so a script borrows one from
# Docker for the length of the job. Each top-level folder or file in input/
# becomes output/<name>.tar.gz, and the original copy is deleted, which
# hopper records as "consumed" (the archive is new, an "extra").
#
# The pattern to copy for any tool container:
#
#   docker run --rm --label "$HOPPER_LABEL" --user "$HOPPER_USER" \
#       -v "$HOPPER_JOB_DIR:/scratch/job" -w /scratch/job IMAGE ARGS...
#
#   --label   lets hopper remove the container if the job is stopped,
#             times out or is cut off by a restart
#   --user    files it makes belong to the same user as everything else
#   -v        the job folder, at /scratch/job inside the tool container;
#             HOPPER_JOB_DIR is the real path on the NAS, which is why the
#             share must be mounted into hopper at the same path
#
# Optional: ARCHIVE_IMAGE (default alpine:3.20). Pin a version: a tool that
# changes under you changes your library.
#
# hopper process script: $1 = input folder, $2 = output folder.
set -euo pipefail
input=$1
image=${ARCHIVE_IMAGE:-alpine:3.20}

cd "$input"
for entry in *; do
    [[ -e $entry ]] || continue
    echo "archive: $entry" | tee "$HOPPER_JOB_DIR/.progress"
    docker run --rm --label "$HOPPER_LABEL" --user "$HOPPER_USER" \
        -v "$HOPPER_JOB_DIR:/scratch/job" -w /scratch/job/input \
        "$image" tar -czf "/scratch/job/output/$entry.tar.gz" "$entry"
    rm -rf -- "$entry"
done
