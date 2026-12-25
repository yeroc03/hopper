"""The graph: a .stack opened with networkx, asked, saved again, and written as a .graph."""
import json
import random
import unittest

import helpers
import networkx as nx

from hopper.spec import contract, design, graph
from hopper.spec.design import Design

assert helpers.REPO.is_dir()            # importing it puts the repository on the path

BOX = "${BOOKS}/.hopperstack/books"
SORT = {"name": "sort", "input": "${BOOKS}/_download", "output": BOX, "unprocessed": "${BOOKS}/_unsorted",
        "process": {"kind": "standard", "name": "move", "arguments": ["*.pdf", "pdfs/{name}", "*.epub", "*.mobi", "epubs/{name}"]}}
PDFS = {"name": "pdfs", "input": f"{BOX}/pdfs", "output": "${BOOKS}/sorted", "unprocessed": "${BOOKS}/_unsorted"}
EPUBS = {"name": "epubs", "input": f"{BOX}/epubs", "output": "sorted",
         "process": {"kind": "git", "location": "${PROCESSORS}/topdf.git@v1"}, "workspace": "${BOOKS}/work"}
BOOKS = Design("books", (SORT, PDFS, EPUBS), {"BOOKS": "/volume2/books", "PROCESSORS": None}, ("${BOOKS}/receipts",))


def item(name, input=None, output=None, unprocessed=None, *arguments, **more):
    said = {"name": name, "input": input, "output": output, "unprocessed": unprocessed, **more}
    if arguments:
        said["process"] = {"kind": "standard", "name": "move", "arguments": list(arguments)}
    return {key: value for key, value in said.items() if value is not None}


def opened(*items, **more):
    return graph.to_graph(Design("s", items, **more))


def lines(found):
    return sorted((a, b, said.get("exit", "watches")) for a, b, said in found.edges(data=True) if not said.get("default"))


def feeds(*items):
    return sorted(graph.feeds(opened(*items)).edges())


class OpenTests(unittest.TestCase):
    def test_hoppers_and_folders_are_nodes_and_every_line_joins_one_of_each(self):
        found = graph.to_graph(BOOKS)
        self.assertEqual(graph.hoppers(found), ["sort", "pdfs", "epubs"])
        self.assertEqual(found.nodes["#pdfs"], {"kind": "hopper", "hopper": {"name": "pdfs"}})       # its folders are its lines
        self.assertEqual(found.nodes["/volume2/books/sorted"], {"kind": "folder", "written": "${BOOKS}/sorted"})
        for a, b in found.edges():
            self.assertEqual({found.nodes[a]["kind"], found.nodes[b]["kind"]}, {"hopper", "folder"})
        self.assertIn(("/volume2/books/_download", "#sort", "watches"), lines(found))
        self.assertIn(("#pdfs", "/volume2/books/sorted", "output"), lines(found))
        self.assertIn(("#pdfs", "/volume2/books/_unsorted", "unprocessed"), lines(found))

    def test_two_spellings_of_a_folder_are_one_node(self):
        found = graph.to_graph(BOOKS)
        self.assertEqual(sorted(found.predecessors("/volume2/books/sorted")), ["#epubs", "#pdfs"])   # "sorted", ${BOOKS}/sorted

    def test_an_input_is_where_it_says_beside_nothing(self):
        found = opened(item("a", "${IN}/x"), variables={"IN": "books"})             # not a whole path: a rule's to say
        self.assertEqual(graph.input_of(found, "a"), "books/x")

    def test_a_folder_left_to_hopper_is_there_and_says_so(self):
        found = opened(item("a", "/v/x/in"))
        self.assertEqual(sorted((b, said) for _, b, said in found.out_edges("#a", data=True) for said in [dict(said)]),
                         [("/v/x/_unprocessed", {"exit": "unprocessed", "default": True}), ("/v/x/processed", {"exit": "output", "default": True})])

    def test_a_folder_nothing_uses_has_no_line(self):
        self.assertEqual(list(nx.isolates(graph.to_graph(BOOKS))), ["/volume2/books/receipts"])

    def test_the_env_files_values_are_where_the_folders_are(self):
        found = graph.to_graph(BOOKS, {"BOOKS": "/volume3/b", "PROCESSORS": "https://hush"})
        self.assertIn("/volume3/b/_download", found)
        self.assertNotIn("hush", graph.write(found))

    def test_a_variable_with_no_value_keeps_its_name(self):
        found = opened(item("a", "${IN}/x", "${IN}/y"), variables={"IN": None})
        self.assertEqual(lines(found), [("#a", "${IN}/y", "output"), ("${IN}/x", "#a", "watches")])


