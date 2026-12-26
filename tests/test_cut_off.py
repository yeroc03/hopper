"""The hopper cut off (a power cut, a kill) at every write it makes while it finishes a job, and
started again: whatever the moment, the files end where they would have, once each."""
import os
import unittest
from unittest import mock

from helpers import Env

from hopper import inbox
from hopper.db import Database

PROCESS = r'''cd "$1"
mv placed.mkv tagged.mp3 clash.mkv same.mkv "$2"/
printf TAG >>"$2/tagged.mp3"
tr a-z A-Z <encoded.mov >"$2/encoded.mp4"; rm encoded.mov
echo new >"$2/poster.jpg"
printf 'odd.mkv\tno match\n' >../.reasons'''
FILES = ("placed.mkv", "tagged.mp3", "clash.mkv", "same.mkv", "encoded.mov", "odd.mkv", "left.txt")


class PowerCut(BaseException):
    """Not an Exception: nothing in hopper catches it."""


class Cutter:
    """Stops the hopper at its nth write: a change to the database, a commit, or a file moved,
    linked or deleted."""

    def __init__(self, at):
        self.left = at
        self.armed = False

    def write(self):
        if self.armed:
            self.left -= 1
            if self.left == 0:
                self.armed = False
                raise PowerCut

    def patches(self):
        """Each write is counted before it happens (just after one is just before the next)."""
        execute = Database.execute

        def change(db, sql, args=()):
            if sql.lstrip().split()[0].upper() in ("INSERT", "UPDATE", "DELETE"):
                self.write()
            return execute(db, sql, args)

        def counted(real):
            def call(*args, **kwargs):
                self.write()
                return real(*args, **kwargs)
            return call
        yield mock.patch.object(Database, "execute", change)
        for name in ("rename", "link", "unlink", "replace"):
            yield mock.patch(f"os.{name}", counted(getattr(os, name)))


