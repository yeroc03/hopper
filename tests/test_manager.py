"""The whole loop, end to end: real scripts, real files, a fake clock."""
import json
import os
import time
import unittest
from pathlib import Path

from helpers import LIBRARY, Env

from hopper import inbox, manager
from hopper.model import FileState, JobState, Outcome

MOVE_ALL = 'cd "$1" && find . -type f -print0 | while IFS= read -r -d "" f; do ' \
           'mkdir -p "$2/$(dirname "$f")"; mv "$f" "$2/$f"; done'


class CopyTests(unittest.TestCase):
    def test_copy_places_every_file_and_records_it(self):
        env = Env(self, process="copy")
        env.start()
        env.tick()                                   # first scan: nothing yet
        env.drop("Some.Movie.2020/movie.mkv", "movie")
        env.drop("Some.Movie.2020/sub/en.srt", "subs")
        job = env.process()
        self.assertEqual(job.state, JobState.DONE)
        self.assertEqual(env.files(env.processed),
                         {"Some.Movie.2020/movie.mkv": "movie", "Some.Movie.2020/sub/en.srt": "subs"})
        self.assertEqual(env.outcomes(job), {
            "Some.Movie.2020/movie.mkv": (Outcome.PROCESSED, "Some.Movie.2020/movie.mkv"),
            "Some.Movie.2020/sub/en.srt": (Outcome.PROCESSED, "Some.Movie.2020/sub/en.srt")})
        self.assertEqual(env.files(env.watch)["Some.Movie.2020/movie.mkv"], "movie")  # untouched
        self.assertFalse((env.scratch / job.name).exists())                         # tidied
        self.assertEqual(env.db.files.count(FileState.HANDLED), 2)
        self.assertEqual(env.db.passes.counts(job), {"processed": 2})
        self.assertFalse(env.unprocessed.exists() and any(env.unprocessed.iterdir()))

    def test_duplicates_are_compared_before_anything_is_placed(self):
        from unittest import mock
        from hopper import content
        env = Env(self, process="copy")
        (env.processed / "Rel").mkdir(parents=True)
        (env.processed / "Rel" / "b.mkv").write_text("b")       # what's coming, already there
        env.start()
        env.tick()
        env.drop("Rel/a.mkv", "a")
        env.drop("Rel/b.mkv", "b")
        placed_yet = []
        real = content.compare

        def spy(x, y, *how):
            placed_yet.append((env.processed / "Rel" / "a.mkv").exists())
            return real(x, y, *how)
        with mock.patch("hopper.content.compare", spy):
            job = env.process()
        self.assertEqual(placed_yet, [False])        # compared once, before a.mkv was placed
        out = env.outcomes(job)
        self.assertEqual(out["Rel/a.mkv"][0], Outcome.PROCESSED)
        self.assertEqual(out["Rel/b.mkv"][0], Outcome.DUPLICATE)

    def test_the_heartbeat_goes_on_while_big_files_are_compared(self):
        # A rerun compares every taken name byte for byte: minutes, inside one turn of the
        # loop, which writes its heartbeat only after. The comparison beats meanwhile.
        from unittest import mock
        from hopper import content
        big = "b" * (3 << 20)
        for hashing in ("lazy", "none"):
            with self.subTest(hashing):
                self.compare_slowly(Env(self, process="copy", hash=hashing), big, content, mock)

    def compare_slowly(self, env, big, content, mock):
        (env.processed / "Rel").mkdir(parents=True)
        (env.processed / "Rel" / "b.mkv").write_text(big)
        env.start()
        env.tick()
        env.drop("Rel/b.mkv", big)
        beats = []
        real = content.compare

        def slow(x, y, *how):
            env.advance(300)                         # five minutes of reading
            found = real(x, y, *how)
            beats.append(json.loads(env.manager.cfg.heartbeat.read_text())["at"] == env.clock())
            return found
        with mock.patch("hopper.content.compare", slow):
            job = env.process()
        self.assertEqual(beats, [True])              # written during the comparison
        self.assertEqual(env.outcomes(job)["Rel/b.mkv"][0], Outcome.DUPLICATE)

    def test_first_scan_counts_what_is_there_as_seen(self):
        env = Env(self, process="copy")
        env.drop("old/file.mkv")
        env.start()
        env.settle()
        env.finish()
        self.assertEqual(env.db.jobs.recent(), [])
        self.assertEqual(env.db.files.count(FileState.HANDLED), 1)

    def test_first_scan_all_processes_what_is_there(self):
        env = Env(self, process="copy", first_scan="all")
        env.drop("old/file.mkv", "old")
        env.start()
        job = env.process()
        self.assertEqual(env.db.passes.counts(job), {"processed": 1})

    def test_waits_for_a_quiet_folder(self):
        env = Env(self, process="copy")
        env.start()
        env.tick()
        env.drop("a/1.mkv")
        env.tick()
        env.advance(30)
        env.drop("a/2.mkv")
        env.advance(10)
        env.tick()
        env.advance(40)                 # 50 s since the last change: not quiet yet (60)
        env.tick()
        self.assertEqual(env.db.jobs.recent(), [])
        env.advance(20)
        env.tick()
        self.assertEqual(len(env.db.jobs.recent()), 1)

    def test_a_growing_temp_file_holds_the_folder(self):
        env = Env(self, process="copy")
        env.start()
        env.tick()
        env.drop("a/1.mkv")
        temp = env.watch / "a" / ".syncthing.2.mkv.tmp"
        temp.write_text("partial")
        env.advance(200)
        env.tick()
        self.assertEqual(env.db.jobs.recent(), [])          # the temp file is new: busy
        env.advance(31 * 60)                                  # stalled: stops counting
        env.tick()
        env.advance(70)
        env.tick()
        self.assertEqual(len(env.db.jobs.recent()), 1)

    def test_redownload_is_processed_again(self):
        env = Env(self, process="copy")
        env.start()
        env.tick()
        env.drop("a/1.mkv", "first")
        env.process()
        env.drop("a/1.mkv", "second")                     # same name, new inode
        job = env.process()
        self.assertEqual(job.number, 2)
        outcome, _ = env.outcomes(job)["a/1.mkv"]
        self.assertEqual(outcome, Outcome.UNPROCESSED)     # the library already has a/1.mkv
        self.assertIn("already in the library", env.db.passes.taken(job.id)[0].reason)
        self.assertEqual(env.files(env.unprocessed / "movies-0002")["a/1.mkv"], "second")