class FeedsTests(unittest.TestCase):
    def test_one_s_output_is_another_s_input(self):
        self.assertEqual(feeds(item("a", "/v/in", "/v/mid"), item("b", "/v/mid", "/v/out"), item("c", "/v/x", "/v/y")), [("a", "b")])

    def test_what_one_sets_aside_is_another_s_input(self):
        self.assertEqual(feeds(item("a", "/v/in", "/v/out", "/v/bad"), item("b", "/v/bad", "/v/out")), [("a", "b")])

    def test_a_splitter_s_line_says_which_files_go_that_way(self):
        found = graph.to_graph(BOOKS)
        self.assertEqual({b: said.get("files") for _, b, said in found.out_edges("#sort", data=True) if said["exit"] == "output"},
                         {"/volume2/books/.hopperstack/books": None, "/volume2/books/.hopperstack/books/pdfs": ["*.pdf"],
                          "/volume2/books/.hopperstack/books/epubs": ["*.epub", "*.mobi"]})

    def test_a_splitter_feeds_only_what_its_rules_reach(self):
        """Every pipe's folder is in the stack's own, also the ones another hopper fills."""
        box = "/v/.hopperstack/s"
        self.assertEqual(feeds(item("split", "/v/in", box, None, "*.pdf", "pdfs/{name}", "{ext}s/{name}"), item("pdfs", f"{box}/pdfs", "/v/1"),
                               item("audio", f"{box}/audio", "/v/2"), item("mp3s", f"{box}/mp3s", "/v/3"), item("take", "/v/new", f"{box}/audio")),
                         [("split", "mp3s"), ("split", "pdfs"), ("take", "audio")])

    def test_which_rule_puts_files_there(self):
        """Its field can be anything, so more than one can: each one's files are said, a rule with no globs as *."""
        box = "/v/out"
        found = opened(item("a", "/v/in", box, None, "*.pdf", "*.pdf", "x/{name}", "*.txt", "{ext}/{name}", "{parent}/{name}"), item("x", f"{box}/x"), item("y", f"{box}/y"))
        self.assertEqual([[said["files"] for said in found["#a"][f"{box}/{name}"].values()] for name in "xy"], [[["*.pdf", "*.txt", "*"]], [["*.txt", "*"]]])

    def test_a_rule_works_by_its_variables_values_and_is_said_by_their_names(self):
        made = Design("s", (item("a", "/v/in", "/v/out", None, "*.${EXT}", "${WHERE}/{name}"), item("b", "/v/out/films")), {"EXT": None, "WHERE": "tv"})
        found = graph.to_graph(made, {"EXT": "hush", "WHERE": "films"})
        self.assertEqual([line["files"] for line in found["#a"]["/v/out/films"].values()], [["*.${EXT}"]])
        self.assertNotIn("hush", graph.write(found))
        self.assertEqual(list(graph.feeds(graph.to_graph(made)).edges()), [])

    def test_two_splitters_share_the_stack_s_folder(self):
        box = "/v/.hopperstack/s"
        self.assertEqual(feeds(item("split", "/v/in", box, None, "*.pdf", "pdfs/{name}", "sort/{name}"), item("sort", f"{box}/sort", box, None, "*.mkv", "films/{name}"),
                               item("films", f"{box}/films", "/v/1"), item("pdfs", f"{box}/pdfs", "/v/2")),
                         [("sort", "films"), ("split", "pdfs"), ("split", "sort")])

    def test_choose_reaches_as_many_as_it_chooses_from(self):
        self.assertEqual(feeds(item("spread", "/v/in", "/v/out", None, "enc{choose:2}/{name}"), *(item(f"enc{n}", f"/v/out/enc{n}", "/v/x") for n in range(3))),
                         [("spread", "enc0"), ("spread", "enc1")])

    def test_the_same_folder_however_it_s_written_and_no_other(self):
        self.assertEqual(feeds(item("a", "/v/in/", "/v/mid/"), item("b", "/v/mid", "/v/out"), item("c", "/v/mid2", "/v/x")), [("a", "b")])

    def test_another_processor_could_use_any_folder_in_its_output(self):
        any_ = {"kind": "path", "location": "/dev/split"}
        self.assertEqual(feeds(item("a", "/v/in", "/v/out", process=any_), item("b", "/v/out/x/y"), item("c", "/v/outside")), [("a", "b")])

    def test_all_places_and_none_doesn_t(self):
        for name, expected in (("all", [("a", "b")]), ("none", [])):
            self.assertEqual(feeds(item("a", "/v/in", "/v/out", process={"kind": "standard", "name": name}), item("b", "/v/out/x")), expected)


