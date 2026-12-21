"""What a hopper's record says once things have moved on: old jobs after the settings change, files that
come round again, what it was told and what it keeps of that."""
import json
import os
import unittest

from helpers import Env, temp_root

from hopper import config, fsops, given, group, inbox, view
from hopper.alerts import Alerts
from hopper.manager import Manager
from hopper.model import FileState, Outcome
from hopper.spec import stack


def ask(env, action, **more):
    rid = inbox.submit(env.data / "requests", action, by="doug", **more)
    env.tick()
    return inbox.wait(env.data / "requests", rid, seconds=0)


def odd(env):
    """A processor that places what's called keep, and says why it left the rest."""
    env.script("process", "process", r'''cd "$1"
for f in $(find . -type f | sed 's|^\./||'); do
  case $f in *keep*) mkdir -p "$2/$(dirname "$f")"; mv "$f" "$2/$f";;
             *) printf '%s\tno match (%s)\n' "$f" "$HOPPER_JOB" >>../.reasons;; esac
done''')


class FoldersTests(unittest.TestCase):
    """An old job's files are where it put them, whatever the settings are now."""

    def setUp(self):
        self.env = env = Env(self)
        odd(env)
        env.start()
        env.tick()
        env.drop("Rel/a-keep.mkv", "a")
        env.drop("Rel/b.mkv", "b")
        env.drop("Rel/c.mkv", "c")
        self.job = env.process()
        env.manager.shutdown()
        env.env.update({"HOPPER_OUTPUT": "sorted", "HOPPER_UNPROCESSED": "_rejects"})
        env.start()
        env.tick()

    def test_it_s_reverted_where_it_was_placed(self):
        env = self.env
        self.assertTrue(ask(env, "revert", job=self.job.name)["ok"])
        self.assertEqual(env.files(env.processed), {})
        self.assertEqual(env.files(env.unprocessed / self.job.name)["Rel/a-keep.mkv"], "a")

    def test_it_s_retried_from_where_it_was_set_aside(self):
        env = self.env
        os.unlink(env.watch / "Rel" / "b.mkv")                      # its original has gone
        env.advance(10)
        env.tick()
        answer = ask(env, "retry", job=self.job.name)
        self.assertEqual((answer["put_back"], answer["queued"]), (["Rel/b.mkv"], ["Rel/c.mkv"]))
        again = env.process()
        self.assertEqual(sorted(env.files(env.share / "_rejects" / again.name)), ["Rel/b.mkv", "Rel/c.mkv", "why.txt"])
        self.assertFalse((env.unprocessed / self.job.name).exists())

    def test_it_s_looked_for_where_it_was_set_aside(self):
        env = self.env
        env.advance(400)
        env.tick()                                                  # nothing taken for cleared
        self.assertEqual(env.db.passes.leftovers(), (2, 1))
        os.unlink(env.unprocessed / self.job.name / "Rel" / "b.mkv")
        env.advance(400)
        env.tick()
        self.assertEqual(env.db.passes.counts(self.job), {"processed": 1, "unprocessed": 1, "cleared": 1})
        with view.Hopper(env.data) as h:
            files = {f["path"]: f for f in view.job(h, self.job.name)["files"]}
            self.assertEqual(files["Rel/a-keep.mkv"]["location"], str(env.processed / "Rel/a-keep.mkv"))
            self.assertEqual(view.status(h)["folders"]["output"], str(env.share / "sorted"))
            self.assertEqual(view.unprocessed(h)["jobs"][0]["folder"], str(env.unprocessed / self.job.name))


