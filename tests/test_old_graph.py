"""The old graph: how a stack's hoppers join, from their folders (and move's rules) alone."""
import unittest

import helpers

from hopper.spec import contract
from hopper.spec import old_graph as graph
from hopper.spec.folders import chain_folder
from hopper.spec.old_graph import OUTPUT, UNPROCESSED, Graph, Node

SHARE = "/volume2/books"
SPLIT = chain_folder(SHARE, "media")                    # a splitter's output: holds its takers' folders


def pipe(taker, stack="media"):
    return chain_folder(SHARE, stack, taker)


def node(name, input, output, process="move", unprocessed=f"{SHARE}/_unsorted"):
    return Node(name, input, output, unprocessed, contract.read_process(process) if process else None)


def joined(*nodes):
    return sorted((e.feeder, e.taker, e.kind) for e in Graph(nodes).edges)


FILEBOT = "https://gitea.home.lan/hopper-processor/filebot.git@v1"
SPLITTER = node("split", f"{SHARE}/_download", SPLIT, "move *.pdf pdfs/{parent}/{name} *.epub epubs/{parent}/{name}")
PDFS = node("pdfs", pipe("pdfs"), f"{SHARE}/pdf")
EPUBS = node("epubs", pipe("epubs"), f"{SHARE}/epub")


assert helpers.REPO.is_dir()            # importing it puts the repository on the path


class EdgeTests(unittest.TestCase):
    def test_one_s_output_is_another_s_input(self):
        self.assertEqual(joined(node("a", "/v/in", "/v/mid"), node("b", "/v/mid", "/v/out"), node("c", "/v/x", "/v/y")),
                         [("a", "b", OUTPUT)])

    def test_several_fill_one(self):
        self.assertEqual(joined(node("a", "/v/1", "/v/mid"), node("b", "/v/2", "/v/mid"), node("c", "/v/mid", "/v/out")),
                         [("a", "c", OUTPUT), ("b", "c", OUTPUT)])

    def test_what_one_sets_aside_is_another_s_input(self):
        self.assertEqual(joined(node("tv", "/v/in", "/v/sorted", FILEBOT, "/v/aside"),
                                node("anime", "/v/aside", "/v/sorted", FILEBOT)), [("tv", "anime", UNPROCESSED)])

    def test_a_splitter_feeds_only_what_its_rules_reach(self):
        """Every chain folder of the stack is inside its output, also ones another hopper fills."""
        series = [node("take", f"{SHARE}/_new", pipe("audio"), FILEBOT), node("audio", pipe("audio"), f"{SHARE}/audio")]
        self.assertEqual(joined(SPLITTER, PDFS, EPUBS, *series),
                         [("split", "epubs", OUTPUT), ("split", "pdfs", OUTPUT), ("take", "audio", OUTPUT)])

    def test_two_splitters_share_the_stack_s_folder(self):
        second = node("sort", pipe("sort"), SPLIT, "move *.mkv films/{parent}/{name} *.pdf pdfs/{parent}/{name}")
        films = node("films", pipe("films"), f"{SHARE}/films")
        feeder = node("split", f"{SHARE}/_download", SPLIT, "move *.pdf pdfs/{parent}/{name} * sort/{parent}/{name}")
        g = Graph([feeder, second, films, PDFS])
        self.assertEqual(sorted((e.feeder, e.taker) for e in g.edges),
                         [("sort", "films"), ("sort", "pdfs"), ("split", "pdfs"), ("split", "sort")])
        self.assertEqual(g.circles(), [])

    def test_choose_reaches_as_many_as_it_chooses_from(self):
        self.assertEqual(joined(node("spread", "/v/in", SPLIT, "move * enc{choose:2}/{parent}/{name}"),
                                *(node(f"enc{n}", pipe(f"enc{n}"), "/v/out") for n in range(3))),
                         [("spread", "enc0", OUTPUT), ("spread", "enc1", OUTPUT)])

    def test_a_processor_that_isn_t_move_might_fill_any_folder_in_its_output(self):
        self.assertEqual(joined(node("a", "/v/in", "/v/split", FILEBOT), node("b", "/v/split/shots", "/v/out")),
                         [("a", "b", OUTPUT)])
        self.assertEqual(joined(node("a", "/v/in", "/v/split", None), node("b", "/v/split/shots", "/v/out")),
                         [("a", "b", OUTPUT)])                          # none chosen: move, as they arrived

    def test_a_name_that_only_begins_the_same_isn_t_inside(self):
        self.assertEqual(joined(node("a", "/v/in", "/v/out"), node("b", "/v/out2", "/v/x")), [])


