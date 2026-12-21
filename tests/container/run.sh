#!/bin/bash
# run.sh: hopper and its web UI in real containers, against a real Docker daemon.
#
#   sudo tests/container/run.sh [--image IMAGE --web-image IMAGE] [--base BASE] [WORK_FOLDER]
#
#   --image IMAGE      test this hopper image, and
#   --web-image IMAGE  this web UI image, e.g. both built from the Dockerfile
#                      (`docker build --target hopper -t hopper:test .`, and
#                      `--target web -t hopper-web:test`)
#   --base BASE        the image the tool containers run (it needs tar and gzip;
#                      default python:3.13-slim-trixie). Without --image, test
#                      images are built on it instead: BASE plus hopper (and,
#                      for the hopper, this machine's docker CLI), for machines
#                      that can't build the real Dockerfile, like the Claude
#                      workspace.
#
# hopper runs the way compose.yaml runs it: started as root with PUID and
# PGID, the share mounted at its own path, a processor's folder mounted at its
# own path and named in HOPPER_PROCESS, the Docker socket. Then:
#
#   0. it made its links (/process to the processor) and runs as PUID, with
#      the socket's group;
#   1. `hopper check` passes, including the same-path mount check;
#   2. a job runs an archiving processor (hopper-archive's pattern), whose tool
#      container is a real `docker run`, then its steps: a postprocessor's folder,
#      mounted like the processor's, and the image's own notify;
#   3. a container a script leaves running is removed by its job's label;
#   4. `docker stop` mid-job, then start: the job runs again from the start,
#      and the clean stop doesn't count as an attempt;
#   5. the web UI, from its own image and hardened as compose.yaml runs it
#      (read-only, every capability dropped but the two it needs to become
#      PUID): it runs as PUID, reads the hopper, and its request is answered;
#      it has no docker CLI, refuses to serve as root, and stops at once;
#   6. hopper notify, run as root by docker exec, becomes PUID and sends through
#      the image's Apprise to a listener in the container: title, body and type
#      arrive, and nothing it prints shows the URL's token. (Skipped for an
#      image without Apprise, like the test images built here.)
#
# WORK_FOLDER should be on btrfs to exercise reflinks. Needs root (or the
# docker group) and a running dockerd.
set -euo pipefail
image=
web_image=
base=python:3.13-slim-trixie
work=
usage="usage: $0 [--image IMAGE --web-image IMAGE] [--base BASE] [WORK_FOLDER]"
while (( $# > 0 )); do
    case $1 in
        --image)     image=$2; shift 2 ;;
        --web-image) web_image=$2; shift 2 ;;
        --base)      base=$2; shift 2 ;;
        -*)          echo "$usage" >&2; exit 2 ;;
        *)           work=$1; shift ;;
    esac
done
if [[ -n $image && -z $web_image || -z $image && -n $web_image ]]; then
    echo "give both --image and --web-image, or neither" >&2
    exit 2
fi
work=${work:-$(mktemp -d)}
repo=$(cd "$(dirname "$0")/../.." && pwd)
name=hopper-container-test
web=hopper-web-container-test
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
in_web() {         # in_web PYTHON [ARG...]: run python in the web UI's container
    docker exec "$web" python3 -c "$@"
}
web_get() {        # web_get PATH: GET it from the web UI, inside its container
    in_web "import sys, urllib.request
print(urllib.request.urlopen('http://127.0.0.1:8380' + sys.argv[1], timeout=5).read().decode())" "$1"
}
uid_of() {         # uid_of CONTAINER WORD: the uid of its process with WORD in its command line
    docker exec "$1" python3 -c '
import os, sys
for pid in os.listdir("/proc"):
    if not pid.isdigit():
        continue
    try:
        cmd = open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")
        status = open(f"/proc/{pid}/status").read().splitlines()
    except OSError:
        continue
    if cmd[0].endswith((b"docker-init", b"tini")) or b"-c" in cmd:   # init, or this probe
        continue
    if any(sys.argv[1].encode() in c for c in cmd):
        print(next(line.split()[1] for line in status if line.startswith("Uid:")))
        break
' "$2"
}
cleanup() { docker rm -f "$name" "$web" >/dev/null 2>&1 || true; }
trap cleanup EXIT