class ContractTests(unittest.TestCase):
    """What a process script does in its job folder, and what hopper makes of it."""

    def test_none_sends_everything_raw_to_unprocessed(self):
        env = Env(self, process="none")
        env.start()
        env.tick()
        env.drop("Rel/a.mkv", "a")
        env.drop("Rel/b.nfo", "b")
        job = env.process()
        self.assertEqual(job.state, JobState.DONE)
        folder = env.unprocessed / "movies-0001"
        got = env.files(folder)
        self.assertEqual({k: v for k, v in got.items() if k != "why.txt"},
                         {"Rel/a.mkv": "a", "Rel/b.nfo": "b"})
        self.assertIn("HOPPER_PROCESS is none: nothing was processed", got["why.txt"])
        self.assertIn("Rel/a.mkv  not processed: HOPPER_PROCESS is none", got["why.txt"])
        self.assertIn("move: 0 moved, 2 left", env.log(job))           # none is move ""
        self.assertEqual(env.outcomes(job)["Rel/a.mkv"], (Outcome.UNPROCESSED, "movies-0001/Rel/a.mkv"))

    def test_all_places_every_file_as_it_arrived(self):
        env = Env(self, process="all")
        env.start()
        env.tick()
        for rel in ("top.txt", "Rel/a.mkv", "Rel/CD 1/it's #1.mp3", "Rel/no_extension", "Rel/two\nlines"):
            env.drop(rel, rel)
        job = env.process()
        self.assertEqual(env.files(env.processed), {rel: rel for rel in (
            "top.txt", "Rel/a.mkv", "Rel/CD 1/it's #1.mp3", "Rel/no_extension", "Rel/two\nlines")})
        self.assertFalse(env.files(env.unprocessed))                  # nothing set aside
        self.assertEqual((job.script, job.args), ("all", []))

    def test_moved_left_and_consumed(self):
        env = Env(self)
        env.script("process", "movies.sh", '''
mkdir -p "$2/Movie (2020)"
mv "$1/Rel/movie.mkv" "$2/Movie (2020)/Movie (2020).mkv"
rm "$1/Rel/source.m2ts"
echo poster > "$2/Movie (2020)/poster.jpg"
''')
        env.start()
        env.tick()
        env.drop("Rel/movie.mkv", "movie")
        env.drop("Rel/sample.mkv", "sample")
        env.drop("Rel/source.m2ts", "source")
        job = env.process()
        self.assertEqual(env.outcomes(job), {
            "Rel/movie.mkv": (Outcome.PROCESSED, "Movie (2020)/Movie (2020).mkv"),
            "Rel/sample.mkv": (Outcome.UNPROCESSED, "movies-0001/Rel/sample.mkv"),
            "Rel/source.m2ts": (Outcome.CONSUMED, None)})
        self.assertEqual(env.files(env.processed), {"Movie (2020)/Movie (2020).mkv": "movie",
                                                    "Movie (2020)/poster.jpg": "poster\n"})
        extras = env.db.passes.made(job.id)
        self.assertEqual([(x.path, x.outcome) for x in extras],
                         [("Movie (2020)/poster.jpg", Outcome.PROCESSED)])
        self.assertEqual(env.db.passes.counts(job), {"processed": 1, "unprocessed": 1, "consumed": 1,
                                           "extra processed": 1})
        changes = (env.data / "changes" / "movies-0001.tsv").read_text().splitlines()
        self.assertEqual(sorted(changes), sorted([
            "processed\tRel/movie.mkv\tMovie (2020)/Movie (2020).mkv",
            "unprocessed\tRel/sample.mkv\tRel/sample.mkv",
            "consumed\tRel/source.m2ts\t-",
            "extra\t-\tMovie (2020)/poster.jpg"]))

    def test_failure_publishes_nothing_and_restores_raw(self):
        env = Env(self)
        env.script("process", "movies.sh", '''
echo tagged >> "$1/Rel/a.flac"
mv "$1/Rel/b.flac" "$2/b.flac"
echo "the database said no" >&2
exit 3
''')
        env.start()
        env.tick()
        env.drop("Rel/a.flac", "a")
        env.drop("Rel/b.flac", "b")
        job = env.process()
        self.assertEqual(job.state, JobState.FAILED)
        self.assertEqual(job.exit_code, 3)
        self.assertIn("the database said no", job.reason)
        self.assertEqual(env.files(env.processed), {})
        got = env.files(env.unprocessed / "movies-0001")
        self.assertEqual(got["Rel/a.flac"], "a")          # fresh from the watch folder, not "a tagged"
        self.assertEqual(got["Rel/b.flac"], "b")          # moved back from output/, raw
        self.assertIn("exited with 3", got["why.txt"])

    def test_identical_file_is_a_duplicate_and_different_one_a_clash(self):
        env = Env(self, process="copy")
        env.processed.mkdir(parents=True)
        (env.processed / "Rel").mkdir()
        (env.processed / "Rel" / "same.mkv").write_text("same")
        (env.processed / "Rel" / "other.mkv").write_text("old")
        env.start()
        env.tick()
        env.drop("Rel/same.mkv", "same")
        env.drop("Rel/other.mkv", "new")
        env.drop("Rel/new.mkv", "brand new")
        job = env.process()
        out = env.outcomes(job)
        self.assertEqual(out["Rel/same.mkv"], (Outcome.DUPLICATE, "Rel/same.mkv"))
        self.assertEqual(out["Rel/other.mkv"], (Outcome.UNPROCESSED, "movies-0001/Rel/other.mkv"))
        self.assertEqual(out["Rel/new.mkv"], (Outcome.PROCESSED, "Rel/new.mkv"))
        self.assertEqual((env.processed / "Rel" / "other.mkv").read_text(), "old")   # never replaced
        self.assertEqual((env.unprocessed / "movies-0001" / "Rel" / "other.mkv").read_text(), "new")

    def test_a_name_differing_only_in_case_is_a_clash(self):
        env = Env(self, process="copy")
        (env.processed / "rel").mkdir(parents=True)
        (env.processed / "rel" / "x.mkv").write_text("x")
        env.start()
        env.tick()
        env.drop("Rel/y.mkv", "y")
        job = env.process()
        outcome, _ = env.outcomes(job)["Rel/y.mkv"]
        self.assertEqual(outcome, Outcome.UNPROCESSED)
        self.assertIn("only in case", env.db.passes.taken(job.id)[0].reason)

    def test_a_clashing_extra_is_kept_in_unprocessed(self):
        env = Env(self)
        env.script("process", "movies.sh", MOVE_ALL + '\necho new > "$2/Rel/cover.jpg"')
        (env.processed / "Rel").mkdir(parents=True)
        (env.processed / "Rel" / "cover.jpg").write_text("old")
        env.start()
        env.tick()
        env.drop("Rel/a.flac", "a")
        job = env.process()
        extras = env.db.passes.made(job.id)
        self.assertEqual([(x.path, x.outcome, x.current_path) for x in extras],
                         [("Rel/cover.jpg", Outcome.UNPROCESSED, "movies-0001/_extras/Rel/cover.jpg")])
        self.assertEqual((env.processed / "Rel" / "cover.jpg").read_text(), "old")
        folder = env.unprocessed / "movies-0001"
        self.assertEqual((folder / "_extras" / "Rel" / "cover.jpg").read_text(), "new\n")
        self.assertIn("_extras/Rel/cover.jpg", (folder / "why.txt").read_text())
        self.assertEqual(env.outcomes(job)["Rel/a.flac"][0], Outcome.PROCESSED)
        changes = (env.data / "changes" / "movies-0001.tsv").read_text()
        self.assertIn("extra-unprocessed\t-\t_extras/Rel/cover.jpg", changes)

    def test_max_files_keeps_releases_whole(self):
        env = Env(self, process="copy", max_files=3)
        env.start()
        env.tick()
        for name in ("a/1", "a/2", "b/1", "b/2", "c/1"):
            env.drop(name)
        env.settle()
        env.finish()
        jobs = sorted(env.db.jobs.recent(), key=lambda j: j.number)
        sizes = [len(env.db.passes.taken(j.id)) for j in jobs]
        self.assertEqual(sizes[0], 2)          # a/ only: adding b/ would make 4
        env.run_until(lambda: env.db.files.count(FileState.WAITING) == 0 and env.idle())
        self.assertEqual(len(env.files(env.processed)), 5)

    def test_timeout_stops_the_script(self):
        env = Env(self, process_timeout_minutes=1)
        env.script("process", "movies.sh", "sleep 30")
        env.start()
        env.tick()
        env.drop("a.mkv")
        env.settle()
        env.tick()
        self.assertEqual(env.db.jobs.recent()[0].state, JobState.RUNNING)
        env.advance(61)
        env.finish()
        job = env.db.jobs.recent()[0]
        self.assertEqual(job.state, JobState.FAILED)
        self.assertIn("timed out after 1 minutes", job.reason)
        self.assertTrue((env.unprocessed / "movies-0001" / "a.mkv").exists())

    def test_progress_is_shown(self):
        env = Env(self)
        env.script("process", "movies.sh", 'echo "halfway" > .progress; sleep 1; ' + MOVE_ALL)
        env.start()
        env.tick()
        env.drop("a.mkv")
        env.settle()
        env.run_until(lambda: env.db.jobs.recent()[0].progress == "halfway", timeout=5, step=0)
        env.finish()

    def test_a_process_script_with_arguments(self):
        env = Env(self, process='rename "{parent}/{stem} (new){suffix}"')
        env.start()
        env.tick()
        env.drop("Rel/a.mkv", "a")
        job = env.process()
        self.assertEqual(env.files(env.processed), {"Rel/a (new).mkv": "a"})
        self.assertEqual([job.script, *job.args], ["rename", "{parent}/{stem} (new){suffix}"])
        self.assertIn("move: 1 moved, 0 left", env.log(job))
        rid = inbox.submit(env.data / "requests", "dry_run", process="rename '{parent}/x {name}'",
                           source=str(env.processed))
        env.tick()
        self.assertTrue(inbox.wait(env.data / "requests", rid, seconds=0)["ok"])
        env.finish()
        dry = env.db.jobs.recent(kind="dry")[0]
        self.assertEqual([dry.script, *dry.args], ["rename", "{parent}/x {name}"])
        report = (env.data / "dry-runs" / f"{dry.name}.tsv").read_text().splitlines()
        self.assertEqual(report[1], "process\tRel/a (new).mkv\tRel/x a (new).mkv\t")

    def test_script_environment(self):
        env = Env(self, extra_env={"MY_SETTING": "kept"})
        env.script("process", "movies.sh", '''
env | grep -E '^(HOPPER_|MY_SETTING)' | sort > "$2/env.txt"
pwd >> "$2/env.txt"
''')
        env.start()
        env.tick()
        env.drop("a.mkv")
        job = env.process()
        text = (env.processed / "env.txt").read_text()
        self.assertIn("MY_SETTING=kept", text)
        self.assertIn(f"HOPPER_JOB={job.name}", text)
        self.assertIn(f"HOPPER_JOB_DIR={env.scratch / job.name}", text)
        self.assertIn(f"HOPPER_LABEL=hopper.job={env.manager.id}/{job.name}", text)
        self.assertIn(f"HOPPER_USER={os.getuid()}:{os.getgid()}", text)
        self.assertIn("HOPPER_NAME=movies", text)
        self.assertIn(f"HOPPER_CONTAINER=hopper-{job.name}", text)
        self.assertIn(f"HOPPER_WORKSPACE={env.scratch}", text)
        self.assertIn("HOPPER_ENABLED=1", text)             # a processor's test.sh isn't read
        self.assertIn(f"HOPPER_LIBRARY_DIR={LIBRARY}", text)
        self.assertIn(f"HOPPER_SCRIPT_DIR={env.scratch / job.name / '.control' / 'processor'}", text)
        self.assertNotIn("HOPPER_INPUT", text)          # hopper's own settings stay hopper's
        self.assertIn(str(env.scratch / job.name), text.splitlines()[-1])   # cwd


