"""A stack as JSON: written the same way every time, read back as the same hoppers."""
import copy
import json
import random
import unittest

import helpers

from hopper import config
from hopper.spec import contract, resolved, settings
from hopper.spec.contract import Command, ContractError, Hopper, Source
from hopper.spec.resolved import Resolved

assert helpers.REPO.is_dir()            # importing it puts the repository on the path
FILEBOT = "https://gitea.home.lan/hopper-processor/filebot.git"
MOVIES = Hopper(
    "movies", "/volume2/movies/.hopperstack/media/movies", output="/volume2/movies/sorted", unprocessed="_unsorted",
    process=Command(Source(contract.GIT, FILEBOT, "v1.3"), ("TheMovieDB", "{ny} {vf}")),
    postprocess=contract.read_postprocess('cleanup "*.nfo"; /volume1/scripts/print; notify problems'),
    settings={"HOPPER_STALLED_MINUTES": "20", "HOPPER_MAX_FILES": "25", "HOPPER_TEMP_PATTERNS": "*.part *.!qB",
              "HOPPER_POSTPROCESS_TIMEOUT_SECONDS": "600", "HOPPER_HASH": "greedy", "TZ": "America/New_York", "PUID": "1026",
              "FILEBOT_LICENSE": "${FILEBOT_LICENSE}"},
    docker={"image": "hopper:0.13.0", "env_file": "stack.env"})
TAKE = Hopper("take", "/volume2/movies/_download", output="/volume2/movies/.hopperstack/media/movies")

WRITTEN = """{
  "format": 1,
  "stack": "media",
  "hoppers": [
    {
      "name": "movies",
      "input": "/volume2/movies/.hopperstack/media/movies",
      "output": "/volume2/movies/sorted",
      "unprocessed": "/volume2/movies/_unsorted",
      "preprocess": {
        "quiet_seconds": 120,
        "stalled_seconds": 1200,
        "scan_seconds": 30,
        "max_files": 25,
        "staging": "reflink-or-copy",
        "first_scan": "now",
        "temp_patterns": ["*.!qB", "*.part"],
        "hash": "greedy"
      },
      "process": {
        "kind": "git",
        "location": "https://gitea.home.lan/hopper-processor/filebot.git@v1.3",
        "arguments": ["TheMovieDB", "{ny} {vf}"],
        "timeout_seconds": 7200,
        "max_attempts": 2
      },
      "postprocess": [
        {
          "kind": "standard",
          "name": "cleanup",
          "arguments": ["*.nfo"],
          "timeout_seconds": 600
        },
        {
          "kind": "path",
          "location": "/volume1/scripts/print",
          "arguments": [],
          "timeout_seconds": 600
        },
        {
          "kind": "standard",
          "name": "notify",
          "arguments": ["problems"],
          "timeout_seconds": 600
        }
      ],
      "environment": {
        "FILEBOT_LICENSE": "${FILEBOT_LICENSE}",
        "PUID": "1026",
        "TZ": "America/New_York"
      },
      "docker": {
        "image": "hopper:0.13.0",
        "env_file": "stack.env"
      }
    },
"""


