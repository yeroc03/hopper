#!/bin/bash
# music: beets tags each album from MusicBrainz, and its tracks are filed flat.
#
#   Artist - Album (2001) [FLAC]/03 track.flac  ->  Artist - Album - 01-03 - Title.flac
#
# beets takes each folder of music in input/ as an album (CD1/ and CD2/ in
# one folder are one album), weighs several MusicBrainz candidates, and tags
# the album with the best only if it's a strong match: over 96% similar and
# no tracks missing or left over, unless your config says otherwise. The
# chroma plugin fingerprints the audio too, so badly tagged files can still
# match. An album it skips stays in input/, so it goes to unprocessed, and
# the job's log says why. Cover art, cue sheets and the like stay too.
#
# beets keeps a library; this one is a throwaway in the job folder, so every
# job starts clean and hopper alone decides what's a duplicate.
#
#   BEETS_IMAGE    default lscr.io/linuxserver/beets:latest. Pin a version you've tested.
#   BEETS_PLUGINS  default "musicbrainz chroma". Keep musicbrainz: since beets 2
#                  it's a plugin, and without it nothing matches. Add
#                  "fetchart embedart" to put cover art in the files.
#   BEETS_PATH     default '$albumartist - $album - $disc-$track - $title': the
#                  name under processed, in beets' path format (a / makes folders)
#   BEETS_CONFIG   a beets config file of yours, as hopper sees it (default:
#                  _beets.yaml beside this script, if there is one): match
#                  thresholds, plugin settings. What this script sets for
#                  hopper (library, folders, paths, plugins, quiet import) wins.
#
# Needs _beets_report.py beside it. beets reads input/ and writes output/ of
# the job folder, which is where hopper's two arguments point.
# hopper process script: $1 = input folder, $2 = output folder.
set -euo pipefail
image=${BEETS_IMAGE:-lscr.io/linuxserver/beets:latest}
wanted=${BEETS_PLUGINS-musicbrainz chroma}
read -ra plugins <<< "${wanted//,/ }"
# shellcheck disable=SC2016 # beets' $fields, not the shell's
path=${BEETS_PATH:-'$albumartist - $album - $disc-$track - $title'}
yours=${BEETS_CONFIG:-}
if [[ -z $yours && -f $HOPPER_SCRIPT_DIR/_beets.yaml ]]; then
    yours=$HOPPER_SCRIPT_DIR/_beets.yaml
fi
job=/scratch/job                    # the job folder, as the beets container sees it
here=$HOPPER_JOB_DIR/beets          # beets' own files: config, library, log

if [[ -n $yours && ! -f $yours ]]; then
    echo "music: BEETS_CONFIG: there's no file $yours" >&2
    exit 1
fi
if (( ${#plugins[@]} == 0 )); then
    echo "music: BEETS_PLUGINS is empty; it needs at least musicbrainz" >&2
    exit 1
fi
list=
for i in "${plugins[@]}"; do
    if [[ ! $i =~ ^[a-z0-9_]+$ ]]; then
        echo "music: BEETS_PLUGINS: \"$i\" isn't a plugin name" >&2
        exit 1
    fi
    list+="$i, "
done

mkdir -p "$here/plugins"
cp -- "$HOPPER_SCRIPT_DIR/_beets_report.py" "$here/plugins/hopperreport.py"

# beets reads its settings in layers, each winning over the one before:
# config.yaml (this script's defaults), yours (which config.yaml includes),
# then hopper.yaml (beet -c; beets 2.14 takes only one -c).
cat > "$here/config.yaml" <<'EOF'
# music.sh's defaults; BEETS_CONFIG can change them.
per_disc_numbering: yes             # track numbers start again on each disc
EOF
if [[ -n $yours ]]; then
    cp -- "$yours" "$here/yours.yaml"
    echo "include: [$job/beets/yours.yaml]" >> "$here/config.yaml"
fi
cat > "$here/hopper.yaml" <<EOF
# Set by music.sh for hopper: these win over every other setting.
directory: $job/output
library: $job/beets/library.db
statefile: $job/beets/state.pickle
create_backup_before_migrations: no # a throwaway library needs no backups
pluginpath: [$job/beets/plugins]
plugins: [${list}hopperreport]
clutter: []                         # with move, beets deletes "clutter" files: not here
ui:
    color: no
paths:
    default: '${path//\'/\'\'}'
    comp: '${path//\'/\'\'}'
import:
    move: yes                       # a move inside the job folder: hopper follows the file
    copy: no
    write: yes
    quiet: yes                      # never ask: apply strong matches, skip the rest
    quiet_fallback: skip
    resume: no
    incremental: no
    singletons: no
    log: $job/beets/import.log
hopperreport:
    input: $job/input
    progress: $job/.progress
EOF

# The image starts its own service by default: run the beet command itself.
docker run --rm --label "$HOPPER_LABEL" --user "$HOPPER_USER" \
    --entrypoint beet -e HOME=/tmp -e BEETSDIR="$job/beets" \
    -v "$HOPPER_JOB_DIR:$job" \
    "$image" -c "$job/beets/hopper.yaml" import "$job/input"
