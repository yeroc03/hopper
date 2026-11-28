"""hopper's web UI: one per group, in an image of its own (``hopper-web``).

It reads through ``hopper.view`` and ``hopper.group`` and asks through
``hopper.inbox``, exactly as the CLI does, and nothing else: no Docker socket,
no shares, no database writes. ``server`` is a small HTTP server from the
standard library: a JSON API and the page in ``static/`` (plain HTML, CSS and
JavaScript, no build step). ``cli`` is the ``hopper-web`` command: it becomes
PUID:PGID, then serves.

The image is built from the same package as a hopper's, so the two always
agree on the database and the requests; when they run different versions,
``hopper.group`` and ``hopper.inbox`` say so rather than guess.
"""
