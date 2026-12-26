"""The read side (hopper.view, the CLI's --json) and the CLI's requests."""
import contextlib
import os
import io
import json
import unittest

from helpers import MOVE, Env

from hopper import cli, inbox, view
from hopper.spec import contract, resolved


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class ViewTests(unittest.TestCase):
    def setUp(self):
        self.env = Env(self, process="none")
        self.env.start()
        self.env.tick()
        self.env.drop("Rel/a.mkv", "a")
        self.job = self.env.process()
        self.env.advance(60)
        self.env.tick()                       # heartbeat

    def test_status(self):
        with view.Hopper(self.env.data) as h:
            data = view.status(h, now=self.env.clock())
        self.assertEqual(data["name"], "movies")
        self.assertEqual(data["id"], self.env.manager.id)
        self.assertEqual(data["status"], "idle")
        self.assertEqual(data["folders"]["input"], str(self.env.watch))
        self.assertEqual(data["folders"]["workspace"], str(self.env.scratch))
        self.assertEqual(data["process"], {"label": "none", "written": "none", "name": "move",
                                           "kind": "standard", "source": "move", "consumes": None,
                                           "commit": None})
        self.assertEqual(data["postprocess"], [])
        self.assertEqual(data["last_job"]["name"], "movies-0001")
        self.assertEqual(data["last_job"]["counts"], {"unprocessed": 1})
        self.assertTrue(data["heartbeat"]["up"])
        json.dumps(data)                        # all plain data

    def test_a_processor_by_its_name_where_it_s_from_and_what_it_says(self):
        written = "https://gitea.lan/hopper-processor/ffmpeg.git@v1 -crf 30"
        hopper = contract.read({**{k: v for k, v in self.env.env.items() if k in contract.SHAPE},
                                "HOPPER_PROCESS": written,
                                "HOPPER_POSTPROCESS": "cleanup; https://gitea.lan/hopper-postprocessor/print.git x"})
        self.env.db.configs.started_with(resolved.line(resolved.item(hopper)), "9.9.9", "")
        self.env.db.configs.in_place("c0de", {"consumes": True, "needs_docker": True, "commits": {
            "https://gitea.lan/hopper-processor/ffmpeg.git@v1": "3f9c2a1"}})
        with view.Hopper(self.env.data) as h:
            data = view.status(h, now=self.env.clock())
        self.assertEqual(data["process"], {
            "label": "ffmpeg -crf 30", "written": written, "name": "ffmpeg",
            "kind": "git", "source": "https://gitea.lan/hopper-processor/ffmpeg.git@v1",
            "consumes": True, "commit": "3f9c2a1"})
        self.assertEqual([(s["label"], s["kind"]) for s in data["postprocess"]],
                         [("cleanup", "standard"), ("print x", "git")])

    def test_job_and_unprocessed(self):
        with view.Hopper(self.env.data) as h:
            data = view.job(h, "movies-0001")
            left = view.unprocessed(h)
            self.assertIsNone(view.job(h, "movies-0099"))
        f = data["files"][0]
        self.assertEqual((f["path"], f["outcome"]), ("Rel/a.mkv", "unprocessed"))
        self.assertEqual(f["location"], str(self.env.unprocessed / "movies-0001" / "Rel" / "a.mkv"))
        self.assertEqual(left["jobs"][0]["folder"], str(self.env.unprocessed / "movies-0001"))

    def test_unprocessed_says_where_a_file_the_processor_made_is(self):
        env = Env(self)
        env.script("process", "p", 'rm "$1"/*; echo made >"$2/cover.jpg"')
        env.processed.mkdir()
        (env.processed / "cover.jpg").write_text("another")
        env.start()
        env.tick()
        env.drop("a.mkv", "a")
        env.process()
        _, out, _ = run_cli("--data", str(env.data), "unprocessed")
        self.assertIn("  .clash/cover.jpg: made by the processor, not placed: ", out)

    def test_history_pages(self):
        with view.Hopper(self.env.data) as h:
            first = view.history(h, limit=2)
            second = view.history(h, limit=2, before=first["next"])
        self.assertEqual(len(first["events"]), 2)
        self.assertLess(second["events"][0]["id"], first["events"][-1]["id"])

    def test_discover(self):
        self.assertEqual(view.discover(self.env.data), [self.env.data])
        self.assertEqual(view.discover(self.env.root), [self.env.data])     # one level down
        self.assertEqual(view.discover(self.env.share), [])
        group = self.env.root / "group"                  # <group>/<hopper>/data
        (group / "movies").mkdir(parents=True)
        os.symlink(self.env.data, group / "movies" / "data")
        self.assertEqual(view.discover(group), [group / "movies" / "data"])

    def test_cli_reads(self):
        data = str(self.env.data)
        code, out, _ = run_cli("--data", data, "status", "--json")
        self.assertEqual((code, json.loads(out)["name"]), (0, "movies"))
        code, out, _ = run_cli("--data", data, "job", "1")
        self.assertIn("Rel/a.mkv", out)
        code, out, _ = run_cli("--data", data, "jobs")
        self.assertIn("movies-0001", out)
        code, out, _ = run_cli("--data", data, "log", "movies-0001")
        self.assertIn("move: 0 moved, 1 left", out)
        code, out, _ = run_cli("--data", data, "history")
        self.assertIn("job started", out)
        self.assertEqual(run_cli("--data", data, "job", "nope")[0], 1)
        code, out, _ = run_cli("--data", data, "job", "dry-1")
        self.assertEqual(code, 1)

    def test_cli_requests(self):
        data = str(self.env.data)
        code, out, _ = run_cli("--data", data, "pause", "--no-wait")
        self.assertEqual(code, 0)
        self.env.tick()
        self.assertTrue(self.env.db.state.get().paused)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            run_cli("--data", data, "reset", "sometime")             # argparse refuses it
        code, _, _ = run_cli("--data", data, "reset", "all", "--no-wait")
        self.assertEqual(code, 0)
        self.env.tick()
        answers = list((self.env.data / "requests" / "answers").glob("*.json"))
        self.assertEqual(len(answers), 2)

    def test_health(self):
        self.assertEqual(run_cli("--data", str(self.env.data), "health", "--max-age", "999999999")[0], 0)
        self.assertEqual(run_cli("--data", str(self.env.root), "health")[0], 1)


