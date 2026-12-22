# A test image: hopper as the real Dockerfile makes it, on any
# base with python3 (3.13+), bash, tar and gzip, with the docker CLI copied in
# rather than downloaded (for machines that can't reach download.docker.com),
# and the package put on PYTHONPATH rather than installed with pip. Built by
# run.sh; not for use on the NAS.
ARG BASE=python:3.13-slim-trixie

FROM ${BASE} AS base
COPY hopper /opt/hopper/hopper
RUN printf '#!/bin/sh\nexec python3 -m hopper "$@"\n' > /usr/local/bin/hopper \
 && chmod a+rx /usr/local/bin/hopper \
 && python3 -m compileall -q /opt/hopper \
 && chmod -R a+rX /opt/hopper
ENV PYTHONPATH=/opt/hopper PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

FROM base AS hopper
COPY docker /usr/local/bin/docker
COPY library /usr/share/hopper
RUN chmod a+rx /usr/local/bin/docker && chmod -R a+rX /usr/share/hopper \
 && chmod a+x /usr/share/hopper/processors/*/process /usr/share/hopper/postprocessors/*/postprocess
ENTRYPOINT ["hopper"]
CMD ["run"]
