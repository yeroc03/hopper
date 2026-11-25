# shellcheck shell=bash
# test.sh: stand-ins for what hopper gives this module, so its entry runs by
# hand on two folders side by side:
#
#   mkdir -p /volume1/tmp/t/input /volume1/tmp/t/output
#   cp ~/samples/clip.mkv /volume1/tmp/t/input/
#   sudo ./process.sh /volume1/tmp/t/input /volume1/tmp/t/output
#   sudo ./ffmpeg.sh /volume1/tmp/t/input/clip.mkv /volume1/tmp/t/output    (one file)
#
# (process.sh runs ffmpeg.sh once per file.)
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
# What the module keeps from one run to the next.
export HOPPER_WORKSPACE=${HOPPER_WORKSPACE:-/tmp/hopper-test-workspace}

# ffmpeg: the image (with the encoder you name), a CPU limit, what counts as a video.
export FFMPEG_IMAGE=${FFMPEG_IMAGE:-lscr.io/linuxserver/ffmpeg:latest}
export FFMPEG_CPUS=${FFMPEG_CPUS:-}
export FFMPEG_EXTENSIONS=${FFMPEG_EXTENSIONS:-}
