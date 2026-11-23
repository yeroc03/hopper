# A test image: hopper as the real image has it, on any base with
# python3 (3.11+), bash, tar and gzip, with the docker CLI copied in rather
# than downloaded (for machines that can't reach download.docker.com).
# Built by run.sh; not for use on the NAS.
ARG BASE=python:3.12-slim
FROM ${BASE}
COPY docker /usr/local/bin/docker
COPY hopper /opt/hopper/hopper
COPY scripts /usr/share/hopper/scripts
COPY examples /usr/share/hopper/examples
RUN printf '#!/bin/sh\nexec python3 -m hopper "$@"\n' > /usr/local/bin/hopper \
 && chmod a+rx /usr/local/bin/hopper /usr/local/bin/docker \
 && chmod -R a+rX /opt/hopper /usr/share/hopper
ENV PYTHONPATH=/opt/hopper PYTHONUNBUFFERED=1
ENTRYPOINT ["hopper"]
CMD ["run"]
