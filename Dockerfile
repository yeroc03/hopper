# hopper's image:
#
#   docker build -t hopper:latest .
#
# A stack's web UI is an image of its own, hopper-stack, from its own repository
# (github.com/yeroc03/hopper-stack). It reads the hoppers' databases and asks them
# for things through files, so updating it never restarts a hopper.
#
#   hopper      the `hopper` command, git (code from repositories), the docker
#               CLI (no daemon: processors run tool containers through the NAS's
#               own Docker), Apprise (hopper notify: every message, to
#               APPRISE_URLS), bash and curl for scripts, and hopper's own code,
#               the library, at /usr/share/hopper: processors/move (also copy,
#               cp, mv, rename and none) and postprocessors/notify. Other processors and postprocessors aren't in the
#               image: hopper clones them, or runs a folder you mount, as
#               HOPPER_PROCESS and HOPPER_POSTPROCESS say. It starts as root:
#               `hopper run` makes its links, takes over its data folder, then
#               runs as PUID:PGID with the Docker socket's group (hopper/user.py).

# The Debian release is named so a base update can't change it underneath.
ARG PYTHON_IMAGE=python:3.13-slim-trixie

# -- Python and the package -------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY hopper ./hopper
RUN pip install --no-cache-dir . && rm -rf /src
WORKDIR /
LABEL org.opencontainers.image.source="https://github.com/yeroc03/hopper" \
      org.opencontainers.image.licenses="MIT"

# -- a hopper -----------------------------------------------------------------------------------
FROM base AS hopper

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

# Apprise sends every message a hopper sends (hopper notify, docs/notifications.md).
# It's a tool in the image, like git and the docker CLI, not a dependency of the
# package: in a venv of its own, so hopper's Python stays the standard library alone
# and an Apprise update can't touch it. Pin the version you've tried.
ARG APPRISE_VERSION=2.3.0
RUN python -m venv /opt/apprise \
 && /opt/apprise/bin/pip install --no-cache-dir "apprise==${APPRISE_VERSION}" \
 && ln -s /opt/apprise/bin/apprise /usr/local/bin/apprise \
 && apprise --version | head -n 1

COPY library /usr/share/hopper
RUN chmod -R a+rX /usr/share/hopper \
 && chmod a+x /usr/share/hopper/processors/*/process /usr/share/hopper/postprocessors/*/postprocess

LABEL org.opencontainers.image.title="hopper" \
      org.opencontainers.image.description="a container that watches one folder and runs each batch through a processor"

# Healthy while the manager's loop keeps going (see `hopper health`).
HEALTHCHECK --interval=1m --timeout=15s --start-period=1m CMD ["hopper", "health"]

ENTRYPOINT ["hopper"]
CMD ["run"]
