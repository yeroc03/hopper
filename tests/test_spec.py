"""The spec library: that it stands on its own, and its small parts (settings, folders,
move's rules, hopper.toml). The graph is in test_graph.py, the JSON in test_resolved.py."""
import ast
import random
import sys
import unittest
from datetime import datetime

from helpers import REPO

from hopper.spec import contract, folders, manifest, move, rules, settings
from hopper.spec.contract import ContractError, Hopper


def hopper(input="/volume2/movies/_download", **more):
    return Hopper(name=more.pop("name", "movies"), input=input, **more)


class BoundaryTests(unittest.TestCase):
    def test_it_uses_nothing_but_python_and_itself(self):
        """hopper-yard and hop take it without the rest of hopper: no disk, no Docker."""
        mine = {p.stem for p in (REPO / "hopper" / "spec").glob("*.py")}
        for path in (REPO / "hopper" / "spec").glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.ImportFrom) and node.level:
                    self.assertEqual(node.level, 1, f"{path.name} reaches outside hopper.spec")
                    for name in [node.module] if node.module else [a.name for a in node.names]:
                        self.assertIn(name, mine, path.name)
                elif isinstance(node, (ast.Import, ast.ImportFrom)):
                    for name in [node.module] if isinstance(node, ast.ImportFrom) else [a.name for a in node.names]:
                        top = name.split(".")[0]
                        if (top, path.name) == ("networkx", "graph.py"):
                            continue                        # the one that needs it
                        self.assertIn(top, sys.stdlib_module_names, path.name)
                        self.assertNotIn(top, ("os", "subprocess", "shutil", "sqlite3", "socket"), path.name)

    def test_hopper_itself_does_without_networkx(self):
        """Its image has none, so nothing of hopper's imports the graph, nor does the rest of the library."""
        for path in (REPO / "hopper").rglob("*.py"):
            if path.name == "graph.py":
                continue
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    named = {alias.name for alias in node.names} | {getattr(node, "module", None)}
                    self.assertFalse(named & {"networkx", "graph", "spec.graph", "hopper.spec.graph"}, path.name)


class NameTests(unittest.TestCase):
    def test_what_a_hopper_can_be_called(self):
        for good in ("movies", "a", "0-tv_2"):
            self.assertIsNone(contract.name_problem(good), good)
        for bad, why in (("", "required"), (None, "required"), ("Movies", "lower-case"), ("x" * 33, "at most 32"),
                         ("job", "ambiguous"), ("tv-dry", "ambiguous")):
            self.assertIn(why, contract.name_problem(bad), bad)


class SettingsTests(unittest.TestCase):
    def test_what_s_wrong_with_a_value(self):
        self.assertIsNone(settings.problem("HOPPER_QUIET_SECONDS", "600"))
        self.assertIn("whole number", settings.problem("HOPPER_QUIET_SECONDS", "ten"))
        self.assertIn("at least 1", settings.problem("HOPPER_MAX_FILES", "0"))
        self.assertIsNone(settings.problem("HOPPER_PROCESS_TIMEOUT_MINUTES", "0"))      # no limit
        self.assertIn("reflink", settings.problem("HOPPER_STAGING", "teleport"))
        self.assertIn("no value", settings.problem("HOPPER_STAGING", " "))
        self.assertIn("isn't one of hopper's settings", settings.problem("HOPPER_QUIET", "1"))

    def test_base_s_options_are_its_settings_by_shorter_names(self):
        options = {s.option: s.variable for s in settings.SETTINGS if s.option}
        self.assertEqual(options, {
            "--quiet": "HOPPER_QUIET_SECONDS", "--stalled": "HOPPER_STALLED_MINUTES",
            "--scan": "HOPPER_SCAN_SECONDS", "--max-files": "HOPPER_MAX_FILES",
            "--staging": "HOPPER_STAGING", "--first-scan": "HOPPER_FIRST_SCAN",
            "--temp-patterns": "HOPPER_TEMP_PATTERNS", "--hash": "HOPPER_HASH"})


