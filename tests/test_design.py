"""A stack as it's designed, a .stack: read, written, and resolved with an env file's values."""
import copy
import json
import random
import unittest

import helpers

from hopper.spec import design, resolved
from hopper.spec.contract import ContractError

assert helpers.REPO.is_dir()            # importing it puts the repository on the path

# Everything a .stack can say that a .json can't: variables, a folder nothing uses yet, a hopper
# that isn't finished, and a hopper's settings left to hopper.
BOOKS = """{
  "format": 1,
  "stack": "books",
  "variables": {
    "BOOKS": "/volume2/books",
    "PROCESSORS": null,
    "QUIET": "300"
  },
  "hoppers": [
    {
      "name": "covers"
    },
    {
      "name": "pdfs",
      "input": "${BOOKS}/_download",
      "output": "${BOOKS}/sorted",
      "preprocess": {
        "quiet_seconds": "${QUIET}",
        "staging": "copy"
      },
      "process": {
        "kind": "git",
        "location": "${PROCESSORS}/topdf.git@v1",
        "arguments": ["--from", "${BOOKS}/fonts", "echo $B ${file%.*} ${OTHER}"]
      },
      "postprocess": [
        {
          "kind": "standard",
          "name": "delete"
        }
      ],
      "environment": {
        "TOPDF_KEY": "${TOPDF_KEY}",
        "TZ": "America/New_York"
      },
      "docker": {
        "image": "hopper:0.16.0",
        "env_file": "stack.env",
        "labels": {
          "kind": "books"
        },
        "mem_limit": "512m"
      }
    }
  ],
  "unattached_folders": ["${BOOKS}/receipts"]
}
"""


def stack_of(*hoppers, **more):
    return json.dumps({"format": 1, "stack": "s", "hoppers": list(hoppers), **more})


def item(**more):
    return {"name": "a", "input": "/v/in", **more}


