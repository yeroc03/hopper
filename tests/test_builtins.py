"""The built-in postprocess steps (delete, cleanup), processors working a file at a time
through each_file, and .reasons."""
import os
import unittest

from helpers import Env

from hopper.model import FileState, Outcome

MOVE_ALL = 'cd "$1" && find . -type f -print0 | while IFS= read -r -d "" f; do ' \
           'mkdir -p "$2/$(dirname "$f")"; mv "$f" "$2/$f"; done'


class DeleteTests(unittest.TestCase):
    def test_delete_removes_every_original_the_job_took(self):
        env = Env(self, process="copy", postprocess="delete")
        env.processed.mkdir(parents=True)
        (env.processed / "dup.txt").write_text("same")
        (env.processed / "Rel").mkdir()
        (env.processed / "Rel" / "clash.mkv").write_text("other")
        env.start()
        env.tick()
        env.drop("Rel/a.mkv", "a")
        env.drop("Rel/clash.mkv", "mine")
        env.drop("dup.txt", "same")
        job = env.process()
        out = env.outcomes(job)
        self.assertEqual(out["Rel/a.mkv"][0], Outcome.PROCESSED)
        self.assertEqual(out["dup.txt"][0], Outcome.DUPLICATE)
        self.assertEqual(out["Rel/clash.mkv"][0], Outcome.UNPROCESSED)
        # Every original is gone, and each has its counterpart elsewhere.
        self.assertEqual(env.files(env.watch), {})
        self.assertFalse((env.watch / "Rel").exists())               # its folder went too
        self.assertEqual((env.unprocessed / job.name / "Rel" / "clash.mkv").read_text(), "mine")
        removed = {f.path: bool(f.removed) for f in env.db.job_files.for_job(job.id)}
        self.assertEqual(removed, {"Rel/a.mkv": True, "dup.txt": True, "Rel/clash.mkv": True})
        self.assertIn("removed 3 originals", env.log(job))
        # Gone from the input folder isn't news: no new job, nothing waiting.
        env.settle()
        env.finish()
        self.assertEqual(len(env.db.jobs.recent()), 1)
        self.assertEqual(env.db.files.count(FileState.WAITING), 0)

    def test_globs_name_what_it_removes(self):
        env = Env(self, process="none", postprocess="delete *.MKV /Extras/*")
        env.start()
        env.tick()
        for name in ("Rel/a.mkv", "Rel/a.nfo", "Extras/x.jpg", "Rel/Extras/y.jpg"):
            env.drop(name, name)
        env.process()
        self.assertEqual(sorted(env.files(env.watch)), ["Rel/Extras/y.jpg", "Rel/a.nfo"])
        env = Env(self, process="none", postprocess="delete Extras/*")      # at any depth
        env.start()
        env.tick()
        for name in ("Extras/x.jpg", "Rel/Extras/y.jpg", "Rel/a.nfo"):
            env.drop(name, name)
        env.process()
        self.assertEqual(sorted(env.files(env.watch)), ["Rel/a.nfo"])

    def test_a_file_changed_since_the_job_took_it_stays(self):
        env = Env(self)
        env.script("process", "slow.sh", f'sleep 1; {MOVE_ALL}')
        env.env["HOPPER_POSTPROCESS"] = "delete"
        env.start()
        env.tick()
        original = env.drop("a.mkv", "first")
        env.settle()                                               # the job has its copy
        os.unlink(original)
        env.drop("a.mkv", "second download")                       # a new file, same name
        env.finish()
        job = env.db.jobs.recent()[0]
        self.assertEqual(env.files(env.processed), {"a.mkv": "first"})
        self.assertEqual(env.files(env.watch), {"a.mkv": "second download"})
        self.assertIn("kept 1 that changed", env.log(job))

    def test_a_syncthing_folder_is_no_exception(self):
        env = Env(self, process="copy", postprocess="delete")
        (env.watch / ".stfolder").mkdir()
        env.start()
        env.tick()
        env.drop("a.mkv", "a")
        env.process()
        self.assertEqual(env.files(env.watch), {})
        self.assertTrue((env.watch / ".stfolder").is_dir())       # not one of the job's files

    def test_delete_and_cleanup_in_either_order(self):
        """Neither depends on the other: a junk leftover is gone for good either way."""
        for steps in ("cleanup; delete", "delete; cleanup"):
            with self.subTest(steps=steps):
                env = Env(self, process="copy *.mkv", postprocess=steps)
                env.start()
                env.tick()
                env.drop("Rel/a.mkv", "a")
                env.drop("Rel/a.nfo", "junk")
                env.drop("Rel/notes.txt", "mine")
                job = env.process()
                self.assertEqual(env.files(env.watch), {})
                self.assertEqual(env.files(env.processed), {"Rel/a.mkv": "a"})
                left = {k for k in env.files(env.unprocessed / job.name) if k != "why.txt"}
                self.assertEqual(left, {"Rel/notes.txt"})           # kept: nobody said otherwise
                self.assertEqual(env.outcomes(job)["Rel/a.nfo"][0], Outcome.TRASHED)


