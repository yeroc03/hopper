"""hopper's own processor and postprocessors, the library in the image, run the way
hopper runs them."""
import json
import os
import subprocess
import time
import unittest

from helpers import FAKE_BIN, LIBRARY, MOVE, temp_root

from hopper import fsops, scripts


class ShippedScriptTests(unittest.TestCase):
    def setUp(self):
        self.root = temp_root()
        self.addCleanup(fsops.remove_tree, self.root)
        self.unprocessed = self.root / "_unprocessed" / "movies-0007"
        self.processed = self.root / "processed"
        self.changes = self.root / "movies-0007.tsv"
        self.processed.mkdir()

    def run_script(self, kind, name, args, **env):
        """hopper's own move (by any of its names), or a step of the library's, run as hopper
        runs it."""
        path = MOVE if kind == "process" else LIBRARY / "postprocessors" / name / "postprocess"
        argv = scripts.argv(path, args)
        full = {"PATH": os.environ["PATH"], "HOPPER_NAME": "movies", "HOPPER_JOB": "movies-0007",
                "HOPPER_RESULT": "ok", **env}
        return subprocess.run(argv, env=full, capture_output=True, text=True, timeout=30)

    def post(self, name, lines, *extra, **env):
        self.changes.write_text("".join("\t".join(line) + "\n" for line in lines))
        return self.run_script("postprocess", name, [str(self.unprocessed), str(self.processed),
                                                     str(self.changes), *extra], **env)

    # -- postprocess ----------------------------------------------------------------------------

    def notify_calls(self):
        log = self.root / "apprise.log"
        if not log.exists():
            return []
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        return [{**{a: c["argv"][i + 1] for i, a in enumerate(c["argv"][:-1]) if a.startswith("--")},
                 "urls": c["urls"]} for c in calls]

    def notify(self, lines, *extra, **env):
        """The notify step, through the hopper command (tests/bin) to the stand-in apprise."""
        env = {"PATH": f"{FAKE_BIN}:{os.environ['PATH']}", "APPRISE_LOG": str(self.root / "apprise.log"),
               "APPRISE_URLS": "gotify://gotify.home.lan/tok", **env}
        return self.post("notify", lines, *extra, **{k: v for k, v in env.items() if v is not None})

    def test_notify(self):
        lines = [("processed", "a.mkv", "A (2020)/A (2020).mkv"), ("trashed", "a.nfo", "-"),
                 ("unprocessed", "b.mkv", "b.mkv")]
        result = self.notify(lines)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("notify: sent to gotify", result.stderr)
        call, = self.notify_calls()
        self.assertEqual(call["--title"], "hopper movies: movies-0007")
        self.assertEqual(call["--notification-type"], "warning")       # it left a file
        self.assertIn("1 processed", call["--body"])
        self.assertIn("+ A (2020)/A (2020).mkv", call["--body"])
        self.assertIn("leftovers: " + str(self.unprocessed), call["--body"])

    def test_notify_a_job_that_placed_everything(self):
        self.notify([("processed", "a.mkv", "A (2020)/A (2020).mkv")])
        call, = self.notify_calls()
        self.assertEqual(call["--notification-type"], "success")
        self.assertNotIn("leftovers", call["--body"])

    def test_notify_problems_only_and_failures(self):
        self.notify([("processed", "a", "a")], "problems")
        self.assertEqual(self.notify_calls(), [])
        self.notify([("unprocessed", "a", "a")], "problems", HOPPER_RESULT="failed",
                    HOPPER_REASON="movies.sh exited with 3")
        call, = self.notify_calls()
        self.assertEqual(call["--title"], "hopper movies: movies-0007 failed")
        self.assertEqual(call["--notification-type"], "failure")
        self.assertTrue(call["--body"].startswith("movies.sh exited with 3\n"))

    def test_notify_success_only(self):
        self.notify([("unprocessed", "a", "a")], "success")
        self.notify([("processed", "a", "a")], "success", HOPPER_RESULT="failed")
        self.assertEqual(self.notify_calls(), [])
        self.notify([("processed", "a", "a")], "success")
        call, = self.notify_calls()
        self.assertEqual(call["--notification-type"], "success")

    def test_notify_problems_and_success_is_every_job(self):
        self.notify([("processed", "a", "a")], "problems", "success")
        self.notify([("unprocessed", "a", "a")], "success", "problems")
        self.assertEqual([c["--notification-type"] for c in self.notify_calls()],
                         ["success", "warning"])

    def test_notify_to_a_variable_of_its_own(self):
        for args in (("problems", "--urls", "EMAIL_URLS"), ("--urls=EMAIL_URLS",)):
            result = self.notify([("unprocessed", "a", "a")], *args,
                                 EMAIL_URLS="mailto://me:pw@gmail.com")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("sent to mailto (EMAIL_URLS)", result.stderr)
        self.assertEqual([c["urls"] for c in self.notify_calls()],
                         ["mailto://me:pw@gmail.com"] * 2)

    def test_notify_failures_to_the_urgent_urls(self):
        self.notify([("processed", "a", "a")], APPRISE_URGENT_URLS="gotify://h/tok?priority=high")
        self.notify([("processed", "a", "a")], HOPPER_RESULT="failed",
                    APPRISE_URGENT_URLS="gotify://h/tok?priority=high")
        self.assertEqual([c["urls"] for c in self.notify_calls()],
                         ["gotify://gotify.home.lan/tok", "gotify://h/tok?priority=high"])

    def test_notify_urls_needs_a_name(self):
        result = self.notify([("processed", "a", "a")], "--urls")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--urls needs the name", result.stderr)
        result = self.notify([("processed", "a", "a")], "--urls", "mailto://me:pw@gmail.com")
        self.assertEqual(result.returncode, 2)
        self.assertIn("not URLs", result.stderr)
        self.assertEqual(self.notify_calls(), [])

    def test_notify_without_apprise_urls_only_says_so(self):
        result = self.notify([("processed", "a", "a")], APPRISE_URLS=None)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("APPRISE_URLS isn't set", result.stderr)
        self.assertEqual(self.notify_calls(), [])

    def test_notify_that_isn_t_sent_fails_the_step(self):
        result = self.notify([("processed", "a", "a")], APPRISE_FAKE="refused")
        self.assertEqual(result.returncode, 1)
        self.assertIn("not sent to every place (gotify)", result.stderr)

    def test_notify_takes_only_its_own_arguments(self):
        result = self.notify([], "jellyfin")
        self.assertEqual(result.returncode, 2)
        self.assertIn("unknown argument jellyfin", result.stderr)

    # -- process --------------------------------------------------------------------------------

    def process(self, name, files, *extra, **env):
        """Run a library entry over a job folder holding files; returns (left in input/,
        in output/)."""
        job = self.root / "job"
        inp, out = job / "input", job / "output"
        for rel, (text, mtime) in files.items():
            path = inp / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            os.utime(path, (mtime, mtime))
        out.mkdir(parents=True)
        result = self.run_script("process", name, [str(inp), str(out), *extra],
                                 HOPPER_JOB_DIR=str(job), **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.last = result
        listing = lambda d: sorted(p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file())
        return listing(inp), listing(out)

    def reasons(self):
        path = self.root / "job" / ".reasons"
        return path.read_text() if path.exists() else ""

    def again(self):
        fsops.remove_tree(self.root / "job")

    def test_none_is_move_with_an_empty_glob_alone(self):
        files = {"a.txt": ("a", 1_700_000_000)}
        self.assertEqual(self.process("move", files, ""), (["a.txt"], []))
        self.assertEqual(self.last.stderr, "")                          # no warning: it's none
        self.assertIn("a.txt\tno rule names it ('')", self.reasons())

    def test_copy_places_everything_as_it_arrived(self):
        files = {"A/b c/d.txt": ("d", 1_700_000_000), "e.txt": ("e", 1_700_000_000)}
        self.assertEqual(self.process("copy", files), ([], ["A/b c/d.txt", "e.txt"]))
        self.assertIn("move: 2 moved, 0 left", self.last.stdout)

    def test_globs_name_what_to_place(self):
        t = 1_709_294_400          # 2024-03-01 12:00 UTC
        files = {"Rel/a.MKV": ("v", t), "Rel/a.srt": ("s", t), "Rel/a.nfo": ("n", t),
                 "Rel/Sample/s.mkv": ("x", t)}
        left, out = self.process("copy", files, "*.mkv", "*.srt")
        self.assertEqual(out, ["Rel/Sample/s.mkv", "Rel/a.MKV", "Rel/a.srt"])   # case ignored
        self.assertEqual(left, ["Rel/a.nfo"])
        self.assertEqual(self.reasons(), "Rel/a.nfo\tno rule names it (*.mkv *.srt)\n")
        self.again()
        left, out = self.process("copy", files, "Rel/*.srt", "Sample/**")      # folders, any depth
        self.assertEqual(out, ["Rel/Sample/s.mkv", "Rel/a.srt"])
        self.again()
        left, out = self.process("copy", files, "/a.srt", "/Rel/*.nfo")        # / is the top
        self.assertEqual(out, ["Rel/a.nfo"])

    def test_names_without_folders(self):
        t = 1_700_000_000
        left, out = self.process("move", {"A/CD1/01.flac": ("a", t), "A/CD2/01.flac": ("b", t),
                                           "A/CD2/02.flac": ("c", t)}, "{name}")
        self.assertEqual(out, ["01.flac", "02.flac"])
        self.assertEqual(left, ["A/CD2/01.flac"])                  # the first one wins the name
        self.assertIn("01.flac is taken by an earlier file", self.reasons())

    def test_dates(self):
        march = 1_709_294_400      # 2024-03-01 12:00 UTC
        files = {"scan.pdf": ("a", march), "x/scan.pdf": ("b", march)}
        left, out = self.process("move", files, "{mtime:%Y/%m}/{name}", TZ="UTC")
        self.assertEqual(out, ["2024/03/scan.pdf"])
        self.assertEqual(left, ["x/scan.pdf"])
        self.again()
        year = time.strftime("%Y")
        _left, out = self.process("rename", {"a.txt": ("a", march)}, "{parent}/{date:%Y} {name}")
        self.assertEqual(out, [f"{year} a.txt"])
        self.again()
        _left, out = self.process("rename", {"a.txt": ("a", march)}, "{mtime} {stem}{suffix}",
                                  TZ="UTC")
        self.assertEqual(out, ["2024-03-01 a.txt"])                # alone: %Y-%m-%d

    def test_a_job_gets_one_time(self):
        files = {f"{n}.txt": ("x", 1_700_000_000) for n in range(5)}
        _left, out = self.process("rename", files, "{date:%H%M%S%f}_{name}")
        self.assertEqual(len({name.split("_")[0] for name in out}), 1)

    def test_the_parts_of_a_name_are_pathlibs(self):
        t = 1_720_094_400          # 2024-07-04 12:00 UTC
        files = {"A/photo.jpg": ("p", t), "archive.tar.gz": ("a", t), ".hidden": ("h", t),
                 "README": ("r", t)}
        _left, out = self.process("rename", files, "{parent}/{stem} (copy){suffix}")
        self.assertEqual(out, [".hidden (copy)", "A/photo (copy).jpg", "README (copy)",
                               "archive.tar (copy).gz"])
        self.again()
        _left, out = self.process("rename", files, "{parent}/Scan - {name}")
        self.assertEqual(out, ["A/Scan - photo.jpg", "Scan - .hidden", "Scan - README",
                               "Scan - archive.tar.gz"])
        self.again()
        _left, out = self.process("rename", {"a 50%.txt": ("x", t)}, "{stem:.3} 100%{suffix}")
        self.assertEqual(out, ["a 5 100%.txt"])                    # % outside braces is a %

    def test_rules_route_files_and_the_first_match_wins(self):
        t = 1_700_000_000
        files = {"Vacation/IMG.JPG": ("p", t), "notes/todo.md": ("t", t), "readme.txt": ("r", t),
                 "clip.mov": ("c", t), "x.jpg.txt": ("j", t)}
        rules = ["*.jpeg", "*.jpg", "pic/{parent}/{name}", "*.txt", "*.md", "text/{parent}/{name}"]
        left, out = self.process("move", files, *rules)
        self.assertEqual(out, ["pic/Vacation/IMG.JPG", "text/notes/todo.md", "text/readme.txt",
                               "text/x.jpg.txt"])
        self.assertEqual(left, ["clip.mov"])
        self.again()
        left, out = self.process("move", files, "*.jpg", "{parent}/{name}", "other/{name}")  # catch-all
        self.assertEqual(out, ["Vacation/IMG.JPG", "other/clip.mov", "other/readme.txt",
                               "other/todo.md", "other/x.jpg.txt"])

    def test_an_empty_glob_places_nothing_and_warns(self):
        files = {"a.txt": ("a", 1_700_000_000), "B/c.txt": ("c", 1_700_000_000)}
        left, out = self.process("move", files, "", "*.md")
        self.assertEqual((left, out), (["B/c.txt", "a.txt"], []))
        self.assertIn("warning: an empty glob names no file", self.last.stderr)
        self.assertIn("a.txt\tno rule names it ('' *.md)", self.reasons())

    def test_the_old_order_is_refused_not_misread(self):
        move = MOVE
        old = subprocess.run([str(move), "--check", "pic/{name}", "*.jpg", "text/{name}", "*.txt"],
                             capture_output=True, text=True)
        self.assertEqual(old.returncode, 2)
        self.assertIn("has no globs, so it takes every file", old.stderr)

    def test_a_path_that_would_leave_the_output_stays(self):
        _left, out = self.process("move", {"...x": ("a", 1_700_000_000)}, "{stem}/{name}")
        self.assertEqual(out, [])
        self.assertIn("isn't inside the output", self.reasons())

    def test_choose_spreads_releases_and_keeps_each_together(self):
        t = 1_700_000_000
        files = {}
        for n in range(60):
            files[f"Film {n:02d}/film.mkv"] = ("v", t)
            files[f"Film {n:02d}/film.srt"] = ("s", t)
        files["loose.mkv"] = ("l", t)
        left, out = self.process("move", files, "enc{choose:3}/{parent}/{name}")
        self.assertEqual(left, [])
        branch = {}
        for path in out:
            number, release = path.split("/")[0], path.split("/")[1]
            branch.setdefault(release, set()).add(number)
        self.assertTrue(all(len(numbers) == 1 for numbers in branch.values()), branch)   # together
        counts = {n: sum(1 for numbers in branch.values() if numbers == {n})
                  for n in ("enc0", "enc1", "enc2")}
        self.assertEqual(sum(counts.values()), 61)
        self.assertTrue(all(10 <= c <= 32 for c in counts.values()), counts)      # spread, not exact
        # the same release, another run: the same branch
        self.again()
        _left, again = self.process("move", {"Film 07/film.mkv": ("v", t)}, "enc{choose:3}/{parent}/{name}")
        self.assertEqual(again[0].split("/")[0], branch["Film 07"].pop())

    def test_choose_needs_how_many(self):
        for rules in (["{choose}/{name}"], ["{choose:0}/{name}"], ["{choose:x}/{name}"]):
            job = self.root / "job"
            (job / "input").mkdir(parents=True)
            (job / "input" / "a.txt").write_text("a")
            result = self.run_script("process", "move", [str(job / "input"), str(job / "output"),
                                                         *rules])
            self.assertEqual(result.returncode, 2, rules)
            self.assertIn("how many to choose from", result.stderr, rules)
            self.again()

    def test_bad_rules_move_nothing(self):
        for rules in (["{nmae}"], ["{name"], ["x/{name}", "y/{name}", "*.jpg"], ["/x/{name}"],
                      ["../{name}"], ["{stem:%Y}"], ["{{x}}"], ["{stem[0]}"]):
            job = self.root / "job"
            (job / "input").mkdir(parents=True)
            (job / "input" / "a.txt").write_text("a")
            result = self.run_script("process", "move", [str(job / "input"), str(job / "output"),
                                                         *rules])
            self.assertEqual(result.returncode, 2, rules)
            self.assertTrue((job / "input" / "a.txt").exists(), rules)
            self.again()

    def test_check_says_what_the_rules_are(self):
        move = MOVE
        ok = subprocess.run([str(move), "--check", "*.jpg", "pic/{name}", "other/{name}"],
                            capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0)
        self.assertEqual(ok.stdout.splitlines(), ["move: *.jpg -> pic/{name}",
                                                  "move: (every file left) -> other/{name}"])
        bad = subprocess.run([str(move), "--check", "{nmae}"], capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)
        self.assertIn("no field {nmae}", bad.stderr)


if __name__ == "__main__":
    unittest.main()
