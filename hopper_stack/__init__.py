"""hopper's web UI: one per group, in an image of its own (``hopper-web``).

It reads through ``hopper.view`` (and ``group``, here, built on it) and asks through
``hopper.inbox``, exactly as the CLI does, and nothing else of hopper but its spec and
``hopper.user``: no Docker socket, no shares, no database writes (tests/test_web.py,
``BoundaryTests``). It's on its way to a repository of its own, hopper-stack. ``server`` is a small HTTP server from the
standard library: a JSON API and the page in ``static/`` (plain HTML, CSS and
JavaScript, no build step). ``cli`` is the ``hopper-web`` command: it becomes
PUID:PGID, then serves.

The image is built from the same package as a hopper's, so the two always
agree on the database and the requests; when they run different versions,
``group`` and ``hopper.inbox`` say so rather than guess.
"""

__version__ = "0.1.0"
