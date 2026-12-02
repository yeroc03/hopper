# shellcheck shell=bash
# test.sh: stand-ins for what hopper gives this module, so its entry runs by
# hand on two folders side by side:
#
#   mkdir -p /volume1/tmp/t/input /volume1/tmp/t/output
#   cp ~/samples/movies/* /volume1/tmp/t/input/
#   sudo FILEBOT_LICENSE=/volume1/docker/hopper/filebot.psm \
#       ./process.sh /volume1/tmp/t/input /volume1/tmp/t/output TheMovieDB "{ny} {vf}"
#
# output/ then holds what hopper would place, and what's left in input/ is
# what hopper would set aside (with any reasons the entry gave in .reasons,
# beside the two folders).
#
# _hopper.sh sources this file only when HOPPER_ENABLED isn't 1;
# hopper sets it, so under hopper this file is never read. Every value keeps
# one you give on the command line, which is where secrets go: this file is
# committed. (sudo drops your environment, so name them after sudo.)

# Who tool containers run as: the user who ran sudo, or you.
export HOPPER_USER=${HOPPER_USER:-${SUDO_UID:-$(id -u)}:${SUDO_GID:-$(id -g)}}
# A label and a name for tool containers: docker ps --filter label=hopper.job=test
export HOPPER_LABEL=${HOPPER_LABEL:-hopper.job=test}
export HOPPER_CONTAINER=${HOPPER_CONTAINER:-hopper-test}
# What the module keeps from one run to the next: FileBot's state, and ids.txt
# in filebot/. To use a hopper's ids.txt by hand, give its workspace:
# HOPPER_WORKSPACE=/volume2/tv/.hopper/tv
export HOPPER_WORKSPACE=${HOPPER_WORKSPACE:-/tmp/hopper-test-workspace}

# FileBot: your license (base64 -w0 your .psm, or the .psm's path), given on
# the command line; the image; a CPU limit; how an ID is written in a folder's name.
export FILEBOT_LICENSE=${FILEBOT_LICENSE:-}
export FILEBOT_IMAGE=${FILEBOT_IMAGE:-rednoah/filebot:latest}
export FILEBOT_CPUS=${FILEBOT_CPUS:-}
export FILEBOT_ID_MARKER=${FILEBOT_ID_MARKER:-}
