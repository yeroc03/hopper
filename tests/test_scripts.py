"""Finding scripts: your folder first, then the library; run-parts for postprocess."""
import unittest
from pathlib import Path

from helpers import temp_root

from hopper import fsops, scripts


class ScriptTests(unittest.TestCase):
    def setUp(self):
        self.root = temp_root()
        self.addCleanup(fsops.remove_tree, self.root)
        self.mine = self.root / "mine"
        self.library = self.root / "library"
        for d in (self.mine, self.library):
            for kind in ("process", "postprocess"):
                (d / kind).mkdir(parents=True)

    def make(self, folder: Path, rel: str, first_line: str = "#!/bin/bash") -> Path:
        path = folder / rel
        path.write_text(first_line + "\nexit 0\n")
        return path

    def test_yours_first_then_the_library_with_or_without_extension(self):
        self.make(self.library, "process/copy.sh")
        found = scripts.find("process", "copy", self.mine, self.library)
        self.assertTrue(found.from_library)
        self.make(self.mine, "process/copy.py")
        found = scripts.find("process", "copy", self.mine, self.library)
        self.assertEqual((found.name, found.from_library), ("copy.py", False))
        self.assertEqual(scripts.find("process", "copy.py", self.mine, self.library).name, "copy.py")

    def test_two_matches_is_an_error(self):
        self.make(self.mine, "process/movies.sh")
        self.make(self.mine, "process/movies.py")
        with self.assertRaisesRegex(scripts.ScriptError, "more than one"):
            scripts.find("process", "movies", self.mine, self.library)

    def test_not_found(self):
        with self.assertRaisesRegex(scripts.ScriptError, "no process script named 'x'"):
            scripts.find("process", "x", self.mine, self.library)

    def test_process_script_by_pipeline_name_or_the_only_one(self):
        self.make(self.mine, "process/tv.sh")
        with self.assertRaises(scripts.ScriptError):
            scripts.process_script("movies", None, self.mine, self.library, only_pipeline=False)
        self.assertEqual(scripts.process_script("movies", None, self.mine, self.library,
                                                only_pipeline=True).name, "tv.sh")
        self.make(self.mine, "process/movies.sh")
        self.assertEqual(scripts.process_script("movies", None, self.mine, self.library,
                                                only_pipeline=True).name, "movies.sh")
        self.make(self.mine, "process/_helper.sh")         # never picked by itself
        self.make(self.mine, "process/README.md")          # not a script
        self.assertEqual(scripts.process_script("tv", None, self.mine, self.library,
                                                only_pipeline=False).name, "tv.sh")

    def test_postprocess_runs_like_run_parts(self):
        for name in ("90-gotify.sh", "10-cleanup.sh", "_manual.sh", ".hidden.sh", "old.sh~",
                     "off.sh.disabled", "notes.txt"):
            self.make(self.mine, "postprocess/" + name)
        found = scripts.postprocess_scripts(None, self.mine, self.library)
        self.assertEqual([s.name for s in found], ["10-cleanup.sh", "90-gotify.sh"])

    def test_postprocess_named_with_arguments_and_missing(self):
        self.make(self.library, "postprocess/cleanup.sh")
        self.make(self.mine, "postprocess/_manual.sh")
        found = scripts.postprocess_scripts((("cleanup", "*.nfo"), ("_manual",), ("nope",)),
                                            self.mine, self.library)
        self.assertEqual(found[0].label, "cleanup.sh *.nfo")
        self.assertEqual(found[1].name, "_manual.sh")
        self.assertIsInstance(found[2], scripts.Missing)

    def test_argv_reads_the_shebang(self):
        py = self.make(self.mine, "process/a.py", "#!/usr/bin/env python3")
        self.assertEqual(scripts.argv(py, ["in", "out"]),
                         ["/usr/bin/env", "python3", str(py), "in", "out"])
        bare = self.mine / "process" / "b"
        bare.write_text("echo hi\n")
        self.assertEqual(scripts.argv(bare), ["/bin/bash", str(bare)])


if __name__ == "__main__":
    unittest.main()