class ReadTests(unittest.TestCase):
    def test_it_reads_and_writes_the_same_text(self):
        found = design.read(BOOKS)
        self.assertEqual(design.write(found), BOOKS)
        self.assertEqual((found.name, [hopper["name"] for hopper in found.hoppers]), ("books", ["covers", "pdfs"]))
        self.assertEqual(found.variables, {"BOOKS": "/volume2/books", "PROCESSORS": None, "QUIET": "300"})
        self.assertEqual(found.unattached_folders, ("${BOOKS}/receipts",))

    def test_the_order_it_was_written_in_doesnt_matter(self):
        def shuffled(value):
            if isinstance(value, dict):
                return {key: shuffled(value[key]) for key in reversed(value)}
            return [shuffled(one) for one in value] if isinstance(value, list) else value
        said = shuffled(json.loads(BOOKS))
        said["hoppers"].reverse()
        self.assertEqual(design.write(design.read(json.dumps(said))), BOOKS)

    def test_what_nobody_chose_isnt_written_in(self):
        text = design.write(design.read(stack_of(item())))
        self.assertEqual(json.loads(text), {"format": 1, "stack": "s", "hoppers": [item()]})

    def test_a_setting_that_was_chosen_is_kept_though_its_hoppers_default(self):
        chosen = item(output="processed", preprocess={"quiet_seconds": 120})
        self.assertEqual(json.loads(design.write(design.read(stack_of(chosen))))["hoppers"], [chosen])

    def test_a_json_is_a_stack_with_nothing_to_fill_in(self):
        text = resolved.write(resolved.read(stack_of(item(environment={"KEY": "${KEY}"}), item(name="b"))))
        self.assertEqual(design.write(design.read(text)), text)

    def test_whats_wrong_says_where(self):
        books = {"BOOKS": "/volume2/books"}
        for text, why in (
                (stack_of(item(outptu="x")), "a: 'outptu' .*did you mean output"),
                (stack_of(item(preprocess={"quiet_seconds": "300"})), 'a: preprocess: quiet_seconds is a whole number, not "300"'),
                (stack_of(item(), item()), "two hoppers are called a"),
                (stack_of({"input": "/v/in"}), "hopper 1: name is needed"),
                (stack_of(item(input="in")), "a: input must be an absolute path"),
                (stack_of(item(), varables=books), "'varables' .*did you mean variables"),
                (stack_of(item(), variables=[]), "variables is an object"),
                (stack_of(item(), variables={"BOOKS": 5}), "variables: BOOKS is text, in quotes, or null, not 5"),
                (stack_of(item(), variables={"MY-BOOKS": "/b"}), "variables: 'MY-BOOKS' can't be a variable's name"),
                (stack_of(item(), variables={**books, "PDFS": "${BOOKS}/pdfs"}), r"variables: PDFS is written with \$\{BOOKS\}"),
                (stack_of(item(output="${BOKS}/x"), variables=books), r"a: output: \$\{BOKS\} isn't one of its variables \(BOOKS\)"),
                (stack_of(item(input="${BOOKS:-/b}/x"), variables=books), r"a: input: \$\{BOOKS:-/b\} isn't one of its variables"),
                (stack_of(item(output="$BOOKS/x")), "a: output: .*isn't one of its variables"),
                (stack_of(item(process={"kind": "git", "location": "${X}/y.git"})), r"a: process: \$\{X\} isn't one of its variables"),
                (stack_of(item(), unattached_folders="/v/x"), "unattached_folders is a list of text"),
                (stack_of(item(), unattached_folders=["x"]), "unattached_folders: x isn't an absolute path"),
                (stack_of(item(), unattached_folders=["/v/x", "/v/x"]), "unattached_folders: /v/x is there twice"),
                (stack_of(item(), unattached_folders=["${X}/y"]), r"unattached_folders: \$\{X\} isn't one of its variables"),
                (stack_of(item(docker={"imgae": "hopper"})), "a: docker: 'imgae' .*did you mean image")):
            with self.assertRaisesRegex(ContractError, why, msg=text):
                design.read(text)

    def test_a_variable_is_good_wherever_a_value_goes(self):
        """What it will be isn't known here, so it isn't guessed at: resolving finds out."""
        names = {"V": None}
        for more in ({"input": "${V}"}, {"output": "${V}/x"}, {"output": "sorted/${V}"}, {"workspace": "${V}/w"},
                     {"process": {"kind": "git", "location": "${V}/x.git@v1"}}, {"process": {"kind": "path", "location": "${V}/x"}},
                     {"process": {"kind": "git", "location": "https://${V}/x.git"}},
                     {"postprocess": [{"kind": "git", "location": "${V}/print.git"}, {"kind": "standard", "name": "notify"}]},
                     {"preprocess": {"stalled_seconds": "${V}", "staging": "${V}", "temp_patterns": ["${V}"]}},
                     {"process": {"kind": "standard", "name": "move", "timeout_seconds": "${V}"}},
                     {"environment": {"ANY": "a ${V} b"}}, {"docker": {"image": "${V}hopper:latest"}}):
            design.read(stack_of(item(**more), variables=names))

    def test_a_damaged_one_is_refused_or_kept_never_a_crash(self):
        dice = random.Random(11)
        good = json.loads(BOOKS)
        junk = [None, True, 0, -1, 1.5, "", "x", "/x", "$X", "${BOOKS}", "${X}", [], ["x"], [1], [[]], {}, {"kind": "git"}]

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
                if dice.random() < 0.2:
                    del holder[key]
                else:
                    holder[key] = dice.choice(junk)
            try:
                found = design.read(json.dumps(damaged))
            except ContractError:
                refused += 1
                continue
            again = design.write(found)
            self.assertEqual(design.write(design.read(again)), again)
            try:
                design.resolve(found, {"PROCESSORS": "https://gitea.home.lan/hopper-processor"})
            except ContractError:
                pass                                        # unfinished, or a value that won't do
        self.assertGreater(refused, 1000)


class WriteTests(unittest.TestCase):
    def test_what_isnt_a_stack_isnt_written(self):
        with self.assertRaisesRegex(ContractError, "two hoppers are called a"):
            design.write(design.Design("s", (item(), item())))


