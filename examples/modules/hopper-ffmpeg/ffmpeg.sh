#!/bin/bash
# ffmpeg.sh: re-encode one video, in ffmpeg's own container. AV1 unless told otherwise.
#
#   holiday.mov  ->  holiday.mkv      (AV1 with SVT-AV1; audio and subtitles copied)
#
# process.sh runs it once per file (each_file), so a video that fails goes
# to the unprocessed folder with ffmpeg's last line as the reason, and the
# rest carry on. A file that isn't a video (by its extension) is left as it is,
# and goes to unprocessed too: "not a video".
#
# The video, audio and subtitle streams are all kept (cover art and data
# tracks aren't), with the source's metadata (-map_metadata 0: a camera's
# creation date survives), and the result gets the source's modification
# time, so a hopper after this one can still date it ({mtime} in a rename).
# Options of your own that include -map replace those maps.
#
# Arguments: [--ext EXT] then ffmpeg's output options. The result is
# NAME.EXT (default mkv), in the folder the source was in.
#
#   FFMPEG_IMAGE       default lscr.io/linuxserver/ffmpeg:latest (ffmpeg is its
#                      entrypoint). Pin a version built with the encoder you name.
#   FFMPEG_CPUS        docker run --cpus for ffmpeg, default: no limit
#   FFMPEG_EXTENSIONS  what counts as a video, separated by spaces
#                      (default: mkv mp4 m4v mov avi wmv mpg mpeg ts m2ts mts webm flv 3gp)
#
# Encodes take as long as they take: give the hopper
# HOPPER_PROCESS_TIMEOUT_MINUTES=0, and HOPPER_MAX_FILES=1 so a restart
# redoes one encode, not a batch.
#
# $1 = the video, $2 = an empty folder for the result, then [--ext EXT]
# [ffmpeg options]. By hand, one file:
#   sudo ./ffmpeg.sh /volume1/tmp/t/input/clip.mkv /volume1/tmp/t/output
set -euo pipefail
source=$1
outdir=$2
shift 2
ext=mkv
if [[ ${1:-} == --ext ]]; then
    ext=${2:?ffmpeg: --ext needs an extension}
    shift 2
fi
options=("$@")
if (( ${#options[@]} == 0 )); then
    options=(-c:v libsvtav1 -crf 32 -preset 6 -c:a copy -c:s copy)
fi
maps=(-map 0:V -map '0:a?' -map '0:s?')         # V: video, not cover art
for i in "${options[@]}"; do
    if [[ $i == -map ]]; then
        maps=()
    fi
done

name=$(basename "$source")
videos=" ${FFMPEG_EXTENSIONS:-mkv mp4 m4v mov avi wmv mpg mpeg ts m2ts mts webm flv 3gp} "
suffix=
if [[ $name == ?*.* ]]; then
    suffix=${name##*.}
fi
if [[ -z $suffix || $videos != *" ${suffix,,} "* ]]; then
    echo "ffmpeg: not a video"
    exit 0                       # made nothing: the file stays, and goes to unprocessed
fi
result=${name%.*}.$ext

# The job folder is mounted once; both paths are inside it.
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)     # its own folder: helpers live beside it
# shellcheck source-path=SCRIPTDIR source=_hopper.sh
source "$here/_hopper.sh" "$source" "$outdir"  # job, user, label, container, in_job
inside=$(in_job "$source")
target=$(in_job "$outdir")/$result

limits=()
if [[ -n ${FFMPEG_CPUS:-} ]]; then
    limits+=(--cpus "$FFMPEG_CPUS")
fi

docker run --rm --label "$label" --name "$container-ffmpeg" "${limits[@]}" \
    --user "$user" \
    -v "$job:/scratch/job" \
    "${FFMPEG_IMAGE:-lscr.io/linuxserver/ffmpeg:latest}" \
    -hide_banner -nostdin -nostats -loglevel warning \
    -i "$inside" \
    "${maps[@]}" -map_metadata 0 "${options[@]}" \
    "$target"

touch -r "$source" "$outdir/$result"
