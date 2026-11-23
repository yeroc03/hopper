#!/bin/bash
# nas-setup.sh: makes hopper's own folders on the NAS for the containers in
# compose.yaml, and copies the media examples into your scripts folder.
#
#   sudo tools/nas-setup.sh /volume1/docker/hopper 1026:100 movies tv music books
#
# Makes HOME/scripts/process, HOME/scripts/postprocess and HOME/data/NAME
# for each NAME, copies examples/media into scripts/ (never over a file
# that's already there), and gives it all to the media user. Safe to run
# again. Docker would otherwise create missing folders as root, and hopper,
# running as the media user, couldn't write to them.
#
# On DSM, Shared Folder permissions (ACLs) can override chown: if a
# container says it can't write, grant the media user access in Control
# Panel > Shared Folder.
set -euo pipefail
if (( $# < 3 )); then
    echo "usage: $0 HOPPER_HOME PUID:PGID NAME..." >&2
    exit 2
fi
home=$1
owner=$2
shift 2
repo=$(cd "$(dirname "$0")/.." && pwd)

mkdir -p "$home/scripts/process" "$home/scripts/postprocess"
for name in "$@"; do
    mkdir -p "$home/data/$name"
    echo "data folder: $home/data/$name"
done
for kind in process postprocess; do
    for script in "$repo/examples/media/$kind"/*; do
        target=$home/scripts/$kind/$(basename "$script")
        if [[ -e $target ]]; then
            echo "kept yours: $target"
        else
            cp "$script" "$target"
            echo "copied:     $target"
        fi
    done
done
chown -R "$owner" "$home/scripts" "$home/data"
chmod -R u+rwX,go+rX "$home/scripts"