if [[ -z $image ]]; then
    image=hopper:container-test
    web_image=hopper-web:container-test
    say "building $image and $web_image on $base"
    context=$(mktemp -d)
    cp -r "$repo/hopper" "$repo/library" "$context/"
    cp "$(command -v docker)" "$context/docker"
    for target in hopper web; do
        tag=$image
        [[ $target == web ]] && tag=$web_image
        docker build -q -t "$tag" --target "$target" --build-arg BASE="$base" \
            -f "$repo/tests/container/Dockerfile" "$context"
    done
    rm -rf "$context"
else
    say "testing $image and $web_image"
fi
docker image inspect "$base" > /dev/null 2>&1 || docker pull -q "$base"

say "the library: hopper's own move"
checked=$(docker run --rm --entrypoint /usr/share/hopper/processors/move/process "$image" --check '*.mkv')
[[ $checked == "move: *.mkv -> {parent}/{name}" ]] || fail "move in the image says: $checked"

say "folders in $work"
rm -rf "$work"
mkdir -p "$work/share/_download" "$work/archive" "$work/steps/count"
# The processor: each arrival packed into a .tar.gz by a tool container, as
# hopper-archive does, after misbehaving if asked: leak leaves a container
# running, slow takes a while.
cp "$repo/template/_hopper.sh" "$repo/template/test.sh" "$work/archive/"
cat > "$work/archive/process" <<'SCRIPT'
#!/bin/bash
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=/dev/null
source "$here/_hopper.sh" "$1" "$2"
if [[ -e $input/leak ]]; then
    docker run -d --label "$label" "$ARCHIVE_IMAGE" sleep 300 > /dev/null
fi
if [[ -e $input/slow ]]; then
    sleep 20
fi
inside=$(in_job "$input")
outside=$(in_job "$output")
cd "$input"
for entry in *; do
    [[ -e $entry ]] || continue
    docker run --rm --label "$label" --name "$container-archive" --user "$user" \
        -v "$job:/scratch/job" -w "$inside" "$ARCHIVE_IMAGE" tar -czf "$outside/$entry.tar.gz" "$entry"
    rm -rf -- "$entry"
done
SCRIPT
chmod +x "$work/archive/process"
# The postprocessor: a folder with a postprocess, which uses a file beside it. (It
# runs in the data folder, and a step may write nowhere in the share.)
echo "finished" > "$work/steps/count/word"
cat > "$work/steps/count/postprocess" <<'SCRIPT'
#!/bin/bash
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
echo "$HOPPER_JOB $(cat "$here/word"): $(grep -c '^extra' "$3") placed" >> counted.txt
SCRIPT
chmod +x "$work/steps/count/postprocess"
chown -R "$uid:$uid" "$work/share"
# The data folder isn't there: hopper makes it, and it's the user's.

docker run -d --name "$name" --init -e PUID="$uid" -e PGID="$uid" \
    -e HOPPER_NAME=test -e HOPPER_INPUT="$work/share/_download" -e HOPPER_PROCESS="$work/archive" \
    -e HOPPER_POSTPROCESS="$work/steps/count; notify" \
    -e HOPPER_QUIET_SECONDS=3 -e HOPPER_SCAN_SECONDS=1 -e ARCHIVE_IMAGE="$base" \
    -v /var/run/docker.sock:/var/run/docker.sock \
    -v "$work/share:$work/share" \
    -v "$work/archive:$work/archive:ro" \
    -v "$work/steps/count:$work/steps/count:ro" \
    -v "$work/data:/data" \
    "$image" > /dev/null
wait_for 20 in_hopper health || fail "the manager never became healthy"

say "0. links, and the user it runs as"
[[ $(docker exec "$name" readlink /input) == "$work/share/_download" ]] || fail "no /input link"
[[ $(docker exec "$name" readlink /workspace) == "$work/share/.hopper/test" ]] \
    || fail "no /workspace link"
[[ $(docker exec "$name" readlink -f /process) == "$work/archive" ]] || fail "/process isn't the processor"
[[ $(stat -c %u "$work/data") == "$uid" && $(stat -c %u "$work/data/hopper.db") == "$uid" ]] \
    || fail "the data folder isn't the user's"
