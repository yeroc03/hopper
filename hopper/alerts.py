"""Alerts: hopper's own warnings about itself, sent to Gotify if it's set up.

These are about the hopper, not about jobs: no script to run, a folder that
can't be read, another hopper holding the lock, real copies being made
because reflinks don't work. What happened to a job's files is for the
postprocess scripts to report (the gotify script that ships with hopper does).

Each alert has a key, and is sent once while its condition lasts: ``clear``
the key when the condition ends, and the next occurrence is sent again.
Every alert also goes to the log and the history, so nothing depends on
Gotify being reachable.

Gotify is set with GOTIFY_URL and GOTIFY_TOKEN in the environment (the
same variables the gotify postprocess script reads). Without them, alerts
are only logged.
"""
from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from typing import Callable, Mapping, Optional, Set

log = logging.getLogger("hopper")


class Alerts:
    def __init__(self, instance: str, env: Optional[Mapping[str, str]] = None,
                 history: Optional[Callable[[str, str], None]] = None,
                 send: Optional[Callable[[str, str, int], bool]] = None):
        env = os.environ if env is None else env
        self.instance = instance
        self.url = (env.get("GOTIFY_URL") or "").rstrip("/")
        self.token = env.get("GOTIFY_TOKEN") or ""
        self.history = history or (lambda title, message: None)
        self.send = send or self._gotify
        self.active: Set[str] = set()

    def raise_(self, key: str, title: str, message: str, priority: int = 6) -> None:
        if key in self.active:
            return
        self.active.add(key)
        log.warning("%s: %s", title, message)
        self.history(title, message)
        self.send(f"hopper {self.instance}: {title}", message, priority)

    def clear(self, key: str) -> None:
        self.active.discard(key)

    def clear_prefix(self, prefix: str) -> None:
        self.active = {k for k in self.active if not k.startswith(prefix)}

    def _gotify(self, title: str, message: str, priority: int) -> bool:
        if not (self.url and self.token):
            return False
        body = json.dumps({"title": title, "message": message, "priority": priority}).encode()
        req = urllib.request.Request(f"{self.url}/message", data=body, method="POST",
                                     headers={"Content-Type": "application/json",
                                              "X-Gotify-Key": self.token})
        try:
            with urllib.request.urlopen(req, timeout=10):
                return True
        except (urllib.error.URLError, OSError) as exc:
            log.warning("couldn't send the alert to Gotify: %s", exc)
            return False
