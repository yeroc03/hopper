"""Globs: one rule for delete, cleanup and move, the same as pathlib's."""
import importlib.util
import unittest
from pathlib import PurePosixPath

from helpers import LIBRARY

from hopper import globs

# (path, glob, matches?)
CASES = [
    ("a.jpg", "*.jpg", True),
    ("Album/CD1/a.JPG", "*.jpg", True),             # any depth, any case
    ("Album/CD1/a.jpg", "CD1/*.jpg", True),         # a folder and a name, any depth
    ("Album/CD1/a.jpg", "Album/*.jpg", False),      # * never crosses a /
    ("Album/a.jpg", "Album/*.jpg", True),
    ("a.jpg", "/*.jpg", True),                      # a leading / is the top
    ("Album/a.jpg", "/*.jpg", False),
    ("x/Album/a.jpg", "/Album/*.jpg", False),
    ("Movie/Sample/clip.mkv", "Sample/**", True),   # everything in a Sample folder
    ("Movie/Sample/sub/clip.mkv", "*sample/**", True),
    ("Movie/Sample", "Sample/**", False),           # a trailing ** needs one more part
    ("a/x/y/b.jpg", "a/**/b.jpg", True),
    ("a/b.jpg", "a/**/b.jpg", True),                # ** may be no folders at all
    ("b.txt", "*/b.txt", False),
    ("a/b.txt", "*/b.txt", True),
    ("m/sample.mkv", "*sample.*", True),
    ("Rel/sample.txt/x", "*.txt", False),           # a name, not a folder
    ("[a].txt", "[[]a].txt", True),
    (".hidden", "*", True),
    ("a/b", "**", True),
    ("a", "/", False),
]


def load_move():
    spec = importlib.util.spec_from_file_location("move", LIBRARY / "process" / "move.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class GlobTests(unittest.TestCase):
    def test_cases(self):
        for path, glob, expected in CASES:
            self.assertEqual(globs.match(path, glob), expected, (path, glob))

    def test_the_same_as_pathlib(self):
        if not hasattr(PurePosixPath, "full_match"):
            self.skipTest("PurePath.full_match is Python 3.13 or later")
        for path, glob, _ in CASES:
            pattern = glob if glob.startswith("/") else "/**/" + glob
            expected = PurePosixPath("/" + path).full_match(pattern, case_sensitive=False)
            self.assertEqual(globs.match(path, glob), expected, (path, glob))

    def test_move_has_the_same_rule(self):
        move = load_move()
        for path, glob, _ in CASES:
            self.assertEqual(move.match(path, glob), globs.match(path, glob), (path, glob))

    def test_the_first_that_matches(self):
        self.assertEqual(globs.matching("Rel/x.NFO", ["*.mkv", "*.nfo"]), "*.nfo")
        self.assertIsNone(globs.matching("Rel/x.mkv", ["*.nfo"]))


if __name__ == "__main__":
    unittest.main()
