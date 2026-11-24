# hopper.bash: the hopper command from the NAS's own shell.
#
# Source it from your ~/.profile:   source /volume1/docker/hopper/repo/tools/hopper.bash
# Then:                             hopper movies status
#                                   hopper tv log tv-0003
#                                   hopper music dry-run --wait
#
# NAME is the hopper's name; its container is hopper-NAME. docker exec runs
# as root, and hopper becomes PUID:PGID before doing anything.
hopper() {
    local name=${1:?usage: hopper NAME COMMAND...}
    shift
    local tty=()
    if [[ -t 0 && -t 1 ]]; then
        tty=(-t)
    fi
    sudo docker exec -i "${tty[@]}" "hopper-$name" hopper "$@"
}