owner=$(uid_of "$name" hopper)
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
[[ $(cat "$work/data/counted.txt") == "test-0001 finished: 2 placed" ]] \
    || fail "the count step said: $(cat "$work/data/counted.txt")"
in_hopper job test-0001 --json | python3 -c '
import json, sys
steps = [(r["script"], r["exit_code"]) for r in json.load(sys.stdin)["post_runs"]]
assert [code for _, code in steps] == [0, 0], steps' || fail "a step of test-0001 failed"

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

say "5. the web UI, from its own image"
docker run --rm --entrypoint sh "$web_image" -c 'command -v docker || command -v git || command -v apprise' > /dev/null 2>&1 \
    && fail "the web UI's image has docker, git or apprise in it"
refusal=$(docker run --rm -v "$work:/hoppers:ro" "$web_image" 2>&1) && fail "it served as root"
[[ $refusal == *"won't serve as root"* ]] || fail "without PUID it said: $refusal"
docker run -d --name "$web" -e PUID="$uid" -e PGID="$uid" \
    --read-only --tmpfs /tmp --cap-drop ALL --cap-add SETUID --cap-add SETGID \
    --security-opt no-new-privileges:true \
    -v "$work:/hoppers" "$web_image" > /dev/null
wait_for 30 docker exec "$web" hopper-web --health || fail "the web UI never became healthy"
[[ $(uid_of "$web" hopper) == "$uid" ]] || fail "the web UI doesn't run as $uid"
board=$(web_get /api/board)
python3 -c 'import json, sys; b = json.loads(sys.argv[1]); assert list(b["hoppers"]) == ["test"], b["hoppers"]; assert not b["problems"], b["problems"]' "$board" \
    || fail "the board doesn't show the hopper: $board"
answer=$(in_web "import json, urllib.request
req = urllib.request.Request('http://127.0.0.1:8380/api/hoppers/test/requests', method='POST',
    data=json.dumps({'action': 'pause'}).encode(), headers={'X-Hopper': 'web'})
print(json.load(urllib.request.urlopen(req, timeout=20))['ok'])")
[[ $answer == True ]] || fail "the hopper didn't carry out the web UI's request: $answer"
[[ $(in_hopper status --json | python3 -c "import json, sys; print(json.load(sys.stdin)['paused'])") == True ]] \
    || fail "the hopper isn't paused"
in_hopper resume > /dev/null
started=$SECONDS
docker stop -t 20 "$web" > /dev/null
(( SECONDS - started < 10 )) || fail "the web UI took $((SECONDS - started)) seconds to stop"
[[ $(docker inspect -f '{{.State.ExitCode}}' "$web") == 0 ]] || fail "the web UI didn't stop cleanly"

say "6. hopper notify, through Apprise"
if docker exec "$name" sh -c 'command -v apprise' > /dev/null; then
    docker exec -d "$name" python3 -c '
import http.server, json
class Listener(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        with open("/tmp/notified.json", "w") as fh:
            json.dump({"path": self.path, **body}, fh)
        self.send_response(200)
        self.end_headers()
    def log_message(self, *args):
        pass
http.server.HTTPServer(("127.0.0.1", 8765), Listener).handle_request()'
    sleep 2
    said=$(docker exec -e APPRISE_URLS=json://127.0.0.1:8765/s3cr3t-t0ken "$name" \
        hopper notify --type warning "a test" "from the container test" 2>&1) \
        || fail "hopper notify failed: $said"
    [[ $said == "notify: sent to json" ]] || fail "hopper notify said: $said"
    got=$(docker exec "$name" cat /tmp/notified.json) || fail "nothing reached the listener"
    python3 -c 'import json, sys; m = json.loads(sys.argv[1]); assert m["path"] == "/s3cr3t-t0ken", m; assert m["title"] == "hopper test: a test", m; assert m["message"] == "from the container test", m; assert m["type"] == "warning", m' "$got" \
        || fail "the listener got: $got"
    said=$(docker exec -e APPRISE_URLS=json://127.0.0.1:1/s3cr3t-t0ken "$name" \
        hopper notify "nobody listens" 2>&1) && fail "a message nobody took counted as sent"
    [[ $said == *"not sent"* && $said != *s3cr3t* ]] || fail "a failed message said: $said"
else
    echo "skipped: $image has no apprise"
fi

say "history"
in_hopper history --limit 30
say "all good"
