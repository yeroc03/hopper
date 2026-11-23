#!/bin/bash
# movies: FileBot names each movie from TheMovieDB and files it flat.
#
#   Some.Movie.2020.1080p.BluRay.x264/some.movie.mkv  ->  Some Movie (2020) 1080p.mkv
#
# Unmatched files, samples and extras stay in input/, so they go to
# _unprocessed/job-NNNN. Needs _filebot.sh beside it, and FILEBOT_LICENSE.
#
#   FILEBOT_DATA  NAS folder for FileBot's cache and logs
#                 (default /volume1/docker/hopper/filebot-movies)
#
# hopper process script: $1 = input folder, $2 = output folder.
set -euo pipefail
# shellcheck source-path=SCRIPTDIR source=_filebot.sh
source "$HOPPER_SCRIPT_DIR/_filebot.sh"

filebot_run TheMovieDB "{ny} {vf}" "${FILEBOT_DATA:-/volume1/docker/hopper/filebot-movies}"