class SaveTests(unittest.TestCase):
    def test_opened_and_saved_it_s_the_same(self):
        self.assertEqual(design.write(graph.to_design(graph.to_graph(BOOKS))), design.write(BOOKS))

    def test_whatever_is_in_it(self):
        for hoppers in (
                (item("a"),), (item("a", output="/v/out"),),                                     # not finished
                (item("a", "/v/in", "/v/same", "/v/same"),),                                     # two lines between the same two
                (item("a", "/v/x", "/v/x"),),                                                    # itself
                (item("a", "/v/in", "../y/out", "bad/"), item("b", "/v/in", "/y/out")),          # its own words for a folder
                (item("a", "/v/in", "/v/out", None, "x/y/{name}"), item("b", "/v/out/x"), item("c", "/v/out/x/y"))):
            made = Design("s", hoppers)
            self.assertEqual(design.write(graph.to_design(graph.to_graph(made))), design.write(made))

    def test_a_line_moved_is_a_folder_changed(self):
        found = graph.to_graph(BOOKS)
        found.remove_edge("#pdfs", "/volume2/books/sorted")
        found.add_edge("#pdfs", "/volume2/books/receipts", exit="output")
        saved = graph.to_design(found)
        self.assertEqual((saved.hoppers[1]["output"], saved.unattached_folders), ("${BOOKS}/receipts", ()))

    def test_random_stacks_come_back(self):
        dice = random.Random(5)
        places = ["/v/in", "/v/a", "/v/a/b", "/v/.hopperstack/s", "/v/.hopperstack/s/h1", "/v/.hopperstack/s/h2", "${X}/a", "sorted", "a", None]
        for _ in range(500):
            hoppers = tuple(item(f"h{n}", dice.choice([p for p in places if p is None or p[0] in "/$"]), dice.choice(places), dice.choice(places),
                                 *dice.choice([(), ("*.x", "h1/{name}"), ("{parent}/{name}",), ("*",)])) for n in range(dice.randint(1, 5)))
            made = Design("s", hoppers, {"X": dice.choice([None, "/v", "/w"])})
            self.assertEqual(design.write(graph.to_design(graph.to_graph(made))), design.write(made))


