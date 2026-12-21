"""Revert: what a job placed goes back out of the output folder, raw, into unprocessed.
And start: the next job now, without waiting for a quiet folder."""
import os
import sqlite3
import unittest

from helpers import REPO, Env, temp_root

from hopper import db as dbmod, fsops, inbox
from hopper.db import Database
from hopper.model import JobState, Outcome


def ask(env, action, **fields):
    rid = inbox.submit(env.data / "requests", action, by="test", **fields)
    env.tick()
    return inbox.wait(env.data / "requests", rid, seconds=0)


def plan(answer):
    return {(s["kind"], s["path"]): (s["action"], s["library"], s["to"], s["how"])
            for s in answer["plan"]}


class RevertTests(unittest.TestCase):
    def test_a_whole_job_goes_back_raw_into_its_unprocessed_folder(self):
        env = Env(self, process="move {name}")
        env.start()
        env.tick()
        env.drop("Rel/a.mkv", "a")
        env.drop("Rel/b.srt", "b")
        job = env.process()
        self.assertEqual(env.files(env.processed), {"a.mkv": "a", "b.srt": "b"})

        answer = ask(env, "revert", job=job.name)
        self.assertTrue(answer["ok"], answer)
        self.assertIn("reverted 2 files", answer["message"])
        self.assertEqual(plan(answer), {
            ("file", "Rel/a.mkv"): ("revert", "a.mkv", "movies-0001/Rel/a.mkv", "moved"),
            ("file", "Rel/b.srt"): ("revert", "b.srt", "movies-0001/Rel/b.srt", "moved")})
        self.assertEqual(env.files(env.processed), {})
        self.assertTrue(env.processed.is_dir())                       # the folder itself stays
        left = env.files(env.unprocessed / job.name)
        self.assertEqual((left["Rel/a.mkv"], left["Rel/b.srt"]), ("a", "b"))
        self.assertIn("was a.mkv in the output folder", left["why.txt"])
        self.assertEqual(env.files(env.watch), {"Rel/a.mkv": "a", "Rel/b.srt": "b"})  # untouched
        rows = {f.path: f for f in env.db.job_files.for_job(job.id)}
        self.assertEqual((rows["Rel/a.mkv"].outcome, rows["Rel/a.mkv"].final_path,
                          rows["Rel/a.mkv"].reverted_from),
                         (Outcome.UNPROCESSED, "movies-0001/Rel/a.mkv", "a.mkv"))
        self.assertIsNotNone(rows["Rel/a.mkv"].reverted)
        self.assertIn("reverted by test", rows["Rel/a.mkv"].reason)
        self.assertEqual(env.db.jobs.get(job.id).counts_dict, {"unprocessed": 2})
        changes = (env.data / "changes" / f"{job.name}.tsv").read_text()
        self.assertIn("unprocessed\tRel/a.mkv\tRel/a.mkv", changes)
        self.assertEqual([e.event for e in env.db.history.recent(limit=2)],
                         ["request revert", "reverted"])

        again = ask(env, "revert", job=job.name)                     # nothing left
        self.assertFalse(again["ok"])

    def test_only_the_files_named(self):
        env = Env(self, process="move {name}")
        env.start()
        env.tick()
        env.drop("Show/e1.mkv", "1")
        env.drop("Show/e2.mkv", "2")
        job = env.process()
        answer = ask(env, "revert", job=job.name, files=["Show/e2.mkv", "Show/nope.mkv"],
                     extras=[])
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(plan(answer)[("file", "Show/nope.mkv")][0], "stuck")
        self.assertEqual(env.files(env.processed), {"e1.mkv": "1"})
        self.assertEqual(env.files(env.unprocessed / job.name)["Show/e2.mkv"], "2")

    def test_check_changes_nothing(self):
        env = Env(self, process="move {name}")
        env.start()
        env.tick()
        env.drop("a.mkv", "a")
        job = env.process()
        answer = ask(env, "revert", job=job.name, check=True)
        self.assertTrue(answer["ok"], answer)
        self.assertTrue(answer["check"])
        self.assertIn("would revert 1 file", answer["message"])
        self.assertEqual(env.files(env.processed), {"a.mkv": "a"})
        self.assertFalse((env.unprocessed / job.name).exists())
        self.assertEqual(env.outcomes(job)["a.mkv"], (Outcome.PROCESSED, "a.mkv"))

    def test_revert_then_retry_does_it_again(self):
        env = Env(self, process="move {name}")
        env.start()
        env.tick()
        env.drop("Rel/a.mkv", "a")
        job = env.process()
        self.assertTrue(ask(env, "revert", job=job.name)["ok"])
        answer = ask(env, "retry", job=job.name)
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(answer["queued"], ["Rel/a.mkv"])            # from the original
        self.assertFalse((env.unprocessed / job.name).exists())
        env.settle()
        env.finish()
        self.assertEqual(env.files(env.processed), {"a.mkv": "a"})
        self.assertEqual(env.db.jobs.recent(limit=1)[0].name, "movies-0002")

    def test_after_delete_then_retry_puts_them_back(self):
        env = Env(self, process="move {name}", postprocess="delete")
        env.start()
        env.tick()
        env.drop("Rel/a.mkv", "a")
        job = env.process()
        self.assertEqual(env.files(env.watch), {})
        self.assertTrue(ask(env, "revert", job=job.name)["ok"])
        self.assertEqual(env.files(env.unprocessed / job.name)["Rel/a.mkv"], "a")
        answer = ask(env, "retry", job=job.name)
        self.assertEqual(answer["put_back"], ["Rel/a.mkv"])
        self.assertEqual(env.files(env.watch), {"Rel/a.mkv": "a"})

    def test_a_changed_copy_gives_way_to_a_fresh_copy_of_the_original(self):
        env = Env(self)                                               # like beets: tags written
        env.script("process", "x.sh", 'echo " tagged" >> "$1/a.mp3"; mv "$1/a.mp3" "$2/a.mp3"')
        env.start()
        env.tick()
        env.drop("a.mp3", "raw")
        job = env.process()
        self.assertEqual(env.files(env.processed), {"a.mp3": "raw tagged\n"})
        answer = ask(env, "revert", job=job.name)
        self.assertEqual(plan(answer)[("file", "a.mp3")][3], "fresh")
        self.assertEqual(env.files(env.processed), {})
        left = env.files(env.unprocessed / job.name)
        self.assertEqual(left["a.mp3"], "raw")
        self.assertIn("fresh copy of the original", left["why.txt"])
        self.assertEqual([p.name for p in (env.unprocessed / job.name).iterdir()
                          if p.name.startswith(".")], [])              # no temp left

    def test_a_changed_copy_is_kept_when_the_original_has_gone(self):
        env = Env(self, postprocess="delete")
        env.script("process", "x.sh", 'echo " tagged" >> "$1/a.mp3"; mv "$1/a.mp3" "$2/a.mp3"')
        env.start()
        env.tick()
        env.drop("a.mp3", "raw")
        job = env.process()
        answer = ask(env, "revert", job=job.name)
        self.assertEqual(plan(answer)[("file", "a.mp3")][3], "changed")
        self.assertEqual(env.files(env.unprocessed / job.name)["a.mp3"], "raw tagged\n")

    def test_a_file_moved_or_replaced_since_stays_where_it_is(self):
        env = Env(self, process="move {name}")
        env.start()
        env.tick()
        env.drop("a.mkv", "a")
        env.drop("b.mkv", "b")
        job = env.process()
        os.rename(env.processed / "a.mkv", env.processed / "renamed.mkv")   # by hand, since
        (env.processed / "b.mkv").unlink()
        (env.processed / "b.mkv").write_text("someone else's")
        answer = ask(env, "revert", job=job.name)
        self.assertFalse(answer["ok"])
        steps = plan(answer)
        self.assertEqual(steps[("file", "a.mkv")][0], "stuck")
        self.assertIn("no longer in the output folder",
                      [s["why"] for s in answer["plan"] if s["path"] == "a.mkv"][0])
        self.assertIn("a different file now",
                      [s["why"] for s in answer["plan"] if s["path"] == "b.mkv"][0])
        self.assertEqual(env.files(env.processed), {"renamed.mkv": "a", "b.mkv": "someone else's"})
        self.assertEqual(env.outcomes(job)["a.mkv"], (Outcome.PROCESSED, "a.mkv"))

    def test_extras_and_consumed_inputs(self):
        env = Env(self)                                               # like an encode
        env.script("process", "x.sh", '''
mkdir -p "$2/Movie"
echo encoded > "$2/Movie/movie.av1.mkv"
rm "$1/movie.mov"
mv "$1/poster.jpg" "$2/Movie/poster.jpg"
''')
        env.start()
        env.tick()
        env.drop("movie.mov", "source")
        env.drop("poster.jpg", "poster")
        job = env.process()
        self.assertEqual(env.outcomes(job)["movie.mov"][0], Outcome.CONSUMED)
        self.assertIsNotNone(env.db.extras.for_job(job.id)[0].inode)      # kept as placed
        answer = ask(env, "revert", job=job.name)
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(plan(answer), {
            ("file", "movie.mov"): ("revert", None, "movies-0001/movie.mov", "fresh"),
            ("file", "poster.jpg"): ("revert", "Movie/poster.jpg", "movies-0001/poster.jpg",
                                     "moved"),
            ("extra", "Movie/movie.av1.mkv"): ("revert", "Movie/movie.av1.mkv",
                                               "movies-0001/_extras/Movie/movie.av1.mkv", None)})
        self.assertEqual(env.files(env.processed), {})
        self.assertFalse((env.processed / "Movie").exists())         # left empty: removed
        left = env.files(env.unprocessed / job.name)
        self.assertEqual((left["movie.mov"], left["poster.jpg"],
                          left["_extras/Movie/movie.av1.mkv"]), ("source", "poster", "encoded\n"))
        x = env.db.extras.for_job(job.id)[0]
        self.assertEqual((x.outcome, x.reverted_from), (Outcome.UNPROCESSED, "Movie/movie.av1.mkv"))
        self.assertEqual(env.db.jobs.get(job.id).counts_dict,
                         {"unprocessed": 2, "extra unprocessed": 1})

    def test_a_branch_of_the_output_stays_when_it_empties(self):
        """Another hopper watches it: removed, that hopper would say its input folder is gone.
        What the files' own names made goes, as ever."""
        env = Env(self, process="move *.pdf pdfs/{parent}/{name} * {parent}/{name}")
        env.start()
        env.tick()
        env.drop("Taxes/w2.pdf", "w2")
        env.drop("Film/film.mkv", "film")
        job = env.process()
        self.assertEqual(sorted(env.files(env.processed)), ["Film/film.mkv", "pdfs/Taxes/w2.pdf"])
        self.assertTrue(ask(env, "revert", job=job.name)["ok"])
        self.assertEqual(sorted(p.name for p in env.processed.iterdir()), ["pdfs"])
        self.assertEqual(list((env.processed / "pdfs").iterdir()), [])

    def test_folders_another_job_still_uses_stay(self):
        env = Env(self, process="move {parent}/{name}", max_files=1)
        env.start()
        env.tick()
        env.drop("Show/S01/e1.mkv", "1")
        first = env.process()
        env.drop("Show/S01/e2.mkv", "2")
        second = env.process()
        self.assertEqual(env.files(env.processed), {"Show/S01/e1.mkv": "1", "Show/S01/e2.mkv": "2"})
        self.assertTrue(ask(env, "revert", job=first.name)["ok"])
        self.assertEqual(env.files(env.processed), {"Show/S01/e2.mkv": "2"})
        self.assertTrue(ask(env, "revert", job=second.name)["ok"])
        self.assertEqual(list(env.processed.iterdir()), [])

    def test_nothing_to_revert(self):
        env = Env(self, process="none")
        env.start()
        env.tick()
        env.drop("a.mkv", "a")
        job = env.process()
        answer = ask(env, "revert", job=job.name)
        self.assertFalse(answer["ok"])
        self.assertIn("nothing", answer["message"])
        named = ask(env, "revert", job=job.name, files=["a.mkv"])
        self.assertEqual(named["plan"][0]["action"], "skip")
        self.assertIn("already in the unprocessed folder", named["plan"][0]["why"])

    def test_refused_for_dry_runs_and_unfinished_jobs(self):
        env = Env(self)
        env.script("process", "x.sh", "sleep 30")
        env.start()
        env.tick()
        env.drop("a.mkv", "a")
        env.settle()
        job = env.db.jobs.active()
        answer = ask(env, "revert", job=job.name)
        self.assertFalse(answer["ok"])
        self.assertIn("hasn't finished", answer["message"])
        self.assertTrue(ask(env, "stop")["ok"])
        env.finish()
        dry = ask(env, "dry_run", process="copy")
        env.finish()
        answer = ask(env, "revert", job=dry["job"])
        self.assertIn("dry run", answer["message"])

    def test_right_after_a_restart_it_waits_for_the_folders_then_runs(self):
        env = Env(self, process="move {name}")
        env.start()
        env.tick()
        env.drop("a.mkv", "a")
        job = env.process()
        env.manager.shutdown()
        env.start()                                     # not ready until its first turn
        answer = ask(env, "revert", job=job.name)       # one tick: deferred, then carried out
        self.assertTrue(answer["ok"], answer)

    def test_refused_when_the_hopper_cant_get_ready(self):
        env = Env(self, process="move {name}")
        env.start()
        env.tick()
        env.drop("a.mkv", "a")
        job = env.process()
        env.manager.shutdown()
        env.start()
        lock = env.scratch / ".lock"                    # another hopper holds the workspace
        import fcntl
        fd = os.open(lock, os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.addCleanup(os.close, fd)
        answer = ask(env, "revert", job=job.name)
        self.assertFalse(answer["ok"])
        self.assertIn("isn't ready: locked", answer["message"])
        self.assertEqual(env.files(env.processed), {"a.mkv": "a"})


class CommandTests(unittest.TestCase):
    def test_hopper_revert_and_start(self):
        import contextlib
        import io
        from unittest import mock
        from hopper import cli
        env = Env(self, process="move {name}")
        env.start()
        env.tick()
        env.drop("Rel/a.mkv", "a")
        env.drop("Rel/b.mkv", "b")
        job = env.process()
        real_wait = inbox.wait

        def wait(folder, rid, seconds=15.0, step=0.25):
            env.tick()                                  # the manager answers
            return real_wait(folder, rid, seconds=0)

        def run(*argv):
            out = io.StringIO()
            with mock.patch.object(cli.inbox, "wait", wait), contextlib.redirect_stdout(out):
                code = cli.main(["--data", str(env.data), *argv])
            return code, out.getvalue()

        code, out = run("revert", "1", "--check")
        self.assertEqual(code, 0, out)
        self.assertIn("would revert 2 files", out)
        self.assertIn("<-  Rel/a.mkv  a.mkv", out)
        code, out = run("revert", job.name, "Rel/b.mkv")
        self.assertEqual(code, 0, out)
        self.assertEqual(env.files(env.processed), {"a.mkv": "a"})
        code, out = run("revert", "1", "Rel/b.mkv", "--json")
        self.assertEqual(code, 1)
        self.assertIn('"action": "skip"', out)
        env.drop("c.mkv", "c")
        code, out = run("start")
        self.assertEqual(code, 0, out)
        self.assertIn("movies-0002 started", out)
        env.finish()


class InterruptedRevertTests(unittest.TestCase):
    """Every step can run twice: a revert cut off part way is finished on restart."""

    def setUp(self):
        self.env = env = Env(self, process="move {name}")
        env.start()
        env.tick()
        env.drop("a.mkv", "a")
        env.drop("b.mkv", "b")
        self.job = env.process()

    def restart(self):
        self.env.manager.shutdown()
        self.env.start()
        self.env.tick()

    def test_recorded_but_not_moved(self):
        env, job = self.env, self.job
        env.db.job_files.set_reverting(job.id, "a.mkv", "movies-0001/a.mkv", "a.mkv")
        self.restart()
        self.assertEqual(env.files(env.processed), {"b.mkv": "b"})
        self.assertEqual(env.files(env.unprocessed / job.name)["a.mkv"], "a")
        self.assertEqual(env.outcomes(job)["a.mkv"], (Outcome.UNPROCESSED, "movies-0001/a.mkv"))

    def test_cut_off_between_link_and_unlink(self):
        env, job = self.env, self.job
        env.db.job_files.set_reverting(job.id, "a.mkv", "movies-0001/a.mkv", "a.mkv")
        (env.unprocessed / job.name).mkdir(parents=True)
        os.link(env.processed / "a.mkv", env.unprocessed / job.name / "a.mkv")
        self.restart()
        self.assertEqual(env.files(env.processed), {"b.mkv": "b"})
        self.assertEqual(env.files(env.unprocessed / job.name)["a.mkv"], "a")
        self.assertEqual(env.outcomes(job)["a.mkv"][0], Outcome.UNPROCESSED)

    def test_someone_else_s_file_at_the_destination_is_never_taken_for_ours(self):
        env, job = self.env, self.job
        env.db.job_files.set_reverting(job.id, "a.mkv", "movies-0001/a.mkv", "a.mkv")
        (env.unprocessed / job.name).mkdir(parents=True)
        (env.unprocessed / job.name / "a.mkv").write_text("not ours")
        self.restart()
        self.assertEqual(env.files(env.processed)["a.mkv"], "a")             # still there
        self.assertEqual((env.unprocessed / job.name / "a.mkv").read_text(), "not ours")
        self.assertEqual(env.outcomes(job)["a.mkv"], (Outcome.PROCESSED, "a.mkv"))

    def test_the_file_left_the_library_in_between(self):
        env, job = self.env, self.job
        env.db.job_files.set_reverting(job.id, "a.mkv", "movies-0001/a.mkv", "a.mkv")
        os.rename(env.processed / "a.mkv", env.processed / "elsewhere.mkv")
        self.restart()
        self.assertEqual(env.outcomes(job)["a.mkv"], (Outcome.PROCESSED, "a.mkv"))   # as it was
        self.assertIsNone(env.db.job_files.for_job(job.id)[0].reverted_from)


class StartTests(unittest.TestCase):
    def test_start_now_skips_the_quiet_time_even_when_paused(self):
        env = Env(self, process="copy")
        env.start()
        env.tick()
        self.assertTrue(ask(env, "pause")["ok"])
        env.drop("a.mkv", "a")
        answer = ask(env, "start")
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(answer["job"], "movies-0001")
        self.assertIn("stays paused", answer["message"])
        env.finish()
        self.assertEqual(env.files(env.processed), {"a.mkv": "a"})
        self.assertTrue(env.db.state.get().paused)

    def test_nothing_waiting_or_busy(self):
        env = Env(self)
        env.script("process", "x.sh", "sleep 30")
        env.start()
        env.tick()
        self.assertIn("nothing is waiting", ask(env, "start")["message"])
        env.drop("a.mkv", "a")
        self.assertTrue(ask(env, "start")["ok"])
        env.drop("b.mkv", "b")
        answer = ask(env, "start")
        self.assertFalse(answer["ok"])
        self.assertIn("busy with movies-0001", answer["message"])
        ask(env, "stop")
        env.finish()


class RequestShapeTests(unittest.TestCase):
    def test_validation(self):
        folder = temp_root()
        self.addCleanup(fsops.remove_tree, folder)
        for bad in ({"files": "a.mkv"}, {"files": [1]}, {"files": [""]}, {"extras": {}},
                    {"check": "yes"}):
            with self.assertRaises(inbox.RequestError, msg=bad):
                inbox.submit(folder, "revert", job="1", **bad)
        with self.assertRaises(inbox.RequestError):
            inbox.submit(folder, "revert")                   # which job?
        inbox.submit(folder, "revert", job="1", files=["a.mkv"], extras=[], check=True)
        inbox.submit(folder, "start")


class FromVersionTwoTests(unittest.TestCase):
    """0.2's database, upgraded in place: revert's columns, extras' identities, indexes."""

    def test_upgrade(self):
        root = temp_root()
        self.addCleanup(fsops.remove_tree, root)
        path = root / "hopper.db"
        conn = sqlite3.connect(path)
        conn.executescript((REPO / "tests" / "fixtures" / "schema_v2.sql").read_text())
        conn.execute("INSERT INTO kv VALUES ('schema_version', '2')")
        conn.execute("INSERT INTO jobs (id, name, kind, number, state, created_at) "
                     "VALUES (4, 'movies-0004', 'job', 4, 'done', '2026-11-20T10:00:00')")
        conn.execute("INSERT INTO job_extras (job_id, path, outcome, final_path) "
                     "VALUES (4, 'poster.jpg', 'processed', 'poster.jpg')")
        conn.commit()
        conn.close()
        db = Database(path)
        self.addCleanup(db.close)
        self.assertEqual(db.version(), dbmod.SCHEMA_VERSION)
        x = db.extras.for_job(4)[0]
        self.assertEqual((x.path, x.inode, x.reverted), ("poster.jpg", None, None))
        db.extras.add(4, "poster.jpg", Outcome.PROCESSED, None, "poster.jpg")   # upsert keeps
        db.extras.identify(4, "poster.jpg", 12, 1)
        db.extras.add(4, "poster.jpg", Outcome.DUPLICATE, "same", "poster.jpg")
        self.assertEqual(db.extras.for_job(4)[0].inode, 12)

    def test_an_extra_placed_before_identities_were_kept_is_left(self):
        env = Env(self)
        env.script("process", "x.sh", 'echo art > "$2/poster.jpg"; mv "$1/a.mkv" "$2/a.mkv"')
        env.start()
        env.tick()
        env.drop("a.mkv", "a")
        job = env.process()
        env.db.extras.identify(job.id, "poster.jpg", None, None)     # as 0.2 left it
        answer = ask(env, "revert", job=job.name)
        self.assertTrue(answer["ok"])
        self.assertEqual(plan(answer)[("extra", "poster.jpg")][0], "stuck")
        self.assertEqual(env.files(env.processed), {"poster.jpg": "art\n"})


class JobStateTests(unittest.TestCase):
    def test_reverting_is_never_left_behind_by_a_finished_revert(self):
        env = Env(self, process="move {name}")
        env.start()
        env.tick()
        env.drop("a.mkv", "a")
        job = env.process()
        ask(env, "revert", job=job.name)
        self.assertEqual(env.db.jobs.reverting(), [])
        self.assertEqual(env.db.jobs.get(job.id).state, JobState.DONE)


if __name__ == "__main__":
    unittest.main()
