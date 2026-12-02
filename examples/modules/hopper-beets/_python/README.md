# _python

Python packages that beets' own plugins need and the beets image doesn't
have. `process.sh` copies this folder into the job's beets folder and puts
it on beets' `PYTHONPATH`, so nothing is installed in the image and nothing
is downloaded per job.

Only pure-Python packages belong here: they work in any version of the
image. A package with compiled parts would have to match the image's Python
and C library, and belongs in an image instead.

It's a separate folder from the plugins (`_beets_report.py` goes to beets'
`pluginpath`) on purpose: beets puts its `pluginpath` first when it looks
for plugins, so a package there named like a plugin (`titlecase`) would be
loaded in place of the plugin.

| Package | Version | For | From |
|---|---|---|---|
| `titlecase/` | 2.4.1 (MIT, `LICENSE.txt`) | beets' `titlecase` plugin | [PyPI](https://pypi.org/project/titlecase/2.4.1/) sdist, sha256 `7d83a277ccbbda11a2944e78a63e5ccaf3d32f828c594312e4862f9a07f635f5`: its `titlecase/__init__.py` unchanged; its tests left out |

titlecase uses the `regex` package when it's there, and Python's `re`
otherwise; `re` is enough for the plugin.