class WriteTests(unittest.TestCase):
    def test_the_whole_of_it(self):
        text = resolved.write(Resolved("media", (TAKE, MOVIES)))              # by name, whatever the order
        self.assertTrue(text.startswith(WRITTEN), text)
        take = json.loads(text)["hoppers"][1]
        self.assertEqual(take["process"], {"kind": "standard", "name": "move", "arguments": [],
                                           "timeout_seconds": 7200, "max_attempts": 2})
        self.assertEqual((take["postprocess"], take["environment"]), ([], {}))
        self.assertEqual(take["unprocessed"], "/volume2/movies/_unprocessed")
        self.assertNotIn("docker", take)
        self.assertTrue(text.endswith("}\n"))

    def test_other_spellings_of_the_same_hopper_are_the_same_json(self):
        def text(**more):
            return resolved.write(Resolved("s", (Hopper("a", "/v/in", **more),)))
        plain = text()
        self.assertEqual(text(output="processed", process=contract.read_process("copy")), plain)
        self.assertEqual(text(output="/v/processed", workspace="/v/.hopper/a"), plain)
        self.assertEqual(text(settings={"HOPPER_QUIET_SECONDS": "120"}), plain)
        self.assertEqual(text(settings={"HOPPER_POSTPROCESS_TIMEOUT_SECONDS": "9"}), plain)      # it has no steps
        self.assertNotEqual(text(process=contract.read_process("all")), plain)
        self.assertEqual(json.loads(text(process=contract.read_process("none")))["hoppers"][0]["process"]["arguments"], [""])

    def test_a_path_is_the_same_path_with_a_slash_after_it(self):
        def text(**more):
            return resolved.write(Resolved("s", (Hopper("a", **more),)))
        plain = text(input="/v/in", output="/v/out", unprocessed="/v/rest", workspace="/v/.hopper/a")
        self.assertEqual(text(input="/v/in/", output="/v//out/", unprocessed="rest/", workspace="/v/.hopper/a/"), plain)
        self.assertNotIn("workspace", plain)

    def test_a_workspace_is_said_only_when_it_s_somewhere_else(self):
        item = json.loads(resolved.write(Resolved("s", (Hopper("a", "/v/in", workspace="/v/work/a"),))))["hoppers"][0]
        self.assertEqual(item["workspace"], "/v/work/a")
        self.assertEqual(list(item)[:5], ["name", "input", "output", "unprocessed", "workspace"])
        self.assertNotIn("workspace", json.loads(resolved.write(Resolved("s", (TAKE,))))["hoppers"][0])

    def test_where_things_are_in_the_container_is_environment(self):
        item = json.loads(resolved.write(Resolved("s", (Hopper("a", "/v/in", settings={"HOPPER_DATA_DIR": "/d"}),))))
        self.assertEqual(item["hoppers"][0]["environment"], {"HOPPER_DATA_DIR": "/d"})

    def test_what_can_t_be_written(self):
        for hoppers, why in (((Hopper("a", "${MOVIES}/in"),), "variable"), ((Hopper("a", "in"),), "absolute"),
                             ((Hopper("A", "/in"),), "lower-case"), ((TAKE, TAKE), "two hoppers are called take"),
                             ((Hopper("a", "/in", settings={"HOPPER_MAX_FILES": "x"}),), "a: HOPPER_MAX_FILES"),
                             ((Hopper("a", "/in", settings={"HOPPER_QUIET": "1"}),), "a: HOPPER_QUIET "),
                             ((Hopper("a", "/in", settings={"HOPPER_GIT_TOKEN": "abc"}),), "secret")):
            with self.assertRaisesRegex(ContractError, why):
                resolved.write(Resolved("s", hoppers))

    def test_a_digest_is_the_hopper_s_not_its_container_s(self):
        """Two programs that write the same hopper get the same digest; the image it runs from,
        and how it was spelt, don't change it."""
        def digest(**more):
            return resolved.digest(resolved.item(Hopper("a", "/v/in", **more)))
        plain = digest()
        self.assertRegex(plain, "^[0-9a-f]{64}$")
        self.assertEqual(digest(docker={"image": "hopper:9", "env_file": "x.env"}), plain)
        self.assertEqual(digest(output="processed", process=contract.read_process("copy")), plain)
        self.assertNotEqual(digest(settings={"HOPPER_MAX_FILES": "1"}), plain)
        self.assertNotEqual(digest(settings={"TZ": "UTC"}), plain)

    def test_every_setting_has_its_place(self):
        """A setting added to hopper has to be somewhere in the JSON."""
        for s in settings.SETTINGS:
            self.assertTrue(s.place == settings.CONTAINER or s.key, s.variable)


