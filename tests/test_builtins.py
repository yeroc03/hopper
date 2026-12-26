"""The built-in postprocess steps (delete, cleanup), a processor's own copy of
itself, and .reasons."""
import os
import unittest

from helpers import Env

from hopper import inbox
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
        removed = {f.path: bool(f.removed_at) for f in env.db.passes.taken(job.id)}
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
        self.assertEqual(env.db.passes.counts(job), {"unprocessed": 2, "trashed": 2})

    def test_arguments_then_the_environment(self):
        _env, _job, left = self.leftovers('cleanup "*.txt"', CLEANUP_PATTERNS="*.mkv")
        self.assertEqual(left, ["Rel/Sample/s.mkv", "Rel/a.NFO", "Rel/a.mkv"])
        _env, _job, left = self.leftovers("cleanup", CLEANUP_PATTERNS="*.mkv")
        self.assertEqual(left, ["Rel/a.NFO", "Rel/notes.txt"])

    def clashes(self, postprocess):
        """A job with a clash and a file its processor made that clashes, once its steps have run."""
        env = Env(self, postprocess=postprocess)
        env.script("process", "p", 'printf TAG >>"$1/a.mkv"; mv "$1/a.mkv" "$2"/; echo made >"$2/x.nfo"')
        env.processed.mkdir()
        (env.processed / "a.mkv").write_text("another")
        (env.processed / "x.nfo").write_text("another")
        env.start()
        env.tick()
        env.drop("a.mkv", "a")
        job = env.process()
        return env, job, sorted(k for k in env.files(env.unprocessed / job.name) if k != "why.txt")

    def test_the_clash_folder_goes_by_default(self):
        env, job, left = self.clashes("cleanup")
        self.assertEqual(left, ["a.mkv"])                            # as it arrived
        taken, made = env.db.passes.for_job(job.id)
        self.assertEqual((taken.outcome, made.outcome), (Outcome.UNPROCESSED, Outcome.TRASHED))
        self.assertIn("its finished file was deleted by cleanup (/.clash/**)", taken.why)
        self.assertNotIn(".clash", env.files(env.unprocessed / job.name)["why.txt"].replace("(/.clash/**)", ""))
        self.assertIn("deleted 1 leftovers and 1 finished files", env.log(job))

    def test_globs_of_your_own_say_what_goes_from_the_clash_folder(self):
        self.assertEqual(self.clashes("cleanup *.txt")[2], [".clash/a.mkv", ".clash/x.nfo", "a.mkv"])
        self.assertEqual(self.clashes("cleanup *.nfo")[2], [".clash/a.mkv", "a.mkv"])
        self.assertEqual(self.clashes("cleanup /.clash/**")[2], ["a.mkv"])
        self.assertEqual(self.clashes("cleanup *")[2], [])

    def test_what_you_reverted_stays_unless_a_glob_of_yours_names_it(self):
        env = Env(self, postprocess="none")
        env.script("process", "p", 'rm "$1"/*; echo made >"$2/x.nfo"')
        env.start()
        env.tick()
        env.drop("a.mkv", "a")
        job = env.process()
        inbox.submit(env.data / "requests", "revert", job=job.name)
        env.tick()
        kept = env.unprocessed / job.name / ".revert" / "x.nfo"
        for steps, stays in (("cleanup", True), ("cleanup *.nfo", False)):
            env.manager.shutdown()
            env.env["HOPPER_POSTPROCESS"] = steps
            env.start()
            env.tick()
            inbox.submit(env.data / "requests", "post", job=job.name)
            env.tick()
            env.finish()
            self.assertEqual(kept.exists(), stays, steps)

    def test_cleanup_never_touches_the_input_or_output(self):
        env = Env(self, process="copy", postprocess="cleanup '*.mkv'")
        env.start()
        env.tick()
        env.drop("a.mkv", "a")
        env.process()
        self.assertEqual(env.files(env.processed), {"a.mkv": "a"})
        self.assertEqual(env.files(env.watch), {"a.mkv": "a"})


class OwnCopyTests(unittest.TestCase):
    """A job runs its own copy of the processor's folder, helpers and all."""

    def script(self, env, body):
        """A processor whose process hands each file to slow.sh, beside it. Returns slow.sh."""
        env.script("process", "process", '''
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
for file in "$1"/*; do
    bash "$here/slow.sh" "$file" "$2"
    rm "$file"
done''')
        helper = env.processor / "slow.sh"
        helper.write_text(body + "\n")
        return helper

    def test_the_job_runs_its_own_copy_of_the_processor(self):
        env = Env(self)
        helper = self.script(env, 'sleep 1; echo first > "$2/$(basename "$1")"')
        env.start()
        env.tick()
        env.drop("a", "a")
        env.settle()                                             # running, from its snapshot
        helper.write_text('echo changed > "$2/$(basename "$1")"\n')
        env.finish()
        self.assertEqual(env.files(env.processed), {"a": "first\n"})
        job = env.db.jobs.recent()[0]
        snapshot = env.scratch / job.name / ".control" / "processor"
        self.assertFalse(snapshot.exists())                      # tidied with the job

    def test_after_a_crash_the_job_runs_again_from_its_copy(self):
        env = Env(self)
        marker = env.root / "started"
        helper = self.script(env, f'touch "{marker}"; sleep 30; echo first > "$2/$(basename "$1")"')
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
        helper.unlink()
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
        out = {f.path: (f.outcome, f.reason) for f in env.db.passes.taken(job.id)}
        self.assertEqual(out["keep.txt"][0], Outcome.PROCESSED)
        self.assertEqual(out["other.txt"], (Outcome.UNPROCESSED, "processor: not a keeper"))


if __name__ == "__main__":
    unittest.main()