class CircleTests(unittest.TestCase):
    def test_each_once_however_it_s_reached(self):
        g = Graph([node("b", "/v/1", "/v/2"), node("a", "/v/2", "/v/1"), node("c", "/v/2", "/v/3")])
        self.assertEqual(g.circles(), [["a", "b"]])

    def test_a_hopper_feeding_itself(self):
        self.assertEqual(Graph([node("a", "/v/1", "/v/1")]).circles(), [["a"]])

    def test_through_what_s_set_aside(self):
        g = Graph([node("a", "/v/1", "/v/out", unprocessed="/v/2"), node("b", "/v/2", "/v/1")])
        self.assertEqual(g.circles(), [["a", "b"]])


class FolderTests(unittest.TestCase):
    def test_who_uses_each(self):
        found = Graph([SPLITTER, PDFS, EPUBS]).folders
        split, pdfs = found[SPLIT], found[pipe("pdfs")]
        self.assertEqual((split.filled_by, split.watched_by, split.holds), (["split"], [], [pipe("pdfs"), pipe("epubs")]))
        self.assertEqual((pdfs.filled_by, pdfs.watched_by, pdfs.within), (["split"], ["pdfs"], [SPLIT]))
        self.assertEqual(found[f"{SHARE}/_unsorted"].set_aside_by, ["split", "pdfs", "epubs"])

    def test_a_trailing_slash_is_the_same_folder(self):
        self.assertEqual(joined(node("a", "/v/in/", "/v/mid/"), node("b", "/v/mid", "/v/out")), [("a", "b", OUTPUT)])


class LaneTests(unittest.TestCase):
    def test_a_lane_is_what_folders_join_each_with_its_depth(self):
        lanes = Graph([SPLITTER, PDFS, EPUBS, node("films", "/v/in", "/v/films")]).lanes()
        self.assertEqual([lane.hoppers for lane in lanes], [["split", "epubs", "pdfs"], ["films"]])
        depth = lanes[0].depth
        self.assertEqual([depth[graph.hopper_id(n)] for n in ("split", "pdfs", "epubs")], [1, 3, 3])
        self.assertEqual([depth[graph.folder_id(p)] for p in (f"{SHARE}/_download", pipe("pdfs"), f"{SHARE}/pdf")],
                         [0, 2, 4])

    def test_the_stack_s_own_folder_isn_t_drawn_only_its_branches(self):
        """Every splitter of a stack has it as its output, so it would join them all."""
        other = node("sort", f"{SHARE}/_new", SPLIT, "move *.mkv films/{parent}/{name}")
        films = node("films", pipe("films"), f"{SHARE}/films")
        lanes = Graph([SPLITTER, PDFS, EPUBS, other, films]).lanes()
        self.assertEqual([lane.hoppers for lane in lanes], [["split", "epubs", "pdfs"], ["sort", "films"]])
        self.assertNotIn(graph.folder_id(SPLIT), lanes[0].depth)
        self.assertIn((graph.hopper_id("split"), graph.folder_id(pipe("pdfs")), "out"), lanes[0].lines)
        alone, = Graph([SPLITTER]).lanes()                      # with no taker yet, it's all there is to draw
        self.assertIn((graph.hopper_id("split"), graph.folder_id(SPLIT), "out"), alone.lines)

    def test_a_folder_someone_named_is_drawn_with_its_branches_inside(self):
        a, b = node("a", "/v/in", "/v/split", "move * shots/{name}"), node("b", "/v/split/shots", "/v/out")
        lane, = Graph([a, b]).lanes()
        self.assertIn((graph.folder_id("/v/split"), graph.folder_id("/v/split/shots"), "inside"), lane.lines)

    def test_sharing_an_unprocessed_folder_doesn_t_join_two_hoppers_unless_one_watches_it(self):
        a, b = node("a", "/v/1", "/v/2", unprocessed="/v/left"), node("b", "/v/3", "/v/4", unprocessed="/v/left")
        self.assertEqual([lane.hoppers for lane in Graph([a, b]).lanes()], [["a"], ["b"]])
        c = node("c", "/v/left", "/v/5", unprocessed="/v/junk")
        lanes = Graph([a, b, c]).lanes()
        self.assertEqual([lane.hoppers for lane in lanes], [["a", "b", "c"]])
        self.assertIn((graph.hopper_id("a"), graph.folder_id("/v/left"), "aside"), lanes[0].lines)

    def test_a_circle_is_still_drawn(self):
        lanes = Graph([node("a", "/v/1", "/v/2"), node("b", "/v/2", "/v/1")]).lanes()
        self.assertEqual([lane.hoppers for lane in lanes], [["a", "b"]])


class NodeTests(unittest.TestCase):
    def test_from_a_hopper_its_defaults_filled_in(self):
        self.assertEqual(graph.node(contract.Hopper("movies", "/v/_download", output="sorted")),
                         Node("movies", "/v/_download", "/v/sorted", "/v/_unprocessed", None))


if __name__ == "__main__":
    unittest.main()
