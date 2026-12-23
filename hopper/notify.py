"""Notify: every message a hopper sends goes out here, whoever sends it.

A hopper's messages go to ``APPRISE_URLS``, in the container's environment.
It holds one or more Apprise URLs, written exactly as Apprise's documentation
gives them for each service (``gotify://HOST/TOKEN``, ``discord://ID/TOKEN``,
``mailtos://...``; https://appriseit.com/services/), separated by spaces or
commas. Two things can send a message elsewhere:

- ``APPRISE_URGENT_URLS``, when it's set, takes every failure instead
  (``gotify://HOST/TOKEN?priority=high``): the same places at a higher
  priority, or others. Unset, failures go to ``APPRISE_URLS`` like the rest.
- A sender can name another variable for its message (``hopper notify
  --urls EMAIL_URLS``, the notify step's ``--urls``). Always a variable's
  name, never the URLs: a step's arguments are kept and shown.

Everything that sends a message goes through ``send``, so those rules hold
for everyone:

- hopper's own alerts (``alerts``), in the manager;
- ``hopper notify TITLE [BODY]``, the command, which is how scripts send:
  the library's ``notify`` postprocess step, a processor's ``notify`` (from
  ``_simulate.sh``), a script of yours, or you, to try it.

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
URGENT = "APPRISE_URGENT_URLS"     # where failures go instead, when it's set
URGENT_TYPES = ("failure",)        # the messages that are urgent
STORAGE = "APPRISE_STORAGE_PATH"   # set it to let Apprise keep its cache there
APPRISE = "apprise"
TYPES = ("info", "success", "warning", "failure")
TIMEOUT = 30                       # seconds for one message, every place together

# Where a URL starts, the way Apprise finds them in APPRISE_URLS: a scheme
# that isn't the end of a longer word, then ://
_URL_START = re.compile(r"(?<![A-Za-z0-9])([A-Za-z0-9]+)://")
_URL_SHOWN = re.compile(r"(?<![A-Za-z0-9])([A-Za-z0-9]+)://\S*")
_LOG_LINE = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+ - ([A-Z]+) - (.*)$")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass
class Result:
    sent: bool                 # every place took the message
    configured: bool           # the variable it goes to (APPRISE_URLS ...) is set
    message: str               # one line for a log: where it went, or why it didn't
    places: List[str] = field(default_factory=list)   # the schemes, in order


def urls(env: Optional[Mapping[str, str]] = None, variable: str = URLS) -> str:
    """The URLs in a variable (APPRISE_URLS unless another is named), or ""."""
    env = os.environ if env is None else env
    return (env.get(variable) or "").strip()


def variable_for(kind: str, to: Optional[str] = None,
                 env: Optional[Mapping[str, str]] = None) -> str:
    """The variable a message goes to: the one its sender named; else, for a failure,
    APPRISE_URGENT_URLS when that's set; else APPRISE_URLS."""
    if to:
        return to
    if kind in URGENT_TYPES and urls(env, URGENT):
        return URGENT
    return URLS


def check_variable(name: str) -> None:
    """Refuse what can't be the name of a variable holding Apprise URLs. The URLs
    themselves are refused too: written as a step's argument, they'd be kept in the
    hopper's database and shown by the web UI."""
    if "://" in name:
        raise ValueError("--urls takes the name of a variable holding Apprise URLs, not "
                         "URLs (they'd be shown with the step): put them in .env as, say, "
                         "EMAIL_URLS, and write --urls EMAIL_URLS")
    if not _NAME.fullmatch(name):
        raise ValueError(f"--urls takes a variable's name (letters, digits and _), not {name!r}")
    if name.startswith("HOPPER_"):
        raise ValueError(f"{name} is one of hopper's own settings, which are shown: name a "
                         "variable of your own for the URLs")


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
         env: Optional[Mapping[str, str]] = None, timeout: float = TIMEOUT,
         to: Optional[str] = None) -> Result:
    """Send one message to every place in APPRISE_URLS: a failure to
    APPRISE_URGENT_URLS instead when it's set, and any message to the variable named
    in to, when there is one.

    title is prefixed with "hopper NAME: " (NAME defaults to HOPPER_NAME); with
    no title the message's title is just "hopper NAME". kind is one of TYPES:
    services that show it (a color, an icon) do. Never raises for a message
    that can't be sent: the Result says what happened.
    """
    if kind not in TYPES:
        raise ValueError(f"the type of a message is one of {', '.join(TYPES)}, not {kind!r}")
    if to is not None:
        check_variable(to)
    if not body:
        title, body = "", title
    if not body:
        raise ValueError("a message needs something to say")
    env = dict(os.environ if env is None else env)
    variable = variable_for(kind, to, env)
    value = urls(env, variable)
    if not value:
        return Result(False, False, f"{variable} isn't set, so nothing was sent")
    env[URLS] = value                  # Apprise reads its URLs from APPRISE_URLS
    places = schemes(value)
    where = ", ".join(places) or "?"
    if variable != URLS:
        where += f" ({variable})"
    program = shutil.which(APPRISE, path=env.get("PATH"))
    if program is None:
        return Result(False, True, f"{variable} is set, but the {APPRISE} command isn't "
                      "installed in this container", places)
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
