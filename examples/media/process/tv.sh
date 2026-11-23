#!/bin/bash
# tv: FileBot names each episode from TheTVDB, one folder per show.
#
#   Show.S01E02.720p/show.s01e02.mkv  ->  Show (2019)/Show - S01E02 - Title.mkv
#
# Needs _filebot.sh beside it, and FILEBOT_LICENSE.
#
#   FILEBOT_DATA  NAS folder for FileBot's cache and logs
#                 (default /volume1/docker/hopper/filebot-tv)
#
# hopper process script: $1 = input folder, $2 = output folder.
set -euo pipefail
# shellcheck source-path=SCRIPTDIR source=_filebot.sh
source "$HOPPER_SCRIPT_DIR/_filebot.sh"

filebot_run TheTVDB "{ny}/{n} - {s00e00} - {t}" "${FILEBOT_DATA:-/volume1/docker/hopper/filebot-tv}"