class FolderTests(unittest.TestCase):
    def test_a_relative_folder_is_beside_the_input(self):
        found = folders.resolve(hopper(output="sorted"))
        self.assertEqual(found, folders.Folders("/volume2/movies/_download", "/volume2/movies/sorted",
                                                "/volume2/movies/_unprocessed", "/volume2/movies/.hopper/movies"))

    def test_a_hopper_fed_by_another_keeps_its_own_folders_out_of_the_chain(self):
        """Its input is /volume2/movies/.hopperstack/media/movies, and beside that is no place
        for its workspace or what it sets aside: they go beside .hopperstack."""
        fed = folders.chain_folder("/volume2/movies", "media", "movies")
        self.assertEqual(fed, "/volume2/movies/.hopperstack/media/movies")
        found = folders.resolve(hopper(fed, output="sorted"))
        self.assertEqual((found.output, found.unprocessed, found.workspace),
                         ("/volume2/movies/sorted", "/volume2/movies/_unprocessed", "/volume2/movies/.hopper/movies"))

    def test_written_through_a_compose_variable(self):
        share = "${MOVIES:-/volume2/movies}"
        found = folders.resolve(hopper(f"{share}/_download", output=f"{share}/sorted", unprocessed="left"))
        self.assertEqual((found.output, found.unprocessed), (f"{share}/sorted", f"{share}/left"))
        fed = folders.chain_folder(share, "media", "movies")
        self.assertEqual(folders.resolve(hopper(fed)).workspace, f"{share}/.hopper/movies")

    def test_the_share_it_s_in(self):
        for path, share in {"/volume2/movies/_download": "/volume2/movies", "/volume2/movies": "/volume2/movies", "/volume2": "/volume2",
                            "/srv/media/in": "/srv", "//srv/x": "/srv", "/": "/", "${MOVIES}/in": None, "in": None}.items():
            self.assertEqual(folders.share(path), share, path)

    def test_whose_chain_folder_it_is(self):
        self.assertEqual(folders.chain("/volume2/tv/.hopperstack/media/anime"), ("media", "anime"))
        self.assertEqual(folders.chain("/volume2/tv/.hopperstack/media"), ("media", None))   # a splitter's output
        self.assertEqual(folders.chain("/volume2/tv/.hopperstack/media/anime/Show/S01"), ("media", "anime"))
        for other in ("/volume2/tv/_download", "/volume2/tv/.hopperstack", None):
            self.assertIsNone(folders.chain(other), other)


class MoveTests(unittest.TestCase):
    def test_its_rules(self):
        self.assertEqual(move.rules(["*.pdf", "*.epub", "books/{name}", "*.jpg"]),
                         [move.Rule(["*.pdf", "*.epub"], "books/{name}"), move.Rule(["*.jpg"], None)])
        self.assertEqual(move.rules([]), [])

    def test_written_and_read_back(self):
        written = [move.Rule(["*.pdf", "a b*"], "pdfs/{parent}/{name}"), move.Rule([""], "x/{name}")]
        text = move.write("move", written)
        self.assertEqual(text, "move\n*.pdf 'a b*' pdfs/{parent}/{name}\n\"\" x/{name}")
        self.assertEqual(move.rules(list(contract.read_process(text).arguments)), written)

    def test_which_folders_it_can_put_files_in(self):
        split = ["*.pdf", "pdfs/{parent}/{name}", "*.mkv", "enc{choose:2}/{name}", "*.jpg", "{mtime:%Y/%m}/{name}"]
        for folder, reached in (("pdfs", True), ("pdfs/Taxes", True), ("epubs", True),       # {mtime}: any name
                                ("epubs/x/y", False)):
            self.assertEqual(move.reaches(split, folder), reached, folder)
        for words, folder, reached in (
                (["*", "pdfs/{name}"], "pdfs", True), (["*", "pdfs/{name}"], "epubs", False),
                (["*", "pdfs/{name}"], "pdfs/deeper", False), (["*", "a/b/{name}"], "a", True),
                (["*", "enc{choose:2}/{name}"], "enc1", True), (["*", "enc{choose:2}/{name}"], "enc2", False),
                (["*", "x-{stem}/{name}"], "x-1", True), (["*", "x-{stem}/{name}"], "pdfs", False),
                (["*", "{name}"], "pdfs", False),                       # flat: no folder at all
                ([], "pdfs", True), (["*.pdf"], "pdfs", True),          # as they arrived: from any folder
                (["", "pdfs/{name}"], "pdfs", True),                    # globs still to be typed
                ([""], "pdfs", False)):                                 # none: nothing is placed
            self.assertEqual(move.reaches(words, folder), reached, (words, folder))

    def test_the_branches_it_names_outright(self):
        self.assertEqual(move.branches(["*.pdf", "pdfs/{parent}/{name}", "*.mkv", "enc{choose:2}/{name}", "*.jpg",
                                        "{mtime:%Y}/{name}", "*.txt", "{name}", "*.x", "pdfs/x/{name}", "*"]),
                         ["pdfs", "enc0", "enc1"])
        self.assertEqual(move.branches([]), [])

    def test_it_never_misses_a_folder_move_really_fills(self):
        """Where the rules really put made-up files: every folder used is one reaches() names."""
        dice = random.Random(3)
        parts = ["pdfs", "enc{choose:3}", "{parent}", "{mtime:%Y/%m}", "x-{suffix}", "{stem:.2}", "b", "{{odd}}"]
        for _ in range(400):
            template = "/".join(dice.sample(parts, dice.randint(0, 3)) + ["{name}"])
            rel = "/".join(dice.sample(["pdfs", "b", "Rel [x]", "2024"], dice.randint(0, 3)) + ["file.mkv"])
            placed = rules.destination(template, rel, 1_700_000_000, datetime(2026, 1, 2))
            for folder in list(placed.parents)[:-1]:
                self.assertTrue(move.reaches(["*", template], str(folder)), (template, rel, str(folder)))


