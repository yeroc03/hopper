"""Notifications: notify.send, the hopper notify command, alerts and a processor's notify.

Against the stand-in apprise in tests/bin, which logs each call to APPRISE_LOG
and behaves as APPRISE_FAKE says; and, when Apprise is installed on this
machine (outside tests/bin), against the real one and a local listener.
"""
import contextlib
import http.server
import io
import json
import os
import shutil
import subprocess
import threading
import unittest
from pathlib import Path
from unittest import mock

from helpers import FAKE_BIN, TEMPLATE, Env, temp_root

from hopper import alerts, cli, fsops, notify

URLS = "gotify://gotify.home.lan/s3cr3tTok discord://11112222/tokenABCD"


class Fake:
    """A folder for one test, with the stand-in's log in it."""

    def __init__(self, test):
        self.root = temp_root()
        test.addCleanup(fsops.remove_tree, self.root)
        self.log = self.root / "apprise.log"

    def env(self, **extra):
        env = {"PATH": f"{FAKE_BIN}:/usr/bin:/bin", "APPRISE_LOG": str(self.log),
               "HOPPER_NAME": "movies", "APPRISE_URLS": URLS}
        env.update(extra)
        return {k: v for k, v in env.items() if v is not None}

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    @staticmethod
    def option(call, name):
        argv = call["argv"]
        return argv[argv.index(name) + 1] if name in argv else None


