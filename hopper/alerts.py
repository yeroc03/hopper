"""Alerts: hopper's own warnings about itself, sent where all its messages go.

These are about the hopper, not about jobs: no script to run, a folder that
can't be read, another hopper holding the lock, real copies being made
because reflinks don't work. What happened to a job's files is for the
postprocess steps to report (the library's notify step does).

Each alert has a key, and is sent once while its condition lasts: ``clear``
the key when the condition ends, and the next occurrence is sent again.
Every alert goes to the log and the history first, so nothing depends on a
message getting through.

They're sent with ``notify.send``, to the places in APPRISE_URLS, the same as
the notify step and a processor's messages, titled "hopper NAME: what happened".
Without APPRISE_URLS, alerts are only logged.
"""
from __future__ import annotations

import logging
import os
from typing import Callable, Mapping, Optional, Set

from . import notify

log = logging.getLogger("hopper")


class Alerts:
    def __init__(self, instance: str, env: Optional[Mapping[str, str]] = None,
                 history: Optional[Callable[[str, str], None]] = None,
                 send: Optional[Callable[[str, str, str], bool]] = None):
        self.instance = instance
        self.env = os.environ if env is None else env
        self.history = history or (lambda title, message: None)
        self.send = send or self._notify
        self.active: Set[str] = set()

    def raise_(self, key: str, title: str, message: str, kind: str = "warning") -> None:
        """Send an alert, unless the one with this key is already out. title says what
        happened ("no process script"), without the hopper's name: the message adds it.
        kind is a notify type: warning, or failure, or info for news that's no problem."""
        if key in self.active:
            return
        self.active.add(key)
        log.warning("%s: %s: %s", self.instance, title, message)
        self.history(title, message)
        self.send(title, message, kind)

    def clear(self, key: str) -> None:
        self.active.discard(key)

    def _notify(self, title: str, message: str, kind: str) -> bool:
        result = notify.send(title, message, kind, name=self.instance, env=self.env)
        if result.configured and not result.sent:
            log.warning("%s: couldn't send the alert: %s", self.instance, result.message)
        return result.sent