class ReasonsTests(unittest.TestCase):
    def test_what_was_said_outlives_what_happens_next(self):
        env = Env(self)
        odd(env)
        env.start()
        env.tick()
        env.drop("a.mkv", "a")
        first = env.process()
        ask(env, "retry", job=first.name)
        second = env.process()
        os.unlink(env.unprocessed / second.name / "a.mkv")
        env.advance(400)
        env.tick()
        [p], [q] = env.db.passes.taken(first.id), env.db.passes.taken(second.id)
        self.assertEqual((p.decision, p.outcome, p.fate_note), ("unprocessed", "retried", "queued again by retry"))
        self.assertEqual((q.decision, q.outcome, q.reason), ("unprocessed", "cleared", "processor: no match (movies-0002)"))
        self.assertEqual(p.file_id, q.file_id)
        with view.Hopper(env.data) as h:
            [f] = view.job(h, second.name)["files"]
        self.assertEqual([(s["by"], s["text"]) for s in f["said"]],
                         [("movies-0001", "processor: no match (movies-0001)"),
                          ("movies-0002", "processor: no match (movies-0002)")])
        self.assertIn("no match (movies-0002); no longer in the unprocessed folder", f["reason"])

    def test_a_fallback_has_a_reason_from_each(self):
        """tv sets aside what it can't match, anime tries it, and neither could."""
        root = temp_root()
        self.addCleanup(fsops.remove_tree, root)
        tv, anime = Env(self, name="tv", unprocessed="_retry"), Env(self, name="anime", postprocess="delete")
        anime.watch = tv.share / "_retry"
        anime.watch.mkdir()
        anime.env.update({"HOPPER_INPUT": str(anime.watch), "HOPPER_UNPROCESSED": "_unsorted"})
        for env in (tv, anime):
            env.env["HOPPER_DATA_DIR"] = str(root / env.name / "data")
            env.data = root / env.name / "data"
            odd(env)
            env.start()
            env.tick()
        tv.drop("Show/e1.mkv", "one")
        job = tv.process()
        anime.process()
        tv.advance(400)
        tv.tick()                                                   # tv notices it has gone
        g = group.load(root)
        steps = group.follow(g, "tv", job.name, "Show/e1.mkv")
        self.assertEqual([(s["hopper"], s["outcome"], s["why"]) for s in steps],
                         [("tv", "cleared", "processor: no match (tv-0001)"),
                          ("anime", "unprocessed", "processor: no match (anime-0001)")])
        back = group.follow(g, "anime", steps[1]["job"], steps[1]["path"])
        self.assertEqual([s["hopper"] for s in back], ["tv", "anime"])


class ArrivalsTests(unittest.TestCase):
    """The same path again, and the same file changed."""

    def setUp(self):
        self.env = env = Env(self, process="copy", postprocess="none")
        env.start()
        env.tick()
        env.drop("a.mkv", "one")
        self.job = env.process()

    def rows(self):
        return [(r["state"], r["size"]) for r in self.env.db.all("SELECT * FROM files ORDER BY id")]

    def test_a_new_file_in_its_place_is_another_arrival(self):
        env = self.env
        env.drop("a.mkv", "longer")
        env.process()
        self.assertEqual(self.rows(), [("gone", 3), ("handled", 6)])
        [old] = env.db.passes.taken(self.job.id)
        self.assertEqual(old.size, 3)

    def test_one_replaced_while_its_job_runs(self):
        env = Env(self)
        env.script("process", "process", 'sleep 0.3; mv "$1"/* "$2"/')
        env.start()
        env.tick()
        env.drop("a.mkv", "one")
        env.settle()
        env.drop("a.mkv", "longer")
        env.advance(10)
        env.finish()
        self.assertEqual(env.files(env.processed), {"a.mkv": "one"})
        env.process()                                               # the new one had its own turn
        self.assertEqual([j.name for j in env.db.jobs.recent()], ["movies-0002", "movies-0001"])
        self.assertEqual([r["state"] for r in env.db.all("SELECT state FROM files ORDER BY id")], ["gone", "handled"])

    def test_one_edited_in_place_after_its_job(self):
        """It isn't new, so it isn't processed; the job's record stays; the folder still goes quiet."""
        env = self.env
        (env.watch / "a.mkv").write_text("edited since")
        for _ in range(3):
            env.advance(10)
            env.tick()
        self.assertEqual(self.rows(), [("handled", 3)])
        self.assertGreaterEqual(env.manager.inventory.quiet_for(), 20)
        self.assertIn("0 originals", env.manager.lifecycle.builtins.delete(self.job, ()))

    def test_retried_after_an_edit_it_s_another_arrival(self):
        env = self.env
        env.env["HOPPER_PROCESS"] = "none"
        env.manager.shutdown()
        env.start()
        env.tick()
        env.drop("b.mkv", "one")
        job = env.process()
        (env.watch / "b.mkv").write_text("edited since")
        ask(env, "retry", job=job.name)
        again = env.process()
        [first], [second] = env.db.passes.taken(job.id), env.db.passes.taken(again.id)
        self.assertEqual((first.size, second.size), (3, 12))
        self.assertNotEqual(first.file_id, second.file_id)

    def test_reset_all_forgets_the_folder_and_not_the_jobs(self):
        env = self.env
        env.drop("seen.mkv", "x")
        env.advance(10)
        env.tick()
        ask(env, "reset", mode="now")
        ask(env, "reset", mode="all")
        again = env.process()
        self.assertEqual([p.path for p in env.db.passes.taken(again.id)], ["a.mkv", "seen.mkv"])
        [old] = env.db.passes.taken(self.job.id)
        self.assertEqual(env.db.files.by_id(old.file_id).state, FileState.GONE)
        self.assertEqual(env.db.passes.counts(again), {Outcome.DUPLICATE: 1, Outcome.PROCESSED: 1})

    def test_a_file_that_changed_after_the_scan_waits_for_the_next(self):
        env = self.env
        env.drop("b.mkv", "one")
        env.advance(10)
        env.tick()
        (env.watch / "b.mkv").write_text("still being written")
        env.manager.next_scan = env.clock() + 1000                  # the scan hasn't seen that yet
        env.advance(200)
        env.tick()
        self.assertIn("left the job: b.mkv: changed before it was copied", env.history_text())
        env.manager.next_scan = 0
        env.process()
        self.assertEqual(env.files(env.processed)["b.mkv"], "still being written")