class WaitingForAScriptTests(unittest.TestCase):
    def test_until_the_processor_is_in_place_nothing_runs(self):
        env = Env(self, first_scan="all")                    # the processor folder is empty
        env.drop("a.mkv")
        env.start()
        for _ in range(3):
            env.tick()
            env.advance(20)
        self.assertEqual(env.db.jobs.recent(), [])
        row = env.db.state.get()
        self.assertEqual(row.status, "no script")
        self.assertIn("has no process", row.status_detail)
        self.assertEqual(len([s for s in env.sent if "can't put the code in place" in s[0]]), 1)
        env.script("process", "process", MOVE_ALL)
        env.advance(20)
        env.tick()
        env.run_until(lambda: env.db.files.count(FileState.WAITING) == 0 and env.idle())
        self.assertEqual(env.files(env.processed), {"a.mkv": "x"})

    def test_a_job_names_its_processor(self):
        env = Env(self, name="anything")
        env.script("process", "process", MOVE_ALL)
        env.start()
        env.tick()
        env.drop("a.mkv")
        job = env.process()
        self.assertEqual(job.script, "processor")     # its folder's name
        self.assertEqual(job.state, JobState.DONE)


class OwnCopyTests(unittest.TestCase):
    def test_a_job_s_copy_of_the_processor_leaves_out_what_isn_t_code(self):
        """Its git history, and .hoppertest, where a processor run by hand keeps its samples."""
        env = Env(self)
        env.script("process", "process", f'ls -A "$(dirname "$0")" > "{env.root / "copy.txt"}"')
        (env.processor / "helper.py").write_text("")
        (env.processor / ".hoppertest" / "input").mkdir(parents=True)
        (env.processor / ".hoppertest" / "input" / "clip.mkv").write_text("a sample")
        (env.processor / ".git").mkdir()
        env.start()
        env.tick()
        env.drop("a.mkv")
        env.process()
        self.assertEqual((env.root / "copy.txt").read_text().split(), ["helper.py", "process"])


