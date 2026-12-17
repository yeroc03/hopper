# shellcheck shell=bash disable=SC2034  # these are for the script that sources this
# _hopper.sh: what a processor's scripts need from hopper, so they run the same
# under hopper and by hand. The same file in every processor: copy it from
# hopper's template/ (tools/adapter) and never edit it.
#
# process sources it with its first two arguments, INPUT and OUTPUT (a
# script run once per file sources it with FILE and OUTDIR):
#
#   here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
#   source "$here/_hopper.sh" "$1" "$2"
#
# Under hopper, HOPPER_ENABLED is 1 and hopper's variables are set. By hand it
# isn't, so this first reads test.sh, beside it, which sets the same
# variables to stand-ins. Then it sets:
#
#   input, output  the two arguments, as absolute paths
#   job            the job folder: HOPPER_JOB_DIR, or by hand the folder both
#                  arguments are in (exported, so scripts run per file share it)
#   user           HOPPER_USER, for docker run --user: what a tool makes is that user's
#   label          HOPPER_LABEL, for docker run --label: hopper removes what it labels
#   container      HOPPER_CONTAINER, for docker run --name
#   workspace      HOPPER_WORKSPACE: what the processor keeps between jobs (a cache)
#
# and three functions:
#
#   in_job PATH                where a tool container sees PATH, when the job
#                              folder is mounted once, at /scratch/job.
#                              Assign it first, so set -e stops the script if
#                              PATH is outside the job folder:
#                                inside=$(in_job "$input")
#                                docker run ... -v "$job:/scratch/job" IMAGE tool "$inside"
#   each_file SCRIPT [ARGS...] runs SCRIPT FILE OUTDIR [ARGS...] for every file
#                              in input, in name order (with _each.py, beside
#                              this file): what SCRIPT leaves in OUTDIR goes
#                              to output; a file it fails on stays, with the
#                              script's last line as the reason
#   notify [--type TYPE] [--urls NAME] TITLE [BODY]
#                              a message, sent where the hopper sends its own
#                              (hopper notify, to APPRISE_URLS; a failure to
#                              APPRISE_URGENT_URLS when it's set), or to the
#                              URLs in the variable NAME; TYPE is info (the
#                              default), success, warning or failure. A
#                              message that can't be sent never stops the
#                              script, and by hand it's only printed
#
# Mount the job folder once, never input and output separately: a move
# between two mounts is a copy and a delete, and hopper, which follows files
# by inode, would see new files instead of renamed ones. By hand, that's why
# the two folders go side by side in one folder.

_hopper_here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

if [[ ${HOPPER_ENABLED:-} != 1 ]]; then
    if [[ ! -f $_hopper_here/test.sh ]]; then
        echo "$(basename "$0"): not under hopper, and there's no $_hopper_here/test.sh to stand in for it" >&2
        exit 2
    fi
    # shellcheck source=/dev/null
    source "$_hopper_here/test.sh"
fi

_hopper_folder() {      # an argument's folder, absolute: a file's is the one it's in
    if [[ -d $1 ]]; then
        (cd "$1" && pwd)
    else
        (cd "$(dirname "$1")" && pwd)
    fi
}

_hopper_path() {        # an argument, absolute
    if [[ -d $1 ]]; then
        (cd "$1" && pwd)
    else
        echo "$(_hopper_folder "$1")/$(basename "$1")"
    fi
}

input=$(_hopper_path "${1:?usage: $(basename "$0") INPUT OUTPUT [arguments]}")
output=$(_hopper_path "${2:?usage: $(basename "$0") INPUT OUTPUT [arguments]}")

if [[ -n ${HOPPER_JOB_DIR:-} ]]; then
    job=$HOPPER_JOB_DIR
else
    job=$(_hopper_folder "$1")/
    _hopper_other=$(_hopper_folder "$2")/
    while [[ $_hopper_other != "$job"* ]]; do
        job=${job%/*/}/
    done
    job=${job%/}
    if [[ -z $job ]]; then
        echo "$(basename "$0"): $1 and $2 have no folder in common but /: put them side by side" >&2
        exit 2
    fi
    unset _hopper_other
    export HOPPER_JOB_DIR=$job
fi
user=${HOPPER_USER:?set HOPPER_USER in test.sh}
label=${HOPPER_LABEL:?set HOPPER_LABEL in test.sh}
container=${HOPPER_CONTAINER:?set HOPPER_CONTAINER in test.sh}
workspace=${HOPPER_WORKSPACE:?set HOPPER_WORKSPACE in test.sh}

in_job() {
    local path
    path=$(_hopper_path "$1")
    if [[ $path != "$job" && $path != "$job"/* ]]; then
        echo "$(basename "$0"): $1 isn't inside the job folder $job" >&2
        exit 2
    fi
    echo "/scratch/job${path#"$job"}"
}

each_file() {
    local script=${1:?each_file: give the script to run for each file}
    shift
    python3 "$_hopper_here/_each.py" "$input" "$output" "$script" "$@"
}

notify() {
    if [[ ${HOPPER_ENABLED:-} == 1 ]]; then
        hopper notify "$@" || echo "$(basename "$0"): that message wasn't sent" >&2
        return 0
    fi
    local type=info
    while (( $# )); do
        case $1 in
            --type=*) type=${1#--type=}; shift ;;
            --type)   type=${2:-info}; shift $(( $# > 1 ? 2 : 1 )) ;;
            --urls=*) shift ;;
            --urls)   shift $(( $# > 1 ? 2 : 1 )) ;;
            *)        break ;;
        esac
    done
    echo "notify ($type): $*" >&2
}
