#!/usr/bin/env python3
"""webhook: POST a JSON summary of a job to a URL.

A postprocess script in Python, to show any language works: hopper runs a
script with the interpreter on its #! line. The URL is this script's first
argument, or WEBHOOK_URL. The body:

    {"instance": "movies", "pipeline": "movies", "job": "job-0017",
     "result": "ok", "reason": null,
     "counts": {"processed": 2, "trashed": 1},
     "changes": [{"status": "processed", "from": "...", "to": "..."}, ...]}

hopper postprocess script: $1 = UNPROCESSED, $2 = PROCESSED, $3 = CHANGES.
"""
import json
import os
import sys
import urllib.request
from collections import Counter


def unescape(text):
    return (text.replace("\\\\", "\0").replace("\\t", "\t").replace("\\n", "\n")
            .replace("\0", "\\"))


def main(argv):
    unprocessed, processed, changes_file, *args = argv
    url = args[0] if args else os.environ.get("WEBHOOK_URL")
    if not url:
        print("webhook: give a URL as the argument, or set WEBHOOK_URL", file=sys.stderr)
        return 2
    changes = []
    with open(changes_file) as fh:
        for line in fh:
            status, src, dst = (unescape(f) for f in line.rstrip("\n").split("\t"))
            changes.append({"status": status, "from": "" if src == "-" else src,
                            "to": "" if dst == "-" else dst})
    body = {
        "instance": os.environ.get("HOPPER_INSTANCE"),
        "pipeline": os.environ.get("HOPPER_PIPELINE"),
        "job": os.environ.get("HOPPER_JOB"),
        "result": os.environ.get("HOPPER_RESULT"),
        "reason": os.environ.get("HOPPER_REASON") or None,
        "processed_dir": processed,
        "unprocessed_dir": unprocessed,
        "counts": dict(Counter(c["status"] for c in changes)),
        "changes": changes,
    }
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        print(f"webhook: {url} answered {resp.status}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
