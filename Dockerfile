# hopper's two images, from one package:
#
#   docker build --target hopper -t hopper:latest .       a hopper (the default target)
#   docker build --target web    -t hopper-web:latest .   a group's web UI
#
# Both hold the same Python package, so a hopper and the web UI built from one
# commit always agree on the database and on requests. They differ in what's
# around it:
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
#
#   web         the `hopper-web` command and nothing else: no docker CLI, no
#               git, no Apprise, no library, no shares. It's the part on the network, so
#               it's the small one. It starts as root only to become PUID:PGID,
#               and won't serve as root.
#
# Updating the web UI's image never restarts a hopper (a restart reruns the
# job it cut off).

# The Debian release is named so a base update can't change it underneath.
ARG PYTHON_IMAGE=python:3.13-slim-trixie

# -- what both have: Python and the package -------------------------------------------------
FROM ${PYTHON_IMAGE} AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY hopper ./hopper
COPY hopper_stack ./hopper_stack
RUN pip install --no-cache-dir . && rm -rf /src
WORKDIR /
LABEL org.opencontainers.image.source="https://github.com/yeroc03/hopper" \
      org.opencontainers.image.licenses="MIT"

# -- the web UI -------------------------------------------------------------------------------
FROM base AS web
LABEL org.opencontainers.image.title="hopper-web" \
      org.opencontainers.image.description="hopper's web UI: one page for a group of hoppers"
EXPOSE 8380
HEALTHCHECK --interval=1m --timeout=15s --start-period=20s CMD ["hopper-web", "--health"]
ENTRYPOINT ["hopper-web"]
CMD ["--root", "/hoppers"]

# -- a hopper (last: the default target) ------------------------------------------------------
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
