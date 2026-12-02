#!/bin/bash
# hopper-filebot: FileBot names what it can match, in FileBot's own container.
#
#   HOPPER_PROCESS: '. TheMovieDB "{ny} {vf}"'
#       Some.Movie.2020.1080p.BluRay.x264/some.movie.mkv  ->  Some Movie (2020) 1080p.mkv
#   HOPPER_PROCESS: '. TheTVDB "{ny}/{n} - {s00e00} - {t}"'
#       Bigshow.S01E01.1080p.WEB/bigshow.s01e01.mkv  ->  Bigshow (2020)/Bigshow - S01E01 - The Pilot.mkv
#
# One module serves every FileBot hopper: movies and tv differ only in the
# database and the format they give it. FileBot moves what it matched from
# input/ to output/ under its new name; what it can't match stays in input/,
# so it goes to the unprocessed folder, raw.
#
# When FileBot can't choose between two shows (or movies) for a file, it says
# so and leaves the file. Your answers go in ids.txt, beside FileBot's state in
# the workspace: a line per question, the ID you chose, then the candidates
# (`353712 | DAN DA DAN | Dandan`). After FileBot's run, each file whose question
# has an answer gets a second run, in a folder named with the ID, so FileBot
# looks it up by ID; for the questions with none, the job's log and why.txt give
# the lines you could add, with each candidate's ID (looked up by
# _lookup.groovy). Then retry the job. See README.md, "When FileBot can't choose".
#
# Arguments: DATABASE FORMAT [FILEBOT ARGUMENTS...]. The first two are
# required; anything after them goes to FileBot as it is, last, e.g.
#   HOPPER_PROCESS: '. TheTVDB "{ny}/{n} - {s00e00} - {t}" --order Airdate --lang en'
# except what the module sets itself (-rename -r --action --output --conflict
# --db --format, and FileBot's other commands), which stops the job.
#
# Settings (environment, from compose and .env):
#   FILEBOT_LICENSE    your license: the .psm file's contents as one line of base64
#                      (base64 -w0 FileBot_License_P1234567.psm), or the NAS path
#                      of the file. Required.
#   FILEBOT_IMAGE      default rednoah/filebot:latest. Pin a version you've tested:
#                      a FileBot that changes changes your library.
#   FILEBOT_CPUS       how many CPUs FileBot may use (docker run --cpus), default: no limit
#   FILEBOT_ID_MARKER  how an ID is written in a folder's name for FileBot to read,
#                      %db and %id standing for the database and the ID; default
#                      {%db-%id} ({tvdb-353712}); if your FileBot doesn't read
#                      that, try %dbid-%id (tvdbid-353712)
#
# FileBot keeps its state (cache, logs, the license) in filebot/ in the
# hopper's workspace, so it lasts between jobs; ids.txt is there too.
#
# hopper's process.sh: $1 = input folder, $2 = output folder, then DATABASE FORMAT [...].
# By hand: sudo ./process.sh /volume1/tmp/t/input /volume1/tmp/t/output TheMovieDB "{ny}"
# (test.sh stands in for hopper).
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)     # the module's folder: helpers live beside it
# shellcheck source-path=SCRIPTDIR source=_hopper.sh
source "$here/_hopper.sh" "$1" "$2"         # input, output, job, user, label, container, workspace, in_job
db=${3:?filebot: give the database (TheMovieDB, TheTVDB ...) as the first argument}
format=${4:?filebot: give the naming format as the second argument}
shift 4
extra=("$@")                                # the rest is FileBot's own: --lang de -non-strict ...

# What the module owns: hopper follows each file by inode from input/ to
# output/, so FileBot must move (not copy or link) into output/, never
# overwrite, and work on input/ alone. DATABASE and FORMAT have their own
# places. Everything else FileBot takes is yours. After -exec it's the
# command's, not FileBot's, so the check stops there.
for arg in "${extra[@]}"; do
    case ${arg%%=*} in
        -exec) break ;;
        -rename|-r|--action|--output|--conflict|--db|--format|-check|-extract|-script|-get-subtitles|-list|-mediainfo|-revert|-find)
            echo "filebot: $arg is the module's to set, not an extra argument" >&2
            exit 2 ;;
    esac
done
log=(--log info)                            # unless you gave your own --log
for arg in "${extra[@]}"; do
    [[ $arg == -exec ]] && break
    [[ ${arg%%=*} == --log ]] && log=()
done

# shellcheck source-path=SCRIPTDIR source=_filebot.sh
source "$here/_filebot.sh"                  # image, data, license; run_filebot, verdict, lookup_ids
ids=$data/ids.txt                           # your answers: the module only reads it
output_c=$(in_job "$output")                # the two folders as FileBot's container sees them
input_c=$(in_job "$input")

# The module's own folder in the job folder: FileBot's output, the second
# run's files, the lookup. On the way out, whatever happened, a file waiting
# for the second run goes back to input/, and the folder goes.
scratch=$(mktemp -d "$job/.hopper-filebot.XXXXXX")
own "$scratch"
tidy() {
    python3 "$here/_ids.py" restore --scratch "$scratch" || true
    rm -f "$scratch"/{first,second,lookup}.log "$scratch"/{state.json,names.txt,found.tsv,lookup.groovy}
    find "$scratch" -depth -type d -empty -delete 2>/dev/null || true
    if [[ -e $scratch ]]; then
        echo "filebot: $scratch still holds files: left as they are" >&2
    fi
}
trap tidy EXIT

rename_with_filebot() {                     # NAME FOLDER LOG: FileBot's -rename of FOLDER into output/
    run_filebot "$1" "$3" -rename -r "$(in_job "$2")" \
        --db "$db" --action move --conflict skip \
        --output "$output_c" --format "$format" \
        "${log[@]}" "${extra[@]}"
}

# 1. FileBot over everything that came.
code=0
rename_with_filebot "$container-filebot" "$input" "$scratch/first.log" || code=$?
case $(verdict "$code" "$scratch/first.log") in
    renamed) ;;
    nothing) echo "filebot: renamed nothing (exit $code): no confident match" ;;
    license) echo "filebot: license missing or expired" >&2
             exit 2 ;;
    *)       echo "filebot: failed with exit code $code" >&2
             exit "$code" ;;
esac

# 2. The files FileBot couldn't choose for: those with an answer in ids.txt
#    wait in the second run's folder, under a release folder named with the ID.
python3 "$here/_ids.py" plan --log "$scratch/first.log" --scratch "$scratch" \
    --input "$input" --container-input "$input_c" --job "$job" \
    --db "$db" --ids "$ids" --marker "${FILEBOT_ID_MARKER:-}"

# 3. FileBot again, over those, looking each up by its ID.
second=skipped
if [[ -d $scratch/second ]]; then
    own "$scratch/second"
    code=0
    rename_with_filebot "$container-filebot-ids" "$scratch/second" "$scratch/second.log" || code=$?
    second=$(verdict "$code" "$scratch/second.log")
    case $second in
        license) echo "filebot: license missing or expired" >&2
                 exit 2 ;;
        failed)  echo "filebot: the second run, by ID, failed with exit code $code"
                 second=failed:$code ;;
    esac
fi

# 4. The questions with no answer yet: their candidates' IDs, for the lines to suggest.
if [[ -s $scratch/names.txt ]]; then
    lookup_ids "$scratch" || echo "filebot: the lookup of the candidates' IDs failed (exit $?)"
fi

# 5. What the second run didn't match back in input/, and every leftover's reason.
python3 "$here/_ids.py" finish --scratch "$scratch" --second "$second"
