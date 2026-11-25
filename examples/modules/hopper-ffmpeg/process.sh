#!/bin/bash
# hopper-ffmpeg: re-encode every video of a job, one file at a time. AV1
# unless told otherwise.
#
#   HOPPER_PROCESS: .                                          the default
#   HOPPER_PROCESS: . -c:v libsvtav1 -crf 28 -preset 4 -c:a copy
#   HOPPER_PROCESS: . --ext mp4 -c:v libx264 -crf 20 -c:a aac
#
# The arguments go to ffmpeg.sh, run once per file (see it for what they
# mean and the settings it reads). A video that fails is set aside with
# ffmpeg's last line as the reason; the rest carry on.
#
# hopper's process.sh: $1 = input folder, $2 = output folder, then the
# arguments. By hand, over a folder of samples:
#   sudo ./process.sh /volume1/tmp/t/input /volume1/tmp/t/output
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)     # the module's folder: helpers live beside it
# shellcheck source-path=SCRIPTDIR source=_hopper.sh
source "$here/_hopper.sh" "$1" "$2"
shift 2
each_file "$here/ffmpeg.sh" "$@"
