"""The FileBot module when FileBot can't choose: ids.txt, the second run by ID, the lookup.

Run through hopper (the real manager, job folders, .reasons, why.txt and retry)
and by hand, with stand-ins for docker and FileBot (tests/bin): what's tested is
the module's plumbing, not FileBot. The questions are like the ones seen on the
NAS: "[SubsPlease] Dandadan - 13 (1080p).mkv" fits both DAN DA DAN and Dandan.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import unittest

from helpers import FAKE_BIN, REPO, Env, temp_root

from hopper import inbox
from hopper.model import JobState, Outcome

MODULE = REPO / "examples" / "modules" / "hopper-filebot"
TV = '. TheTVDB "{n}/{n} - {s00e00} - {t}"'
SHOWS = [
    {"id": 353712, "name": "DAN DA DAN", "year": "2024", "network": "MBS", "words": ["dandadan"]},
    {"id": 300832, "name": "Dandan", "year": "2008", "network": "NHK",
     "words": ["dandadan", "dandan"]},
]
QUESTION = "DAN DA DAN | Dandan"
EP = "DAN DA DAN (2024)/[SubsPlease] Dandadan - {} (1080p).mkv"


def load_ids():
    """The module's _ids.py, without leaving a __pycache__ in the module's folder."""
    spec = importlib.util.spec_from_file_location("filebot_ids", MODULE / "_ids.py")
    mod = importlib.util.module_from_spec(spec)
    before, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = before
    return mod


ids = load_ids()


def ask(env, action, **fields):
    rid = inbox.submit(env.data / "requests", action, by="test", **fields)
    env.tick()
    return inbox.wait(env.data / "requests", rid, seconds=0)


class ThroughHopperTests(unittest.TestCase):
    def tv(self, shows=SHOWS, process=TV, **extra):
        root = temp_root()
        self.addCleanup(shutil.rmtree, root, True)
        (root / "shows.json").write_text(json.dumps(shows))
        env = Env(self, name="tv", process=process, extra_env={
            "FILEBOT_LICENSE": "/volume1/docker/hopper/FileBot.psm",
            "FAKE_FILEBOT_SHOWS": str(root / "shows.json"),
            "FAKE_FILEBOT_NOTHING_EXIT": "3", **extra})
        shutil.rmtree(env.module)
        shutil.copytree(MODULE, env.module)
        env.start()
        env.tick()
        return env

    def ids_txt(self, env, text):
        path = env.scratch / "filebot" / "ids.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def why(self, env, job):
        return (env.unprocessed / job.name / "why.txt").read_text()

    def drop_episodes(self, env, *numbers):
        for n in numbers:
            env.drop(EP.format(n), f"ep{n}")

    def test_a_question_with_no_answer_is_left_with_the_lines_to_add(self):
        env = self.tv()
        self.drop_episodes(env, 13, 14)
        env.drop("Some.Movie.2020.1080p/Some.Movie.2020.1080p.mkv", "movie")
        job = env.process()
        log = env.log(job)
        self.assertEqual(job.state, JobState.DONE, log)              # not a failure
        self.assertEqual(env.files(env.processed), {"Some Movie (2020).mkv": "movie"})
        self.assertEqual(env.outcomes(job)[EP.format(13)][0], Outcome.UNPROCESSED)
        ids_path = env.scratch / "filebot" / "ids.txt"
        why = self.why(env, job)
        self.assertIn(f"FileBot couldn't choose: {QUESTION}. Add one line to {ids_path}", why)
        self.assertIn(f'"353712 | {QUESTION}" (DAN DA DAN, 2024)', why)
        self.assertIn(f'"300832 | {QUESTION}" (Dandan, 2008)', why)
        self.assertIn(f"To choose, add one of these lines to {ids_path}, then retry the job "
                      f"(hopper tv retry {job.name})", log)
        self.assertIn(f"353712 | {QUESTION}    # DAN DA DAN, 2024, MBS, "
                      "https://thetvdb.com/dereferrer/series/353712", log)
        self.assertIn(f"300832 | {QUESTION}    # Dandan, 2008, NHK", log)
        self.assertFalse(ids_path.exists())                          # only you write it
        self.assertIn("-filebot-lookup", env.docker_log.read_text())

    def test_an_answer_then_retry_and_from_then_on_by_itself(self):
        env = self.tv()
        self.drop_episodes(env, 13, 14)
        first = env.process()
        self.assertEqual(set(env.files(env.unprocessed / first.name)) - {"why.txt"},
                         {EP.format(13), EP.format(14)})
        self.ids_txt(env, f"# my answers\n353712 | {QUESTION}    # DAN DA DAN, 2024\n")
        answer = ask(env, "retry", job=first.name)
        self.assertTrue(answer["ok"], answer)
        env.finish()
        env.run_until(lambda: len(env.files(env.processed)) == 2)
        self.assertEqual(env.files(env.processed), {
            "DAN DA DAN/DAN DA DAN - 13.mkv": "ep13", "DAN DA DAN/DAN DA DAN - 14.mkv": "ep14"})
        again = env.db.jobs.recent(kind="job", limit=1)[0]
        self.assertNotEqual(again.name, first.name)
        log = env.log(again)
        self.assertIn(f"ids.txt: {{tvdb-353712}} for {QUESTION}: 2 files for a second run", log)
        self.assertIn(f"second run: {{tvdb-353712}} for {QUESTION}: 2 of 2 matched", log)
        self.assertIn("-filebot-ids", env.docker_log.read_text())
        self.assertNotIn("-filebot-lookup", log)             # an answered question isn't looked up

        # Next week's episode: the same question, answered already.
        self.drop_episodes(env, 15)
        week = env.process()
        self.assertEqual(week.state, JobState.DONE, env.log(week))
        self.assertEqual(env.files(env.processed)["DAN DA DAN/DAN DA DAN - 15.mkv"], "ep15")
        self.assertEqual(env.outcomes(week)[EP.format(15)][0], Outcome.PROCESSED)

    def test_the_candidates_in_another_order_are_the_same_question(self):
        env = self.tv(FAKE_FILEBOT_REVERSE="1")             # FileBot says [Dandan, DAN DA DAN]
        self.ids_txt(env, f"353712 | {QUESTION}\n")
        self.drop_episodes(env, 13)
        job = env.process()
        self.assertIn("Dandan, DAN DA DAN]", env.log(job))
        self.assertEqual(list(env.files(env.processed)), ["DAN DA DAN/DAN DA DAN - 13.mkv"])

    def test_a_new_candidate_makes_a_new_question(self):
        shows = SHOWS + [{"id": 999001, "name": "Dandadan Recap", "year": "2026",
                          "words": ["dandadan"]}]
        env = self.tv(shows=shows)
        self.ids_txt(env, f"353712 | {QUESTION}\n")         # answers the old question only
        self.drop_episodes(env, 13)
        job = env.process()
        self.assertEqual(env.files(env.processed), {})
        why = self.why(env, job)
        self.assertIn("FileBot couldn't choose: DAN DA DAN | Dandan | Dandadan Recap", why)
        # Three offers don't fit in the 300 characters hopper keeps of a reason: the log has them.
        self.assertIn("The job's log has the line to add", why)
        self.assertIn("999001 | DAN DA DAN | Dandan | Dandadan Recap    # Dandadan Recap, 2026",
                      env.log(job))

    def test_lines_that_cant_be_used_are_said_and_skipped(self):
        env = self.tv()
        path = self.ids_txt(env, "\n".join([
            f"abc | {QUESTION}",                            # not an ID
            "353712 | DAN DA DAN",                          # one candidate isn't a question
            f"353712 | {QUESTION}",
            "300832 | Dandan | DAN DA DAN",                # the same question, another answer
            "  # a comment, and a blank line:", "",
        ]) + "\n")
        self.drop_episodes(env, 13)
        job = env.process()
        log = env.log(job)
        self.assertIn(f"{path}: line 1: 'abc' isn't an ID (digits only)", log)
        self.assertIn(f"{path}: line 2: after the ID come the candidates", log)
        self.assertIn(f"{path}: line 4: Dandan | DAN DA DAN already has 353712 (line 3); "
                      "neither is used until one goes", log)
        self.assertEqual(env.files(env.processed), {})          # neither answer was used
        self.assertIn("FileBot couldn't choose", self.why(env, job))

    def test_when_the_lookup_fails_the_reason_still_says_what_to_do(self):
        env = self.tv(FAKE_FILEBOT_LOOKUP_FAIL="3")
        self.drop_episodes(env, 13)
        job = env.process()
        log = env.log(job)
        self.assertEqual(job.state, JobState.DONE, log)
        self.assertIn("the lookup of the candidates' IDs failed (exit 3)", log)
        self.assertIn(f"ID | {QUESTION}    # DAN DA DAN: the lookup didn't work, find its ID "
                      "by hand", log)
        self.assertIn("The job's log has the line to add", self.why(env, job))

    def test_a_real_exit_3_fails_the_job(self):
        env = self.tv(FAKE_FILEBOT_FAIL="3")
        self.drop_episodes(env, 13)
        job = env.process()
        self.assertEqual(job.state, JobState.FAILED)
        self.assertIn("failed with exit code 3", job.reason)

    def test_exit_3_saying_it_matched_nothing_finishes_the_job(self):
        env = self.tv(shows=[])
        env.drop("home video/clip.mkv", "clip")
        job = env.process()
        self.assertEqual(job.state, JobState.DONE, env.log(job))
        self.assertIn("renamed nothing (exit 3): no confident match", env.log(job))
        self.assertTrue((env.unprocessed / job.name / "home video" / "clip.mkv").exists())

    def test_exit_1_fails_unless_filebot_says_it_matched_nothing(self):
        env = self.tv(FAKE_FILEBOT_FAIL="1")
        env.drop("home video/clip.mkv", "clip")
        self.assertEqual(env.process().state, JobState.FAILED)
        env = self.tv(shows=[], FAKE_FILEBOT_NOTHING_EXIT="1")
        env.drop("home video/clip.mkv", "clip")
        self.assertEqual(env.process().state, JobState.DONE)

    def test_a_second_run_that_doesnt_match_puts_the_files_back_as_they_came(self):
        env = self.tv(FAKE_FILEBOT_IGNORE_MARKER="1")         # a FileBot that ignores the ID
        self.ids_txt(env, f"353712 | {QUESTION}\n")
        self.drop_episodes(env, 13)
        job = env.process()
        self.assertEqual(job.state, JobState.DONE, env.log(job))
        self.assertEqual(env.files(env.unprocessed / job.name)[EP.format(13)], "ep13")  # raw
        self.assertIn("FileBot didn't match it by ID either ({tvdb-353712} from ids.txt)",
                      self.why(env, job))
        self.assertIn("FILEBOT_ID_MARKER", self.why(env, job))

    def test_a_failed_second_run_keeps_the_first_runs_work(self):
        env = self.tv(FAKE_FILEBOT_FAIL_SECOND="3")
        self.ids_txt(env, f"353712 | {QUESTION}\n")
        self.drop_episodes(env, 13)
        env.drop("Some.Movie.2020.1080p/Some.Movie.2020.1080p.mkv", "movie")
        job = env.process()
        self.assertEqual(job.state, JobState.DONE, env.log(job))
        self.assertEqual(env.files(env.processed), {"Some Movie (2020).mkv": "movie"})
        self.assertIn("second run, by ID ({tvdb-353712} from ids.txt), failed (exit 3)",
                      self.why(env, job))

    def test_another_way_of_writing_the_id(self):
        env = self.tv(FILEBOT_ID_MARKER="%dbid-%id")
        self.ids_txt(env, f"353712 | {QUESTION}\n")
        self.drop_episodes(env, 13)
        job = env.process()
        self.assertIn("DAN DA DAN (2024) tvdbid-353712", env.log(job))
        self.assertEqual(list(env.files(env.processed)), ["DAN DA DAN/DAN DA DAN - 13.mkv"])

    def test_a_marker_without_the_id_is_said(self):
        env = self.tv(FILEBOT_ID_MARKER="{tvdb}")
        self.ids_txt(env, f"353712 | {QUESTION}\n")
        self.drop_episodes(env, 13)
        job = env.process()
        self.assertEqual(env.files(env.processed), {})
        self.assertIn("ids.txt has 353712 for it, but FILEBOT_ID_MARKER ('{tvdb}') has no %id",
                      self.why(env, job))

    def test_a_database_the_module_cant_give_ids_to(self):
        env = self.tv(process='. OMDb "{ny}"')
        self.drop_episodes(env, 13)
        job = env.process()
        self.assertIn("ids.txt works with --db TheTVDB, TheMovieDB, TheMovieDB::TV and AniDB, "
                      "not OMDb", self.why(env, job))
        self.assertNotIn("-filebot-lookup", env.docker_log.read_text())

    def test_movies_by_their_tmdb_id(self):
        films = [{"id": 1091, "name": "The Thing", "year": "1982", "words": ["the thing"]},
                 {"id": 60935, "name": "The Thing", "year": "2011", "words": ["the thing"]}]
        env = self.tv(shows=films, process='. TheMovieDB "{ny}"')
        env.drop("The.Thing.1982.1080p/The.Thing.1982.1080p.mkv", "thing")
        job = env.process()
        log = env.log(job)
        self.assertIn("1091  | The Thing | The Thing    # The Thing, 1982, "
                      "https://www.themoviedb.org/movie/1091", log)
        self.assertIn("60935 | The Thing | The Thing    # The Thing, 2011", log)
        self.ids_txt(env, "1091 | The Thing | The Thing\n")
        self.assertTrue(ask(env, "retry", job=job.name)["ok"])
        env.finish()
        env.run_until(lambda: bool(env.files(env.processed)))
        again = env.db.jobs.recent(kind="job", limit=1)[0]
        self.assertIn("The.Thing.1982.1080p {tmdb-1091}", env.log(again))
        self.assertEqual(env.files(env.processed), {"The Thing (1982).mkv": "thing"})

    def test_a_dry_run_reports_the_second_run_and_places_nothing(self):
        env = self.tv()
        self.ids_txt(env, f"353712 | {QUESTION}\n")
        env.drop(EP.format(13), "ep13")
        self.assertTrue(ask(env, "pause")["ok"])                  # no real job: a dry run only
        answer = ask(env, "dry_run")
        self.assertTrue(answer["ok"], answer)
        env.finish()
        dry = env.db.jobs.recent(kind="dry", limit=1)[0]
        self.assertEqual(dry.state, JobState.DONE, env.log(dry))
        self.assertIn(f"second run: {{tvdb-353712}} for {QUESTION}: 1 of 1 matched", env.log(dry))
        self.assertEqual(env.files(env.processed), {})
        self.assertTrue((env.watch / EP.format(13)).exists())      # the input is never touched
        self.assertFalse(any(p.name.startswith("tv-") for p in env.scratch.iterdir()))


class ByHandTests(unittest.TestCase):
    def setUp(self):
        self.root = temp_root()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.job = self.root / "t"
        self.input = self.job / "input"
        self.output = self.job / "output"
        self.input.mkdir(parents=True)
        self.output.mkdir()
        (self.root / "shows.json").write_text(json.dumps(SHOWS))
        self.env = {"PATH": f"{FAKE_BIN}:{os.environ['PATH']}",
                    "DOCKER_LOG": str(self.root / "docker.log"),
                    "HOPPER_WORKSPACE": str(self.root / "workspace"),
                    "FAKE_FILEBOT_SHOWS": str(self.root / "shows.json"),
                    "FAKE_FILEBOT_NOTHING_EXIT": "3",
                    "FILEBOT_LICENSE": "/volume1/docker/hopper/FileBot.psm",
                    "SUDO_UID": "1026", "SUDO_GID": "100"}

    def run_it(self, script, *args, **env):
        return subprocess.run([str(MODULE / script), *map(str, args)], env={**self.env, **env},
                              capture_output=True, text=True, timeout=30)

    def test_by_hand_the_job_folder_is_left_as_it_was_but_for_the_results(self):
        (self.input / "DAN DA DAN (2024)").mkdir()
        (self.input / EP.format(13)).write_text("ep13")
        done = self.run_it("process.sh", self.input, self.output, "TheTVDB", "{n}")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("then run the job again", done.stdout)
        self.assertEqual(sorted(p.name for p in self.job.iterdir()), [".reasons", "input", "output"])
        (self.root / "workspace" / "filebot" / "ids.txt").write_text(f"353712 | {QUESTION}\n")
        (self.job / ".reasons").unlink()
        done = self.run_it("process.sh", self.input, self.output, "TheTVDB", "{n}")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([p.relative_to(self.output).as_posix() for p in self.output.rglob("*.mkv")],
                         ["DAN DA DAN/DAN DA DAN - 13.mkv"])
        self.assertEqual(sorted(p.name for p in self.job.iterdir()), ["input", "output"])
        self.assertEqual(list(self.input.rglob("*")), [])           # emptied folders went too

    def test_extra_arguments_go_to_filebot_and_the_modules_own_are_refused(self):
        (self.input / "Some.Movie.2020.1080p.mkv").write_text("movie")
        done = self.run_it("process.sh", self.input, self.output, "TheMovieDB", "{ny}",
                           "--lang", "de", "--file-filter", "f.video")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("--lang de --file-filter f.video", (self.root / "docker.log").read_text())
        done = self.run_it("process.sh", self.input, self.output, "TheMovieDB", "{ny}",
                           "--action", "copy")
        self.assertEqual(done.returncode, 2)
        self.assertIn("--action is the module's to set", done.stderr)

    def test_lookup_by_hand(self):
        done = self.run_it("lookup.sh", "TheTVDB", "Dandan", "DAN DA DAN")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("   300832  Dandan, 2008, NHK  https://thetvdb.com/dereferrer/series/300832",
                      done.stdout)
        self.assertIn("   353712  DAN DA DAN, 2024, MBS", done.stdout)
        done = self.run_it("lookup.sh", "TheTVDB", "Nothing Like It")
        self.assertEqual(done.returncode, 1)
        self.assertIn("Nothing Like It: nothing found", done.stdout)


class IdsTests(unittest.TestCase):
    """_ids.py's reading of FileBot's lines and of ids.txt."""

    def setUp(self):
        self.root = temp_root()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.input = self.root / "input"
        (self.input / "Rel: [A] cut").mkdir(parents=True)
        (self.input / "Rel: [A] cut" / "x.mkv").write_text("x")
        (self.input / "loose.mkv").write_text("y")

    def test_filebots_lines(self):
        text = "\n".join([
            "Multiple options for ambiguous file path: /scratch/job/input/Rel: [A] cut/x.mkv: [A, B]",
            "Multiple Options: /scratch/job/input/loose.mkv: [Doctor Who (2005), Doctor Who]",
            "Multiple options for ambiguous file path: /scratch/job/input/gone.mkv: [A, B]",
            "Multiple options for ambiguous file path: /scratch/job/input/loose.mkv: [Only One]",
            "CmdlineException: Multiple options: Force auto-select requires non-strict: [A, B]",
        ])
        self.assertEqual(ids.parse_ambiguous(text, "/scratch/job/input", self.input), [
            ("Rel: [A] cut/x.mkv", ["A", "B"]),
            ("loose.mkv", ["Doctor Who (2005)", "Doctor Who"])])

    def test_ids_txt(self):
        path = self.root / "ids.txt"
        path.write_text("# answers\n"
                        "12 | B | A   # comment\n"
                        "12|A|B\n"                                  # the same answer again: fine
                        "34 | Show #1 | Show#2 #comment\n"          # a # in a name
                        "\n")
        chosen, problems = ids.read_ids(path)
        self.assertEqual(problems, [])
        self.assertEqual(chosen, {("A", "B"): "12", ("Show #1", "Show#2 #comment"): "34"})
        self.assertEqual(ids.read_ids(self.root / "none.txt"), ({}, []))

    def test_a_candidate_with_a_year_filebot_gave_it(self):
        hits = [ids.Hit("My Dress-Up Darling (2024)", "1", "My Dress-Up Darling", "2024", ""),
                ids.Hit("My Dress-Up Darling (2024)", "2", "My Dress-Up Darling", "2022", ""),
                ids.Hit("Oshi no Ko", "3", "OSHI NO KO", "2023", "")]
        self.assertEqual([h.id for h in ids.hits_for("My Dress-Up Darling (2024)", hits)], ["1"])
        self.assertEqual([h.id for h in ids.hits_for("Oshi no Ko", hits)], ["3"])
        self.assertEqual(ids.hits_for("Dandan", hits), [])

    def test_where_a_file_waits_for_the_second_run(self):
        self.assertEqual(ids.staged_path("Rel/Season 1/x.mkv", "{tvdb-1}"),
                         "Rel {tvdb-1}/Season 1/x.mkv")
        self.assertEqual(ids.staged_path("x.mkv", "{tvdb-1}"), "{tvdb-1}/x.mkv")


if __name__ == "__main__":
    unittest.main()