class CleanupTests(unittest.TestCase):
    def leftovers(self, postprocess, **env_vars):
        env = Env(self, process="none", postprocess=postprocess, extra_env=env_vars)
        env.start()
        env.tick()
        for name in ("Rel/a.mkv", "Rel/a.NFO", "Rel/Sample/s.mkv", "Rel/notes.txt"):
            env.drop(name, name)
        job = env.process()
        return env, job, sorted(k for k in env.files(env.unprocessed / job.name) if k != "why.txt")

    def test_default_patterns(self):
        env, job, left = self.leftovers("cleanup")
        self.assertEqual(left, ["Rel/a.mkv", "Rel/notes.txt"])
        out = env.outcomes(job)
        self.assertEqual(out["Rel/a.NFO"][0], Outcome.TRASHED)       # case is ignored
        self.assertEqual(out["Rel/Sample/s.mkv"][0], Outcome.TRASHED)
        self.assertEqual(env.db.jobs.get(job.id).counts_dict, {"unprocessed": 2, "trashed": 2})

    def test_arguments_then_the_environment(self):
        _env, _job, left = self.leftovers('cleanup "*.txt"', CLEANUP_PATTERNS="*.mkv")
        self.assertEqual(left, ["Rel/Sample/s.mkv", "Rel/a.NFO", "Rel/a.mkv"])
        _env, _job, left = self.leftovers("cleanup", CLEANUP_PATTERNS="*.mkv")
        self.assertEqual(left, ["Rel/a.NFO", "Rel/notes.txt"])

    def test_cleanup_never_touches_the_input_or_output(self):
        env = Env(self, process="copy", postprocess="cleanup '*.mkv'")
        env.start()
        env.tick()
        env.drop("a.mkv", "a")
        env.process()
        self.assertEqual(env.files(env.processed), {"a.mkv": "a"})
        self.assertEqual(env.files(env.watch), {"a.mkv": "a"})


