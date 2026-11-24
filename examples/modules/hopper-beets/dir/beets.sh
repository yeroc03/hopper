#!/bin/bash
# beets: beets tags each album from MusicBrainz, and files it the way your config says.
#
#   Artist - Album (2001) [FLAC]/03 track.flac  ->  Artist/Album/Artist - Album - 03 - Title.flac
#
# beets takes each folder of music in input/ as an album (CD1/ and CD2/ in
# one folder are one album), weighs several MusicBrainz candidates, and tags
# the album with the best only if it's a strong match, by your config's
# thresholds. The chroma plugin fingerprints the audio too, so badly tagged
# files can still match. An album it skips stays in input/, so it goes to
# unprocessed, and the job's log says why. Cover art, cue sheets and the like
# stay too.
#
# beets keeps a library; this one is a throwaway in the job folder, so every
# job starts clean and hopper alone decides what's a duplicate.
#
# Your beets config is _beets.yaml beside this script (or the file
# BEETS_CONFIG names): plugins, paths, match thresholds, plugin settings,
# anything beets reads. beets reads three layers, each winning over the one
# before:
#
#   1. this script's defaults: the settings below, per_disc_numbering;
#   2. your config;
#   3. what hopper needs: the output folder, a throwaway library and log, and
#      a quiet import that moves files inside the job folder (that's how
#      hopper follows each file). Your directory, library and import.log are
#      replaced; everything else of yours stands.
#
#   BEETS_IMAGE    default lscr.io/linuxserver/beets:latest. Pin a version you've tested.
#   BEETS_PLUGINS  the plugins, instead of your config's plugins line; without
#                  either, "musicbrainz chroma". musicbrainz is added if it's
#                  missing: since beets 2 it's a plugin, and without it nothing
#                  matches.
#   BEETS_PATH     the path format when your config has no paths; default
#                  '$albumartist - $album - $disc-$track - $title' (a / makes folders)
#   BEETS_CONFIG   a beets config file of yours, as hopper sees it, instead of
#                  _beets.yaml
#
# Needs _beets_report.py beside it. beets reads input/ and writes output/ of
# the job folder, which is where hopper's two arguments point.
# hopper dir/ entry: $1 = input folder, $2 = output folder.
set -euo pipefail
image=${BEETS_IMAGE:-lscr.io/linuxserver/beets:latest}
# shellcheck disable=SC2016 # beets' $fields, not the shell's
path=${BEETS_PATH:-'$albumartist - $album - $disc-$track - $title'}
yours=${BEETS_CONFIG:-}
if [[ -z $yours && -f $HOPPER_SCRIPT_DIR/_beets.yaml ]]; then
    yours=$HOPPER_SCRIPT_DIR/_beets.yaml
fi
job=/scratch/job                    # the job folder, as the beets container sees it
here=$HOPPER_JOB_DIR/beets          # beets' own files: config, library, log

if [[ -n $yours && ! -f $yours ]]; then
    echo "beets: BEETS_CONFIG: there's no file $yours" >&2
    exit 1
fi

# The top-level plugins line of a beets config, as words: "plugins: a b",
# "plugins: [a, b]", or "plugins:" followed by "  - a" lines.
config_plugins() {
    awk '
        BEGIN                               { listing = 0 }
        /^plugins:[ \t]*(#.*)?$/            { listing = 1; next }
        listing && /^[ \t]+-/               { sub(/^[ \t]+-[ \t]*/, ""); sub(/[ \t]*#.*/, ""); printf "%s ", $0; next }
        listing                             { exit }
        /^plugins:/                         { sub(/^plugins:[ \t]*/, ""); sub(/[ \t]*#.*/, ""); gsub(/[][,"\047]/, " "); print; exit }
    ' "$1"
}

if [[ -n ${BEETS_PLUGINS+set} ]]; then
    wanted=$BEETS_PLUGINS
    if [[ -z ${wanted//[ ,]/} ]]; then
        echo "beets: BEETS_PLUGINS is empty; it needs at least musicbrainz" >&2
        exit 1
    fi
elif [[ -n $yours && -n $(config_plugins "$yours" | tr -d ' ') ]]; then
    wanted=$(config_plugins "$yours")
else
    wanted="musicbrainz chroma"
fi
read -ra plugins <<< "${wanted//,/ }"
list=
for i in "${plugins[@]}"; do
    if [[ ! $i =~ ^[a-z0-9_]+$ ]]; then
        echo "beets: plugins: \"$i\" isn't a plugin name" >&2
        exit 1
    fi
    list+="$i, "
done
if [[ " ${plugins[*]} " != *" musicbrainz "* ]]; then
    echo "beets: added the musicbrainz plugin (a plugin since beets 2: without it nothing matches)"
    list="musicbrainz, $list"
fi

mkdir -p "$here/plugins"
cp -- "$HOPPER_SCRIPT_DIR/_beets_report.py" "$here/plugins/hopperreport.py"

# The three layers: config.yaml (the defaults, and an include of yours, which
# beats them), then hopper.yaml (beet -c; beets 2.14 takes only one -c).
cat > "$here/config.yaml" <<EOF
# This entry's defaults; your config wins over them.
per_disc_numbering: yes             # track numbers start again on each disc
paths:
    default: '${path//\'/\'\'}'
    comp: '${path//\'/\'\'}'
EOF
if [[ -n $yours ]]; then
    cp -- "$yours" "$here/yours.yaml"
    echo "include: [$job/beets/yours.yaml]" >> "$here/config.yaml"
fi
cat > "$here/hopper.yaml" <<EOF
# Set by this entry for hopper: these win over every other setting.
directory: $job/output
library: $job/beets/library.db
statefile: $job/beets/state.pickle
create_backup_before_migrations: no # a throwaway library needs no backups
pluginpath: [$job/beets/plugins]
plugins: [${list}hopperreport]
clutter: []                         # with move, beets deletes "clutter" files: not here
ui:
    color: no
import:
    move: yes                       # a move inside the job folder: hopper follows the file
    copy: no
    link: no
    hardlink: no
    reflink: no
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
docker run --rm --label "$HOPPER_LABEL" --name "$HOPPER_CONTAINER-beets" \
    --user "$HOPPER_USER" \
    --entrypoint beet -e HOME=/tmp -e BEETSDIR="$job/beets" \
    -v "$HOPPER_JOB_DIR:$job" \
    "$image" -c "$job/beets/hopper.yaml" import "$job/input"
