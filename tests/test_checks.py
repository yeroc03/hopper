"""hopper check: what it catches before a job runs."""
import unittest

from helpers import FAKE_BIN, Env

from hopper import checks


def levels(findings, subject=None):
    return [(f.level, f.message) for f in findings if subject is None or f.subject == subject]


class CheckTests(unittest.TestCase):
    def test_a_good_setup(self):
        env = Env(self, process="copy")
        findings = checks.run(env.config(), use_docker=False)
        errors = [f for f in findings if f.level == checks.ERROR]
        self.assertEqual(errors, [])
        text = " ".join(f.message for f in findings)
        self.assertIn("copy (hopper's own)", text)
        self.assertIn("move: (every file) -> {parent}/{name}", text)   # move checks its rules

    def test_move_checks_its_own_rules(self):
        env = Env(self, process="move {nmae}")
        findings = checks.run(env.config(), use_docker=False)
        self.assertIn((checks.ERROR, "move: '{nmae}': no field {nmae}; the fields are {parent} "
                       "{name} {stem} {suffix} {date} {mtime} {choose}"), levels(findings, "process"))

    def test_process_none(self):
        env = Env(self, process="none")
        found = levels(checks.run(env.config(), use_docker=False), "process")
        self.assertEqual(found[0], (checks.OK, "none (hopper's own)"))
        self.assertNotIn(checks.ERROR, [level for level, _ in found])

    def test_a_missing_input_folder(self):
        env = Env(self)
        env.watch.rmdir()                       # made when the hopper starts: a warning
        findings = checks.run(env.config(), use_docker=False)
        self.assertTrue(any(f.level == checks.WARN and "hopper will make it" in f.message
                            for f in findings))
        env.env["HOPPER_INPUT"] = str(env.root / "no-share" / "_download")
        findings = checks.run(env.config(), use_docker=False)
        self.assertTrue(any(f.level == checks.ERROR and "is the share mounted" in f.message
                            for f in findings))

    def test_a_folder_needs_its_process(self):
        env = Env(self)
        self.assertIn((checks.ERROR, f"processor: {env.processor} has no process at its top (a "
                       "processor's entry point)"), levels(checks.run(env.config(), use_docker=False)))
        env.script("process", "process", "true")
        self.assertIn((checks.OK, f"processor from {env.processor}"),
                      levels(checks.run(env.config(), use_docker=False), "process"))

    def test_output_inside_the_input_folder(self):
        env = Env(self, process="copy")
        env.env["HOPPER_OUTPUT"] = str(env.watch / "done")
        findings = checks.run(env.config(), use_docker=False)
        self.assertTrue(any("inside the input folder" in m for lvl, m in levels(findings)
                            if lvl == checks.ERROR))

    def test_a_forgotten_semicolon(self):
        env = Env(self, process="copy", postprocess="notify cleanup")
        findings = checks.run(env.config(), use_docker=False)
        self.assertTrue(any(f.level == checks.WARN and "(notify; cleanup)" in f.message
                            for f in findings))

    def test_steps(self):
        env = Env(self, process="copy")
        env.script("postprocess", "count.sh", "true")
        env.postprocess("cleanup *.nfo; @count.sh; notify; delete; @nosuch")
        found = levels(checks.run(env.config(), use_docker=False), "postprocess")
        self.assertEqual(found, [
            (checks.OK, "cleanup *.nfo (built in)"),
            (checks.OK, f"count.sh ({env.steps / 'count.sh'})"),
            (checks.OK, "notify (hopper's own)"),
            (checks.OK, "delete (built in)"),
            (checks.ERROR, f"nosuch: {env.steps / 'nosuch'} isn't there"),
            (checks.OK, "delete with cleanup: a leftover cleanup throws away is removed for good "
                        "(its original goes too)")])

    def test_a_missing_interpreter(self):
        env = Env(self, process="copy")
        env.script("process", "process", "true", shebang="#!/usr/bin/env no-such-language")
        env.env["HOPPER_PROCESS"] = str(env.processor)
        messages = [m for lvl, m in levels(checks.run(env.config(), use_docker=False))
                    if lvl == checks.ERROR]
        self.assertTrue(any("no-such-language" in m for m in messages))


class NotifyCheckTests(unittest.TestCase):
    """Where messages go: APPRISE_URLS, asked of (the stand-in) apprise with a dry run,
    and shown by scheme only."""

    def findings(self, postprocess="none", **env):
        hopper = Env(self, process="copy", postprocess=postprocess)
        environment = {"PATH": f"{FAKE_BIN}:/usr/bin:/bin", **env}
        return levels(checks.run(hopper.config(), use_docker=False, env=environment), "notify")

    def test_not_set(self):
        self.assertEqual(self.findings(), [(checks.OK, "APPRISE_URLS isn't set: hopper's alerts "
                                            "are only logged")])

    def test_not_set_with_a_notify_step(self):
        self.assertEqual(self.findings("cleanup; notify"),
                         [(checks.WARN, "APPRISE_URLS isn't set: hopper's alerts and the notify "
                           "step are only logged")])

    def test_where_messages_go_by_scheme_only(self):
        found = self.findings(APPRISE_URLS="gotify://gotify.home.lan/s3cr3t discord://1111/2222")
        self.assertEqual(found, [(checks.OK, "messages go to 2 places: gotify, discord")])

    def test_a_url_apprise_doesn_t_understand(self):
        (level, message), = self.findings(
            APPRISE_URLS="gotify://gotify.home.lan/s3cr3t bogus://s3cr3t")
        self.assertEqual(level, checks.ERROR)
        self.assertIn("apprise understands 1 of the 2 URLs in APPRISE_URLS (gotify, bogus): "
                      "Unparseable URL bogus://…", message)
        self.assertNotIn("s3cr3t", message)

    def test_set_but_apprise_isn_t_installed(self):
        hopper = Env(self, process="copy")
        found = levels(checks.run(hopper.config(), use_docker=False,
                                  env={"PATH": "/nonexistent", "APPRISE_URLS": "json://h/x"}),
                       "notify")
        self.assertEqual(found, [(checks.ERROR, "APPRISE_URLS is set, but the apprise command "
                                  "isn't installed in this container")])


if __name__ == "__main__":
    unittest.main()