class ReadTests(unittest.TestCase):
    def item(self, **more):
        return {"name": "a", "input": "/v/in", **more}

    def read(self, *items, **top):
        return resolved.read(json.dumps({"format": 1, "stack": "s", "hoppers": list(items), **top}))

    def test_what_s_written_reads_back_and_writes_the_same(self):
        text = resolved.write(Resolved("media", (TAKE, MOVIES)))
        back = resolved.read(text)
        self.assertEqual(resolved.write(back), text)
        movies, take = back.hoppers
        self.assertEqual((movies.process, movies.postprocess), (MOVIES.process, MOVIES.postprocess))
        self.assertEqual(movies.docker, MOVIES.docker)

    def test_it_runs_as_the_hopper_it_was_written_from(self):
        """Through JSON and back, hopper's own Config is the same."""
        for given in (MOVIES, TAKE, Hopper("a", "/v/in", process=contract.read_process("none"), workspace="w",
                                           settings={"HOPPER_FIRST_SCAN": "all", "HOPPER_PROCESS_TIMEOUT_MINUTES": "0"})):
            back, = resolved.read(resolved.write(Resolved("s", (given,)))).hoppers
            def runs(h):
                env = {k: v for k, v in contract.environment(h).items() if k.startswith("HOPPER_")}
                found = vars(config.load(env)).copy()
                found["temp_patterns"] = set(found["temp_patterns"])
                found["process"] = (found["process"].source, found["process"].arguments)      # none, move "": the same
                return found
            self.assertEqual(runs(back), runs(given))

    def test_a_hopper_by_hand_needs_only_a_name_and_an_input(self):
        found = self.read(self.item())
        self.assertEqual(resolved.write(found), resolved.write(Resolved("s", (Hopper("a", "/v/in"),))))
        self.assertEqual(self.read(self.item(output="sorted")).hoppers[0].output, "sorted")

    def test_a_standard_one_by_name_the_others_by_location(self):
        def process(**p):
            return self.read(self.item(process=p)).hoppers[0].process
        self.assertEqual(process(kind="standard", name="move", arguments=["*"]), Command(Source(contract.STANDARD, "move"), ("*",)))
        self.assertEqual(process(kind="path", location="/x/filebot").source, Source(contract.PATH, "/x/filebot"))
        for wrong, why in (({"name": "move"}, "kind"), ({"kind": "docker", "location": "x"}, "standard, git or path"),
                           ({"kind": "git", "location": "/x"}, "git"), ({"kind": "path", "location": "https://x/y.git"}, "path"),
                           ({"kind": "standard", "location": "move"}, "location"), ({"kind": "git", "name": "x"}, "name"),
                           ({"kind": "standard", "name": "filebot"}, "filebot"), ({"kind": "standard"}, "name"),
                           ({"kind": "git"}, "location"), ({"kind": "standard", "name": "move", "arguments": "*"}, "arguments")):
            with self.assertRaisesRegex(ContractError, why, msg=wrong):
                process(**wrong)

    def test_what_s_wrong_says_where(self):
        step = {"kind": "standard", "name": "notify"}
        for items, why in (
                ([self.item(outptu="x")], "a: 'outptu' .*did you mean output"),
                ([self.item(limits={})], "a: 'limits'"),
                ([self.item(preprocess={"quiet": 5})], "a: preprocess: 'quiet'.*quiet_seconds"),
                ([self.item(preprocess={"quiet_seconds": "5"})], "a: preprocess: quiet_seconds is a whole number, not \"5\""),
                ([self.item(preprocess={"quiet_seconds": True})], "quiet_seconds is a whole number, not true"),
                ([self.item(preprocess={"quiet_seconds": 0})], "a: preprocess: quiet_seconds must be at least 1"),
                ([self.item(preprocess={"stalled_seconds": 90})], "stalled_seconds.*whole minutes"),
                ([self.item(preprocess={"staging": "teleport"})], "staging must be one of"),
                ([self.item(preprocess={"hash": "sometimes"})], "hash must be one of greedy, lazy, none"),
                ([self.item(preprocess={"temp_patterns": "*.part"})], "temp_patterns is a list"),
                ([self.item(preprocess={"temp_patterns": ["a b"]})], "temp_patterns.*space"),
                ([self.item(preprocess={"temp_patterns": []})], "a: preprocess: temp_patterns.*leave it out"),
                ([self.item(postprocess=[{**step, "timeout_seconds": 5}, {"kind": "standard", "name": "delete"}])], "every step.*the same"),
                ([self.item(postprocess=step)], "postprocess is a list"),
                ([self.item(environment={"HOPPER_MAX_FILES": "5"})], "environment: HOPPER_MAX_FILES.*preprocess"),
                ([self.item(environment={"TZ": 5})], "environment: TZ is text"),
                ([self.item(docker={"imgae": "x"})], "docker: 'imgae'.*did you mean image"),
                ([self.item(input=5)], "a: input is text"), ([{"name": "a"}], "a: .*input"), ([{"input": "/x"}], "hopper 1: .*name"),
                ([self.item(), self.item()], "two hoppers are called a"), (["a"], "hopper 1: a hopper is an object")):
            with self.assertRaisesRegex(ContractError, why, msg=items):
                self.read(*items)

    def test_the_outside_of_it(self):
        for text, why in (("{", "isn't JSON"), ("[]", "an object"), ('{"stack": "s", "hoppers": []}', "format"),
                          ('{"format": 2, "stack": "s", "hoppers": []}', "format 2"), ('{"format": 1, "hoppers": []}', "stack"),
                          ('{"format": 1, "stack": "s"}', "hoppers"), ('{"format": 1, "stack": "s", "hoppers": {}}', "hoppers is a list"),
                          ('{"format": 1, "stack": "s", "stack": "t", "hoppers": []}', "stack is there twice"),
                          ('{"format": 1, "stack": "s", "hoppers": [], "x": 1}', "'x'"),
                          ('{"format": true, "stack": "s", "hoppers": []}', "format")):
            with self.assertRaisesRegex(ContractError, why, msg=text):
                resolved.read(text)

    def test_a_damaged_one_is_refused_or_runs_never_a_crash(self):
        dice = random.Random(7)
        good = json.loads(resolved.write(Resolved("media", (TAKE, MOVIES))))
        junk = [None, True, 0, -1, 7, 1.5, "", "x", "/x", "$X", [], ["x"], [1], [[]], {}, {"kind": "git"}]

        def places(value):
            inside = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
            for key, one in list(inside):
                yield value, key
                yield from places(one)
        refused = 0
        for _ in range(3000):
            damaged = copy.deepcopy(good)
            for _ in range(dice.randint(1, 2)):
                holder, key = dice.choice(list(places(damaged)))
                what = dice.random()
                if what < 0.2:
                    del holder[key]
                elif what < 0.35 and isinstance(holder, dict):
                    holder[dice.choice(["x", "kind", "name", "location", "timeout_seconds"])] = dice.choice(junk)
                else:
                    holder[key] = dice.choice(junk)
            try:
                found = resolved.read(json.dumps(damaged))
            except ContractError:
                refused += 1
                continue
            try:
                again = resolved.write(found)
            except ContractError:                           # a path that isn't absolute: said when written
                continue
            self.assertEqual(resolved.write(resolved.read(again)), again)
            for hopper in found.hoppers:
                config.load({k: v for k, v in contract.environment(hopper).items() if k.startswith("HOPPER_")})
        self.assertGreater(refused, 1000)


if __name__ == "__main__":
    unittest.main()