class ConfigurationsTests(unittest.TestCase):
    """Every configuration the hopper has run with, and which jobs ran with it."""

    def restart(self, env, **change):
        env.manager.shutdown()
        env.env.update(change)
        env.start()
        env.tick()

    def test_a_row_only_when_something_is_different(self):
        env = Env(self)
        env.script("process", "process", 'mv "$1"/* "$2"/')
        env.start()
        env.tick()
        def rows():
            return env.db.one("SELECT COUNT(*) FROM configs")[0]
        env.drop("a.mkv", "a")
        first = env.process()
        self.restart(env)
        self.assertEqual(rows(), 1)                                 # nothing changed
        self.restart(env, HOPPER_MAX_FILES="7")
        self.assertEqual(rows(), 2)
        self.restart(env, HOPPER_MAX_FILES="500")
        self.assertEqual((rows(), env.db.state.get().config_id), (2, first.config_id))      # as before
        env.script("process", "process", 'mv "$1"/* "$2"/   # better')
        env.drop("b.mkv", "b")
        second = env.process()                                      # your own folder, edited meanwhile
        self.assertEqual(rows(), 3)
        codes = [env.db.configs.get(j.config_id).code for j in (first, second)]
        self.assertNotEqual(*codes)
        self.restart(env)
        self.assertEqual((rows(), env.db.state.get().config_id), (3, second.config_id))

    def test_what_you_wrote_is_what_you_read(self):
        env = Env(self, process="copy *.mkv")
        env.start()
        env.tick()
        with view.Hopper(env.data) as h:
            self.assertEqual(view.process(h)["label"], "copy *.mkv")
        env.drop("a.mkv", "a")
        self.assertEqual(env.process().script_label, "copy *.mkv")

    def test_it_s_known_before_its_code_is_in_place(self):
        env = Env(self, process="/not/there")
        env.start()
        env.tick()
        with view.Hopper(env.data) as h:
            self.assertEqual((h.name, view.status(h)["status"]), ("movies", "no script"))


class FileTests(unittest.TestCase):
    """A hopper given its settings as a file."""

    def test_from_the_file_to_a_job_and_no_secret_kept(self):
        env = Env(self, name="movies")
        env.script("process", "process", 'echo "key $TMDB_KEY zone $TZ"; mv "$1"/* "$2"/')
        folder = env.root / "config"
        folder.mkdir()
        (folder / "config.json").write_text(json.dumps({"format": 1, "stack": "media", "hoppers": [{
            "name": "movies", "input": str(env.watch), "output": "sorted",
            "preprocess": {"quiet_seconds": 60, "scan_seconds": 10},
            "process": {"kind": "path", "location": str(env.processor)},
            "environment": {"TMDB_KEY": "${MY_KEY}", "TZ": "UTC"}}]}))
        told = given.read({"HOPPER_CONFIG_DIR": str(folder), "HOPPER_DATA_DIR": str(env.data), "MY_KEY": "s3cr3t",
                           "HOPPER_LIBRARY_DIR": env.env["HOPPER_LIBRARY_DIR"], "PATH": env.env["PATH"],
                           "HOPPER_MAX_FILES": "9"})
        cfg = config.load(told.env)
        env.manager = Manager(cfg, clock=env.clock, alerts=Alerts(cfg.name, {}, send=env._send), told=told)
        env.manager.start()
        env.tick()
        env.drop("a.mkv", "a")
        job = env.process()
        self.assertIn("key s3cr3t zone UTC", env.log(job))
        self.assertEqual(env.files(env.share / "sorted"), {"a.mkv": "a"})

        said = stack.read((env.data / "config.json").read_text())
        self.assertEqual((said.name, said.hoppers[0].settings["TMDB_KEY"]), ("media", "${MY_KEY}"))
        self.assertEqual(said.hoppers[0].settings["HOPPER_MAX_FILES"], "9")
        with view.Hopper(env.data) as h:
            self.assertEqual(view.status(h)["config"]["digest"], stack.digest(stack.item(said.hoppers[0])))
        env.manager.db.close()
        for path in env.data.rglob("*"):
            if path.is_file() and path.parent.name != "logs":       # (a script may print what it likes)
                self.assertNotIn(b"s3cr3t", path.read_bytes(), path)


if __name__ == "__main__":
    unittest.main()
