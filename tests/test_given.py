"""What a hopper is told: a config.json, the container's variables over it, and what's kept of both."""
import json
import unittest

import helpers

from hopper import config, fsops, given
from hopper.config import ConfigError
from hopper.spec import resolved

FILE = {"format": 1, "stack": "media", "hoppers": [{
    "name": "movies", "input": "/volume2/movies/_download", "output": "/volume2/movies/sorted",
    "preprocess": {"quiet_seconds": 300, "hash": "greedy"},
    "process": {"kind": "git", "location": "https://gitea.home.lan/hopper-processor/filebot.git@v1.3",
                "arguments": ["TheMovieDB", "{ny} {vf}"]},
    "environment": {"TZ": "America/New_York", "PUID": "1026", "FILEBOT_LICENSE": "${LICENSE}",
                    "APPRISE_URLS": "gotify://gotify.lan/${TOKEN}", "HOPPER_GIT_TOKEN": "${HOPPER_GIT_TOKEN}"},
    "docker": {"image": "hopper:0.13.0"}}]}


class Case(unittest.TestCase):
    def setUp(self):
        self.root = helpers.temp_root()
        self.addCleanup(fsops.remove_tree, self.root)

    def read(self, content=FILE, **env):
        (self.root / "config.json").write_text(content if isinstance(content, str) else json.dumps(content))
        return given.read({"HOPPER_CONFIG_DIR": str(self.root), **env})


class FileTests(Case):
    def test_without_one_the_environment_is_everything(self):
        env = {"HOPPER_CONFIG_DIR": str(self.root), "HOPPER_NAME": "a", "TZ": "UTC"}
        found = given.read(env)
        self.assertEqual((found.env, found.said, found.notes), (env, None, ()))

    def test_a_hopper_from_its_file(self):
        found = self.read(LICENSE="secret-1", TOKEN="secret-2", HOPPER_GIT_TOKEN="secret-3")
        cfg = config.load(found.env)
        self.assertEqual((cfg.name, str(cfg.output_dir), cfg.quiet_seconds, cfg.hash),
                         ("movies", "/volume2/movies/sorted", 300, "greedy"))
        self.assertEqual(cfg.process.arguments, ("TheMovieDB", "{ny} {vf}"))
        self.assertEqual({name: found.env[name] for name in ("TZ", "PUID", "FILEBOT_LICENSE", "APPRISE_URLS")},
                         {"TZ": "America/New_York", "PUID": "1026", "FILEBOT_LICENSE": "secret-1",
                          "APPRISE_URLS": "gotify://gotify.lan/secret-2"})
        self.assertEqual(found.notes, ())

    def test_the_container_s_variables_win_and_it_s_said(self):
        found = self.read(LICENSE="l", TOKEN="t", HOPPER_GIT_TOKEN="g", HOPPER_QUIET_SECONDS="60", TZ="UTC",
                          HOPPER_MAX_FILES="", PUID="1026")
        self.assertEqual((config.load(found.env).quiet_seconds, found.env["TZ"]), (60, "UTC"))
        self.assertEqual(config.load(found.env).max_files, 500)             # a blank one says nothing
        self.assertEqual(found.notes, ("HOPPER_QUIET_SECONDS is 60 in the environment, over the file's 300",
                                       "TZ is set in the environment, over the file's"))

    def test_a_reference_nobody_fills(self):
        found = self.read(LICENSE="l", HOPPER_GIT_TOKEN="g")
        self.assertNotIn("APPRISE_URLS", found.env)
        self.assertEqual(found.notes, ("APPRISE_URLS needs TOKEN, which the container isn't given: it's left unset",))

    def test_a_stack_s_file_and_which_one_this_is(self):
        both = {**FILE, "hoppers": [*FILE["hoppers"], {"name": "take", "input": "/v/in"}]}
        self.assertEqual(self.read(both, HOPPER_NAME="take").env["HOPPER_INPUT"], "/v/in")
        for env, why in (({}, "movies, take: HOPPER_NAME says which"), ({"HOPPER_NAME": "tv"}, "no hopper called tv")):
            with self.assertRaisesRegex(ConfigError, why):
                self.read(both, **env)
        with self.assertRaisesRegex(ConfigError, "no hopper in it"):
            self.read({**FILE, "hoppers": []})

    def test_one_that_can_t_be_read_says_where(self):
        for content, why in (("{", "config.json: it isn't JSON"),
                             ({**FILE, "hoppers": [{"name": "a"}]}, "config.json: a: input is needed")):
            with self.assertRaisesRegex(ConfigError, why):
                self.read(content)


class RecordTests(Case):
    """What a hopper keeps of what it was told: enough to run it again, and no secret."""

    def record(self, found):
        return resolved.item(given.record(found))

    def test_what_the_file_said_as_it_said_it(self):
        found = self.read(LICENSE="secret-1", TOKEN="secret-2", HOPPER_GIT_TOKEN="secret-3")
        item = self.record(found)
        self.assertEqual(item, resolved.item(resolved.hopper(FILE["hoppers"][0])))
        self.assertNotIn("secret", json.dumps(item))

    def test_a_variable_over_the_file_s_is_kept_by_name(self):
        found = self.read(LICENSE="l", TOKEN="t", HOPPER_GIT_TOKEN="g", TZ="UTC", HOPPER_QUIET_SECONDS="60")
        item = self.record(found)
        self.assertEqual(item["environment"]["TZ"], "${TZ}")
        self.assertEqual(item["preprocess"]["quiet_seconds"], 60)

    def test_without_a_file_nothing_else_is_kept(self):
        """hopper can't tell which of its variables are secrets."""
        item = self.record(given.read({"HOPPER_CONFIG_DIR": str(self.root), "HOPPER_NAME": "a", "HOPPER_INPUT": "/v/in",
                                       "HOPPER_MAX_FILES": "5", "HOPPER_GIT_TOKEN": "secret", "HOPPER_DATA_DIR": "/d",
                                       "TMDB_KEY": "secret", "TZ": "UTC"}))
        self.assertEqual(item["environment"], {"HOPPER_DATA_DIR": "/d", "HOPPER_GIT_TOKEN": "${HOPPER_GIT_TOKEN}"})
        self.assertEqual(item["preprocess"]["max_files"], 5)


if __name__ == "__main__":
    unittest.main()
