# shellcheck shell=bash disable=SC2154  # job, user, label ... come from _hopper.sh; here and db from the script
# _filebot.sh: FileBot's container, for process.sh and lookup.sh. Sourced after
# _hopper.sh (which sets job, user, label, container and workspace), from a script
# whose folder is $here. It sets:
#
#   image, data, license, limits   FILEBOT_IMAGE; FileBot's state in the workspace;
#                                  FILEBOT_LICENSE, as a file; FILEBOT_CPUS
#
# and three functions:
#
#   run_filebot NAME LOG ARGS...   FileBot with ARGS in a container called NAME, the job
#                                  folder mounted once at /scratch/job; its output on
#                                  stdout and in LOG; returns FileBot's exit code
#   verdict CODE LOG               what FileBot's exit code and output mean: renamed,
#                                  nothing, license or failed
#   lookup_ids FOLDER              the IDs of the names in FOLDER/names.txt, searched in
#                                  $db, into FOLDER/found.tsv (FOLDER is in the job folder)
#   own PATH...                    run by hand as root (sudo), gives PATH (and what's in
#                                  it) to the user FileBot runs as, so FileBot can write
#                                  there; under hopper, which runs as that user, nothing

image=${FILEBOT_IMAGE:-rednoah/filebot:latest}
data=$workspace/filebot
mkdir -p "$data"

# The license: a path is used as it is; anything else is base64, written into
# FileBot's own folder on every run, so a renewed license is a new value in .env.
license=${FILEBOT_LICENSE:?filebot: set FILEBOT_LICENSE (base64 -w0 your .psm file)}
if [[ $license != /* ]]; then
    if ! (umask 077; printf '%s' "$license" | base64 -d > "$data/license.psm.new" 2>/dev/null); then
        rm -f "$data/license.psm.new"
        echo "filebot: FILEBOT_LICENSE isn't a path or valid base64" >&2
        exit 2
    fi
    mv "$data/license.psm.new" "$data/license.psm"
    license=$data/license.psm
fi

limits=()
[[ -n ${FILEBOT_CPUS:-} ]] && limits+=(--cpus "$FILEBOT_CPUS")

# The job folder is mounted once, so FileBot's move from input to output is a
# rename and each file keeps its inode: that's how hopper knows which output
# came from which input. Never mount the two separately. (Run by hand, the
# folder holding INPUT and OUTPUT side by side is the job folder: see _hopper.sh.)
# The FileBot image switches to PUID:PGID itself, so no --user here.
run_filebot() {
    local name=$1 log=$2
    shift 2
    docker run --rm --label "$label" --name "$name" "${limits[@]}" \
        -e PUID="${user%%:*}" -e PGID="${user##*:}" \
        -v "$data:/data" \
        -v "$license:/data/filebot/license.txt:ro" \
        -v "$job:/scratch/job" \
        "$image" "$@" 2>&1 | tee "$log"
}

# FileBot's exit codes: 0 it renamed something; 100 it had nothing to do; 2 no
# valid license; 1 and 3 an error, except that FileBot also exits 3 (and older
# versions 1) when it renamed nothing because it matched nothing, which it says.
verdict() {
    case $1 in
        0)   echo renamed ;;
        100) echo nothing ;;
        2)   echo license ;;
        1|3) if grep -qE 'Failed to identify or process any files|Finished without processing any files|No files selected for processing' "$2"; then
                 echo nothing
             else
                 echo failed
             fi ;;
        *)   echo failed ;;
    esac
}

own() {
    if [[ $(id -u) == 0 && ${user%%:*} != 0 ]]; then
        chown -R "$user" "$@"
    fi
}

lookup_ids() {
    cp "$here/_lookup.groovy" "$1/lookup.groovy"
    own "$1"
    run_filebot "$container-filebot-lookup" "$1/lookup.log" \
        -script "$(in_job "$1/lookup.groovy")" \
        --def db="$db" names="$(in_job "$1/names.txt")" out="$(in_job "$1/found.tsv")" \
        --log info
}