class MoreCliTests(unittest.TestCase):
    def test_dry_run_report_and_scripts(self):
        env = Env(self, process="copy")
        env.drop("Rel/a.mkv", "a")
        env.start()
        env.tick()
        data = str(env.data)
        code, out, _ = run_cli("--data", data, "dry-run", "--no-wait")
        self.assertEqual(code, 0)
        env.tick()
        env.finish()
        code, out, _ = run_cli("--data", data, "report", "movies-dry-0001")
        self.assertIn("process  Rel/a.mkv  Rel/a.mkv", out)
        code, out, _ = run_cli("--data", data, "report", "movies-dry-0001", "--json")
        self.assertEqual(json.loads(out)["rows"][0]["status"], "process")
        code, out, _ = run_cli("--data", data, "jobs", "--dry")
        self.assertIn("movies-dry-0001", out)
        saved = dict(os.environ)
        try:
            os.environ.update({k: v for k, v in env.env.items() if k.startswith("HOPPER_")})
            code, out, _ = run_cli("scripts", "--json")
        finally:
            os.environ.clear()
            os.environ.update(saved)
        got = json.loads(out)
        self.assertEqual((got["process"]["label"], got["process"]["source"]), ("copy", "move"))
        self.assertEqual(got["process"]["path"], str(MOVE))
        self.assertIn("notify", got["library"]["postprocessors"])

    def test_stopping_a_queued_dry_run_cancels_it(self):
        env = Env(self)
        env.script("process", "movies.sh", "sleep 30")
        env.start()
        env.tick()
        env.drop("a.mkv")
        env.settle()                                         # movies-0001 running
        rid = inbox.submit(env.data / "requests", "dry_run")
        env.tick()
        self.assertTrue(inbox.wait(env.data / "requests", rid, seconds=0)["ok"])
        dry = env.db.jobs.recent(kind="dry")[0]
        self.assertEqual(dry.state, "queued")
        rid = inbox.submit(env.data / "requests", "stop", job=dry.name)
        env.tick()
        self.assertEqual(inbox.wait(env.data / "requests", rid, seconds=0)["message"],
                         "movies-dry-0001 cancelled")
        self.assertEqual(env.db.jobs.get(dry.id).state, "failed")


class InboxTests(unittest.TestCase):
    def test_validation(self):
        for data, message in (({"action": "explode"}, "unknown action"),
                              ({"action": "reset", "mode": "later"}, "now"),
                              ({"action": "retry"}, "needs job"),
                              ({"action": "pause", "colour": "red"}, "doesn't take"),
                              ({"action": "dry_run", "limit": 0}, "at least 1")):
            with self.subTest(data=data), self.assertRaisesRegex(inbox.RequestError, message):
                inbox.validate(data)

    def test_requests_carry_their_format_and_a_newer_one_is_refused(self):
        env = Env(self, process="none")
        folder = env.data / "requests"
        rid = inbox.submit(folder, "pause", by="cli")
        written = json.loads((folder / f"{rid}.json").read_text())
        self.assertEqual(written["v"], inbox.VERSION)
        self.assertNotIn("v", inbox.validate(written).fields)
        self.assertEqual(inbox.validate({"action": "pause"}).action, "pause")   # no v: 1
        with self.assertRaisesRegex(inbox.RequestError, "newer than this hopper's"):
            inbox.validate({"action": "pause", "v": inbox.VERSION + 1})
        for bad in (0, "1", True):
            with self.subTest(v=bad), self.assertRaisesRegex(inbox.RequestError, "whole number"):
                inbox.validate({"action": "pause", "v": bad})

    def test_the_manager_answers_a_newer_request_with_the_reason(self):
        env = Env(self, process="none")
        env.start()
        folder = env.data / "requests"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "20261127T120000-abcdef.json").write_text(
            json.dumps({"id": "20261127T120000-abcdef", "v": inbox.VERSION + 1, "action": "pause"}))
        env.tick()
        answer = inbox.wait(folder, "20261127T120000-abcdef", seconds=0)
        self.assertFalse(answer["ok"])
        self.assertIn("update this hopper", answer["message"])
        self.assertFalse(env.db.state.get().paused)


if __name__ == "__main__":
    unittest.main()
