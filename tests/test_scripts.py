"""What runs: the processor (hopper's move, or what setup put in place), the steps, and how
a script is started."""
import unittest
from pathlib import Path

from helpers import LIBRARY, temp_root

from hopper import config, fsops, scripts
from hopper.setup import setup


class ScriptTests(unittest.TestCase):
    def setUp(self):
        self.root = temp_root()
        self.addCleanup(fsops.remove_tree, self.root)
        self.processor = self.root / "tv"
        self.steps = self.root / "steps"
        for d in (self.processor, self.steps, self.root / "in"):
            d.mkdir(parents=True)

    def make(self, path: Path, first_line: str = "#!/bin/bash") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(first_line + "\nexit 0\n")
        return path

    def config(self, process=None, postprocess="none"):
        env = {"HOPPER_NAME": "tv", "HOPPER_INPUT": str(self.root / "in"),
               "HOPPER_DATA_DIR": str(self.root / "data"), "HOPPER_LIBRARY_DIR": str(LIBRARY),
               "HOPPER_POSTPROCESS": postprocess}
        if process:
            env["HOPPER_PROCESS"] = process
        return config.load(env)

    def test_hopper_s_own_move_by_any_of_its_names(self):
        for written, name, args in (("move", "move", ()), ("copy *.mkv", "copy", ("*.mkv",)),
                                    ("all", "all", ("*",)), ("none", "none", ("",))):
            with self.subTest(written):
                found = scripts.processor(self.config(written))
                self.assertEqual((found.name, found.args, found.label),
                                 (name, args, written))
                self.assertEqual(found.path, LIBRARY / "processors" / "move" / "process")

    def test_a_folder_runs_from_where_setup_put_it(self):
        cfg = self.config(f"{self.processor} TheTVDB '{{n}}'")
        with self.assertRaisesRegex(scripts.ScriptError, "no processor in place"):
            scripts.processor(cfg)                         # not set up yet
        self.make(self.processor / "process")
        setup(cfg, {})
        found = scripts.processor(cfg)
        self.assertEqual((found.name, found.args, found.label), ("tv", ("TheTVDB", "{n}"), "tv TheTVDB {n}"))
        self.assertEqual(found.path.resolve(), (self.processor / "process").resolve())

    def test_a_dry_run_names_move_or_this_hopper_s_processor(self):
        self.make(self.processor / "process")
        cfg = self.config(f"{self.processor} TheTVDB")
        setup(cfg, {})
        self.assertEqual(scripts.processor(cfg, ["copy", "*.mkv"]).label, "copy *.mkv")
        found = scripts.processor(cfg, ["tv", "TheMovieDB"])          # by its name
        self.assertEqual((found.label, found.path), ("tv TheMovieDB", cfg.process_dir / "process"))
        for words, message in ((["/elsewhere/x"], "this hopper's processor"),
                               (["filebot"], "isn't hopper's own processor")):
            with self.subTest(words), self.assertRaisesRegex(scripts.ScriptError, message):
                scripts.processor(cfg, words)

    def test_steps_built_in_in_place_and_missing(self):
        mine = self.make(self.steps / "count" / "postprocess")
        cfg = self.config("copy", f"cleanup '*.nfo'; {mine.parent} x; notify; delete")
        found = scripts.steps(cfg)
        self.assertEqual([type(s).__name__ for s in found], ["Builtin", "Missing", "Missing", "Builtin"])
        self.assertIn("isn't in place", found[1].message)
        setup(cfg, {})
        found = scripts.steps(cfg)
        self.assertEqual([(type(s).__name__, s.label) for s in found], [
            ("Builtin", "cleanup *.nfo"), ("Script", "count x"), ("Script", "notify"),
            ("Builtin", "delete")])
        self.assertEqual(found[1].path.resolve(), mine.resolve())
        self.assertEqual(found[2].path.resolve(),
                         (LIBRARY / "postprocessors" / "notify" / "postprocess").resolve())

    def test_checksum_follows_the_whole_processor(self):
        a = self.make(self.processor / "a.sh")
        first = scripts.checksum(self.processor)
        self.make(self.processor / "_helper.sh", "#!/bin/sh")
        second = scripts.checksum(self.processor)
        self.assertNotEqual(first, second)
        (self.processor / ".git").mkdir()
        (self.processor / ".git" / "HEAD").write_text("ref")
        self.assertEqual(second, scripts.checksum(self.processor))   # git's own files don't count
        (self.processor / ".hoppertest" / "input").mkdir(parents=True)
        (self.processor / ".hoppertest" / "input" / "clip.mkv").write_text("a sample")
        self.assertEqual(second, scripts.checksum(self.processor))   # nor a run by hand's folder
        a.write_text("changed")
        self.assertNotEqual(second, scripts.checksum(self.processor))

    def test_argv_reads_the_shebang(self):
        py = self.make(self.processor / "a.py", "#!/usr/bin/env python3")
        self.assertEqual(scripts.argv(py, ["in", "out"]),
                         ["/usr/bin/env", "python3", str(py), "in", "out"])
        bare = self.processor / "b"
        bare.write_text("echo hi\n")
        self.assertEqual(scripts.argv(bare), ["/bin/bash", str(bare)])


if __name__ == "__main__":
    unittest.main()
