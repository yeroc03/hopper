"""Config: one hopper from the environment, and the errors a typo gets."""
import unittest
from pathlib import Path

from helpers import REPO  # first: it puts the repo on the path
from hopper.config import ConfigError, SETTINGS, load

BASE = {"HOPPER_NAME": "movies", "HOPPER_INPUT": "/volume2/movies/_download"}


class EnvTests(unittest.TestCase):
    def test_a_hopper_from_the_environment(self):
        cfg = load({**BASE, "HOPPER_OUTPUT": "sorted", "HOPPER_UNPROCESSED": "_unsorted"})
        self.assertEqual(cfg.name, "movies")
        self.assertEqual(cfg.input_dir, Path("/volume2/movies/_download"))
        self.assertEqual(cfg.output_dir, Path("/volume2/movies/sorted"))       # beside the input
        self.assertEqual(cfg.unprocessed_dir, Path("/volume2/movies/_unsorted"))
        self.assertEqual(cfg.workspace_dir, Path("/volume2/movies/.hopper/movies"))
        self.assertEqual(cfg.process_dir, Path("/process"))
        self.assertEqual(cfg.postprocess_dir, Path("/postprocess"))
        self.assertEqual(cfg.data_dir, Path("/data"))
        self.assertIsNone(cfg.process)
        self.assertIsNone(cfg.postprocess)
        self.assertEqual(set(cfg.spaces()), {"input", "output", "unprocessed", "workspace"})

    def test_defaults_and_absolute_folders(self):
        cfg = load({**BASE, "HOPPER_OUTPUT": "/volume3/library", "HOPPER_WORKSPACE": "/scratch/m"})
        self.assertEqual(cfg.output_dir, Path("/volume3/library"))
        self.assertEqual(cfg.unprocessed_dir, Path("/volume2/movies/_unprocessed"))
        self.assertEqual(cfg.workspace_dir, Path("/scratch/m"))
        self.assertEqual(load(BASE).output_dir, Path("/volume2/movies/processed"))

    def test_steps_are_command_lines(self):
        cfg = load({**BASE, "HOPPER_PROCESS": 'rename "{date:%Y %m} {name}"',
                    "HOPPER_POSTPROCESS": "cleanup '*.nfo' '*.txt'; gotify problems\njellyfin"})
        self.assertEqual(cfg.process, ("rename", "{date:%Y %m} {name}"))
        self.assertEqual(cfg.postprocess,
                         (("cleanup", "*.nfo", "*.txt"), ("gotify", "problems"), ("jellyfin",)))
        cfg = load({**BASE, "HOPPER_POSTPROCESS": 'cleanup "a;b";; gotify'})
        self.assertEqual(cfg.postprocess, (("cleanup", "a;b"), ("gotify",)))
        with self.assertRaisesRegex(ConfigError, "one script"):
            load({**BASE, "HOPPER_PROCESS": "copy; none"})
        with self.assertRaisesRegex(ConfigError, "quotation"):
            load({**BASE, "HOPPER_PROCESS": 'rename "unclosed'})

    def test_process_is_one_command_on_any_number_of_lines(self):
        cfg = load({**BASE, "HOPPER_PROCESS": "move\n  pic/{name} *.jpg\n  text/{name} *.txt\n"})
        self.assertEqual(cfg.process, ("move", "pic/{name}", "*.jpg", "text/{name}", "*.txt"))

    def test_none_is_nothing_and_stands_alone(self):
        for word in ("none", "null"):
            self.assertEqual(load({**BASE, "HOPPER_PROCESS": word}).process, ())
            self.assertEqual(load({**BASE, "HOPPER_POSTPROCESS": word}).postprocess, ())
        with self.assertRaisesRegex(ConfigError, "takes no arguments"):
            load({**BASE, "HOPPER_PROCESS": "none *.mkv"})
        with self.assertRaisesRegex(ConfigError, "stands alone"):
            load({**BASE, "HOPPER_POSTPROCESS": "cleanup; none"})
        self.assertIsNone(load(BASE).process)                 # unset: the module's only entry

    def test_typos_are_errors_with_a_hint(self):
        with self.assertRaisesRegex(ConfigError, "did you mean HOPPER_OUTPUT"):
            load({**BASE, "HOPPER_OUTPT": "x"})

    def test_settings_from_0_1_say_what_they_became(self):
        with self.assertRaisesRegex(ConfigError, "renamed in 0.2: use HOPPER_INPUT"):
            load({"HOPPER_NAME": "a", "HOPPER_WATCH_DIR": "/a"})
        for old in ("HOPPER_CONFIG", "HOPPER_INSTANCE", "HOPPER_SCRIPTS_DIR"):
            with self.subTest(old=old), self.assertRaisesRegex(ConfigError, "removed in 0.2"):
                load({**BASE, old: "x"})

    def test_variables_hopper_sets_for_scripts_are_not_typos(self):
        load({**BASE, "HOPPER_JOB": "movies-0001", "HOPPER_JOB_DIR": "/x", "HOPPER_LABEL": "l",
              "HOPPER_CONTAINER": "hopper-movies-0001", "HOPPER_WORKSPACE": "/w",
              "HOPPER_ENABLED": "1"})

    def test_bad_values(self):
        for env, message in (
                ({**BASE, "HOPPER_QUIET_SECONDS": "soon"}, "whole number"),
                ({**BASE, "HOPPER_NAME": "Movies!"}, "lower-case"),
                ({**BASE, "HOPPER_NAME": "dry"}, "ambiguous"),
                ({**BASE, "HOPPER_NAME": "movies-dry"}, "ambiguous"),
                ({"HOPPER_INPUT": "relative/path", "HOPPER_NAME": "x"}, "absolute"),
                ({"HOPPER_NAME": "x"}, "HOPPER_INPUT is required"),
                ({"HOPPER_INPUT": "/a"}, "HOPPER_NAME is required"),
                ({**BASE, "HOPPER_STAGING": "teleport"}, "HOPPER_STAGING must be"),
                ({**BASE, "HOPPER_FIRST_SCAN": "later"}, "HOPPER_FIRST_SCAN"),
                ({**BASE, "HOPPER_FIRST_SCAN": "null"}, 'called "all" now'),
                ({**BASE, "HOPPER_MAX_FILES": "0"}, "at least 1"),
                ({**BASE, "HOPPER_PROCESS_TIMEOUT_MINUTES": "-1"}, "negative"),
                ({**BASE, "HOPPER_PROCESS": "../evil"}, "plain file name"),
                ({**BASE, "HOPPER_POSTPROCESS": "delete; * x"}, "takes no arguments")):
            with self.subTest(env=env), self.assertRaisesRegex(ConfigError, message):
                load(env)

    def test_every_setting_is_documented(self):
        doc = (REPO / "docs" / "parameters.md").read_text()
        for var in SETTINGS:
            with self.subTest(var=var):
                self.assertIn(f"`{var}`", doc)


if __name__ == "__main__":
    unittest.main()
