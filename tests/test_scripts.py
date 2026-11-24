"""Finding scripts: the module's dir/ or file/, then the library; postprocess steps."""
import unittest
from pathlib import Path

from helpers import temp_root

from hopper import fsops, scripts


class ScriptTests(unittest.TestCase):
    def setUp(self):
        self.root = temp_root()
        self.addCleanup(fsops.remove_tree, self.root)
        self.module = self.root / "process"          # /process
        self.post = self.root / "postprocess"        # /postprocess
        self.library = self.root / "library"
        for d in (self.module, self.post, self.library / "dir", self.library / "file",
                  self.library / "postprocess"):
            d.mkdir(parents=True)

    def make(self, folder: Path, rel: str, first_line: str = "#!/bin/bash") -> Path:
        path = folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(first_line + "\nexit 0\n")
        return path

    def find(self, named=None):
        return scripts.find_process(named, self.module, self.library)

    def test_the_folder_names_the_contract(self):
        self.make(self.module, "dir/filebot.sh")
        found = self.find()
        self.assertEqual((found.name, found.contract, found.from_library), ("filebot.sh", "dir", False))
        self.assertEqual(found.folder, self.module / "dir")
        fsops.remove_tree(self.module / "dir")
        self.make(self.module, "file/av1.sh")
        self.assertEqual(self.find().contract, "file")

    def test_a_module_is_one_or_the_other(self):
        self.make(self.module, "dir/a.sh")
        self.make(self.module, "file/b.sh")
        with self.assertRaisesRegex(scripts.ScriptError, "both dir/ and file/"):
            self.find()

    def test_no_module(self):
        with self.assertRaisesRegex(scripts.ScriptError, "no dir/ or file/"):
            self.find()
        self.make(self.module, "loose.sh")                  # scripts must be in dir/ or file/
        with self.assertRaisesRegex(scripts.ScriptError, "no dir/ or file/"):
            self.find()

    def test_the_only_entry_or_a_named_one(self):
        self.make(self.module, "dir/filebot.sh")
        self.make(self.module, "dir/_helper.sh")            # never picked by itself
        self.make(self.module, "dir/README.md")             # not a script
        self.assertEqual(self.find().name, "filebot.sh")
        self.make(self.module, "dir/other.sh")
        with self.assertRaisesRegex(scripts.ScriptError, "name one with HOPPER_PROCESS"):
            self.find()
        found = self.find(("filebot", "TheMovieDB", "{ny}"))
        self.assertEqual((found.name, found.args), ("filebot.sh", ("TheMovieDB", "{ny}")))

    def test_yours_first_then_the_library_with_or_without_extension(self):
        self.make(self.library, "file/prefix.sh")
        self.make(self.library, "dir/flatten.sh")
        found = self.find(("prefix", "%Y_"))
        self.assertEqual((found.from_library, found.contract), (True, "file"))
        self.assertEqual(self.find(("flatten",)).contract, "dir")
        self.make(self.module, "dir/prefix.py")
        found = self.find(("prefix",))
        self.assertEqual((found.name, found.from_library, found.contract), ("prefix.py", False, "dir"))
        self.assertEqual(self.find(("prefix.py",)).name, "prefix.py")

    def test_two_matches_and_not_found(self):
        self.make(self.module, "dir/movies.sh")
        self.make(self.module, "dir/movies.py")
        with self.assertRaisesRegex(scripts.ScriptError, "more than one"):
            self.find(("movies",))
        with self.assertRaisesRegex(scripts.ScriptError, "no process entry named 'x'"):
            self.find(("x",))

    def test_each_is_in_the_library(self):
        with self.assertRaisesRegex(scripts.ScriptError, "no each"):
            scripts.each_script(self.library)
        self.make(self.library, "dir/each.py", "#!/usr/bin/env python3")
        self.assertEqual(scripts.each_script(self.library).name, "each.py")

    def test_postprocess_runs_like_run_parts(self):
        for name in ("90-gotify.sh", "10-notify.sh", "_manual.sh", ".hidden.sh", "old.sh~",
                     "off.sh.disabled", "notes.txt"):
            self.make(self.post, name)
        found = scripts.postprocess_steps(None, self.post, self.library)
        self.assertEqual([s.name for s in found], ["10-notify.sh", "90-gotify.sh"])

    def test_a_star_runs_the_whole_folder_among_named_steps(self):
        for name in ("20-b.sh", "10-a.sh", "_manual.sh"):
            self.make(self.post, name)
        found = scripts.postprocess_steps((("cleanup",), ("*",), ("delete",)), self.post,
                                          self.library)
        self.assertEqual([s.name for s in found], ["cleanup", "10-a.sh", "20-b.sh", "delete"])

    def test_postprocess_named_builtins_arguments_and_missing(self):
        self.make(self.library, "postprocess/gotify.sh")
        self.make(self.post, "_manual.sh")
        found = scripts.postprocess_steps(
            (("delete",), ("cleanup", "*.nfo"), ("gotify", "problems"), ("_manual",), ("nope",)),
            self.post, self.library)
        self.assertIsInstance(found[0], scripts.Builtin)
        self.assertEqual(found[1].label, "cleanup *.nfo")
        self.assertIsInstance(found[1], scripts.Builtin)
        self.assertEqual(found[2].label, "gotify.sh problems")
        self.assertEqual(found[3].name, "_manual.sh")
        self.assertIsInstance(found[4], scripts.Missing)

    def test_checksum_follows_the_whole_module(self):
        a = self.make(self.module, "dir/a.sh")
        first = scripts.checksum(self.module / "dir")
        self.make(self.module, "dir/_helper.sh", "#!/bin/sh")
        second = scripts.checksum(self.module / "dir")
        self.assertNotEqual(first, second)
        (self.module / "dir" / ".git").mkdir()
        (self.module / "dir" / ".git" / "HEAD").write_text("ref")
        self.assertEqual(second, scripts.checksum(self.module / "dir"))   # git's own files don't count
        a.write_text("changed")
        self.assertNotEqual(second, scripts.checksum(self.module / "dir"))

    def test_argv_reads_the_shebang(self):
        py = self.make(self.module, "dir/a.py", "#!/usr/bin/env python3")
        self.assertEqual(scripts.argv(py, ["in", "out"]),
                         ["/usr/bin/env", "python3", str(py), "in", "out"])
        bare = self.module / "dir" / "b"
        bare.write_text("echo hi\n")
        self.assertEqual(scripts.argv(bare), ["/bin/bash", str(bare)])


if __name__ == "__main__":
    unittest.main()
