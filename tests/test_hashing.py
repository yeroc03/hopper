"""HOPPER_HASH: what greedy, lazy and none each read, and what's known afterwards."""
import hashlib
import os
import shutil
import unittest
from unittest import mock

from helpers import Env

from hopper import content, hasher, inbox
from hopper.model import Outcome

MIB = 1 << 20
BIG = "big film " * 400_000                             # 3.4 MiB: more than its two ends


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class Case(unittest.TestCase):
    def hopper(self, hashing, **more):
        more = {"process": "copy", **more}
        env = Env(self, hash=hashing, **more)
        env.start()
        env.tick()
        return env

    def reads(self):
        """Every file read in full from here on, by name."""
        found = []
        real = content.Reading.__init__

        def spy(reading, path):
            found.append(os.path.basename(path))
            real(reading, path)
        patch = mock.patch.object(content.Reading, "__init__", spy)
        patch.start()
        self.addCleanup(patch.stop)
        return found

    def reflinks(self):
        """Staging as it is on btrfs, whatever this disk is: a copy nobody had to read."""
        def stage(src, dst, mode, keep=True, beat=None):
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            return False, None
        patch = mock.patch("hopper.content.stage", stage)
        patch.start()
        self.addCleanup(patch.stop)

    def one(self, env, job):
        [p] = env.db.passes.taken(job.id)
        return p


class LazyTests(Case):
    def test_a_real_copy_is_hashed_as_it_s_made(self):
        env = self.hopper("lazy", staging="copy")
        read = self.reads()
        env.drop("a.mkv", BIG)
        p = self.one(env, env.process())
        self.assertEqual((p.original_sha256, p.sha256), (sha(BIG), sha(BIG)))
        self.assertEqual(content.known(env.processed / "a.mkv"), sha(BIG))      # it carries it
        self.assertEqual(os.listxattr(env.watch / "a.mkv"), [])                 # the original doesn't
        self.assertEqual(read, [])                                              # only the copying read it

    def test_a_duplicate_is_read_once_and_never_again(self):
        env = self.hopper("lazy", staging="copy")
        env.processed.mkdir(exist_ok=True)
        (env.processed / "a.mkv").write_text(BIG)                               # nobody has hashed it
        read = self.reads()
        env.drop("a.mkv", BIG)
        self.assertEqual(self.one(env, env.process()).outcome, Outcome.DUPLICATE)
        self.assertEqual(read, ["a.mkv"])                                       # the library's, that once
        env.drop("a.mkv", BIG)
        self.assertEqual(self.one(env, env.process()).outcome, Outcome.DUPLICATE)
        self.assertEqual(read, ["a.mkv"])

    def test_the_same_size_and_ends_is_still_not_a_duplicate(self):
        env = self.hopper("lazy")
        env.processed.mkdir(exist_ok=True)
        (env.processed / "a.mkv").write_text(BIG[:2 * MIB] + "X" + BIG[2 * MIB + 1:])
        env.drop("a.mkv", BIG)
        p = self.one(env, env.process())
        self.assertEqual((p.outcome, p.wanted_path), (Outcome.UNPROCESSED, "a.mkv"))
        self.assertIn("already in the library as a.mkv", p.reason)

    def test_a_file_the_processor_changed_keeps_no_hash_of_what_it_was(self):
        env = Env(self, hash="lazy", staging="copy")
        env.script("process", "process", 'printf TAG >>"$1/a.mp3"; mv "$1/a.mp3" "$2/a.mp3"')
        env.start()
        env.tick()
        env.drop("a.mp3", BIG)
        p = self.one(env, env.process())
        self.assertEqual((p.original_sha256, p.sha256), (sha(BIG), None))
        self.assertIsNone(content.known(env.processed / "a.mp3"))

    def test_a_small_file_s_hash_costs_nothing(self):
        env = self.hopper("lazy")
        env.drop("a.srt", "small")
        p = self.one(env, env.process())
        self.assertEqual((p.fingerprint, p.original_sha256, p.sha256), (sha("small"),) * 3)

    def test_the_next_hopper_needn_t_read_it_again(self):
        first = self.hopper("lazy", staging="copy", output="_staged", name="take")
        first.drop("a.mkv", BIG)
        first.process()
        read = self.reads()
        second = Env(self, name="movies", process="copy", hash="lazy")
        second.env["HOPPER_INPUT"] = str(first.share / "_staged")
        second.watch = first.share / "_staged"
        second.start()
        second.tick()
        inbox.submit(second.data / "requests", "reset", mode="all")
        p = self.one(second, second.process())
        self.assertEqual(p.original_sha256, sha(BIG))
        self.assertEqual(read, [])

    def test_a_filesystem_without_attributes_is_only_slower(self):
        with mock.patch("os.setxattr", side_effect=OSError(95, "no")), \
                mock.patch("os.getxattr", side_effect=OSError(95, "no")):
            env = self.hopper("lazy")
            for _ in range(2):
                env.drop("a.mkv", BIG)
                p = self.one(env, env.process())
        self.assertEqual(p.outcome, Outcome.DUPLICATE)


class NoneTests(Case):
    def test_nothing_is_hashed_and_nothing_carried(self):
        env = self.hopper("none", staging="copy")
        read = self.reads()
        for _ in range(2):
            env.drop("a.mkv", BIG)
            p = self.one(env, env.process())
        self.assertEqual((p.outcome, p.original_sha256, p.sha256), (Outcome.DUPLICATE, None, None))
        self.assertIsNotNone(p.fingerprint)                                     # its ends, always
        self.assertEqual((read, os.listxattr(env.processed / "a.mkv")), ([], []))