class CutOffTests(unittest.TestCase):
    def hopper(self, postprocess="none"):
        env = Env(self, postprocess=postprocess)
        env.script("process", "process", PROCESS)
        env.processed.mkdir()
        (env.processed / "clash.mkv").write_text("another film")
        (env.processed / "same.mkv").write_text("same.mkv")
        (env.processed / "poster.jpg").write_text("another poster")
        env.start()
        env.tick()
        for name in FILES:
            env.drop(name, name)
        return env

    def power_off(self, env):
        """The process is gone: what wasn't committed is undone, its lock is free."""
        m = env.manager
        m.db.conn.close()
        if m.lock_fd is not None:
            os.close(m.lock_fd)
        env.manager = None

    def run_cut(self, env, cutter, drive, where, what):
        """Drive the hopper, to be cut off while it's in one of its methods. False if it never was."""
        real = getattr(where, what)

        def armed(*args, **kwargs):
            cutter.armed = True
            try:
                return real(*args, **kwargs)
            finally:
                cutter.armed = False
        setattr(where, what, armed)
        patches = list(cutter.patches())
        for patch in patches:
            patch.start()
        try:
            drive()
            return False
        except PowerCut:
            return True
        finally:
            for patch in patches:
                patch.stop()

    def test_while_it_places_a_job_s_files(self):
        clean = self.hopper()
        clean.process()
        expected = self.state(clean)
        self.check(expected)
        for at in range(1, 200):
            env = self.hopper()
            cut = self.run_cut(env, Cutter(at), env.process, env.manager.lifecycle, "publish")
            if cut:
                self.power_off(env)
                env.start()
                env.finish()
            with self.subTest(cut_at=at):
                self.assertEqual(self.state(env), expected)
                self.assertEqual(env.db.all("PRAGMA foreign_key_check"), [])
            env.close()
            if not cut:
                break
        self.assertGreater(at, 25)                      # it was cut off that many times
        self.assertLess(at, 199)

    def state(self, env):
        """Everything there is to see. (A clash found just before the cut is known to be one, and no
        longer why: the note says a little less.)"""
        job = env.db.jobs.recent()[0]
        unprocessed = {name: text.replace("its name was taken", "a different file already has that name")
                       for name, text in env.files(env.unprocessed).items()}
        return {
            "job": (job.name, job.state, env.db.passes.counts(job)),
            "files": {p.path: (p.made, p.decision, p.outcome, p.current_path, p.wanted_path)
                      for p in env.db.passes.for_job(job.id)},
            "said": sorted(len(p.reasons) for p in env.db.passes.for_job(job.id)),
            "output": env.files(env.processed), "unprocessed": unprocessed,
            "input": sorted(env.files(env.watch)), "jobs left": sorted(p.name for p in env.scratch.iterdir()),
        }

    def test_while_clash_places_files(self):
        clean = self.hopper("clash")
        clean.process()
        expected = self.state(clean)
        self.assertEqual({name: text for name, text in expected["output"].items() if "(" in name},
                         {"clash (1).mkv": "clash.mkv", "poster (1).jpg": "new\n"})
        self.assertEqual(sorted(name.split("/", 1)[1] for name in expected["unprocessed"]),
                         ["left.txt", "odd.mkv", "why.txt"])
        for at in range(1, 100):
            env = self.hopper("clash")
            cut = self.run_cut(env, Cutter(at), env.process, env.manager.lifecycle, "builtin_step")
            if cut:
                self.power_off(env)
                env.start()
                env.finish()
            with self.subTest(cut_at=at):
                self.assertEqual(self.state(env), expected)
            env.close()
            if not cut:
                break
        self.assertGreater(at, 10)
        self.assertLess(at, 99)

    def test_a_clash_the_processor_changed(self):
        """What it made of the file is placed, wherever it's cut off: while publishing keeps it, or
        while clash places it. The only file, so the job's folder goes too."""
        def tagged(postprocess="clash"):
            env = Env(self, postprocess=postprocess)
            env.script("process", "process", 'printf TAG >>"$1/a.mp3"; mv "$1/a.mp3" "$2"/')
            env.processed.mkdir()
            (env.processed / "a.mp3").write_text("another song")
            env.start()
            env.tick()
            env.drop("a.mp3", "song")
            return env
        for what, least in (("publish", 12), ("builtin_step", 8)):
            for at in range(1, 100):
                env = tagged()
                cut = self.run_cut(env, Cutter(at), env.process, env.manager.lifecycle, what)
                if cut:
                    self.power_off(env)
                    env.start()
                    env.finish()
                with self.subTest(cutting=what, cut_at=at):
                    self.assertEqual(env.files(env.processed), {"a.mp3": "another song", "a (1).mp3": "songTAG"})
                    self.assertEqual(sorted(env.unprocessed.rglob("*")), [])
                    self.assertEqual(env.db.passes.for_job(1)[0].outcome, "processed")
                env.close()
                if not cut:
                    break
            self.assertGreater(at, least, what)
            self.assertLess(at, 99)

        # Without clash it goes back as it arrived, whole, and what was made of it is kept beside it.
        for at in range(1, 100):
            env = tagged("none")
            cut = self.run_cut(env, Cutter(at), env.process, env.manager.lifecycle, "publish")
            if cut:
                self.power_off(env)
                env.start()
                env.finish()
            with self.subTest(cutting="publish, without clash", cut_at=at):
                left = env.files(env.unprocessed)
                self.assertEqual(sorted(left), ["movies-0001/.clash/a.mp3", "movies-0001/a.mp3", "movies-0001/why.txt"])
                self.assertEqual(left["movies-0001/.clash/a.mp3"], "songTAG")
                self.assertEqual(left["movies-0001/a.mp3"], "song")
                self.assertEqual(env.files(env.processed), {"a.mp3": "another song"})
                self.assertEqual(len(env.db.passes.for_job(1)), 1)
            env.close()
            if not cut:
                break
        self.assertGreater(at, 10)

    def test_while_cleanup_empties_the_clash_folder(self):
        for at in range(1, 50):
            env = self.hopper("cleanup")
            cut = self.run_cut(env, Cutter(at), env.process, env.manager.lifecycle, "builtin_step")
            if cut:
                self.power_off(env)
                env.start()
                env.finish()
            with self.subTest(cut_at=at):
                left = {name.split("/", 1)[1]: text for name, text in env.files(env.unprocessed).items()}
                self.assertNotIn(".clash/", left.pop("why.txt").replace("/.clash/**", ""))
                self.assertEqual(left, {"clash.mkv": "clash.mkv", "odd.mkv": "odd.mkv", "left.txt": "left.txt"})
                self.assertEqual([p.outcome for p in env.db.passes.made(1) if p.path == "poster.jpg"], ["trashed"])
            env.close()
            if not cut:
                break
        self.assertGreater(at, 4)
        self.assertLess(at, 49)

    def reverted(self, env):
        """What matters after a revert. (Cut off after its last file, the note beside them can be
        out of date, or half written.)"""
        state = self.state(env)
        return {"output": state["output"], "input": state["input"], "jobs left": state["jobs left"],
                "unprocessed": {k: v for k, v in state["unprocessed"].items() if "why.txt" not in k},
                "files": {path: row[1:4] for path, row in state["files"].items()}}

    def test_while_it_reverts_a_job(self):
        def ask(env):
            job = env.process()
            inbox.submit(env.data / "requests", "revert", job=job.name, by="doug")
        clean = self.hopper()
        ask(clean)
        clean.tick()
        expected = self.reverted(clean)
        self.assertEqual(expected["output"], {"clash.mkv": "another film", "poster.jpg": "another poster",
                                              "same.mkv": "same.mkv"})
        for at in range(1, 200):
            env = self.hopper()
            ask(env)
            cut = self.run_cut(env, Cutter(at), env.tick, env.manager.lifecycle.reverter, "revert")
            if cut:
                self.power_off(env)
                env.start()
            for _ in range(3):
                env.tick()
                env.advance(5)
            with self.subTest(cut_at=at):
                self.assertEqual(self.reverted(env), expected)
            env.close()
            if not cut:
                break
        self.assertGreater(at, 15)
        self.assertLess(at, 199)

    def check(self, state):
        """That what every cut ended in is what a job should end in."""
        self.assertEqual(state["output"], {
            "clash.mkv": "another film", "encoded.mp4": "ENCODED.MOV", "placed.mkv": "placed.mkv",
            "poster.jpg": "another poster", "same.mkv": "same.mkv", "tagged.mp3": "tagged.mp3TAG"})
        left = {name.split("/", 1)[1]: text for name, text in state["unprocessed"].items()}
        why = left.pop("why.txt")
        self.assertEqual(left, {"clash.mkv": "clash.mkv", "odd.mkv": "odd.mkv", "left.txt": "left.txt",
                                ".clash/clash.mkv": "clash.mkv", ".clash/poster.jpg": "new\n"})
        self.assertIn("no match", why)
        self.assertEqual(state["said"], [0, 0, 0, 0, 0, 1, 1, 1, 1])
        self.assertEqual(state["input"], sorted(FILES))
        self.assertEqual(state["jobs left"], [".lock"])


if __name__ == "__main__":
    unittest.main()