class PostprocessTests(unittest.TestCase):
    def test_runs_in_the_order_written_with_its_arguments(self):
        env = Env(self, process="none")
        out = env.root / "post.txt"
        env.script("postprocess", "second", f'echo "second $4" >> "{out}"')
        env.script("postprocess", "first",
                   f'{{ echo "first $1 | $2"; cat "$3"; echo "$HOPPER_RESULT"; }} > "{out}"')
        env.postprocess("@first; @second 'an argument'")
        env.start()
        env.tick()
        env.drop("Rel/a.nfo", "n")
        job = env.process()
        text = out.read_text()
        self.assertIn(f"first {env.unprocessed / 'movies-0001'} | {env.processed}", text)
        self.assertIn("unprocessed\tRel/a.nfo\tRel/a.nfo", text)
        self.assertIn("ok", text)
        self.assertTrue(text.endswith("second an argument\n"))
        runs = env.db.post_runs.for_job(job.id)
        self.assertEqual([r.script for r in runs], ["first", "second 'an argument'"])

    def test_cleanup_trashes_and_tidies(self):
        env = Env(self, process="none", postprocess="cleanup")
        env.start()
        env.tick()
        env.drop("Rel/info.nfo", "n")
        env.drop("Rel/Sample/clip.mkv", "s")
        env.drop("Rel/keep.mkv", "k")
        job = env.process()
        out = env.outcomes(job)
        self.assertEqual(out["Rel/info.nfo"][0], Outcome.TRASHED)
        self.assertEqual(out["Rel/Sample/clip.mkv"][0], Outcome.TRASHED)
        self.assertEqual(out["Rel/keep.mkv"][0], Outcome.UNPROCESSED)
        folder = env.unprocessed / "movies-0001"
        self.assertEqual(sorted(env.files(folder)), ["Rel/keep.mkv", "why.txt"])
        self.assertNotIn("info.nfo", (folder / "why.txt").read_text())
        self.assertEqual(env.db.passes.counts(job), {"trashed": 2, "unprocessed": 1})

    def test_cleanup_of_everything_removes_the_folder(self):
        env = Env(self, process="none", postprocess="cleanup")
        env.start()
        env.tick()
        env.drop("Rel/info.nfo", "n")
        env.process()
        self.assertFalse((env.unprocessed / "movies-0001").exists())

    def test_runs_after_a_failed_job_too(self):
        env = Env(self)
        env.script("process", "process", "exit 1")
        env.script("postprocess", "note",
                   f'echo "$HOPPER_RESULT: $HOPPER_REASON" > "{env.root / "note.txt"}"')
        env.postprocess("@note")
        env.start()
        env.tick()
        env.drop("a.mkv")
        env.process()
        self.assertEqual((env.root / "note.txt").read_text().strip(),
                         "failed: processor exited with 1")

    def test_a_step_finds_the_files_beside_it(self):
        env = Env(self, process="none")
        out = env.root / "said.txt"
        env.script("postprocess", "print",
                   'here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)\n'
                   f'{{ cat "$here/words.txt"; echo "$HOPPER_SCRIPT_DIR/words.txt"; }} > "{out}"')
        (env.steps / "print" / "words.txt").write_text("hello\n")
        env.postprocess("@print")
        env.start()
        env.tick()
        env.drop("a.mkv")
        env.process()
        said, beside = out.read_text().splitlines()
        self.assertEqual((said, Path(beside).read_text()), ("hello", "hello\n"))

    def test_a_step_without_its_execute_bit_runs(self):
        env = Env(self, process="none")
        out = env.root / "ran.txt"
        env.script("postprocess", "print", f'echo ran > "{out}"').chmod(0o644)
        env.postprocess("@print")
        env.start()
        env.tick()
        env.drop("a.mkv")
        env.process()
        self.assertEqual(out.read_text(), "ran\n")

    def test_a_step_gone_since_setup_is_noted_and_skipped(self):
        env = Env(self, process="none")
        step = env.script("postprocess", "gone", "true")
        env.postprocess("@gone; delete")
        env.start()
        env.tick()
        step.unlink()
        env.drop("a.mkv")
        job = env.process()
        runs = env.db.post_runs.for_job(job.id)
        self.assertEqual([(r.script, r.exit_code) for r in runs], [("gone", None), ("delete", 0)])
        self.assertTrue(any("postprocess script missing" in t for t, _ in env.sent))

    def test_post_again(self):
        env = Env(self, process="none")
        counter = env.root / "count.txt"
        env.script("postprocess", "count", f'echo x >> "{counter}"')
        env.postprocess("@count")
        env.start()
        env.tick()
        env.drop("a.mkv")
        job = env.process()
        inbox.submit(env.data / "requests", "post", job=job.name)
        env.finish()
        env.run_until(lambda: len(counter.read_text().split()) == 2 and env.idle())