class SendTests(unittest.TestCase):
    def setUp(self):
        self.fake = Fake(self)

    def test_without_apprise_urls_nothing_is_sent(self):
        result = notify.send("t", "b", env=self.fake.env(APPRISE_URLS=None))
        self.assertFalse(result.configured)
        self.assertFalse(result.sent)
        self.assertIn("APPRISE_URLS isn't set", result.message)
        self.assertEqual(self.fake.calls(), [])

    def test_title_body_and_type_go_to_apprise_and_the_urls_stay_off_its_command_line(self):
        result = notify.send("movies-0017", "2 processed", "warning", env=self.fake.env())
        self.assertTrue(result.sent, result.message)
        self.assertEqual(result.message, "sent to gotify, discord")
        self.assertEqual(result.places, ["gotify", "discord"])
        call, = self.fake.calls()
        self.assertEqual(self.fake.option(call, "--title"), "hopper movies: movies-0017")
        self.assertEqual(self.fake.option(call, "--body"), "2 processed")
        self.assertEqual(self.fake.option(call, "--notification-type"), "warning")
        self.assertEqual(call["urls"], URLS)
        self.assertNotIn("s3cr3tTok", " ".join(call["argv"]))
        self.assertEqual(self.fake.option(call, "--storage-mode"), "memory")

    def test_one_argument_is_the_message_under_the_hopper_s_name(self):
        notify.send("just this", "", env=self.fake.env())
        call, = self.fake.calls()
        self.assertEqual(self.fake.option(call, "--title"), "hopper movies")
        self.assertEqual(self.fake.option(call, "--body"), "just this")

    def test_the_name_given_wins_and_without_one_it_s_just_hopper(self):
        notify.send("t", "b", name="tv", env=self.fake.env())
        notify.send("t", "b", env=self.fake.env(HOPPER_NAME=None))
        titles = [self.fake.option(c, "--title") for c in self.fake.calls()]
        self.assertEqual(titles, ["hopper tv: t", "hopper: t"])

    def test_a_storage_path_lets_apprise_keep_its_cache(self):
        notify.send("t", "b", env=self.fake.env(APPRISE_STORAGE_PATH=str(self.fake.root)))
        call, = self.fake.calls()
        self.assertNotIn("--storage-mode", call["argv"])

    def test_a_refusal_says_why(self):
        result = notify.send("t", "b", env=self.fake.env(APPRISE_FAKE="refused"))
        self.assertFalse(result.sent)
        self.assertTrue(result.configured)
        self.assertEqual(result.message, "not sent to every place (gotify, discord): A Connection "
                         "error occurred sending Gotify notification to gotify.home.lan.")

    def test_what_apprise_says_is_masked(self):
        result = notify.send("t", "b", env=self.fake.env(APPRISE_FAKE="echo"))
        self.assertFalse(result.sent)
        self.assertNotIn("s3cr3tTok", result.message)
        self.assertNotIn("tokenABCD", result.message)
        self.assertNotIn("11112222", result.message)
        self.assertNotIn("2026-01-01", result.message)            # Apprise's timestamps go
        self.assertIn("Unparseable URL gotify://…", result.message)

    def test_a_url_apprise_can_t_read_is_not_sent_even_when_it_exits_0(self):
        result = notify.send("t", "b", env=self.fake.env(APPRISE_FAKE="partial"))
        self.assertFalse(result.sent)
        self.assertIn("Unparseable URL gotify://…", result.message)

    def test_without_apprise_installed(self):
        result = notify.send("t", "b", env=self.fake.env(PATH="/nonexistent"))
        self.assertTrue(result.configured)
        self.assertFalse(result.sent)
        self.assertIn("the apprise command isn't installed", result.message)

    def test_a_slow_apprise_is_given_up_on(self):
        result = notify.send("t", "b", env=self.fake.env(APPRISE_FAKE="slow"), timeout=1)
        self.assertFalse(result.sent)
        self.assertIn("didn't finish within 1 seconds", result.message)

    def test_types_and_an_empty_message(self):
        with self.assertRaises(ValueError):
            notify.send("t", "b", "urgent", env=self.fake.env())
        with self.assertRaises(ValueError):
            notify.send("", "", env=self.fake.env())
        self.assertEqual(self.fake.calls(), [])

    def test_a_failure_goes_to_the_urgent_urls_when_they_re_set(self):
        urgent = "gotify://gotify.home.lan/s3cr3tTok?priority=high mailto://me:pw0rd@gmail.com"
        result = notify.send("movies-0017 failed", "exited 3", "failure",
                             env=self.fake.env(APPRISE_URGENT_URLS=urgent))
        self.assertTrue(result.sent, result.message)
        self.assertEqual(result.message, "sent to gotify, mailto (APPRISE_URGENT_URLS)")
        call, = self.fake.calls()
        self.assertEqual(call["urls"], urgent)
        self.assertNotIn("pw0rd", result.message)

    def test_everything_else_stays_on_apprise_urls(self):
        env = self.fake.env(APPRISE_URGENT_URLS="gotify://h/tok?priority=high")
        for kind in ("info", "success", "warning"):
            self.assertEqual(notify.send("t", "b", kind, env=env).message,
                             "sent to gotify, discord")
        self.assertTrue(all(call["urls"] == URLS for call in self.fake.calls()))

    def test_without_urgent_urls_a_failure_goes_where_the_rest_do(self):
        result = notify.send("t", "b", "failure", env=self.fake.env())
        self.assertEqual(result.message, "sent to gotify, discord")
        self.assertEqual(self.fake.calls()[0]["urls"], URLS)

    def test_a_sender_names_a_variable_of_its_own(self):
        email = "mailto://me:pw0rd@gmail.com"
        env = self.fake.env(EMAIL_URLS=email, APPRISE_URGENT_URLS="gotify://h/tok")
        result = notify.send("t", "b", "failure", env=env, to="EMAIL_URLS")
        self.assertEqual(result.message, "sent to mailto (EMAIL_URLS)")
        call, = self.fake.calls()
        self.assertEqual(call["urls"], email)          # named: urgent doesn't come into it
        self.assertNotIn(email, " ".join(call["argv"]))

    def test_a_variable_that_isn_t_set(self):
        result = notify.send("t", "b", env=self.fake.env(), to="EMAIL_URLS")
        self.assertFalse(result.configured)
        self.assertEqual(result.message, "EMAIL_URLS isn't set, so nothing was sent")
        self.assertEqual(self.fake.calls(), [])

    def test_only_a_variable_s_name_never_urls_or_hopper_s_own(self):
        for to, says in (("mailto://me:pw@gmail.com", "not URLs"),
                         ("HOPPER_NAME", "hopper's own settings"),
                         ("EMAIL URLS", "a variable's name")):
            with self.assertRaises(ValueError) as caught:
                notify.send("t", "b", env=self.fake.env(), to=to)
            self.assertIn(says, str(caught.exception))
        self.assertEqual(self.fake.calls(), [])

    def test_schemes_split_and_mask(self):
        value = ("gotify://gotify.home.lan/s3cr3tTok  discord://11112222/tokenABCD, "
                 "mailtos://doug:pa55word@smtp.example.com?to=a@x.com,b@y.com;"
                 "tgram://123456789:AAbbCCdd/987654321")
        self.assertEqual(notify.schemes(value), ["gotify", "discord", "mailtos", "tgram"])
        self.assertEqual(notify.split(value)[2],
                         "mailtos://doug:pa55word@smtp.example.com?to=a@x.com,b@y.com")
        shown = notify.mask("to gotify.home.lan with s3cr3tTok, pa55word, AAbbCCdd and "
                            "987654321; Telegram:123456789; tgram://123456789:AAbbCCdd/9", value)
        self.assertEqual(shown, "to gotify.home.lan with …, …, … and …; Telegram:…; tgram://…")


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.fake = Fake(self)

    def hopper(self, *argv, stdin="", **env):
        err = io.StringIO()
        with mock.patch.dict(os.environ, self.fake.env(**env), clear=True), \
                mock.patch("sys.stdin", io.StringIO(stdin)), contextlib.redirect_stderr(err):
            code = cli.main(["notify", *argv])
        return code, err.getvalue()

    def test_sent(self):
        code, said = self.hopper("--type", "success", "a test", "hello")
        self.assertEqual((code, said), (0, "notify: sent to gotify, discord\n"))
        call, = self.fake.calls()
        self.assertEqual(self.fake.option(call, "--notification-type"), "success")

    def test_not_set_up_isn_t_a_failure(self):
        code, said = self.hopper("a test", APPRISE_URLS=None)
        self.assertEqual(code, 0)
        self.assertIn("APPRISE_URLS isn't set", said)

    def test_not_sent_is(self):
        code, said = self.hopper("a test", APPRISE_FAKE="refused")
        self.assertEqual(code, 1)
        self.assertIn("not sent to every place", said)

    def test_the_body_from_stdin(self):
        self.hopper("a test", "-", stdin="line one\nline two\n")
        self.assertEqual(self.fake.option(self.fake.calls()[0], "--body"), "line one\nline two")

    def test_urls_from_a_variable(self):
        code, said = self.hopper("--urls", "EMAIL_URLS", "a test", EMAIL_URLS="mailto://me:pw@x.com")
        self.assertEqual((code, said), (0, "notify: sent to mailto (EMAIL_URLS)\n"))
        self.assertEqual(self.fake.calls()[0]["urls"], "mailto://me:pw@x.com")

    def test_urls_themselves_are_refused(self):
        code, said = self.hopper("--urls", "mailto://me:pw@x.com", "a test")
        self.assertEqual(code, 2)
        self.assertIn("not URLs", said)
        self.assertNotIn("pw@", said)
        self.assertEqual(self.fake.calls(), [])

    def test_a_type_it_doesn_t_know(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.main(["notify", "--type", "urgent", "t"])


class AlertTests(unittest.TestCase):
    def setUp(self):
        self.fake = Fake(self)
        self.history = []

    def alerts(self, **env):
        return alerts.Alerts("movies", self.fake.env(**env),
                             history=lambda t, m: self.history.append((t, m)))

    def test_once_per_condition_titled_with_the_hopper_s_name(self):
        a = self.alerts()
        a.raise_("script", "no process script", "nothing in /process")
        a.raise_("script", "no process script", "nothing in /process")
        self.assertEqual(len(self.fake.calls()), 1)
        call, = self.fake.calls()
        self.assertEqual(self.fake.option(call, "--title"), "hopper movies: no process script")
        self.assertEqual(self.fake.option(call, "--body"), "nothing in /process")
        self.assertEqual(self.fake.option(call, "--notification-type"), "warning")
        a.clear("script")
        a.raise_("script", "no process script", "still nothing", kind="failure")
        self.assertEqual(self.fake.option(self.fake.calls()[1], "--notification-type"), "failure")
        self.assertEqual(self.history, [("no process script", "nothing in /process"),
                                        ("no process script", "still nothing")])

    def test_a_failing_alert_goes_to_the_urgent_urls(self):
        a = self.alerts(APPRISE_URGENT_URLS="gotify://h/tok?priority=high")
        a.raise_("setup", "can't put the code in place", "no such repository", kind="failure")
        a.raise_("locked", "locked", "by another hopper")
        first, second = self.fake.calls()
        self.assertEqual(first["urls"], "gotify://h/tok?priority=high")
        self.assertEqual(second["urls"], URLS)

    def test_without_apprise_urls_only_logged_and_recorded(self):
        self.alerts(APPRISE_URLS=None).raise_("locked", "locked", "by another hopper")
        self.assertEqual(self.fake.calls(), [])
        self.assertEqual(self.history, [("locked", "by another hopper")])

    def test_one_that_can_t_be_sent_is_still_recorded(self):
        with self.assertLogs("hopper", "WARNING") as logged:
            self.alerts(APPRISE_FAKE="refused").raise_("locked", "locked", "by another hopper")
        self.assertEqual(self.history, [("locked", "by another hopper")])
        self.assertTrue(any("couldn't send the alert" in line for line in logged.output))


class JobNotifyTests(unittest.TestCase):
    """A real job with the library's notify step: the container's APPRISE_URLS reaches
    the step (which gets none of hopper's own settings) and hopper notify sends."""

    def test_a_job_s_message(self):
        fake = Fake(self)
        env = Env(self, process="copy", postprocess="notify",
                  extra_env={"APPRISE_URLS": URLS, "APPRISE_LOG": str(fake.log)})
        env.start()
        env.tick()
        env.drop("Rel/a.mkv", "a")
        job = env.process(timeout=30)
        call, = fake.calls()
        self.assertEqual(fake.option(call, "--title"), f"hopper movies: {job.name}")
        self.assertEqual(fake.option(call, "--notification-type"), "success")
        self.assertEqual(fake.option(call, "--body"), "1 processed\n+ Rel/a.mkv")
        self.assertEqual(call["urls"], URLS)
        self.assertIn("notify: sent to gotify, discord", env.files(env.data / "logs")
                      .get(f"{job.name}.log", ""))


class ProcessorNotifyTests(unittest.TestCase):
    """notify in _hopper.sh: under hopper it's hopper notify, by hand it's printed, and a
    message that can't be sent never stops the script."""

    def setUp(self):
        self.fake = Fake(self)
        self.processor = self.fake.root / "processor"
        self.processor.mkdir()
        for name in ("_hopper.sh", "test.sh"):
            shutil.copy(TEMPLATE / name, self.processor / name)
        script = self.processor / "process"
        script.write_text('#!/bin/bash\nset -euo pipefail\nhere=$(dirname "$0")\n'
                          'source "$here/_hopper.sh" "$1" "$2"\n'
                          'notify --type warning "two candidates" "for The Thing"\n'
                          'notify "a line"\n'
                          'notify --urls EMAIL_URLS --type failure "by email"\necho finished\n')
        script.chmod(0o755)
        job = self.fake.root / "job"
        for name in ("input", "output"):
            (job / name).mkdir(parents=True)
        self.args = [str(script), str(job / "input"), str(job / "output")]
        self.under_hopper = {"HOPPER_ENABLED": "1", "HOPPER_JOB_DIR": str(job),
                             "HOPPER_USER": "1000:1000", "HOPPER_LABEL": "hopper.job=x/movies-0001",
                             "HOPPER_CONTAINER": "hopper-movies-0001",
                             "HOPPER_WORKSPACE": str(self.fake.root)}

    def run_processor(self, **env):
        return subprocess.run(self.args, env=self.fake.env(**env), capture_output=True,
                              text=True, timeout=30)

    def test_by_hand_it_s_printed(self):
        done = self.run_processor()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("notify (warning): two candidates for The Thing", done.stderr)
        self.assertIn("notify (info): a line", done.stderr)
        self.assertIn("notify (failure): by email", done.stderr)
        self.assertEqual(self.fake.calls(), [])

    def test_under_hopper_it_s_sent(self):
        done = self.run_processor(**self.under_hopper)
        self.assertEqual(done.returncode, 0, done.stderr)
        first, second = self.fake.calls()
        self.assertEqual(self.fake.option(first, "--title"), "hopper movies: two candidates")
        self.assertEqual(self.fake.option(first, "--body"), "for The Thing")
        self.assertEqual(self.fake.option(first, "--notification-type"), "warning")
        self.assertEqual(self.fake.option(second, "--title"), "hopper movies")
        self.assertEqual(self.fake.option(second, "--body"), "a line")

    def test_under_hopper_to_a_variable_of_its_own(self):
        done = self.run_processor(EMAIL_URLS="mailto://me:pw@gmail.com", **self.under_hopper)
        self.assertEqual(done.returncode, 0, done.stderr)
        third = self.fake.calls()[2]
        self.assertEqual(third["urls"], "mailto://me:pw@gmail.com")
        self.assertEqual(self.fake.option(third, "--notification-type"), "failure")

    def test_one_that_can_t_be_sent_doesn_t_stop_the_processor(self):
        done = self.run_processor(APPRISE_FAKE="refused", **self.under_hopper)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("finished", done.stdout)
        self.assertIn("that message wasn't sent", done.stderr)


def real_apprise():
    """The apprise command, if this machine has one of its own (not the stand-in)."""
    path = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep)
                           if p and Path(p).resolve() != FAKE_BIN.resolve())
    return shutil.which("apprise", path=path)