class ManifestTests(unittest.TestCase):
    TEXT = 'about = "Renames"\nconsumes = true\n[[arguments]]\nname = "database"\nchoices = ["A", "B"]\n' \
           '[needs]\ndocker = true\n[[needs.variables]]\nname = "KEY"\nsecret = true\n'

    def test_what_a_processor_says(self):
        found, problems = manifest.read(self.TEXT)
        self.assertEqual(problems, [])
        self.assertEqual((found["about"], found["consumes"], found["needs"]["docker"]), ("Renames", True, True))
        self.assertEqual(found["arguments"], [{"name": "database", "choices": ["A", "B"]}])
        self.assertEqual(found["needs"]["variables"], [{"name": "KEY", "secret": True}])

    def test_what_s_wrong_is_said_and_left_out(self):
        found, problems = manifest.read('consumes = "yes"\nabuot = "x"\n[needs]\ndocker = 1\n')
        self.assertEqual(found, manifest.empty())
        self.assertEqual(len(problems), 3)
        found, problems = manifest.read("consumes = ")
        self.assertEqual((found, len(problems)), (manifest.empty(), 1))
        self.assertIn("isn't TOML", problems[0])

    def test_a_list_keeps_what_s_right_in_it(self):
        found, problems = manifest.read("""
colour = "green"
[[arguments]]
name = "has space"
[[arguments]]
name = "ok"
required = "yes"
[[arguments]]
name = "ok"
[[options]]
flag = "nodash"
[[options]]
flag = "-non-strict"
[[needs.variables]]
name = "HOPPER_INPUT"
""")
        self.assertEqual(found["arguments"], [{"name": "ok"}])
        self.assertEqual((found["options"], found["needs"]["variables"]), ([{"flag": "-non-strict"}], []))
        self.assertEqual(problems, [
            "hopper.toml has 'colour', which means nothing here",
            "arguments 1 has no good name ('has space')",
            "arguments ok's required should be bool",
            "arguments has ok twice",
            "options 1 has no good flag ('nodash')",
            "HOPPER_INPUT is a hopper setting, not a variable the processor needs"])


class ReadTests(unittest.TestCase):
    def test_kinds_are_named_as_the_json_names_them(self):
        self.assertEqual((contract.STANDARD, contract.GIT, contract.PATH), ("standard", "git", "path"))
        with self.assertRaises(ContractError):
            contract.process_command(["cleanup"])


if __name__ == "__main__":
    unittest.main()
