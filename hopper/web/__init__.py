"""hopper's web UI: one per group, in the same image (``hopper web``).

It reads through ``hopper.view`` and ``hopper.group`` and asks through
``hopper.inbox``, exactly as the CLI does, and nothing else: no Docker socket,
no shares, no database writes. ``server`` is a small HTTP server from the
standard library: a JSON API and the page in ``static/`` (plain HTML, CSS and
JavaScript, no build step).
"""
