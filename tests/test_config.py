"""Config: one hopper from the environment, and the errors a typo gets."""
import unittest
from pathlib import Path

from helpers import REPO  # first: it puts the repo on the path
from hopper.config import ConfigError, SETTINGS, load
from hopper.spec.contract import SHAPE

BASE = {"HOPPER_NAME": "movies", "HOPPER_INPUT": "/volume2/movies/_download"}


class EnvTests(unittest.TestCase):
    def test_a_hopper_from_the_environment(self):
        cfg = load({**BASE, "HOPPER_OUTPUT": "sorted", "HOPPER_UNPROCESSED": "_unsorted"})
        self.assertEqual(cfg.name, "movies")
        self.assertEqual(cfg.input_dir, Path("/volume2/movies/_download"))
        self.assertEqual(cfg.output_dir, Path("/volume2/movies/sorted"))       # beside the input
        self.assertEqual(cfg.unprocessed_dir, Path("/volume2/movies/_unsorted"))
        self.assertEqual(cfg.workspace_dir, Path("/volume2/movies/.hopper/movies"))
        self.assertEqual(cfg.data_dir, Path("/data"))
        self.assertEqual(cfg.process_dir, Path("/data/process"))              # setup fills these
        self.assertEqual(cfg.postprocess_dir, Path("/data/postprocess"))
        self.assertEqual(cfg.process.label, "move")          # unset: every file, as it arrived
        self.assertEqual(cfg.postprocess, ())
        self.assertEqual(set(cfg.spaces()), {"input", "output", "unprocessed", "workspace"})

    def test_defaults_and_absolute_folders(self):
        cfg = load({**BASE, "HOPPER_OUTPUT": "/volume3/library", "HOPPER_WORKSPACE": "/scratch/m"})
        self.assertEqual(cfg.output_dir, Path("/volume3/library"))
        self.assertEqual(cfg.unprocessed_dir, Path("/volume2/movies/_unprocessed"))
        self.assertEqual(cfg.workspace_dir, Path("/scratch/m"))
        self.assertEqual(load(BASE).output_dir, Path("/volume2/movies/processed"))

    def test_a_hopper_fed_by_another_has_its_own_folders_beside_the_chain(self):
        cfg = load({"HOPPER_NAME": "movies", "HOPPER_INPUT": "/v/movies/.hopperstack/media/movies",
                    "HOPPER_OUTPUT": "sorted"})
        self.assertEqual([str(p) for p in (cfg.output_dir, cfg.unprocessed_dir, cfg.workspace_dir)],
                         ["/v/movies/sorted", "/v/movies/_unprocessed", "/v/movies/.hopper/movies"])

    def test_a_variable_nobody_filled_in(self):
        for var in ("HOPPER_INPUT", "HOPPER_OUTPUT", "HOPPER_UNPROCESSED", "HOPPER_WORKSPACE"):
            with self.assertRaisesRegex(ConfigError, var):
                load({"HOPPER_NAME": "movies", "HOPPER_INPUT": "/v/_download", var: "${MOVIES}/x"})

    def test_the_processor_and_steps_are_the_contract_s(self):
        cfg = load({**BASE, "HOPPER_PROCESS": 'rename "{date:%Y %m} {name}"',
                    "HOPPER_POSTPROCESS": "cleanup '*.nfo' '*.txt'; notify problems\n/x/jellyfin"})
        self.assertEqual((cfg.process.name, cfg.process.arguments), ("move", ("{date:%Y %m} {name}",)))
        self.assertEqual([(s.name, s.arguments) for s in cfg.postprocess],
                         [("cleanup", ("*.nfo", "*.txt")), ("notify", ("problems",)), ("jellyfin", ())])
        with self.assertRaisesRegex(ConfigError, "one processor"):
            load({**BASE, "HOPPER_PROCESS": "copy; none"})
        with self.assertRaisesRegex(ConfigError, "quotation"):
            load({**BASE, "HOPPER_PROCESS": 'rename "unclosed'})

    def test_every_repository_once(self):
        print_ = "https://g/hopper-postprocessor/print.git"
        cfg = load({**BASE, "HOPPER_PROCESS": "https://g/hopper-processor/filebot.git@v1 x",
                    "HOPPER_POSTPROCESS": f"{print_} a; notify; /volume1/steps/stash"})
        self.assertEqual([str(s) for s in cfg.git_sources()],
                         ["https://g/hopper-processor/filebot.git@v1", print_])

    def test_settings_that_have_gone_are_unknown(self):
        with self.assertRaisesRegex(ConfigError, "did you mean HOPPER_PROCESS"):
            load({**BASE, "HOPPER_PROCESS_REPO": "https://g/x.git"})

    def test_typos_are_errors_with_a_hint(self):
        with self.assertRaisesRegex(ConfigError, "did you mean HOPPER_OUTPUT"):
            load({**BASE, "HOPPER_OUTPT": "x"})

    def test_an_unknown_setting_with_nothing_close_points_to_the_list(self):
        with self.assertRaisesRegex(ConfigError, "every setting is in docs/parameters.md"):
            load({**BASE, "HOPPER_QQQQQQQQQQQQQQQQQQ": "x"})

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
                ({**BASE, "HOPPER_FIRST_SCAN": "null"}, 'or "all"'),
                ({**BASE, "HOPPER_MAX_FILES": "0"}, "at least 1"),
                ({**BASE, "HOPPER_PROCESS_TIMEOUT_MINUTES": "-1"}, "negative"),
                ({**BASE, "HOPPER_PROCESS": "../evil"}, "absolute path"),
                ({**BASE, "HOPPER_POSTPROCESS": "delete; * x"}, "isn't one of hopper's own steps"),
                ({**BASE, "HOPPER_GIT_TOKEN": "t", "HOPPER_GIT_TOKEN_FILE": "/f"}, "keep one")):
            with self.subTest(env=env), self.assertRaisesRegex(ConfigError, message):
                load(env)

    def test_when_files_are_hashed(self):
        self.assertEqual(load(BASE).hash, "lazy")
        self.assertEqual(load({**BASE, "HOPPER_HASH": "greedy"}).hash, "greedy")
        with self.assertRaisesRegex(ConfigError, "HOPPER_HASH must be one of greedy, lazy, none, not 'yes'"):
            load({**BASE, "HOPPER_HASH": "yes"})

    def test_every_setting_is_documented(self):
        doc = (REPO / "docs" / "parameters.md").read_text()
        for var in (*SHAPE, *SETTINGS):
            with self.subTest(var=var):
                self.assertIn(f"`{var}`", doc)


if __name__ == "__main__":
    unittest.main()