class SortedByHandTests(unittest.TestCase):
    """Leftovers you take out of the unprocessed folder yourself: noticed, noted ``cleared``."""

    def leave(self, *names):
        env = Env(self, process="none", postprocess="none")
        env.start()
        env.tick()
        for name in names:
            env.drop(name, name)
        return env, env.process()

    def check(self, env):
        env.advance(manager.CLEARED_CHECK_SECONDS + 1)
        env.tick()

    def test_a_leftover_moved_out_is_noted_and_no_longer_waits(self):
        env, job = self.leave("Rel/a.mkv", "Rel/b.mkv")
        folder = env.unprocessed / "movies-0001"
        os.rename(folder / "Rel/a.mkv", env.root / "a.mkv")            # sorted by hand
        self.check(env)
        out = env.outcomes(job)
        self.assertEqual(out["Rel/a.mkv"][0], Outcome.CLEARED)
        self.assertEqual(out["Rel/b.mkv"][0], Outcome.UNPROCESSED)
        self.assertEqual(env.db.passes.leftovers(), (1, 1))
        self.assertEqual(env.db.passes.counts(job), {"cleared": 1, "unprocessed": 1})
        why = (folder / "why.txt").read_text()
        self.assertNotIn("a.mkv", why)
        self.assertIn("b.mkv", why)
        event = env.db.history.recent(limit=1)[0]
        self.assertEqual((event.event, event.job), ("cleared", "movies-0001"))
        self.assertIn("1 file no longer in", event.detail)

    def test_a_job_folder_emptied_by_hand_goes(self):
        env, job = self.leave("Rel/a.mkv")
        folder = env.unprocessed / "movies-0001"
        (folder / "Rel/a.mkv").unlink()
        self.check(env)
        self.assertEqual(env.outcomes(job)["Rel/a.mkv"][0], Outcome.CLEARED)
        self.assertFalse(folder.exists())                              # why.txt and all

    def test_nothing_is_noted_while_the_folder_is_missing(self):
        env, job = self.leave("Rel/a.mkv")
        os.rename(env.unprocessed, env.root / "elsewhere")             # a share not mounted
        self.check(env)
        self.assertEqual(env.outcomes(job)["Rel/a.mkv"][0], Outcome.UNPROCESSED)

    def test_it_looks_only_every_few_minutes(self):
        env, job = self.leave("Rel/a.mkv")
        env.advance(manager.CLEARED_CHECK_SECONDS + 1)
        env.tick()                                                     # looked: still there
        (env.unprocessed / "movies-0001/Rel/a.mkv").unlink()
        env.advance(10)
        env.tick()
        self.assertEqual(env.outcomes(job)["Rel/a.mkv"][0], Outcome.UNPROCESSED)
        self.check(env)
        self.assertEqual(env.outcomes(job)["Rel/a.mkv"][0], Outcome.CLEARED)

    def test_a_cleared_file_is_not_retried_or_reverted(self):
        env, job = self.leave("Rel/a.mkv", "Rel/b.mkv")
        (env.unprocessed / "movies-0001/Rel/a.mkv").unlink()
        self.check(env)
        steps = env.manager.lifecycle.reverter.plan(job, files=["Rel/a.mkv"])
        self.assertEqual((steps[0].action, steps[0].why),
                         ("skip", "cleared: taken out of the unprocessed folder by hand"))
        rid = inbox.submit(env.data / "requests", "retry", job=job.name)
        env.tick()
        self.assertTrue(inbox.wait(env.data / "requests", rid, seconds=0)["ok"])
        out = env.outcomes(job)
        self.assertEqual((out["Rel/a.mkv"][0], out["Rel/b.mkv"][0]),
                         (Outcome.CLEARED, Outcome.RETRIED))


