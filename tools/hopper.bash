# hopper.bash: the hopper command from the NAS's own shell.
#
# Source it from your ~/.profile:   source /volume1/docker/hopper/repo/tools/hopper.bash
# Then:                             hopper movies status
#                                   hopper tv log tv-0003
#                                   hopper music dry-run --wait
#                                   hopper media-movies status
#
# NAME is the hopper's name (movies), or its stack's and its own (media-movies) when two
# stacks have a hopper of that name; its container is hopper-NAME or hopper-STACK-NAME.
# docker exec runs as root, and hopper becomes PUID:PGID before doing anything.
hopper() {
    local name=${1:?usage: hopper NAME COMMAND...}
    shift
    local container
    container=$(sudo docker ps --format '{{.Names}}' | grep -x -m 1 -e "hopper-$name" -e "hopper-.*-$name") || {
        echo "hopper: no running container is hopper $name" >&2
        return 1
    }
    local tty=()
    if [[ -t 0 && -t 1 ]]; then
        tty=(-t)
    fi
    sudo docker exec -i "${tty[@]}" "$container" hopper "$@"
}
