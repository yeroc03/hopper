"""The spec: what a hopper is, and what a stack of them is.

hopper runs what's described here; hopper-yard and hop write it. Each fact is
in one place, so the three can't come to disagree:

- ``contract``  one hopper: its name, folders, processor and steps, read from
                its environment (``HOPPER_*``) and written back
- ``settings``  the settings that tune it, their defaults, and what's wrong
                with a value
- ``folders``   where its folders are: what a relative one is beside, where the
                folders between two hoppers go (``.hopperstack``)
- ``rules``     files chosen by globs, and the names a template gives them
- ``move``      the rules of hopper's own processor, and where they can put files
- ``manifest``  what a processor or postprocessor says about itself (hopper.toml)
- ``graph``     how a stack's hoppers join, worked out from their folders
- ``resolved``  a stack as JSON with nothing left to fill in, a .json: what a hopper can run from
- ``design``    a stack as it's designed, a .stack: with variables, and whatever isn't finished

``docs/spec.md`` explains each, and ``docs/stack.md`` the JSON, field by field.

Nothing here touches the disk or Docker, needs more than Python itself, or
uses any other part of hopper (``tests/test_spec.py`` holds that).
"""