class GreedyTests(Case):
    def test_an_arrival_is_hashed_while_the_folder_settles(self):
        self.reflinks()
        env = self.hopper("greedy")
        env.drop("a.mkv", BIG)
        env.advance(10)
        env.tick()                                              # seen
        self.assertIsNone(env.db.files.get("a.mkv").sha256)     # it may still be being written
        env.advance(10)
        env.tick()
        self.assertEqual(env.db.files.get("a.mkv").sha256, sha(BIG))
        read = self.reads()
        p = self.one(env, env.process())
        self.assertEqual(p.original_sha256, sha(BIG))
        self.assertEqual((p.sha256, content.known(env.processed / "a.mkv")), (sha(BIG), sha(BIG)))
        self.assertEqual(read, [])                              # once was enough

    def test_a_slice_at_a_time(self):
        env = self.hopper("greedy")
        env.drop("a.mkv", BIG)
        env.advance(10)
        env.tick()
        with mock.patch.object(hasher, "SLICE", MIB):
            for turns in range(1, 10):
                env.advance(10 if turns == 1 else 1)
                env.tick()
                if env.db.files.get("a.mkv").sha256:
                    break
        self.assertEqual(turns, 4)

    def test_one_that_changes_meanwhile_is_read_again(self):
        env = self.hopper("greedy")
        env.drop("a.mkv", BIG)
        env.advance(10)
        env.tick()
        with mock.patch.object(hasher, "SLICE", MIB):
            env.advance(10)
            env.tick()                                          # half read
            with open(env.watch / "a.mkv", "a") as fh:
                fh.write("more")
            for _ in range(8):
                env.advance(5)
                env.tick()
        self.assertEqual(env.db.files.get("a.mkv").sha256, sha(BIG + "more"))

    def test_a_job_doesn_t_wait_and_the_placed_file_is_hashed_after(self):
        self.reflinks()
        env = self.hopper("greedy", postprocess="delete")       # the original is gone by then
        env.drop("a.mkv", BIG)
        with mock.patch.object(hasher, "SLICE", 1000), mock.patch.object(content, "CHUNK", 1000):
            job = env.process()
        self.assertEqual(self.one(env, job).outcome, Outcome.PROCESSED)
        self.assertIsNone(self.one(env, job).sha256)
        for _ in range(3):
            env.advance(1)
            env.tick()
        p = self.one(env, job)
        self.assertEqual((p.sha256, p.original_sha256), (sha(BIG), sha(BIG)))
        self.assertEqual(content.known(env.processed / "a.mkv"), sha(BIG))

    def test_a_placed_file_retagged_as_it_s_hashed_doesn_t_carry_the_old_hash(self):
        self.reflinks()
        env = self.hopper("greedy", postprocess="delete")
        env.drop("a.mkv", BIG)
        with mock.patch.object(hasher, "SLICE", 1000), mock.patch.object(content, "CHUNK", 1000):
            env.process()
        placed, record = env.processed / "a.mkv", env.db.passes.hashed

        def retag(*found):
            with open(placed, "r+b") as fh:
                fh.seek(MIB + 5)
                fh.write(b"another tag")
            record(*found)
        with mock.patch.object(env.db.passes, "hashed", retag):
            for _ in range(3):
                env.advance(1)
                env.tick()
        self.assertIn(b"another tag", placed.read_bytes())
        self.assertIsNone(content.known(placed))

    def test_a_restart_carries_on_with_what_greedy_placed(self):
        self.reflinks()
        env = self.hopper("lazy")
        env.drop("before.mkv", BIG)
        env.process()
        env.manager.shutdown()
        env.env["HOPPER_HASH"] = "greedy"
        env.start()
        with mock.patch.object(hasher.Hasher, "step"):
            env.drop("after.mkv", BIG)
            env.process()
        env.manager.shutdown()
        env.start()
        for _ in range(4):
            env.advance(1)
            env.tick()
        found = {p.path: p.sha256 for job in env.db.jobs.recent() for p in env.db.passes.taken(job.id)}
        self.assertEqual(found, {"after.mkv": sha(BIG), "before.mkv": None})    # never the whole library

    def test_a_file_it_can_t_read_is_left_alone(self):
        env = self.hopper("greedy")
        env.drop("a.mkv", BIG)
        env.advance(10)
        env.tick()
        with mock.patch("hopper.content.Reading", side_effect=PermissionError(13, "no")) as tried:
            for _ in range(5):
                env.advance(5)
                env.tick()
        self.assertEqual(tried.call_count, 1)
        self.assertNotIn("error", env.db.state.get().status)


class DeleteTests(Case):
    """An original is deleted only while it's what the job worked on."""

    def job(self, meanwhile):
        env = Env(self, hash="lazy", process="copy", postprocess="@meddle; delete")
        env.postprocess("@meddle; delete")
        env.script("postprocess", "meddle", meanwhile.format(file=env.watch / "a.mp3"))
        env.start()
        env.tick()
        env.drop("a.mp3", BIG)
        env.process()
        return env

    def test_touched_but_the_same(self):
        """The hopper before this one marks what it placed, which is this one's original."""
        for meddling in ("chmod 600 {file}", "python3 -c 'import os; os.setxattr(\"{file}\", \"user.x\", b\"1\")'"):
            with self.subTest(meddling):
                self.assertFalse((self.job(meddling).watch / "a.mp3").exists())

    def test_a_tag_rewritten_in_place_and_the_time_put_back(self):
        env = self.job("""touch -r {file} /tmp/hopper-was-$$; printf TAG | dd of={file} conv=notrunc status=none
touch -r /tmp/hopper-was-$$ {file}; rm /tmp/hopper-was-$$""")
        self.assertTrue((env.watch / "a.mp3").exists())
        self.assertIn("kept 1 that changed", env.history_text())


if __name__ == "__main__":
    unittest.main()