class RequestTests(unittest.TestCase):
    def ask(self, env, action, **fields):
        rid = inbox.submit(env.data / "requests", action, **fields)
        env.tick()
        return inbox.wait(env.data / "requests", rid, seconds=0)

    def test_pause_and_resume(self):
        env = Env(self, process="copy")
        env.start()
        env.tick()
        self.assertTrue(self.ask(env, "pause")["ok"])
        env.drop("a.mkv")
        env.settle()
        env.advance(100)
        env.tick()
        self.assertEqual(env.db.jobs.recent(), [])
        self.assertEqual(env.db.state.get().status, "paused")
        self.assertTrue(self.ask(env, "resume")["ok"])
        env.finish()
        env.run_until(lambda: env.files(env.processed) == {"a.mkv": "x"})

    def test_stop(self):
        env = Env(self)
        env.script("process", "movies.sh", "sleep 60")
        env.start()
        env.tick()
        env.drop("a.mkv")
        env.settle()
        answer = self.ask(env, "stop")
        self.assertTrue(answer["ok"], answer)
        env.finish()
        job = env.db.jobs.recent()[0]
        self.assertEqual(job.state, JobState.FAILED)
        self.assertIn("stopped by request", job.reason)
        self.assertTrue((env.unprocessed / "movies-0001" / "a.mkv").exists())

    def test_retry(self):
        env = Env(self, process="none")
        env.start()
        env.tick()
        env.drop("Rel/a.mkv", "a")
        job = env.process()
        self.assertTrue((env.unprocessed / "movies-0001" / "Rel" / "a.mkv").exists())
        env.env["HOPPER_PROCESS"] = "copy"                  # fix the pipeline, restart
        env.manager.shutdown()
        env.start()
        answer = self.ask(env, "retry", job=job.name)
        self.assertTrue(answer["ok"], answer)
        self.assertFalse((env.unprocessed / "movies-0001").exists())     # the leftover went
        env.finish()
        env.run_until(lambda: env.files(env.processed) == {"Rel/a.mkv": "a"})
        self.assertEqual(env.outcomes(job)["Rel/a.mkv"][0], Outcome.RETRIED)

    def test_retry_puts_back_leftovers_whose_originals_left(self):
        env = Env(self, process="none", postprocess="delete")        # the originals go
        env.start()
        env.tick()
        env.drop("Rel/a.mkv", "a")
        job = env.process()
        self.assertEqual(env.files(env.watch), {})
        env.env.update({"HOPPER_PROCESS": "copy", "HOPPER_POSTPROCESS": "none"})
        env.manager.shutdown()
        env.start()
        answer = self.ask(env, "retry", job=job.name)
        self.assertTrue(answer["ok"], answer)
        self.assertIn("1 put back", answer["message"])
        self.assertEqual(env.files(env.watch), {"Rel/a.mkv": "a"})     # where it arrived
        self.assertFalse((env.unprocessed / job.name).exists())
        env.run_until(lambda: env.files(env.processed) == {"Rel/a.mkv": "a"})
        self.assertEqual(env.outcomes(job)["Rel/a.mkv"][0], Outcome.RETRIED)

    def test_retry_never_overwrites_a_new_file(self):
        env = Env(self, process="none", postprocess="delete")
        env.start()
        env.tick()
        env.drop("a.mkv", "old")
        job = env.process()
        env.drop("a.mkv", "a new download")                           # same name, since
        answer = self.ask(env, "retry", job=job.name)
        self.assertFalse(answer["ok"])
        self.assertIn("1 can't be", answer["message"])
        self.assertEqual((env.unprocessed / job.name / "a.mkv").read_text(), "old")
        self.assertEqual((env.watch / "a.mkv").read_text(), "a new download")

    def test_reset_all_then_now(self):
        env = Env(self, process="copy")
        env.drop("old.mkv", "old")
        env.start()
        env.tick()
        answer = self.ask(env, "reset", mode="all")
        self.assertTrue(answer["ok"], answer)
        env.settle()
        env.finish()
        self.assertEqual(env.files(env.processed), {"old.mkv": "old"})
        env.drop("new.mkv", "new")
        env.tick()
        self.assertTrue(self.ask(env, "reset", mode="now")["ok"])
        env.settle()
        env.finish()
        self.assertNotIn("new.mkv", env.files(env.processed))

    def test_bad_requests_are_answered(self):
        env = Env(self, process="copy")
        env.start()
        self.assertFalse(self.ask(env, "retry", job="movies-0042")["ok"])
        with self.assertRaises(inbox.RequestError):            # refused before it's written
            inbox.submit(env.data / "requests", "pause", pipeline="movies")
        (env.data / "requests" / "garbage.json").write_text("{not json")
        env.tick()
        answer = inbox.wait(env.data / "requests", "garbage", seconds=0)
        self.assertFalse(answer["ok"])


