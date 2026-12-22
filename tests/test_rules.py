"""The rules: globs, the same as pathlib's, and destinations. One reading for move, delete,
cleanup, the graph and hop."""
import os
import re
import subprocess
import unittest
from datetime import datetime
from pathlib import PurePosixPath

from helpers import MOVE

from hopper.spec import move, rules

WHEN = datetime(2026, 12, 21)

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


class GlobTests(unittest.TestCase):
    def test_cases(self):
        for path, glob, expected in CASES:
            self.assertEqual(rules.match(path, glob), expected, (path, glob))

    def test_the_same_as_pathlib(self):
        for path, glob, _ in CASES:
            pattern = glob if glob.startswith("/") else "/**/" + glob
            expected = PurePosixPath("/" + path).full_match(pattern, case_sensitive=False)
            self.assertEqual(rules.match(path, glob), expected, (path, glob))

    def test_the_first_that_matches(self):
        self.assertEqual(rules.matching("Rel/x.NFO", ["*.mkv", "*.nfo"]), "*.nfo")
        self.assertIsNone(rules.matching("Rel/x.mkv", ["*.nfo"]))


class RuleTests(unittest.TestCase):
    def test_split_forgives_and_parse_checks(self):
        words = ["*.pdf", "books/{name}", "*.jpg"]
        self.assertEqual(rules.split(words), [rules.Rule(["*.pdf"], "books/{name}"), rules.Rule(["*.jpg"], None)])
        self.assertEqual(rules.parse(words), [rules.Rule(["*.pdf"], "books/{name}"),
                                              rules.Rule(["*.jpg"], "{parent}/{name}")])
        self.assertEqual(rules.split([]), [])
        self.assertEqual(rules.parse([]), [rules.Rule([], "{parent}/{name}")])
        self.assertEqual(rules.split(["{nmae}"]), [rules.Rule([], "{nmae}")])
        for wrong, why in ((["{nmae}"], r"no field \{nmae\}"), (["a/{name}", "*.x", "b/{name}"], "has no globs"),
                           (["../{name}"], "inside the output"), (["{{x}}"], "has no field")):
            with self.assertRaisesRegex(rules.RuleError, why):
                rules.parse(wrong)

    def test_a_default_of_your_own(self):
        self.assertEqual(rules.parse(["*.srt"], "x/{name}"), [rules.Rule(["*.srt"], "x/{name}")])
        self.assertEqual(rules.parse([], "x/{name}"), [rules.Rule([], "x/{name}")])

    def test_which_files_a_rule_is_for(self):
        self.assertTrue(rules.Rule(["*.mkv", "Extras/*"], None).names("Film/Extras/a.txt"))
        self.assertFalse(rules.Rule(["*.mkv"], None).names("a.txt"))
        self.assertTrue(rules.Rule([], None).names("a.txt"))                     # no globs: every file
        self.assertFalse(rules.Rule([""], None).names("a.txt"))                  # an empty one: none

    def test_a_destination(self):
        when, rel = datetime(2026, 11, 25), "Taxes/w2.pdf"
        for template, path in (("{parent}/{name}", "Taxes/w2.pdf"), ("{stem}_{date:%Y}{suffix}", "w2_2026.pdf"),
                               ("{{x}}/{name}", "{x}/w2.pdf"), ("./{parent}//{name}", "Taxes/w2.pdf")):
            self.assertEqual(rules.destination(template, rel, 0, when), PurePosixPath(path))
        self.assertIsNone(rules.destination("{parent}", "w2.pdf", 0, when))

    def test_the_names_a_number_gives(self):
        """Empty for 0, one space around it, and each name read back as its number."""
        for template, names in {
            "{stem}{num}{suffix}": ["Film.mkv", "Film (1).mkv", "Film (2).mkv"],
            "{stem} {num}{suffix}": ["Film.mkv", "Film (1).mkv", "Film (2).mkv"],
            "{stem}{num:%d}{suffix}": ["Film.mkv", "Film1.mkv", "Film2.mkv"],
            "{stem}{num: v%02d}{suffix}": ["Film.mkv", "Film v01.mkv", "Film v02.mkv"],
            "{stem} {date} {num}{suffix}": ["Film 2026-12-21.mkv", "Film 2026-12-21 (1).mkv",
                                            "Film 2026-12-21 (2).mkv"],
            "{stem}{repeat}{suffix}": ["Film.mkv", "Film (copy).mkv", "Film (copy) (copy).mkv"],
            "{stem} {repeat}{suffix}": ["Film.mkv", "Film (copy).mkv", "Film (copy) (copy).mkv"],
            "{stem}{repeat:_}{suffix}": ["Film.mkv", "Film_.mkv", "Film__.mkv"],
            "{stem}{{num}}{num}{suffix}": ["Film{num}.mkv", "Film{num} (1).mkv", "Film{num} (2).mkv"],
        }.items():
            rules.parse([template])
            read = rules.Numbered(template, "Film.mkv", 0, WHEN)
            for number, name in enumerate(names):
                self.assertEqual(str(rules.destination(template, "Film.mkv", 0, WHEN, number)), name, template)
                self.assertEqual(read.number_of(name), number or None, (template, name))
            self.assertIsNone(read.number_of("Another film (1).mkv"))

    def test_numbers_among_brackets(self):
        read = rules.Numbered("{parent}/{stem}{num}{suffix}", "Film (2020) [1080p]/a [x].mkv", 0, WHEN)
        self.assertEqual(read.folder, PurePosixPath("Film (2020) [1080p]"))
        self.assertEqual([read.number_of(name) for name in ("a [x] (17).mkv", "a x (7).mkv", "a [x].mkv")],
                         [17, None, None])

    def test_a_number_in_a_folder_s_name(self):
        read = rules.Numbered("dupes{num}/{parent}/{name}", "Film/a.mkv", 0, WHEN)
        self.assertEqual((read.folder, read.number_of("dupes (3)")), (PurePosixPath("."), 3))
        self.assertEqual([str(rules.destination("{parent}/{num}/{name}", "Film/a.mkv", 0, WHEN, n)) for n in (0, 1)],
                         ["Film/a.mkv", "Film/(1)/a.mkv"])

    def test_what_a_number_refuses(self):
        for template, why in (("{stem}{num:02}", "{num} needs one %d for the number: {num: (%d)}"),
                              ("{stem}{num: %s}", "{num} needs one %d for the number: {num: (%d)}"),
                              ("{stem}{num: %d of %d}", "{num} needs one %d for the number: {num: (%d)}"),
                              ("{stem}{repeat:/x}", "{repeat}'s text can't have a / in it"),
                              ("{stem}{num}{repeat}", "one {num} or {repeat} is enough")):
            with self.assertRaisesRegex(rules.RuleError, re.escape(why)):
                rules.parse([template])

    def test_move_reads_them_here_too(self):
        self.assertIs(move.rules, rules.split)
        self.assertIs(move.Rule, rules.Rule)

    def test_move_runs_by_hand_from_a_clone(self):
        """With no hopper installed: it finds the one it's in."""
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        done = subprocess.run([str(MOVE), "--check", "*"], cwd="/", env=env, capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "move: * -> {parent}/{name}\n", ""))


if __name__ == "__main__":
    unittest.main()
