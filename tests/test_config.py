"""Config: environment variables, a TOML file, and the errors a typo gets."""
import unittest
from pathlib import Path

from helpers import temp_root

from hopper import fsops
from hopper.config import ConfigError, load

BASE = {"HOPPER_NAME": "movies", "HOPPER_WATCH_DIR": "/volume2/movies/_download"}


class EnvTests(unittest.TestCase):
    def test_one_pipeline_from_the_environment(self):
        cfg = load({**BASE, "HOPPER_PROCESSED_DIR": "sorted", "HOPPER_UNPROCESSED_DIR": "_unsorted"})
        p = cfg.pipeline("movies")
        self.assertEqual(p.watch_dir, Path("/volume2/movies/_download"))
        self.assertEqual(p.processed_dir, Path("/volume2/movies/sorted"))     # beside the watch folder
        self.assertEqual(p.unprocessed_dir, Path("/volume2/movies/_unsorted"))
        self.assertEqual(p.scratch_dir, Path("/volume2/movies/.hopper"))
        self.assertIsNone(p.process_script)
        self.assertIsNone(p.postprocess_scripts)
        self.assertEqual(cfg.settings.instance, "movies")                     # the only pipeline

    def test_scripts_are_command_lines(self):
        p = load({**BASE, "HOPPER_PROCESS": 'suffix "_%Y %m"',
                  "HOPPER_POSTPROCESS": "cleanup '*.nfo' '*.txt'; gotify problems\njellyfin"}).pipelines[0]
        self.assertEqual(p.process_script, ("suffix", "_%Y %m"))
        self.assertEqual(p.postprocess_scripts,
                         (("cleanup", "*.nfo", "*.txt"), ("gotify", "problems"), ("jellyfin",)))
        p = load({**BASE, "HOPPER_POSTPROCESS": 'cleanup "a;b";; gotify'}).pipelines[0]
        self.assertEqual(p.postprocess_scripts, (("cleanup", "a;b"), ("gotify",)))
        p = load({**BASE, "HOPPER_POSTPROCESS": "none"}).pipelines[0]
        self.assertEqual(p.postprocess_scripts, ())
        with self.assertRaisesRegex(ConfigError, "one script"):
            load({**BASE, "HOPPER_PROCESS": "copy; null"})
        with self.assertRaisesRegex(ConfigError, "quotation"):
            load({**BASE, "HOPPER_PROCESS": 'suffix "unclosed'})

    def test_typos_are_errors_with_a_hint(self):
        with self.assertRaisesRegex(ConfigError, "did you mean HOPPER_PROCESSED_DIR"):
            load({**BASE, "HOPPER_PROCESED_DIR": "x"})

    def test_variables_hopper_sets_for_scripts_are_not_typos(self):
        load({**BASE, "HOPPER_JOB": "job-0001", "HOPPER_JOB_DIR": "/x", "HOPPER_LABEL": "l"})

    def test_bad_values(self):
        for env, message in (
                ({**BASE, "HOPPER_QUIET_SECONDS": "soon"}, "whole number"),
                ({**BASE, "HOPPER_NAME": "Movies!"}, "lower-case"),
                ({"HOPPER_WATCH_DIR": "relative/path", "HOPPER_NAME": "x"}, "absolute"),
                ({"HOPPER_PROCESS": "copy"}, "HOPPER_WATCH_DIR is required"),
                ({**BASE, "HOPPER_STAGING": "teleport"}, "staging must be"),
                ({**BASE, "HOPPER_FIRST_SCAN": "later"}, "first_scan"),
                ({**BASE, "HOPPER_PROCESS": "../evil"}, "plain file name")):
            with self.subTest(env=env), self.assertRaisesRegex(ConfigError, message):
                load(env)


class FileTests(unittest.TestCase):
    def write(self, text: str) -> str:
        root = temp_root()
        self.addCleanup(fsops.remove_tree, root)
        path = root / "hopper.toml"
        path.write_text(text)
        return str(path)

    def test_top_level_settings_are_defaults_for_every_pipeline(self):
        path = self.write('''
instance = "media"
processed_dir = "sorted"
quiet_seconds = 300

[[pipeline]]
name = "movies"
watch_dir = "/volume2/movies/_download"

[[pipeline]]
name = "tv"
watch_dir = "/volume2/tv/_download"
quiet_seconds = 600
process_script = ["suffix", "_%Y%m%d"]
postprocess_scripts = ["cleanup", ["gotify", "problems"]]
''')
        cfg = load({"HOPPER_CONFIG": path})
        self.assertEqual(cfg.settings.instance, "media")
        self.assertEqual(cfg.pipeline("movies").processed_dir, Path("/volume2/movies/sorted"))
        self.assertEqual(cfg.pipeline("movies").quiet_seconds, 300)
        self.assertEqual(cfg.pipeline("tv").quiet_seconds, 600)
        self.assertEqual(cfg.pipeline("tv").postprocess_scripts, (("cleanup",), ("gotify", "problems")))
        self.assertEqual(cfg.pipeline("tv").process_script, ("suffix", "_%Y%m%d"))
        self.assertIsNone(cfg.pipeline("movies").process_script)

    def test_the_environment_wins_for_settings_and_adds_a_pipeline(self):
        path = self.write('scan_seconds = 5\n[[pipeline]]\nname = "a"\nwatch_dir = "/a/in"\n')
        cfg = load({"HOPPER_CONFIG": path, "HOPPER_SCAN_SECONDS": "7", "HOPPER_NAME": "b",
                    "HOPPER_WATCH_DIR": "/b/in"})
        self.assertEqual(cfg.settings.scan_seconds, 7)
        self.assertEqual(cfg.names, ["a", "b"])

    def test_unknown_keys_and_duplicates(self):
        with self.assertRaisesRegex(ConfigError, "did you mean quiet_seconds"):
            load({"HOPPER_CONFIG": self.write('[[pipeline]]\nname="a"\nwatch_dir="/a"\nquiet_second=1\n')})
        with self.assertRaisesRegex(ConfigError, "unique"):
            load({"HOPPER_CONFIG": self.write('[[pipeline]]\nname="a"\nwatch_dir="/a"\n'
                                              '[[pipeline]]\nname="a"\nwatch_dir="/b"\n')})
        with self.assertRaisesRegex(ConfigError, "doesn't exist"):
            load({"HOPPER_CONFIG": "/nonexistent.toml"})


if __name__ == "__main__":
    unittest.main()
