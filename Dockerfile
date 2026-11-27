# hopper: one image for every hopper (a hopper is one container watching one folder).
#
#   docker build -t hopper:latest .
#
# Inside: the hopper command, Python's standard library (hopper needs
# nothing else), bash and curl for scripts, git for HOPPER_PROCESS_REPO
# (a module cloned from Gitea), the docker CLI (no daemon) so
# modules can run tool containers through the NAS's own Docker, and the
# library at /usr/share/hopper/scripts: process/ (move, which is also copy
# and rename) and postprocess/ (gotify, jellyfin, webhook). Modules aren't in
# the image: a hopper's module, a folder with a process.sh, is mounted at
# /process (the examples in examples/modules, a clone of a module's repo, or
# a copy of template/), or cloned by hopper itself (HOPPER_PROCESS_REPO).
#
# The container starts as root: `hopper run` makes /input, /output,
# /unprocessed and /workspace, takes over its data folder, then runs as
# PUID:PGID with the Docker socket's group (see hopper/user.py).
FROM python:3.12-slim

# The docker CLI talks to the NAS's Docker through the mounted socket and
# negotiates the API version down to it. DSM's Container Manager runs an
# older Docker, so keep this from running far ahead of it. Any version at
# https://download.docker.com/linux/static/stable/ will do.
ARG DOCKER_VERSION=27.5.1

RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      bash ca-certificates coreutils curl findutils git tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && curl -fsSL "https://download.docker.com/linux/static/stable/$(uname -m)/docker-${DOCKER_VERSION}.tgz" \
    | tar -xz --strip-components=1 -C /usr/local/bin docker/docker \
 && docker --version

WORKDIR /src
COPY pyproject.toml README.md ./
COPY hopper ./hopper
RUN pip install --no-cache-dir . && rm -rf /src

COPY scripts /usr/share/hopper/scripts
RUN chmod -R a+rX /usr/share/hopper \
 && find /usr/share/hopper -name '*.sh' -o -name '*.py' | xargs chmod a+x

WORKDIR /
ENV PYTHONUNBUFFERED=1

# Healthy while the manager's loop keeps going (see `hopper health`).
HEALTHCHECK --interval=1m --timeout=15s --start-period=1m CMD ["hopper", "health"]

ENTRYPOINT ["hopper"]
CMD ["run"]