class ResolveTests(unittest.TestCase):
    def only(self, values, variables=None, **more):
        """One hopper's item, resolved."""
        found = design.resolve(design.read(stack_of(item(**more), variables=variables or {})), values)
        return resolved.item(found.hoppers[0])

    def test_nothing_is_left_to_fill_in(self):
        said = json.loads(BOOKS)
        del said["hoppers"][0]                              # covers, which isn't finished
        found = design.resolve(design.read(json.dumps(said)), {"PROCESSORS": "https://gitea.home.lan/p", "TOPDF_KEY": "secret"})
        pdfs = json.loads(resolved.write(found))["hoppers"][0]
        self.assertEqual((pdfs["input"], pdfs["output"], pdfs["unprocessed"]),
                         ("/volume2/books/_download", "/volume2/books/sorted", "/volume2/books/_unprocessed"))
        self.assertEqual(pdfs["process"]["location"], "https://gitea.home.lan/p/topdf.git@v1")
        self.assertEqual(pdfs["process"]["arguments"], ["--from", "/volume2/books/fonts", "echo $B ${file%.*} ${OTHER}"])
        self.assertEqual((pdfs["preprocess"]["quiet_seconds"], pdfs["preprocess"]["scan_seconds"]), (300, 30))
        self.assertEqual(pdfs["docker"], {"image": "hopper:0.16.0", "env_file": "stack.env", "labels": {"kind": "books"}, "mem_limit": "512m"})

    def test_the_env_file_comes_before_the_default(self):
        names = {"BOOKS": "/volume2/books"}
        self.assertEqual(self.only({}, names, output="${BOOKS}/x")["output"], "/volume2/books/x")
        self.assertEqual(self.only({"BOOKS": "/b"}, names, output="${BOOKS}/x")["output"], "/b/x")
        self.assertEqual(self.only({"BOOKS": ""}, names, output="${BOOKS}/x")["output"], "/volume2/books/x")    # as compose's :-

    def test_every_name_without_a_value_is_said_at_once(self):
        two = stack_of(item(output="${B}/x"), item(name="b", output="${A}/${B}"), variables={"A": None, "B": None, "UNUSED": None})
        with self.assertRaisesRegex(ContractError, "^A and B have no value: the env file has to give them$"):
            design.resolve(design.read(two), {})
        with self.assertRaisesRegex(ContractError, "^A has no value: the env file has to give it$"):
            design.resolve(design.read(two), {"B": "/b"})

    def test_a_value_from_the_env_file_stays_out_of_environment(self):
        """It may be a secret, and the hopper has the env file: it fills the name in itself."""
        names = {"KEY": None, "MODE": "fast", "EMPTY": ""}
        said = {"A": "${KEY}", "B": "x ${MODE} y", "C": "${EMPTY}", "D": "${ELSEWHERE}"}
        self.assertEqual(self.only({"KEY": "secret", "MODE": "secret"}, names, environment=said)["environment"],
                         {"A": "${KEY}", "B": "x ${MODE} y", "C": "", "D": "${ELSEWHERE}"})
        self.assertEqual(self.only({}, names, environment=said)["environment"],
                         {"A": "${KEY}", "B": "x fast y", "C": "", "D": "${ELSEWHERE}"})        # the default is in the .stack for all to see

    def test_who_it_runs_as_and_its_time_zone_are_no_secret(self):
        said = {"PUID": "${ME}", "PGID": "${ME}", "TZ": "${TZ}", "HOPPER_DATA_DIR": "${DATA}"}
        names = {"ME": "1026", "TZ": None, "DATA": None}
        self.assertEqual(self.only({"ME": "1000", "TZ": "UTC", "DATA": "/d"}, names, environment=said)["environment"],
                         {"PUID": "1000", "PGID": "1000", "TZ": "UTC", "HOPPER_DATA_DIR": "/d"})
        self.assertEqual(self.only({}, names, environment={"TZ": "${TZ}"})["environment"], {"TZ": "${TZ}"})

    def test_docker_is_filled_in_as_far_as_it_isnt_secret(self):
        names = {"REGISTRY": "", "TAG": "latest", "HASHED": None}
        said = {"image": "${REGISTRY}hopper:${TAG}", "data": "/d/${TAG}", "labels": {"auth": "${HASHED}", "tag": "${TAG}"}}
        self.assertEqual(self.only({"REGISTRY": "gitea/", "HASHED": "doug:x"}, names, docker=said)["docker"],
                         {"image": "gitea/hopper:latest", "data": "/d/latest", "labels": {"auth": "${HASHED}", "tag": "latest"}})

    def test_a_value_that_wont_do_is_found_here(self):
        for more, value, why in (({"preprocess": {"quiet_seconds": "${V}"}}, "soon", 'a: preprocess: quiet_seconds is a whole number, not "soon"'),
                                 ({"preprocess": {"stalled_seconds": "${V}"}}, "90", "whole minutes"),
                                 ({"preprocess": {"staging": "${V}"}}, "teleport", "staging must be one of"),
                                 ({"output": "${V}/x"}, "${W}", "a: "),
                                 ({"input": "${V}/x"}, "books", "a: input must be an absolute path, not books/x"),
                                 ({"process": {"kind": "git", "location": "${V}/x.git"}}, "/volume1/git", "its kind is git")):
            with self.assertRaisesRegex(ContractError, why, msg=more):
                self.only({"V": value}, {"V": None}, **more)

    def test_an_unfinished_hopper_is_refused_by_name(self):
        with self.assertRaisesRegex(ContractError, "^covers: input is needed$"):
            design.resolve(design.read(BOOKS), {"PROCESSORS": "https://gitea.home.lan/p"})

    def test_a_secret_that_turns_out_blank_isn_t_one(self):
        """HOPPER_GIT_TOKEN: ${GIT_TOKEN:-} in a compose file, on a NAS that needs none."""
        found = design.Design("s", ({"name": "a", "input": "/v/in", "environment": {"HOPPER_GIT_TOKEN": "${T}", "URL": "${U}", "X": ""}},), {"T": "", "U": ""})
        self.assertEqual(design.resolve(found, {}).hoppers[0].settings, {"URL": "", "X": ""})          # as compose gives them
        self.assertEqual(design.resolve(found, {"T": "hush"}).hoppers[0].settings, {"URL": "", "X": "", "HOPPER_GIT_TOKEN": "${T}"})

    def test_resolving_twice_changes_nothing(self):
        once = resolved.write(design.resolve(design.read(stack_of(item(output="${B}/x", environment={"K": "${B}"}), variables={"B": "/b"})), {"B": "/c"}))
        self.assertEqual(resolved.write(design.resolve(design.read(once), {"B": "/d"})), once)


