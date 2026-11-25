#!/bin/bash
# run.sh: hopper in a real container, against a real Docker daemon.
#
#   sudo tests/container/run.sh [--image IMAGE] [--base BASE] [WORK_FOLDER]
#
#   --image IMAGE  test this hopper image, e.g. one built from the Dockerfile
#                  (`docker build -t hopper:test .`)
#   --base BASE    the image the tool containers run (it needs tar and gzip;
#                  default python:3.12-slim). Without --image, a test image
#                  is built on it instead: BASE plus hopper and this
#                  machine's docker CLI (for machines that can't build the
#                  real Dockerfile, like the Claude workspace).
#
# hopper runs the way compose.yaml runs it: started as root with PUID and
# PGID, the share mounted at its own path, a module at /process, the Docker
# socket. Then:
#
#   0. it made its links and runs as PUID, with the socket's group;
#   1. `hopper check` passes, including the same-path mount check;
#   2. a job runs the hopper-archive module, whose tool container is a real
#      `docker run`;
#   3. a container a script leaves running is removed by its job's label;
#   4. `docker stop` mid-job, then start: the job runs again from the start,
#      and the clean stop doesn't count as an attempt.
#
# WORK_FOLDER should be on btrfs to exercise reflinks. Needs root (or the
# docker group) and a running dockerd.
set -euo pipefail
image=
base=python:3.12-slim
work=
while (( $# > 0 )); do
    case $1 in
        --image) image=$2; shift 2 ;;
        --base)  base=$2; shift 2 ;;
        -*)      echo "usage: $0 [--image IMAGE] [--base BASE] [WORK_FOLDER]" >&2; exit 2 ;;
        *)       work=$1; shift ;;
    esac
done
work=${work:-$(mktemp -d)}
repo=$(cd "$(dirname "$0")/../.." && pwd)
name=hopper-container-test
uid=1000

say() { printf '\n== %s\n' "$*"; }
fail() { printf 'FAIL: %s\n' "$*" >&2; docker logs "$name" 2>&1 | tail -20 >&2; exit 1; }
in_hopper() { docker exec "$name" hopper "$@"; }
job_field() {      # job_field JOB FIELD
    in_hopper job "$1" --json | python3 -c "import json, sys; print(json.load(sys.stdin)['$2'])"
}
wait_for() {       # wait_for SECONDS COMMAND...
    local deadline=$((SECONDS + $1))
    shift
    until "$@" >/dev/null 2>&1; do
        if (( SECONDS > deadline )); then
            return 1
        fi
        sleep 1
    done
}
job_is() { [[ $(job_field "$1" state) == "$2" ]]; }
cleanup() { docker rm -f "$name" >/dev/null 2>&1 || true; }
trap cleanup EXIT

if [[ -z $image ]]; then
    image=hopper:container-test
    say "building $image on $base"
    context=$(mktemp -d)
    cp -r "$repo/hopper" "$repo/scripts" "$context/"
    cp "$(command -v docker)" "$context/docker"
    docker build -q -t "$image" --build-arg BASE="$base" -f "$repo/tests/container/Dockerfile" "$context"
    rm -rf "$context"
else
    say "testing $image"
fi
docker image inspect "$base" > /dev/null 2>&1 || docker pull -q "$base"

say "the library: copy and rename are move"
checked=$(docker run --rm --entrypoint /usr/share/hopper/scripts/process/copy "$image" --check '*.mkv')
[[ $checked == "copy: {parent}/{name} *.mkv" ]] || fail "copy in the image says: $checked"

say "folders in $work"
rm -rf "$work"
mkdir -p "$work/share/_download" "$work/module"
# The module: hopper-archive, its process.sh renamed archive.sh behind one
# that can misbehave first.
cp -r "$repo/examples/modules/hopper-archive/." "$work/module/"
mv "$work/module/process.sh" "$work/module/archive.sh"
cat > "$work/module/process.sh" <<'SCRIPT'
#!/bin/bash
# leak: leave a container running; slow: take a while; then archive
set -euo pipefail
if [[ -e $1/leak ]]; then
    docker run -d --label "$HOPPER_LABEL" "$ARCHIVE_IMAGE" sleep 300 > /dev/null
