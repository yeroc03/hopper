"""The read side (hopper.view, the CLI's --json) and the CLI's requests."""
import contextlib
import os
import io
import json
import unittest

from helpers import Env

from hopper import cli, inbox, view


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class ViewTests(unittest.TestCase):
    def setUp(self):
        self.env = Env(self, process="null")
        self.env.start()
        self.env.tick()
        self.env.drop("Rel/a.mkv", "a")
        self.job = self.env.process()
        self.env.advance(60)
        self.env.tick()                       # heartbeat

    def test_status(self):
        with view.Hopper(self.env.data) as h:
            data = view.status(h, now=self.env.clock())
        self.assertEqual(data["instance"], "movies")
        p = data["pipelines"][0]
        self.assertEqual(p["status"], "idle")
        self.assertEqual(p["folders"]["watch_dir"], str(self.env.watch))
        self.assertEqual(p["last_job"]["name"], "job-0001")
        self.assertEqual(p["last_job"]["counts"], {"unprocessed": 1})
        self.assertTrue(data["heartbeat"]["up"])
        json.dumps(data)                        # all plain data

    def test_job_and_unprocessed(self):
        with view.Hopper(self.env.data) as h:
            data = view.job(h, "job-0001")
            left = view.unprocessed(h)
            self.assertIsNone(view.job(h, "job-0099"))
        f = data["files"][0]
        self.assertEqual((f["path"], f["outcome"]), ("Rel/a.mkv", "unprocessed"))
        self.assertEqual(f["location"], str(self.env.unprocessed / "job-0001" / "Rel" / "a.mkv"))
        self.assertEqual(left["jobs"][0]["folder"], str(self.env.unprocessed / "job-0001"))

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

    def test_cli_reads(self):
        data = str(self.env.data)
        code, out, _ = run_cli("--data", data, "status", "--json")
        self.assertEqual((code, json.loads(out)["instance"]), (0, "movies"))
        code, out, _ = run_cli("--data", data, "job", "1")
        self.assertIn("Rel/a.mkv", out)
        code, out, _ = run_cli("--data", data, "jobs")
        self.assertIn("job-0001", out)
        code, out, _ = run_cli("--data", data, "log", "job-0001")
        self.assertIn("null.sh", out)
        code, out, _ = run_cli("--data", data, "history")
        self.assertIn("job started", out)
        self.assertEqual(run_cli("--data", data, "job", "nope")[0], 2)

    def test_cli_requests(self):
        data = str(self.env.data)
        code, out, _ = run_cli("--data", data, "pause", "--no-wait")
        self.assertEqual(code, 0)
        self.env.tick()
        self.assertTrue(self.env.db.pipelines.get("movies").paused)
        code, out, err = run_cli("--data", data, "reset", "movies", "sometime")
        self.assertEqual(code, 2)
        code, _, _ = run_cli("--data", data, "reset", "null", "--no-wait")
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
        code, out, _ = run_cli("--data", data, "report", "dry-0001")
        self.assertIn("process  Rel/a.mkv  Rel/a.mkv", out)
        code, out, _ = run_cli("--data", data, "report", "dry-0001", "--json")
        self.assertEqual(json.loads(out)["rows"][0]["status"], "process")
        code, out, _ = run_cli("--data", data, "dry-runs")
        self.assertIn("dry-0001", out)
        saved = dict(os.environ)
        try:
            os.environ.update({k: v for k, v in env.env.items() if k.startswith("HOPPER_")})
            code, out, _ = run_cli("scripts", "--json")
        finally:
            os.environ.clear()
            os.environ.update(saved)
        got = json.loads(out)
        self.assertEqual(got["pipelines"][0]["process"]["name"], "copy.sh")
        self.assertIn("by-date.sh", got["library"]["process"])

    def test_stopping_a_queued_dry_run_cancels_it(self):
        env = Env(self)
        env.script("process", "movies.sh", "sleep 30")
        env.start()
        env.tick()
        env.drop("a.mkv")
        env.settle()                                         # job-0001 running
        rid = inbox.submit(env.data / "requests", "dry_run")
        env.tick()
        self.assertTrue(inbox.wait(env.data / "requests", rid, seconds=0)["ok"])
        dry = env.db.jobs.recent(kind="dry")[0]
        self.assertEqual(dry.state, "queued")
        rid = inbox.submit(env.data / "requests", "stop", job=dry.name)
        env.tick()
        self.assertEqual(inbox.wait(env.data / "requests", rid, seconds=0)["message"],
                         "dry-0001 cancelled")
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


if __name__ == "__main__":
    unittest.main()