class TwoFormsTests(unittest.TestCase):
    def test_a_json_reader_says_that_its_a_stack(self):
        """So what ends in .json can be trusted to have nothing left to fill in."""
        for more in ({"variables": {}}, {"unattached_folders": []}):
            with self.assertRaisesRegex(ContractError, f"it has {next(iter(more))}, so it's a \\.stack, as it was designed: a \\.json is one that's been resolved"):
                resolved.read(stack_of(item(), **more))

    def test_a_container_can_read_several_env_files(self):
        text = '{"format": 1, "stack": "s", "hoppers": [{"name": "a", "input": "/v/in", "docker": {"env_file": %s}}]}'
        found = resolved.read(text % '["stack.env", "more.env"]')
        self.assertEqual(resolved.read(resolved.write(found)).hoppers[0].docker, {"env_file": ["stack.env", "more.env"]})
        for wrong in ('[1]', '[]', '{"path": "x"}', '1'):
            with self.assertRaises(ContractError) as refused:
                resolved.read(text % wrong)
            self.assertIn("docker: env_file is a file's name, or a list of them", str(refused.exception))

    def test_dockers_own_keys_go_through_a_json_too(self):
        text = stack_of(item(docker={"mem_limit": "512m", "image": "hopper", "ports": ["1:1"]}))
        once = resolved.write(resolved.read(text))
        self.assertEqual(list(json.loads(once)["hoppers"][0]["docker"]), ["image", "mem_limit", "ports"])
        self.assertEqual(resolved.write(resolved.read(once)), once)


if __name__ == "__main__":
    unittest.main()