class DryRunTests(unittest.TestCase):
    def test_dry_run_over_the_watch_folder(self):
        env = Env(self, process="copy")
        env.drop("Rel/a.mkv", "a")
        env.start()
        env.tick()
        rid = inbox.submit(env.data / "requests", "dry_run")
        env.tick()
        answer = inbox.wait(env.data / "requests", rid, seconds=0)
        self.assertEqual(answer["job"], "movies-dry-0001")
        env.finish()
        dry = env.db.jobs.recent(kind="dry")[0]
        self.assertEqual(dry.state, JobState.DONE)
        self.assertEqual(env.files(env.processed), {})                 # nothing published
        report = (env.data / "dry-runs" / "movies-dry-0001.tsv").read_text().splitlines()
        self.assertEqual(report[1], "process\tRel/a.mkv\tRel/a.mkv\t")
        self.assertEqual(env.db.jobs.recent(kind="job"), [])            # own numbering

    def test_what_a_dry_run_would_leave_isn_t_waiting_for_you(self):
        env = Env(self, process="none")
        env.drop("Rel/a.mkv", "a")
        env.start()
        env.tick()
        inbox.submit(env.data / "requests", "dry_run")
        env.tick()
        env.finish()
        dry = env.db.jobs.recent(kind="dry")[0]
        self.assertEqual(env.outcomes(dry)["Rel/a.mkv"][0], "unprocessed")   # would be
        self.assertEqual(env.db.passes.leftovers(), (0, 0))
        self.assertEqual(env.db.jobs.with_leftovers(), [])

    def test_dry_run_over_the_library_finds_it_unchanged(self):
        env = Env(self, process="copy")
        (env.processed / "Rel").mkdir(parents=True)
        (env.processed / "Rel" / "a.mkv").write_text("a")
        env.start()
        inbox.submit(env.data / "requests", "dry_run", source=str(env.processed))
        env.tick()
        env.finish()
        report = (env.data / "dry-runs" / "movies-dry-0001.tsv").read_text().splitlines()
        self.assertEqual(report[1].split("\t")[0], "unchanged")
        self.assertEqual((env.processed / "Rel" / "a.mkv").read_text(), "a")


class RecoveryTests(unittest.TestCase):
    def crash(self, env):
        """The container dies: children killed, nothing tidied."""
        for child in env.manager.lifecycle.children.values():
            os.killpg(child.proc.pid, 9)
            child.proc.wait()
        env.manager.db.close()
        if env.manager.lock_fd is not None:
            os.close(env.manager.lock_fd)
        env.manager = None

    def test_an_interrupted_job_runs_again_then_gives_up(self):
        env = Env(self)
        env.script("process", "movies.sh", "sleep 60")
        env.start()
        env.tick()
        env.drop("a.mkv", "a")
        env.settle()
        self.crash(env)
        env.start()
        env.tick()
        job = env.db.jobs.recent()[0]
        self.assertEqual((job.state, job.attempt), (JobState.RUNNING, 2))
        self.crash(env)
        env.start()
        env.finish()
        job = env.db.jobs.recent()[0]
        self.assertEqual(job.state, JobState.FAILED)
        self.assertIn("interrupted 2 times", job.reason)
        self.assertEqual((env.unprocessed / "movies-0001" / "a.mkv").read_text(), "a")

    def test_a_clean_shutdown_is_not_an_attempt(self):
        env = Env(self)
        marker = env.root / "runs"
        env.script("process", "movies.sh",
                   f'echo run >> "{marker}"; [ "$(wc -l < "{marker}")" -ge 2 ] || sleep 60; ' + MOVE_ALL)
        env.start()
        env.tick()
        env.drop("a.mkv", "a")
        env.settle()
        env.run_until(lambda: marker.exists(), step=0)
        env.manager.shutdown()
        env.start()
        env.finish()
        job = env.db.jobs.recent()[0]
        self.assertEqual((job.state, job.attempt), (JobState.DONE, 1))
        self.assertEqual(env.files(env.processed), {"a.mkv": "a"})

    def test_original_gone_during_the_job_keeps_the_jobs_copy(self):
        env = Env(self)
        env.script("process", "movies.sh", "sleep 60")
        env.start()
        env.tick()
        env.drop("a.mkv", "a")
        env.settle()
        self.crash(env)
        (env.watch / "a.mkv").unlink()                  # Syncthing deleted it meanwhile
        env.env["HOPPER_PROCESS_TIMEOUT_MINUTES"] = "1"
        env.start()
        env.tick()
        env.advance(61)
        env.finish()
        self.assertEqual((env.unprocessed / "movies-0001" / "a.mkv").read_text(), "a")

    def test_publishing_twice_changes_nothing(self):
        from hopper import jobs
        env = Env(self, process="copy")
        env.start()
        env.tick()
        for name in ("Rel/1", "Rel/2", "Rel/3"):
            env.drop(name, name)
        real_place = jobs.place
        calls = []

        def place_then_die(src, root, rel):
            if len(calls) == 1:
                raise RuntimeError("the container stopped here")
            calls.append(rel)
            return real_place(src, root, rel)

        jobs.place = place_then_die
        try:
            env.settle()
            env.run_until(lambda: env.db.jobs.recent()[0].state == JobState.PUBLISHING, step=0)
            env.tick()
        finally:
            jobs.place = real_place
        env.advance(30)
        env.finish()
        job = env.db.jobs.recent()[0]
        self.assertEqual(job.state, JobState.DONE)
        self.assertEqual(env.files(env.processed), {"Rel/1": "Rel/1", "Rel/2": "Rel/2",
                                                    "Rel/3": "Rel/3"})
        self.assertEqual(env.db.passes.counts(job), {"processed": 3})


