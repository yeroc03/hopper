#!/bin/bash
# hopper-wrtag: the beets module's job done with wrtag instead. wrtag is stricter:
# one MusicBrainz candidate per release, the same number of tracks, 95% alike.
# To use it, mount this module at /process instead of hopper-beets.
#
#   Artist - Album (2001) [FLAC]/03 track.flac  ->  Artist - Album - 1-03 - Title.flac
#
# wrtag works on one release folder at a time, so it runs once per folder in
# input/. A release it can't match confidently is left where it is (it goes
# to unprocessed) and the rest carry on. Loose files at the top of input/
# aren't a release: they go to unprocessed too.
#
# wrtag wants a folder per release in its path format, so it tags into
# tagged/<n>/ inside the job folder, and the audio files then move to
# output/ flat. Anything else wrtag carried along (cover art, cue sheets)
# stays behind: an input goes to unprocessed, a new file is dropped.
#
#   WRTAG_IMAGE  default sentriz/wrtag:latest. Pin a version you've tested.
#
# hopper's process.sh: $1 = input folder, $2 = output folder.
# By hand: sudo ./process.sh /volume1/tmp/t/input /volume1/tmp/t/output
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)     # the module's folder: helpers live beside it
# shellcheck source-path=SCRIPTDIR source=_hopper.sh
source "$here/_hopper.sh" "$1" "$2"         # job, user, label, container, workspace, in_job
input=$1
output=$2
inside=$(in_job "$1")                       # input/, as the wrtag container sees it
image=${WRTAG_IMAGE:-sentriz/wrtag:latest}
track='{{ artistsEn .Release.Artists | sort | join ", " | safepath }} - {{ releaseOrGroupEn .Release | safepath }} - {{ .Media.Position }}-{{ pad0 2 .Track.Position }} - {{ .Track.Title | safepath }}{{ .Ext }}'

n=0
for release in "$input"/*/; do
    [[ -d $release ]] || continue
    n=$((n + 1))
    name=${release#"$input"/}
    name=${name%/}
    echo "wrtag: $name" | tee "$job/.progress"
    # The image starts wrtagweb by default: run the wrtag tool itself.
    if ! docker run --rm --label "$label" --name "$container-wrtag" --user "$user" \
            --entrypoint wrtag -e HOME=/tmp \
            -e WRTAG_PATH_FORMAT="/scratch/job/tagged/$n/release/$track" \
            -v "$job:/scratch/job" \
            "$image" move "$inside/$name"; then
        echo "wrtag: refused $name (the err= line above says why); it goes to unprocessed"
    fi
done

[[ -d $job/tagged ]] || exit 0
# The audio types wrtag reads; anything else it carried along stays behind.
find "$job/tagged" -type f -regextype posix-extended -iregex \
        '.*\.(aac|aif|aifc|aiff|ape|dff|dsf|flac|m4a|m4b|mp2|mp3|mpc|oga|ogg|opus|spx|tta|wav|wma|wv)' \
        -print0 | sort -z |
while IFS= read -r -d '' file; do
    base=$(basename "$file")
    if [[ -e $output/$base ]]; then
        echo "music: two tracks named $base; the second goes to unprocessed"
        continue
    fi
    mv -- "$file" "$output/$base"
done
