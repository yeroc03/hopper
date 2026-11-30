#!/bin/bash
# lookup.sh: the IDs of shows or movies by name, looked up the way the module
# does when FileBot can't choose (with _lookup.groovy, in FileBot's container).
# Run it by hand, to see that the lookup works with your FileBot, or to find an
# ID yourself:
#
#   sudo FILEBOT_LICENSE=/volume1/docker/hopper/filebot.psm ./lookup.sh TheTVDB "DAN DA DAN" Dandan
#
# One line per match: the ID, the name, the year it first aired, the network,
# and the database's page. Exits 1 if a name found nothing.
# DATABASE is FileBot's: TheTVDB, TheMovieDB, TheMovieDB::TV or AniDB.
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
if (( $# < 2 )); then
    echo "usage: lookup.sh DATABASE NAME..." >&2
    exit 2
fi
db=$1
shift

# A folder of its own stands in for a job folder: FileBot's container mounts it.
folder=$(mktemp -d)
trap 'rm -rf "$folder"' EXIT
mkdir "$folder/input" "$folder/output"
# shellcheck source-path=SCRIPTDIR source=_hopper.sh
source "$here/_hopper.sh" "$folder/input" "$folder/output"
# shellcheck source-path=SCRIPTDIR source=_filebot.sh
source "$here/_filebot.sh"
printf '%s\n' "$@" > "$folder/names.txt"
lookup_ids "$folder" || echo "lookup.sh: FileBot exited with $?" >&2
echo
python3 "$here/_ids.py" show --found "$folder/found.tsv" --db "$db" "$@"