class LayoutTests(unittest.TestCase):
    def test_folders_in_two_mounts_make_the_pipeline_unavailable(self):
        from unittest import mock
        env = Env(self, process="copy")
        with mock.patch("hopper.fsops.same_mount", return_value=False):
            env.start()
            env.tick()
        row = env.db.state.get()
        self.assertEqual(row.status, "unavailable")
        self.assertIn("mount the share once", row.status_detail)
        self.assertTrue(any("folder unavailable" in title for title, _ in env.sent))

    def test_an_input_folder_is_made_but_never_a_share(self):
        env = Env(self, process="copy")
        env.watch.rmdir()
        env.start()
        env.tick()
        self.assertTrue(env.watch.is_dir())                  # another hopper's output, say
        self.assertIn("made a folder", env.history_text())
        other = Env(self, process="copy")
        other.env["HOPPER_INPUT"] = str(other.root / "not-mounted" / "_download")
        other.start()
        other.tick()
        self.assertEqual(other.db.state.get().status, "unavailable")
        self.assertFalse((other.root / "not-mounted").exists())

    def test_a_second_hopper_on_the_same_folders_is_locked_out(self):
        env = Env(self, process="copy")
        env.start()
        env.tick()
        other = Env(self, process="copy")
        other.env["HOPPER_INPUT"] = env.env["HOPPER_INPUT"]      # same input, same name:
        #                                                          the same workspace
        other.start()
        other.tick()
        self.assertEqual(other.db.state.get().status, "locked")

    def test_hoppers_in_series(self):
        """encode's output is tv's input: two hoppers, no special case between them."""
        encode = Env(self, name="encode", process="copy")
        chain = encode.share / "_encoded"
        encode.env["HOPPER_OUTPUT"] = str(chain)
        tv = Env(self, name="tv", process="move {name}")
        tv.env.update({"HOPPER_INPUT": str(chain), "HOPPER_OUTPUT": "sorted"})
        chain.mkdir()
        encode.start()
        tv.start()
        encode.tick()
        tv.tick()
        encode.drop("Show/S01/e1.mkv", "e1")
        deadline = time.monotonic() + 20
        while not (encode.share / "sorted" / "e1.mkv").exists():
            self.assertLess(time.monotonic(), deadline, encode.history_text() + tv.history_text())
            for env in (encode, tv):
                env.tick()
                env.advance(20)
            time.sleep(0.02)
        self.assertEqual(encode.files(encode.share / "sorted"), {"e1.mkv": "e1"})
        self.assertEqual(encode.files(chain), {"Show/S01/e1.mkv": "e1"})   # encode keeps its output


if __name__ == "__main__":
    unittest.main()


class CommitTests(unittest.TestCase):
    """Every commit waits for the disk (an fsync: tens of milliseconds on a NAS), so a job's
    files are recorded in transactions, not a commit per file and per step."""

    def commits(self, files: int) -> int:
        env = Env(self, process="copy", postprocess="delete; cleanup")
        env.start()
        env.tick()
        for i in range(files):
            env.drop(f"Rel/f{i}.txt", str(i))
        env.advance(10)
        env.tick()                                    # seen: waiting
        inside, outside = [False], [0]

        def trace(sql: str) -> None:
            word = sql.strip().split()[0].upper()
            if word == "BEGIN":
                inside[0] = True
            elif word in ("COMMIT", "ROLLBACK"):
                inside[0] = False
            elif word in ("INSERT", "UPDATE", "DELETE") and not inside[0] \
                    and not sql.startswith("UPDATE state"):    # (the hopper's status, not the job's: once a
                outside[0] += 1                       # turn.) A statement that's a commit of its own
        env.db.conn.set_trace_callback(trace)
        job = env.process()
        env.db.conn.set_trace_callback(None)
        self.assertEqual((job.state, env.db.passes.counts(job)), ("done", {"processed": files}))
        return outside[0]

    def test_a_job_s_commits_do_not_grow_with_its_files(self):
        self.assertEqual(self.commits(3), self.commits(40))
