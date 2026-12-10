"""Notify: every message a hopper sends goes out here, whoever sends it.

A hopper's messages have one destination: ``APPRISE_URLS``, in the
container's environment. It holds one or more Apprise URLs, written exactly
as Apprise's documentation gives them for each service (``gotify://HOST/TOKEN``,
``discord://ID/TOKEN``, ``mailtos://...``; https://appriseit.com/services/),
separated by spaces or commas. Everything that sends a message goes through
``send``, so everything goes to the same place:

- hopper's own alerts (``alerts``), in the manager;
- ``hopper notify TITLE [BODY]``, the command, which is how scripts send:
  the library's ``notify`` postprocess step, a processor's ``notify`` (from
  ``_hopper.sh``), a script of yours, or you, to try it.

Apprise does the sending. It's in the image, in its own venv, and hopper
runs it as the ``apprise`` command rather than importing it, so hopper's
package stays the standard library alone. The URLs reach it in its
environment (``APPRISE_URLS`` is Apprise's own variable), never on its
command line.

URLs hold tokens and passwords, so nothing hopper prints, logs or records
shows more of them than their schemes ("sent to gotify, discord"), and
what Apprise says when something goes wrong is masked the same way before
hopper repeats it.

Without ``APPRISE_URLS`` nothing is sent and ``send`` says so. That isn't an
error: a hopper works without notifications, and its alerts still go to its
log and its history.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import List, Mapping, Optional, Set
from urllib.parse import parse_qsl, urlsplit

URLS = "APPRISE_URLS"              # where messages go: Apprise's own variable
STORAGE = "APPRISE_STORAGE_PATH"   # set it to let Apprise keep its cache there
APPRISE = "apprise"
TYPES = ("info", "success", "warning", "failure")
TIMEOUT = 30                       # seconds for one message, every place together

# Where a URL starts, the way Apprise finds them in APPRISE_URLS: a scheme
# that isn't the end of a longer word, then ://
_URL_START = re.compile(r"(?<![A-Za-z0-9])([A-Za-z0-9]+)://")
_URL_SHOWN = re.compile(r"(?<![A-Za-z0-9])([A-Za-z0-9]+)://\S*")
_LOG_LINE = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+ - ([A-Z]+) - (.*)$")


@dataclass
class Result:
    sent: bool                 # every place took the message
    configured: bool           # APPRISE_URLS is set
    message: str               # one line for a log: where it went, or why it didn't
    places: List[str] = field(default_factory=list)   # the schemes, in order


def urls(env: Optional[Mapping[str, str]] = None) -> str:
    env = os.environ if env is None else env
    return (env.get(URLS) or "").strip()


def schemes(value: str) -> List[str]:
    """Each URL's scheme, in order: what may be shown of APPRISE_URLS."""
    return [m.group(1).lower() for m in _URL_START.finditer(value)]


def split(value: str) -> List[str]:
    """The URLs in APPRISE_URLS, one by one, as Apprise splits them."""
    starts = [m.start() for m in _URL_START.finditer(value)]
    return [value[a:b].strip(" \t\r\n,;") for a, b in zip(starts, starts[1:] + [len(value)])]


def mask(text: str, value: str) -> str:
    """text with every URL shown only as its scheme, and every part of the URLs in
    value that may be secret (users, passwords, paths, query values, hosts that
    aren't host names) replaced by ..."""
    text = _URL_SHOWN.sub(lambda m: m.group(1) + "://…", text)
    for secret in sorted(_secrets(value), key=len, reverse=True):
        text = text.replace(secret, "…")
    return text


def _secrets(value: str) -> Set[str]:
    """The parts of each URL that may be secret. A host name (one with a dot) isn't:
    it says where a message was going. Every other part may be: Telegram's "host" is
    its bot's token, Pushover's is a user key, a Discord URL is two tokens."""
    found: Set[str] = set()
    for url in split(value):
        try:
            parts = urlsplit(url)
        except ValueError:                 # not even URL-shaped: hide all of it
            found.add(url[url.find("://") + 3:])
            continue
        userinfo, _, hostport = parts.netloc.rpartition("@")
        host, _, port = hostport.partition(":")
        pieces = userinfo.split(":") + [port] + parts.path.split("/")
        pieces += [v for _, v in parse_qsl(parts.query, keep_blank_values=True)]
        if "." not in host and host != "localhost":
            pieces.append(host)
        found.update(p for p in pieces if len(p) >= 4)
    return found


def title_for(name: Optional[str], title: str) -> str:
    """hopper movies: TITLE, or just hopper movies."""
    who = f"hopper {name}" if name else "hopper"
    return f"{who}: {title}" if title else who


def send(title: str, body: str, kind: str = "info", name: Optional[str] = None,
         env: Optional[Mapping[str, str]] = None, timeout: float = TIMEOUT) -> Result:
    """Send one message to every place in APPRISE_URLS.

    title is prefixed with "hopper NAME: " (NAME defaults to HOPPER_NAME); with
    no title the message's title is just "hopper NAME". kind is one of TYPES:
    services that show it (a color, an icon) do. Never raises for a message
    that can't be sent: the Result says what happened.
    """
    if kind not in TYPES:
        raise ValueError(f"the type of a message is one of {', '.join(TYPES)}, not {kind!r}")
    if not body:
        title, body = "", title
    if not body:
        raise ValueError("a message needs something to say")
    env = dict(os.environ if env is None else env)
    value = urls(env)
    if not value:
        return Result(False, False, f"{URLS} isn't set, so nothing was sent")
    places = schemes(value)
    where = ", ".join(places) or "?"
    program = shutil.which(APPRISE, path=env.get("PATH"))
    if program is None:
        return Result(False, True, f"{URLS} is set, but the {APPRISE} command isn't installed "
                      "in this container", places)
    argv = [program, "-v", "--notification-type", kind,
            "--title", title_for(name or env.get("HOPPER_NAME"), title), "--body", body]
    if not env.get(STORAGE):
        argv += ["--storage-mode", "memory"]   # nothing kept between messages
    try:
        done = subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return Result(False, True, f"{APPRISE} didn't finish within {timeout:g} seconds "
                      f"({where})", places)
    except OSError as exc:
        return Result(False, True, f"couldn't run {APPRISE}: {exc.strerror}", places)
    said, errors = explain(done.stderr + "\n" + done.stdout, value)
    # Apprise skips a URL it can't read with an error, and still exits 0 if the
    # others worked: that's not every place either.
    if done.returncode == 0 and not errors:
        return Result(True, True, f"sent to {where}", places)
    why = "; ".join(said[-3:]) or f"{APPRISE} exited with {done.returncode}"
    return Result(False, True, f"not sent to every place ({where}): {why}", places)


def explain(output: str, value: str):
    """What Apprise printed, a line each, without its timestamps and masked; and
    whether any of it was an error."""
    lines: List[str] = []
    errors = False
    for raw in output.splitlines():
        found = _LOG_LINE.match(raw.strip())
        if found:
            level, text = found.groups()
            errors = errors or level in ("ERROR", "CRITICAL")
        else:
            text = raw.strip()
        if text and not text.startswith("Try 'apprise"):
            lines.append(mask(text, value))
    return lines, errors
