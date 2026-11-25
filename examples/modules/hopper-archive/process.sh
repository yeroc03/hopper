#!/bin/bash
# hopper-archive: pack each arrival into a .tar.gz, in a throwaway container.
#
#   HOPPER_PROCESS: .
#       Holiday 2024/ (a folder of photos)  ->  Holiday 2024.tar.gz
#
# The smallest module that borrows a tool from Docker for the length of a
# job, to copy for any other. Each top-level folder or file in input/
# becomes output/<name>.tar.gz, and its copy in input/ is deleted, which
# hopper records as "consumed" (the archive is new, an "extra").
#
# The pattern, with _hopper.sh beside it (job, user, label, container and
# in_job: hopper's, or test.sh's stand-ins by hand):
#
#   inside=$(in_job "$input")
#   docker run --rm --label "$label" --name "$container-tool" --user "$user" \
#       -v "$job:/scratch/job" IMAGE ARGS... "$inside" ...
#
#   --label   lets hopper remove the container if the job is stopped,
#             times out or is cut off by a restart
#   --user    files it makes belong to the same user as everything else
#   -v        the job folder, once, at /scratch/job inside the tool
#             container; it's the real path on the NAS (Docker reads it
#             there), which is why the share is mounted into hopper at the
#             same path
#
#   ARCHIVE_IMAGE   default alpine:3.20. Pin a version: a tool that changes
#                   under you changes your library.
#
# hopper's process.sh: $1 = input folder, $2 = output folder.
# By hand: sudo ./process.sh /volume1/tmp/t/input /volume1/tmp/t/output
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)     # the module's folder: helpers live beside it
# shellcheck source-path=SCRIPTDIR source=_hopper.sh
source "$here/_hopper.sh" "$1" "$2"         # input, output, job, user, label, container, in_job
inside=$(in_job "$input")                   # input/ and output/, as the container sees them
outside=$(in_job "$output")
image=${ARCHIVE_IMAGE:-alpine:3.20}

cd "$input"
for entry in *; do
    [[ -e $entry ]] || continue
    echo "archive: $entry" | tee "$job/.progress"
    docker run --rm --label "$label" --name "$container-archive" --user "$user" \
        -v "$job:/scratch/job" -w "$inside" \
        "$image" tar -czf "$outside/$entry.tar.gz" "$entry"
    rm -rf -- "$entry"
done