class AskTests(unittest.TestCase):
    def test_who_does_what_with_a_folder(self):
        found = graph.to_graph(BOOKS)
        self.assertEqual(graph.watching(found, "/volume2/books/_download"), ["sort"])
        self.assertEqual(graph.filling(found, "/volume2/books/sorted"), ["pdfs", "epubs"])
        self.assertEqual(graph.setting_aside(found, "/volume2/books/_unsorted"), ["sort", "pdfs"])

    def test_a_hopper_s_folders(self):
        """A splitter has a line to each folder it fills, and one output."""
        found = graph.to_graph(BOOKS)
        self.assertEqual([graph.input_of(found, "sort"), graph.exit_of(found, "sort", graph.OUTPUT), graph.exit_of(found, "sort", graph.UNPROCESSED)],
                         ["/volume2/books/_download", "/volume2/books/.hopperstack/books", "/volume2/books/_unsorted"])
        bare = opened(item("a"))
        self.assertEqual([graph.input_of(bare, "a"), graph.exit_of(bare, "a", graph.OUTPUT)], [None, None])

    def test_every_folder_a_hopper_fills(self):
        """Its output, and each one in it that another watches. Not where it sets files aside."""
        found = graph.to_graph(BOOKS)
        box = "/volume2/books/.hopperstack/books"
        self.assertEqual(graph.filled_by(found, "sort"), [box, f"{box}/pdfs", f"{box}/epubs"])
        self.assertEqual(graph.filled_by(found, "pdfs"), ["/volume2/books/sorted"])
        self.assertEqual(graph.filled_by(opened(item("a")), "a"), [])                    # with no input, there's no telling

    def test_what_a_hopper_runs(self):
        found = graph.to_graph(BOOKS)
        self.assertEqual([graph.runs(found, name).name for name in ("sort", "pdfs", "epubs")], ["move", "move", "topdf"])
        self.assertEqual(graph.runs(found, "sort").arguments[:2], ("*.pdf", "pdfs/{name}"))
        odd = opened(item("a", process={"kind": "git", "location": "${WHERE}"}), item("b", process={"kind": "path", "location": "/dev/x@y"}))
        self.assertEqual([graph.runs(odd, name).source.kind for name in "ab"], ["git", "path"])

    def test_circles_once_each_from_the_first_name(self):
        found = opened(item("b", "/v/2", "/v/1"), item("a", "/v/1", "/v/2"), item("c", "/v/3", "/v/3"), item("d", "/v/4", "/v/5"))
        self.assertEqual(graph.circles(found), [["a", "b"], ["c"]])

    def test_a_circle_goes_through_a_folder_once(self):
        """Nine that all fill the folder they all watch are nine circles, not each way to go round them."""
        found = opened(*(item(f"h{n}", "/v/a", "/v/a") for n in range(9)))
        self.assertEqual(graph.circles(found), [[f"h{n}"] for n in range(9)])

    def test_pipelines(self):
        """Joined by what one gives another, or by filling one folder; not by a folder of rejects nobody
        watches, nor by the one that holds every splitter's folders."""
        found = opened(item("a", "/v/1", "/v/2", "/v/bad"), item("b", "/v/2", "/v/out", "/v/bad"), item("c", "/v/3", "/v/out", "/v/bad"),
                       item("x", "/v/4", "/v/5", "/v/bad"), item("s1", "/v/6", "/v/.hopperstack/s", None, "*", "t1/{name}"), item("t1", "/v/.hopperstack/s/t1", "/v/7"),
                       item("s2", "/v/8", "/v/.hopperstack/s", None, "*", "t2/{name}"), item("t2", "/v/.hopperstack/s/t2", "/v/9"))
        self.assertEqual(graph.pipelines(found), [["a", "b", "c"], ["x"], ["s1", "t1"], ["s2", "t2"]])


