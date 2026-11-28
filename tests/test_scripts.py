"""Finding scripts: the module's process script, the library, none; postprocess steps."""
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
        for d in (self.module, self.post, self.library / "process", self.library / "postprocess"):
            d.mkdir(parents=True)

    def make(self, folder: Path, rel: str, first_line: str = "#!/bin/bash") -> Path:
        path = folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(first_line + "\nexit 0\n")
        return path

    def find(self, named=None):
        return scripts.find_process(named, self.module, self.library)

    def test_the_module_is_its_process_script(self):
        self.make(self.module, "process.sh")
        self.make(self.module, "_hopper.sh")               # a helper: never run by hopper
        self.make(self.module, "other.sh")                 # the module's own business
        for named in (None, (".",), ("process",), ("process.sh",)):
            found = self.find(named)
            self.assertEqual((found.name, found.from_library, found.folder),
                             ("process.sh", False, self.module), named)
        found = self.find((".", "TheMovieDB", "{ny}"))
        self.assertEqual((found.name, found.args), ("process.sh", ("TheMovieDB", "{ny}")))
        with self.assertRaisesRegex(scripts.ScriptError, "is process.sh"):
            self.find(("process.py",))                     # named, but it isn't that one

    def test_any_language(self):
        self.make(self.module, "process.py", "#!/usr/bin/env python3")
        self.assertEqual(self.find().name, "process.py")
        self.make(self.module, "process.sh")
        with self.assertRaisesRegex(scripts.ScriptError, "2 process scripts"):
            self.find()

    def test_no_module(self):
        with self.assertRaisesRegex(scripts.ScriptError, "no process script"):
            self.find()
        self.make(self.module, "dir/filebot.sh")           # the 0.2 drafts' layout
        with self.assertRaisesRegex(scripts.ScriptError, "one process.sh at its top"):
            self.find()

    def test_the_library_by_name_with_or_without_extension(self):
        self.make(self.library, "process/move.py", "#!/usr/bin/env python3")
        (self.library / "process" / "copy").symlink_to("move.py")
        self.make(self.module, "process.sh")
        found = self.find(("move", "{name}"))
        self.assertEqual((found.name, found.from_library, found.args), ("move.py", True, ("{name}",)))
        self.assertEqual(self.find(("copy",)).name, "copy")         # a link: the same script
        self.assertEqual(self.find(("move.py",)).name, "move.py")
        with self.assertRaisesRegex(scripts.ScriptError, "write . as the first word"):
            self.find(("filebot", "TheMovieDB"))                     # the old way of naming

    def test_none_runs_nothing(self):
        for named in ((), ("none",), ("null",)):
            self.assertTrue(self.find(named).is_none, named)
        self.assertIsNone(scripts.checksum(self.find(()).folder))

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

    def test_a_module_s_own_steps_are_found_by_name_after_yours(self):
        self.make(self.module, "process.sh")
        self.make(self.module, "postprocess/calibre-add.sh")
        self.make(self.module, "postprocess/notify.sh")
        self.make(self.post, "notify.sh")                     # yours: wins
        self.make(self.library, "postprocess/gotify.sh")
        found = scripts.postprocess_steps((("calibre-add",), ("notify",), ("gotify",)),
                                          self.post, self.library, self.module)
        self.assertEqual([s.path for s in found], [self.module / "postprocess" / "calibre-add.sh",
                                                   self.post / "notify.sh",
                                                   self.library / "postprocess" / "gotify.sh"])
        self.assertFalse(found[0].from_library)

    def test_a_module_s_steps_run_only_when_named(self):
        self.make(self.module, "postprocess/calibre-add.sh")
        self.assertEqual(scripts.postprocess_steps(None, self.post, self.library, self.module), [])
        self.assertEqual(scripts.postprocess_steps((("*",),), self.post, self.library,
                                                   self.module), [])
        missing = scripts.postprocess_steps((("nope",),), self.post, self.library, self.module)[0]
        self.assertIn("the module's postprocess/", missing.message)

    def test_checksum_follows_the_whole_module(self):
        a = self.make(self.module, "a.sh")
        first = scripts.checksum(self.module)
        self.make(self.module, "_helper.sh", "#!/bin/sh")
        second = scripts.checksum(self.module)
        self.assertNotEqual(first, second)
        (self.module / ".git").mkdir()
        (self.module / ".git" / "HEAD").write_text("ref")
        self.assertEqual(second, scripts.checksum(self.module))   # git's own files don't count
        a.write_text("changed")
        self.assertNotEqual(second, scripts.checksum(self.module))

    def test_argv_reads_the_shebang(self):
        py = self.make(self.module, "a.py", "#!/usr/bin/env python3")
        self.assertEqual(scripts.argv(py, ["in", "out"]),
                         ["/usr/bin/env", "python3", str(py), "in", "out"])
        bare = self.module / "b"
        bare.write_text("echo hi\n")
        self.assertEqual(scripts.argv(bare), ["/bin/bash", str(bare)])


if __name__ == "__main__":
    unittest.main()
