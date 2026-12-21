"""The contract: a hopper read from its environment, and written back."""
import unittest

from helpers import REPO  # noqa: F401  (puts the repository on the path)

from hopper.spec import contract
from hopper.spec.contract import (FOLDER, GIT, HOPPER, MOVE, Command, ContractError, Hopper, Processor,
                             Source, environment, read, source)

FILEBOT = "https://gitea.home.lan/hopper-processor/filebot.git"


def env(**more):
    base = {"HOPPER_NAME": "movies", "HOPPER_INPUT": "/volume2/movies/_download"}
    base.update({"HOPPER_" + k.upper(): v for k, v in more.items()})
    return base


class SourceTests(unittest.TestCase):

    def test_a_first_word_says_where_code_comes_from(self):
        self.assertEqual(source("move"), Source(HOPPER, "move"))
        self.assertEqual(source(FILEBOT + "@v1.0"), Source(GIT, FILEBOT, "v1.0"))
        self.assertEqual(source("git@gitea:hopper/filebot.git"), Source(GIT, "git@gitea:hopper/filebot.git"))
        self.assertEqual(source("file:///volume1/git/print.git@v2"),
                         Source(GIT, "file:///volume1/git/print.git", "v2"))
        self.assertEqual(source("/volume1/steps/stash.py"), Source(FOLDER, "/volume1/steps/stash.py"))
        self.assertEqual(source("/volume1/procs/tv/"), Source(FOLDER, "/volume1/procs/tv"))
        with self.assertRaisesRegex(ContractError, "absolute path"):
            source("procs/tv")
        with self.assertRaises(ContractError):
            source(FILEBOT + "@")

    def test_names(self):
        self.assertEqual(source(FILEBOT + "@v1").name, "filebot")
        self.assertEqual(source("git@gitea:hopper/print.git").name, "print")
        self.assertEqual(source("/volume1/steps/stash.py").name, "stash.py")
        self.assertEqual(str(source(FILEBOT + "@v1")), FILEBOT + "@v1")


class ReadTests(unittest.TestCase):

    def test_the_shape_and_the_rest(self):
        h = read(env(output="/volume2/movies/sorted", max_files="25") | {"FILEBOT_IDS": "ids.txt"})
        self.assertEqual((h.name, h.input, h.output, h.unprocessed, h.workspace),
                         ("movies", "/volume2/movies/_download", "/volume2/movies/sorted", None, None))
        self.assertEqual(h.settings, {"HOPPER_MAX_FILES": "25", "FILEBOT_IDS": "ids.txt"})
        self.assertIsNone(h.process)
        self.assertEqual(h.postprocess, ())

    def test_a_processor_by_its_source(self):
        h = read(env(process=f'{FILEBOT}@v1.0 TheMovieDB "{{ny}} {{vf}}"\n--file-filter "f.video"'))
        self.assertEqual(h.process, Command(Source(GIT, FILEBOT, "v1.0"),
                                            ("TheMovieDB", "{ny} {vf}", "--file-filter", "f.video")))

    def test_hoppers_own_processor_by_any_of_its_names(self):
        self.assertEqual(read(env(process="move *.mkv {parent}/{name}")).process,
                         Command(Source(HOPPER, MOVE), ("*.mkv", "{parent}/{name}")))
        self.assertEqual(read(env(process="copy *.mkv")).process.label, "copy *.mkv")
        none = read(env(process="none")).process
        self.assertEqual((none.source, none.arguments, none.label), (Source(HOPPER, MOVE), ("",), "none"))
        every = read(env(process="all")).process
        self.assertEqual((every.source, every.arguments, every.label), (Source(HOPPER, MOVE), ("*",), "all"))

    def test_words_that_mean_nothing_now_say_what_to_write(self):
        for written, words in ((".", "isn't hopper's own processor"),
                               ("filebot", "isn't hopper's own processor"),
                               ("none *.mkv", "none places nothing, so it takes no arguments"),
                               ("all *.mkv", "all places every file, .*takes no arguments")):
            with self.subTest(written), self.assertRaisesRegex(ContractError, words):
                read(env(process=written))

    def test_steps(self):
        h = read(env(postprocess="cleanup *.nfo; https://g/hopper-postprocessor/print.git@v1 /x;\n"
                                 "/volume1/steps/stash /data\nnotify"))
        self.assertEqual([(s.name, s.source.kind, s.arguments) for s in h.postprocess], [
            ("cleanup", HOPPER, ("*.nfo",)), ("print", GIT, ("/x",)),
            ("stash", FOLDER, ("/data",)), ("notify", HOPPER, ())])
        self.assertEqual(read(env(postprocess="none")).postprocess, ())
        self.assertTrue(read(env(postprocess="delete")).deletes_input)

    def test_steps_that_cant_be(self):
        for written, words in (("calibre-add", "isn't one of hopper's own steps"),
                               ("*", "isn't one of hopper's own steps"),
                               ("cleanup; none", "stands alone"),
                               ("all", "isn't one of hopper's own steps"),
                               ("https://g/a/notify.git", "one of hopper's own steps"),
                               ("https://g/a/print.git; /x/print", "two steps are called print"),
                               ("jellyfin", r"postprocessor of its own, \$\{POSTPROCESSORS\}/jellyfin.git"),
                               ("notify; webhook http://x", r"\$\{POSTPROCESSORS\}/webhook.git")):
            with self.subTest(written), self.assertRaisesRegex(ContractError, words):
                read(env(postprocess=written))

    def test_jellyfin_and_webhook_from_their_repositories(self):
        steps = read(env(postprocess="notify; https://g/p/jellyfin.git@v1.0; /x/webhook http://h")).postprocess
        self.assertEqual([(step.name, step.source.kind) for step in steps],
                         [("notify", HOPPER), ("jellyfin", GIT), ("webhook", FOLDER)])

    def test_name_and_input_are_required(self):
        with self.assertRaises(ContractError):
            read({"HOPPER_NAME": "movies"})


class EnvironmentTests(unittest.TestCase):

    def test_each_undoes_the_other(self):
        written = env(output="sorted", workspace="/w", process=f"{FILEBOT}@v1 'a b' \"it's\" $5",
                      postprocess="cleanup '*.nfo'; https://g/p/print.git@v2; notify",
                      max_files="25") | {"FILEBOT_IDS": "ids.txt"}
        h = read(written)
        self.assertEqual(read(environment(h)), h)
        for process in ("none", "all", "copy *.mkv", "move \"\"", "/volume1/p/tv x"):
            with self.subTest(process):
                h = read(env(process=process))
                self.assertEqual(read(environment(h)), h)

    def test_unset_stays_unset(self):
        self.assertEqual(environment(Hopper("movies", "/in")),
                         {"HOPPER_NAME": "movies", "HOPPER_INPUT": "/in"})


class ProcessorTests(unittest.TestCase):

    def test_what_a_processor_says_about_itself(self):
        self.assertEqual(Processor.read('consumes = true\n[needs]\ndocker = true\n'), Processor(True, True))
        self.assertEqual(Processor.read('about = "x"\n'), Processor(None, None))
        with self.assertRaises(ContractError):
            Processor.read("consumes = ")


class LibraryTests(unittest.TestCase):

    def test_the_library_steps_are_the_librarys_files(self):
        folder = REPO / "library" / "postprocessors"
        self.assertEqual(sorted(p.name for p in folder.iterdir()), sorted(contract.LIBRARY_STEPS))
        for step in contract.LIBRARY_STEPS:                  # each like anyone's: NAME/postprocess
            self.assertTrue((folder / step / "postprocess").is_file(), step)


if __name__ == "__main__":
    unittest.main()