class WriteTests(unittest.TestCase):
    def test_a_graph_s_text(self):
        """networkx's own form (node_link_data), a line for each hopper, node and edge, the hoppers in an array."""
        text = graph.write(graph.to_graph(BOOKS))
        found = json.loads(text)
        self.assertEqual(found["graph"]["variables"], {"BOOKS": "/volume2/books", "PROCESSORS": None})
        self.assertEqual(found["graph"]["hoppers"][1], {"name": "pdfs"})
        self.assertIn('    {"id": "#pdfs", "kind": "hopper"}', text)
        self.assertIn('    {"source": "#sort", "target": "/volume2/books/.hopperstack/books/pdfs", "exit": "output", "files": ["*.pdf"], "key": 0}', text)
        self.assertTrue(text.endswith("}\n"))

    def test_networkx_reads_it(self):
        made = graph.to_graph(BOOKS)
        read = nx.node_link_graph(json.loads(graph.write(made)), edges="edges")
        self.assertEqual(sorted(read.edges(keys=True)), sorted(made.edges(keys=True)))
        for hopper in read.graph.pop("hoppers"):
            read.nodes[graph.hopper_id(hopper["name"])]["hopper"] = hopper
        self.assertEqual(design.write(graph.to_design(read)), design.write(BOOKS))