fi
if [[ -e $1/slow ]]; then
    sleep 20
fi
exec "$(dirname "$0")/archive.sh" "$@"
SCRIPT
chmod +x "$work/module/process.sh"
chown -R "$uid:$uid" "$work/share"
# The data folder isn't there: hopper makes it, and it's the user's.

docker run -d --name "$name" --init -e PUID="$uid" -e PGID="$uid" \
    -e HOPPER_NAME=test -e HOPPER_INPUT="$work/share/_download" -e HOPPER_POSTPROCESS=none \
    -e HOPPER_QUIET_SECONDS=3 -e HOPPER_SCAN_SECONDS=1 -e ARCHIVE_IMAGE="$base" \
    -v /var/run/docker.sock:/var/run/docker.sock \
    -v "$work/share:$work/share" \
    -v "$work/module:/process:ro" \
    -v "$work/data:/data" \
    "$image" > /dev/null
wait_for 20 in_hopper health || fail "the manager never became healthy"

say "0. links, and the user it runs as"
[[ $(docker exec "$name" readlink /input) == "$work/share/_download" ]] || fail "no /input link"
[[ $(docker exec "$name" readlink /workspace) == "$work/share/.hopper/test" ]] \
    || fail "no /workspace link"
[[ $(stat -c %u "$work/data") == "$uid" && $(stat -c %u "$work/data/hopper.db") == "$uid" ]] \
    || fail "the data folder isn't the user's"
owner=$(docker exec "$name" python3 -c '
import os
for pid in os.listdir("/proc"):
    if not pid.isdigit() or pid == "1":            # 1 is docker-init, root
        continue
    try:
        cmd = open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")
        status = open(f"/proc/{pid}/status").read().splitlines()
    except OSError:
        continue
    if b"run" in cmd and any(c.endswith(b"hopper") for c in cmd):
        print(next(line.split()[1] for line in status if line.startswith("Uid:")))
        break
')
[[ $owner == "$uid" ]] || fail "the manager runs as ${owner:-?}, not $uid"
id=$(in_hopper status --json | python3 -c "import json, sys; print(json.load(sys.stdin)['id'])")

say "1. hopper check"
in_hopper check || fail "hopper check found a problem"
in_hopper check | grep -q "mounted at its own path" || fail "check didn't confirm the mount"

say "2. a job with a real tool container"
mkdir -p "$work/share/_download/photos"
echo one > "$work/share/_download/photos/1.jpg"
echo two > "$work/share/_download/notes.txt"
chown -R "$uid:$uid" "$work/share/_download"
wait_for 60 job_is test-0001 "done" || fail "test-0001 didn't finish"
ls "$work/share/processed"
[[ -f $work/share/processed/photos.tar.gz && -f $work/share/processed/notes.txt.tar.gz ]] \
    || fail "the archives aren't in processed"
tar -tzf "$work/share/processed/photos.tar.gz" | grep -q photos/1.jpg || fail "bad archive"
[[ $(stat -c %u "$work/share/processed/photos.tar.gz") == "$uid" ]] \
    || fail "the tool container's file isn't owned by the hopper user"

say "3. a leaked container is removed by its label"
echo x > "$work/share/_download/leak"
chown "$uid:$uid" "$work/share/_download/leak"
wait_for 60 job_is test-0002 "done" || fail "test-0002 didn't finish"
left=$(docker ps -q --filter "label=hopper.job=$id/test-0002")
[[ -z $left ]] || fail "container $left is still running"

say "4. docker stop mid-job, then start"
echo x > "$work/share/_download/slow"
echo three > "$work/share/_download/3.txt"
chown "$uid:$uid" "$work/share/_download/slow" "$work/share/_download/3.txt"
wait_for 60 job_is test-0003 running || fail "test-0003 didn't start"
docker stop -t 30 "$name" > /dev/null
docker start "$name" > /dev/null
wait_for 90 job_is test-0003 "done" || fail "test-0003 didn't finish after the restart"
[[ $(job_field test-0003 attempt) == 1 ]] || fail "the clean stop counted as an attempt"
[[ -f $work/share/processed/3.txt.tar.gz ]] || fail "test-0003's archive is missing"

say "history"
in_hopper history --limit 30
say "all good"
