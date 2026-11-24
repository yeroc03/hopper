"""Docker: the two things hopper itself asks Docker, through the docker CLI.

Scripts start tool containers with ``--label "$HOPPER_LABEL"``. When a job is
stopped, times out, or was cut off by a restart, hopper finds the containers
still carrying that label and removes them. That label is its only handle on
them, since they run beside hopper rather than inside it.

hopper also asks Docker how its own container's folders are mounted, so
``hopper check`` can warn when a folder isn't mounted at its real path (a
tool container would then be handed a path that doesn't exist on the NAS).

Without a docker CLI or socket (tests, a machine without Docker) both answer
"nothing", quietly.
"""
from __future__ import annotations

import json
import shutil
import socket
import subprocess
from typing import Dict, List, Optional


def label(hopper_id: str, job_name: str) -> str:
    """The label a job's tool containers carry: hopper.job=3f9a2c1d/movies-0017.

    The id is the hopper's own, made on its first start and kept in its data
    folder, so two hoppers that happen to share a name can never remove each
    other's containers. The job's name is there for people (and Portainer).
    """
    return f"hopper.job={hopper_id}/{job_name}"


def available() -> bool:
    return shutil.which("docker") is not None


def _docker(*args: str, timeout: int = 60) -> Optional[subprocess.CompletedProcess]:
    if not available():
        return None
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None


def remove_labelled(container_label: str) -> List[str]:
    """Remove every container carrying the label. Returns their IDs."""
    found = _docker("ps", "-aq", "--filter", f"label={container_label}")
    if not found or found.returncode != 0:
        return []
    ids = found.stdout.split()
    if ids:
        _docker("rm", "-f", *ids)
    return ids


def own_mounts() -> Optional[Dict[str, str]]:
    """This container's mounts, destination -> source. None when it can't be asked."""
    result = _docker("inspect", socket.gethostname(), timeout=20)
    if not result or result.returncode != 0:
        return None
    try:
        info = json.loads(result.stdout)[0]
    except (ValueError, IndexError):
        return None
    return {m.get("Destination", ""): m.get("Source", "") for m in info.get("Mounts", [])}


def version() -> Optional[str]:
    result = _docker("version", "--format", "{{.Server.Version}}", timeout=20)
    if not result or result.returncode != 0:
        return None
    return result.stdout.strip() or None