class ReadTests(unittest.TestCase):
    """A .graph's text, back to the stack it was made from. It says some things twice, so one that was edited has to hold together."""
    ROOT = "/volume2/books"

    def back(self, text, values={}):
        found = graph.read(text)
        graph.check(found, values)
        return design.write(graph.to_design(found))

    def edited(self, *changes, of=BOOKS, values={}):
        """What's said of a .graph with some of its text changed."""
        text = graph.write(graph.to_graph(of, values))
        for old, new in changes:
            self.assertIn(old, text)
            text = text.replace(old, new)
        try:
            return self.back(text)
        except contract.ContractError as error:
            return str(error)

    def test_it_s_the_same_stack(self):
        self.assertEqual(self.back(graph.write(graph.to_graph(BOOKS))), design.write(BOOKS))

    def test_with_an_env_file_s_values_and_no_need_of_the_file(self):
        """What a folder's variables stand for is read off the folders: ${BOOKS}/sorted is /volume3/b/sorted there."""
        self.assertEqual(self.back(graph.write(graph.to_graph(BOOKS, {"BOOKS": "/volume3/b/"}))), design.write(BOOKS))
        two = Design("s", (item("a", "${ROOT}/${SHARE}/in", "${ROOT}/x"), item("b", "/srv/media/films/out", "${ROOT}/y/${SHARE}")), {"ROOT": None, "SHARE": None})
        self.assertEqual(self.back(graph.write(graph.to_graph(two, {"ROOT": "/srv", "SHARE": "media/films"}))), design.write(two))

    def test_random_stacks_come_back(self):
        dice = random.Random(6)
        places = ["/v/in", "/v/a", "/v/a/b", "/v/.hopperstack/s", "/v/.hopperstack/s/h1", "/v/.hopperstack/s/h2", "${X}/a", "${X}", "sorted", "a", "../up/", None]
        for _ in range(1000):
            hoppers = tuple(item(f"h{n}", dice.choice([p for p in places if p is None or p[0] in "/$"]), dice.choice(places), dice.choice(places),
                                 *dice.choice([(), ("*.x", "h1/{name}"), ("{parent}/{name}",), ("*",), ("${Y}/{name}",)])) for n in range(dice.randint(1, 5)))
            made = Design("s", hoppers, {"X": dice.choice([None, "/v", "/w"]), "Y": "h1"}, dice.choice([(), ("/v/spare",), ("${X}/spare",)]))
            values = dice.choice([{}, {"X": "/v"}, {"X": "/v/"}])
            self.assertEqual(self.back(graph.write(graph.to_graph(made, values)), values), design.write(made))

    def test_an_edit_that_holds_together(self):
        library = self.edited(('{"source": "#pdfs", "target": "/volume2/books/sorted"', '{"source": "#pdfs", "target": "/volume2/books/library"'),
                              ('{"id": "#epubs"', '{"id": "/volume2/books/library", "kind": "folder", "written": "${BOOKS}/library"},\n    {"id": "#epubs"'))
        self.assertEqual(library, design.write(Design("books", (SORT, {**PDFS, "output": "${BOOKS}/library"}, EPUBS), BOOKS.variables, BOOKS.unattached_folders)))

    def test_a_line_of_a_splitter_s_that_its_rules_don_t_make(self):
        pdfs, epubs, spare = (f"{self.ROOT}/{path}" for path in (".hopperstack/books/pdfs", ".hopperstack/books/epubs", "receipts"))
        line = f'{{"source": "#sort", "target": "{pdfs}", "exit": "output", "files": ["*.pdf"], "key": 0}},\n    '
        for said, *changes in (
                (f"#sort has a line to {epubs} with *.pdf on it, and its rules put *.epub *.mobi there", (f'"{pdfs}", "exit": "output", "files": ["*.pdf"]', f'"{epubs}", "exit": "output", "files": ["*.pdf"]')),
                (f"#sort has a line to {spare}, which no hopper watches", (f'"{pdfs}", "exit": "output", "files": ["*.pdf"]', f'"{spare}", "exit": "output", "files": ["*.pdf"]')),
                (f"#sort's rules put *.pdf in {pdfs}, and it has no line there", (line, "")),
                (f"#sort has a line to {self.ROOT}/_download, and none of its rules puts a file there", (f'"{pdfs}", "exit": "output", "files": ["*.pdf"]', f'"{self.ROOT}/_download", "exit": "output", "files": ["*.pdf"]')),
                ("#sort has no line to its output, only to folders in it", (f'{{"source": "#sort", "target": "{self.ROOT}/.hopperstack/books", "exit": "output", "key": 0}},\n    ', "")),
                (f"#sort has a line to {pdfs} with *.cbz on it, and its rules put *.pdf there", ('"files": ["*.pdf"]', '"files": ["*.cbz"]')),
                (f"#sort has a line to {epubs} with *.epub *.mobi on it, and its rules put *.epub there", ('"*.epub", "*.mobi", "epubs/{name}"', '"*.epub", "epubs/{name}"'))):
            with self.subTest(said):
                self.assertEqual(self.edited(*changes), said)

    def test_a_folder_that_isn_t_the_one_it_s_written_as(self):
        self.assertEqual(self.edited((f"{self.ROOT}/sorted", f"{self.ROOT}/library")), f"the folder {self.ROOT}/library is written as ${{BOOKS}}/sorted, which is another")
        self.assertEqual(self.edited((f"{self.ROOT}/sorted", "/volume3/books/sorted")), "the folder /volume3/books/sorted is written as ${BOOKS}/sorted, which is another")
        self.assertEqual(self.edited(('"written": "sorted"', '"written": "library"')), f"the folder {self.ROOT}/sorted is written as library, which is another")

    def test_a_folder_left_to_hopper_is_the_one_hopper_makes(self):
        left = Design("s", (item("a", "/v/in"),))
        moved = ('"target": "/v/processed", "exit"', '"target": "/v/x", "exit"'), ('"id": "/v/processed"', '"id": "/v/x"'), ('"written": "/v/processed"', '"written": "/v/x"')
        self.assertEqual(self.edited(*moved, of=left), "#a's output is left to hopper (default), which makes it /v/processed, not /v/x")

    def test_a_hopper_has_one_of_each_folder(self):
        """The one that's kept is said, and no guess is made of which was meant."""
        a = Design("s", (item("a", "/v/in", "/v/out", "/v/bad"), item("b", "/v/2", "/v/3", "/v/4")))
        self.assertEqual(self.edited(('{"source": "#a", "target": "/v/bad"', '{"source": "/v/2", "target": "#a", "key": 1},\n    {"source": "#a", "target": "/v/bad"'), of=a),
                         "#a has a line from /v/2 and one from /v/in: a hopper watches one folder")
        self.assertEqual(self.edited(('{"source": "#a", "target": "/v/bad"', '{"source": "#a", "target": "/v/4", "exit": "unprocessed", "key": 1},\n    {"source": "#a", "target": "/v/bad"'), of=a),
                         "#a has a line to /v/4 and one to /v/bad: a hopper has one unprocessed folder")

    def test_a_rule_s_variable_needs_the_values_it_was_written_with(self):
        made = Design("s", (item("a", "/v/in", "/v/out", None, "*.x", "${WHERE}/{name}"), item("b", "/v/out/films", "/v/z")), {"WHERE": "tv"})
        text = graph.write(graph.to_graph(made, {"WHERE": "films"}))
        self.assertEqual(self.back(text, {"WHERE": "films"}), design.write(made))
        with self.assertRaises(contract.ContractError) as refused:
            self.back(text)
        self.assertEqual(str(refused.exception), "#a has a line to /v/out/films, and none of its rules puts a file there (if an env file gives ${WHERE} another value, it's needed too)")

    def test_a_hopper_is_still_a_hopper(self):
        self.assertIn("pdfs: ", self.edited(('{"name": "pdfs"}', '{"name": "pdfs", "colour": "red"}')))

    def test_what_isn_t_a_graph(self):
        """Its own message for each, and never a crash: anybody can have edited it."""
        for text, said in (
                ("", "it isn't JSON"), ('{"graph": {}, "nodes": [], "nodes": []}', "nodes is there twice"), ("[]", "a .graph is an object"), ('{"graph": 1}', "a .graph is an object"), (design.write(BOOKS), "a .graph is an object"),
                ('{"graph": {"stack": "s", "hoppers": [1]}, "nodes": [], "edges": []}', "hoppers is a list of objects, each with its name"),
                ('{"graph": {"stack": "s", "hoppers": []}, "nodes": [{"id": "#a"}], "edges": []}', "nodes is a list of objects, each with its id and kind"),
                ('{"graph": {"stack": "s", "hoppers": []}, "nodes": [{"id": "/a", "kind": "folder"}], "edges": []}', "the folder /a has no written"),
                ('{"graph": {"stack": "s", "hoppers": []}, "nodes": [{"id": "/a", "kind": "box"}], "edges": []}', "/a is a box: a node is a hopper or a folder"),
                ('{"graph": {"stack": "s", "hoppers": []}, "nodes": [{"id": "#a", "kind": "hopper"}], "edges": []}', "there's a node for #a, and hoppers hasn't got it"),
                ('{"graph": {"stack": "s", "hoppers": [{"name": "a"}]}, "nodes": [], "edges": []}', "hoppers has a, and there's no node for #a"),
                ('{"graph": {"stack": "s", "hoppers": [{"name": "a"}, {"name": "a", "workspace": "/w"}]}, "nodes": [{"id": "#a", "kind": "hopper"}], "edges": []}', "hoppers has a twice"),
                ('{"graph": {"stack": "s", "hoppers": [{"name": "a"}]}, "nodes": [{"id": "#a", "kind": "hopper"}], "edges": [{"source": "/x", "target": "#a"}]}', "a line goes from /x to #a, and there's no node for /x"),
                ('{"graph": {"stack": "s", "hoppers": [{"name": "a"}]}, "nodes": [{"id": "#a", "kind": "hopper"}, {"id": "/x", "kind": "folder", "written": "/x"}], "edges": [{"source": "#a", "target": "/x"}]}',
                 "the line from #a to /x has no exit: output or unprocessed"),
                ('{"graph": {"stack": "s", "hoppers": [{"name": "a"}]}, "nodes": [{"id": "#a", "kind": "hopper"}, {"id": "/x", "kind": "folder", "written": "/x"}], "edges": [{"source": "#a", "target": "/x", "exit": []}]}',
                 "the line from #a to /x has no exit: output or unprocessed"),
                ('{"graph": {"stack": "s", "hoppers": []}, "nodes": [{"id": "/x", "kind": "folder", "written": "/x"}, {"id": "/y", "kind": "folder", "written": "/y"}], "edges": [{"source": "/x", "target": "/y"}]}',
                 "a line goes from /x to /y: it joins a hopper and a folder")):
            with self.subTest(said), self.assertRaises(contract.ContractError) as refused:
                self.back(text)
            self.assertIn(said, str(refused.exception))


if __name__ == "__main__":
    unittest.main()
