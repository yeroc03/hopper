"""The scripts that ship in the image, run the way hopper runs them."""
import http.server
import json
import os
import subprocess
import threading
import unittest
from pathlib import Path

from helpers import LIBRARY, temp_root

from hopper import fsops, scripts


class Recorder(http.server.BaseHTTPRequestHandler):
    calls = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        Recorder.calls.append((self.path, dict(self.headers), body))
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


class ShippedScriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), Recorder)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        Recorder.calls.clear()
        self.root = temp_root()
        self.addCleanup(fsops.remove_tree, self.root)
        self.unprocessed = self.root / "_unprocessed" / "movies-0007"
        self.processed = self.root / "processed"
        self.changes = self.root / "movies-0007.tsv"
        self.processed.mkdir()

    def run_script(self, kind, name, args, **env):
        """A library script, run as hopper runs it: a file/ entry through each."""
        if kind == "process":
            script = scripts.find_process((name,), Path("/nonexistent"), LIBRARY)
            argv = scripts.argv(script.path, args)
            if script.contract == scripts.FILE:
                argv = scripts.argv(scripts.each_script(LIBRARY), [*args[:2], str(script.path),
                                                                   *args[2:]])
        else:
            argv = scripts.argv(scripts.find_postprocess(name, Path("/nonexistent"), LIBRARY).path,
                                args)
        full = {"PATH": os.environ["PATH"], "HOPPER_NAME": "movies", "HOPPER_JOB": "movies-0007",
                "HOPPER_RESULT": "ok", **env}
        return subprocess.run(argv, env=full, capture_output=True, text=True, timeout=30)

    def post(self, name, lines, *extra, **env):
        self.changes.write_text("".join("\t".join(line) + "\n" for line in lines))
        return self.run_script("postprocess", name, [str(self.unprocessed), str(self.processed),
                                                     str(self.changes), *extra], **env)

    # -- postprocess ----------------------------------------------------------------------------

    def test_gotify(self):
        lines = [("processed", "a.mkv", "A (2020)/A (2020).mkv"), ("trashed", "a.nfo", "-"),
                 ("unprocessed", "b.mkv", "b.mkv")]
        result = self.post("gotify", lines, GOTIFY_URL=self.url + "/", GOTIFY_TOKEN="tok")
        self.assertEqual(result.returncode, 0, result.stderr)
        path, headers, body = Recorder.calls[0]
        self.assertEqual(path, "/message")
        self.assertEqual(headers["X-Gotify-Key"], "tok")
        text = body.decode()
        self.assertIn("hopper movies: movies-0007", text)
        self.assertIn("1 processed", text)
        self.assertIn("+ A (2020)/A (2020).mkv", text)
        self.assertIn("leftovers: " + str(self.unprocessed), text)

    def test_gotify_problems_only_and_failures(self):
        self.post("gotify", [("processed", "a", "a")], "problems", GOTIFY_URL=self.url,
                  GOTIFY_TOKEN="t")
        self.assertEqual(Recorder.calls, [])
        self.post("gotify", [("unprocessed", "a", "a")], "problems", GOTIFY_URL=self.url,
                  GOTIFY_TOKEN="t", HOPPER_RESULT="failed", HOPPER_REASON="movies.sh exited with 3")
        body = Recorder.calls[0][2].decode()
        self.assertIn("movies-0007 failed", body)
        self.assertIn("movies.sh exited with 3", body)
        self.assertIn('name="priority"\r\n\r\n8', body)

    def test_gotify_needs_its_settings(self):
        result = self.post("gotify", [])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("GOTIFY_URL", result.stderr)

    def test_jellyfin_only_when_something_was_placed(self):
        env = {"JELLYFIN_URL": self.url, "JELLYFIN_TOKEN": "key"}
        self.post("jellyfin", [("unprocessed", "a", "a")], **env)
        self.assertEqual(Recorder.calls, [])
        result = self.post("jellyfin", [("processed", "a", "A/a")], **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        path, headers, _ = Recorder.calls[0]
        self.assertEqual(path, "/Library/Refresh")
        self.assertEqual(headers["Authorization"], 'MediaBrowser Token="key"')

    def test_webhook(self):
        result = self.post("webhook", [("processed", "a\\tb", "x"), ("extra", "-", "poster.jpg")],
                           self.url + "/hook")
        self.assertEqual(result.returncode, 0, result.stderr)
        path, _, body = Recorder.calls[0]
        data = json.loads(body)
        self.assertEqual(path, "/hook")
        self.assertEqual(data["job"], "movies-0007")
        self.assertEqual(data["hopper"], "movies")
        self.assertEqual(data["counts"], {"processed": 1, "extra": 1})
        self.assertEqual(data["changes"][0]["from"], "a\tb")
        self.assertEqual(data["changes"][1]["from"], "")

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

    def test_flatten(self):
        t = 1_700_000_000
        left, out = self.process("flatten", {"A/CD1/01.flac": ("a", t), "A/CD2/01.flac": ("b", t),
                                             "A/CD2/02.flac": ("c", t)})
        self.assertEqual(out, ["01.flac", "02.flac"])
        self.assertEqual(left, ["A/CD2/01.flac"])

    def test_by_date(self):
        march = 1_709_294_400      # 2024-03-01 12:00 UTC
        left, out = self.process("by-date", {"scan.pdf": ("a", march), "x/scan.pdf": ("b", march)},
                                 TZ="UTC")
        self.assertEqual(out, ["2024/03/scan.pdf"])
        self.assertEqual(left, ["x/scan.pdf"])
        fsops.remove_tree(self.root / "job")
        _left, out = self.process("by-date", {"scan.pdf": ("a", march)}, "%Y/%Y-%m-%d", TZ="UTC")
        self.assertEqual(out, ["2024/2024-03-01/scan.pdf"])

    def test_suffix_and_prefix(self):
        t = 1_700_000_000
        files = {"A/photo.jpg": ("p", t), "archive.tar.gz": ("a", t), ".hidden": ("h", t),
                 "README": ("r", t)}
        _left, out = self.process("suffix", files, " (copy)")
        self.assertEqual(out, [".hidden (copy)", "A/photo (copy).jpg", "README (copy)",
                               "archive.tar (copy).gz"])
        fsops.remove_tree(self.root / "job")
        _left, out = self.process("prefix", files, "Scan - ")
        self.assertEqual(out, ["A/Scan - photo.jpg", "Scan - .hidden", "Scan - README",
                               "Scan - archive.tar.gz"])

    def test_suffix_dates(self):
        year = subprocess.run(["date", "+%Y"], capture_output=True, text=True).stdout.strip()
        _left, out = self.process("suffix", {"a.txt": ("a", 1_700_000_000)}, "_%Y_100%%")
        self.assertEqual(out, [f"a_{year}_100%.txt"])
        fsops.remove_tree(self.root / "job")
        _left, out = self.process("suffix", {"a.txt": ("a", 1_700_000_000)})     # the default
        self.assertRegex(out[0], r"^a_\d{8}-\d{6}\.txt$")

    def test_file_dates(self):
        july = 1_720_094_400       # 2024-07-04 12:00 UTC
        files = {"holiday.jpg": ("h", july), "b/scan.pdf": ("s", july)}
        _left, out = self.process("prefix", files, "--file-date", "%Y-%m-%d ", TZ="UTC")
        self.assertEqual(out, ["2024-07-04 holiday.jpg", "b/2024-07-04 scan.pdf"])
        fsops.remove_tree(self.root / "job")
        _left, out = self.process("suffix", files, "--file-date", "_%Y%m%d", TZ="UTC")
        self.assertEqual(out, ["b/scan_20240704.pdf", "holiday_20240704.jpg"])

    def test_a_job_gets_one_time(self):
        files = {f"{n}.txt": ("x", 1_700_000_000) for n in range(5)}
        _left, out = self.process("prefix", files, "%H%M%S%N_")
        self.assertEqual(len({name.split("_")[0] for name in out}), 1)

    def test_globs_name_what_to_place(self):
        t = 1_709_294_400          # 2024-03-01 12:00 UTC
        files = {"Rel/a.MKV": ("v", t), "Rel/a.srt": ("s", t), "Rel/a.nfo": ("n", t),
                 "Rel/Sample/s.mkv": ("x", t)}
        left, out = self.process("copy", files, "*.mkv", "*.srt")
        self.assertEqual(out, ["Rel/Sample/s.mkv", "Rel/a.MKV", "Rel/a.srt"])   # case ignored
        self.assertEqual(left, ["Rel/a.nfo"])
        reasons = (self.root / "job" / ".reasons").read_text()
        self.assertEqual(reasons, "Rel/a.nfo\tnot one of: *.mkv *.srt\n")
        fsops.remove_tree(self.root / "job")
        left, out = self.process("copy", files, "*.mkv", "!*/Sample/*")      # no ! in plain globs
        self.assertEqual(out, ["Rel/Sample/s.mkv", "Rel/a.MKV"])
        fsops.remove_tree(self.root / "job")
        left, out = self.process("flatten", files, "Rel/*.srt")              # a / matches the path
        self.assertEqual(out, ["a.srt"])
        fsops.remove_tree(self.root / "job")
        left, out = self.process("by-date", files, "*.mkv", TZ="UTC")       # the default format
        self.assertEqual(out, ["2024/03/a.MKV", "2024/03/s.mkv"])
        fsops.remove_tree(self.root / "job")
        left, out = self.process("by-date", files, "%Y", "*.srt", TZ="UTC")
        self.assertEqual(out, ["2024/a.srt"])

    def test_copy_and_null(self):
        files = {"A/b c/d.txt": ("d", 1_700_000_000)}
        self.assertEqual(self.process("copy", files), ([], ["A/b c/d.txt"]))
        fsops.remove_tree(self.root / "job")
        self.assertEqual(self.process("null", files), (["A/b c/d.txt"], []))


if __name__ == "__main__":
    unittest.main()