class FileModuleTests(unittest.TestCase):
    """A processor that works a file at a time: its process hands each file to a script
    through the template's each_file."""

    def test_each_runs_the_entry_once_per_file(self):
        env = Env(self)
        env.script("file", "upper.sh", '''
case $1 in *.bad) echo "can't read $(basename "$1")"; exit 3 ;; esac
case $1 in *.skip) echo "not mine"; exit 0 ;; esac
tr a-z A-Z < "$1" > "$2/$(basename "$1").up"
''')
        env.start()
        env.tick()
        env.drop("Rel/a.txt", "a")
        env.drop("Rel/b.bad", "b")
        env.drop("c.skip", "c")
        job = env.process()
        self.assertEqual(job.state, "done", env.log(job))
        self.assertEqual(env.files(env.processed), {"Rel/a.txt.up": "A"})
        out = env.outcomes(job)
        self.assertEqual(out["Rel/a.txt"][0], Outcome.CONSUMED)        # made into something new
        self.assertEqual(out["Rel/b.bad"][0], Outcome.UNPROCESSED)
        self.assertEqual(out["c.skip"][0], Outcome.UNPROCESSED)
        why = (env.unprocessed / job.name / "why.txt").read_text()
        self.assertIn("processor: upper.sh exited with 3: can't read b.bad", why)
        self.assertIn("upper.sh made nothing from it: not mine", why)
        self.assertEqual(env.db.jobs.get(job.id).process_script, "processor")   # its folder's name
        self.assertIn("each_file: 1 of 3 files done with upper.sh", env.log(job))

    def test_an_entry_that_renames_its_file_places_it(self):
        env = Env(self)
        env.script("file", "rename.sh", 'mv "$1" "$2/renamed-$(basename "$1")"')
        env.start()
        env.tick()
        env.drop("Rel/a.txt", "a")
        job = env.process()
        self.assertEqual(env.files(env.processed), {"Rel/renamed-a.txt": "a"})
        self.assertEqual(env.outcomes(job)["Rel/a.txt"], (Outcome.PROCESSED, "Rel/renamed-a.txt"))

    def test_two_files_made_into_one_name(self):
        env = Env(self)
        env.script("file", "same.sh", 'echo x > "$2/same.txt"')
        env.start()
        env.tick()
        env.drop("a", "a")
        env.drop("b", "b")
        job = env.process()
        out = env.outcomes(job)
        self.assertEqual(sorted(o for o, _ in out.values()), [Outcome.CONSUMED, Outcome.UNPROCESSED])
        self.assertIn("already taken in output/", (env.unprocessed / job.name / "why.txt").read_text())

    def test_arguments_and_a_job_wide_time(self):
        env = Env(self)
        env.env["HOPPER_PROCESS"] += ' "%Y %%"'
        env.script("file", "stamp.sh", 'echo "$3|$EACH_STARTED" > "$2/$(basename "$1")"')
        env.start()
        env.tick()
        for name in ("a", "b", "c"):
            env.drop(name)
        env.process()
        values = set(env.files(env.processed).values())
        self.assertEqual(len(values), 1)                             # one time for the whole job
        self.assertTrue(values.pop().startswith("%Y %%|"))

    def test_the_job_runs_its_own_copy_of_the_processor(self):
        env = Env(self)
        entry = env.script("file", "slow.sh", 'sleep 1; echo first > "$2/$(basename "$1")"')
        env.start()
        env.tick()
        env.drop("a", "a")
        env.settle()                                             # running, from its snapshot
        entry.write_text('#!/bin/bash\necho changed > "$2/$(basename "$1")"\n')
        env.finish()
        self.assertEqual(env.files(env.processed), {"a": "first\n"})
        job = env.db.jobs.recent()[0]
        snapshot = env.scratch / job.name / ".control" / "processor"
        self.assertFalse(snapshot.exists())                      # tidied with the job

    def test_after_a_crash_the_job_runs_again_from_its_copy(self):
        env = Env(self)
        marker = env.root / "started"
        entry = env.script("file", "slow.sh",
                           f'touch "{marker}"; sleep 30; echo first > "$2/$(basename "$1")"')
        env.start()
        env.tick()
        env.drop("a", "a")
        env.settle()
        env.run_until(marker.exists, step=0)
        for child in env.manager.lifecycle.children.values():   # the container dies
            os.killpg(child.proc.pid, 9)
            child.proc.wait()
        env.manager.db.close()
        os.close(env.manager.lock_fd)
        env.manager = None
        # The processor changes meanwhile: the job keeps its own copy.
        entry.unlink()
        env.script("process", "process", "exit 1")
        job_dir = next(env.scratch.glob("movies-*"))
        copy = job_dir / ".control" / "processor" / "slow.sh"
        copy.write_text('#!/bin/bash\necho again > "$2/$(basename "$1")"\n')   # quick, this time
        env.start()
        env.finish()
        job = env.db.jobs.recent()[0]
        self.assertEqual((job.state, job.attempt), ("done", 2), env.log(job))
        self.assertEqual(env.files(env.processed), {"a": "again\n"})


class ReasonsTests(unittest.TestCase):
    def test_a_processor_says_why_it_left_files(self):
        env = Env(self)
        env.script("process", "picky.sh", r'''
cd "$1"
for f in *; do
    if [[ $f == keep* ]]; then mv "$f" "$2/"; else printf '%s\tnot a keeper\n' "$f" >> ../.reasons; fi
done
''')
        env.start()
        env.tick()
        env.drop("keep.txt")
        env.drop("other.txt")
        job = env.process()
        out = {f.path: (f.outcome, f.reason) for f in env.db.job_files.for_job(job.id)}
        self.assertEqual(out["keep.txt"][0], Outcome.PROCESSED)
        self.assertEqual(out["other.txt"], (Outcome.UNPROCESSED, "processor: not a keeper"))


if __name__ == "__main__":
    unittest.main()