class Listener(http.server.BaseHTTPRequestHandler):
    got = []

    def do_POST(self):
        Listener.got.append((self.path, json.loads(self.rfile.read(
            int(self.headers["Content-Length"])))))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


@unittest.skipUnless(real_apprise(), "Apprise isn't installed here (pip install apprise)")
class RealAppriseTests(unittest.TestCase):
    """The contract with the real Apprise: the URLs from APPRISE_URLS, the flags hopper
    gives, its exit codes and what it prints. A json:// URL is a POST to a listener."""

    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), Listener)
        cls.port = cls.server.server_port
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        Listener.got.clear()
        self.env = {"PATH": f"{Path(real_apprise()).parent}:/usr/bin:/bin",
                    "HOME": str(temp_root()), "HOPPER_NAME": "movies"}
        self.addCleanup(fsops.remove_tree, Path(self.env["HOME"]))

    def send(self, urls, *args, **kwargs):
        return notify.send(*args, env={**self.env, "APPRISE_URLS": urls}, **kwargs)

    def test_sent(self):
        result = self.send(f"json://127.0.0.1:{self.port}/s3cr3t", "movies-0017", "2 processed",
                           "warning")
        self.assertTrue(result.sent, result.message)
        (path, message), = Listener.got
        self.assertEqual(path, "/s3cr3t")
        self.assertEqual((message["title"], message["message"], message["type"]),
                         ("hopper movies: movies-0017", "2 processed", "warning"))

    def test_two_places(self):
        urls = f"json://127.0.0.1:{self.port}/one, json://127.0.0.1:{self.port}/two"
        self.assertTrue(self.send(urls, "t", "b").sent)
        self.assertEqual(sorted(path for path, _ in Listener.got), ["/one", "/two"])

    def test_a_place_that_s_down(self):
        result = self.send("json://127.0.0.1:1/s3cr3t", "t", "b")
        self.assertFalse(result.sent)
        self.assertIn("not sent to every place (json)", result.message)
        self.assertNotIn("s3cr3t", result.message)

    def test_a_url_it_can_t_read(self):
        result = self.send(f"bogus://s3cr3t json://127.0.0.1:{self.port}/ok", "t", "b")
        self.assertFalse(result.sent)
        self.assertIn("bogus://…", result.message)
        self.assertNotIn("s3cr3t", result.message)
        self.assertEqual([path for path, _ in Listener.got], ["/ok"])
