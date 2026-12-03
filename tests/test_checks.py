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
        self.assertIn("copy (in hopper's library)", text)
        self.assertIn("copy: {parent}/{name} (every file)", text)      # move checks its rules

    def test_move_checks_its_own_rules(self):
        env = Env(self, process="move {nmae}")
        findings = checks.run(env.config(), use_docker=False)
        self.assertIn((checks.ERROR, "move: '{nmae}': no field {nmae}; the fields are {parent} "
                       "{name} {stem} {suffix} {date} {mtime}"), levels(findings, "process"))

    def test_process_none(self):
        env = Env(self, process="none")
        findings = checks.run(env.config(), use_docker=False)
        self.assertEqual(levels(findings, "process")[0][0], checks.OK)
        self.assertIn("none: nothing runs", levels(findings, "process")[0][1])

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

    def test_no_process_script_is_a_warning(self):
        env = Env(self)
        findings = checks.run(env.config(), use_docker=False)
        self.assertTrue(any(f.level == checks.WARN and "no process script" in f.message
                            for f in findings))

    def test_a_module_with_two_process_scripts_is_an_error(self):
        env = Env(self)
        env.script("process", "a.sh", "true")
        env.script("process", "a.py", "pass", shebang="#!/usr/bin/env python3")
        findings = checks.run(env.config(), use_docker=False)
        self.assertTrue(any(f.level == checks.ERROR and "2 process scripts" in f.message
                            for f in findings))

    def test_a_library_entry_with_a_module_mounted(self):
        env = Env(self, process="copy")
        env.script("process", "process.sh", "true")
        findings = checks.run(env.config(), use_docker=False)
        self.assertTrue(any(f.level == checks.WARN and "HOPPER_PROCESS" in f.message
                            for f in findings), levels(findings, "process"))

    def test_output_inside_the_input_folder(self):
        env = Env(self, process="copy")
        env.env["HOPPER_OUTPUT"] = str(env.watch / "done")
        findings = checks.run(env.config(), use_docker=False)
        self.assertTrue(any("inside the input folder" in m for lvl, m in levels(findings)
                            if lvl == checks.ERROR))

    def test_a_forgotten_semicolon(self):
        env = Env(self, process="copy", postprocess="notify jellyfin")
        findings = checks.run(env.config(), use_docker=False)
        self.assertTrue(any(f.level == checks.WARN and "(notify; jellyfin)" in f.message
                            for f in findings))

    def test_builtins(self):
        env = Env(self, process="copy", postprocess="cleanup '*.nfo'; *; delete")
        env.script("postprocess", "cleanup.sh", "true")
        findings = checks.run(env.config(), use_docker=False)
        oks = [m for lvl, m in levels(findings) if lvl == checks.OK]
        errors = [m for lvl, m in levels(findings) if lvl == checks.ERROR]
        self.assertTrue(any("name of a built-in" in m for m in errors))
        self.assertTrue(any("removed for good" in m for m in oks))       # said, not refused

    def test_every_script_in_the_folder(self):
        env = Env(self, process="copy", postprocess="delete; *")
        findings = checks.run(env.config(), use_docker=False)
        self.assertTrue(any(f.level == checks.WARN and "there are none" in f.message
                            for f in findings))

    def test_missing_postprocess_and_bad_interpreter(self):
        env = Env(self, process=".", postprocess="nosuch")
        env.script("process", "movies.sh", "true", shebang="#!/usr/bin/env no-such-language")
        findings = checks.run(env.config(), use_docker=False)
        messages = [m for lvl, m in levels(findings) if lvl == checks.ERROR]
        self.assertTrue(any("no-such-language" in m for m in messages))
        self.assertTrue(any("nosuch" in m for m in messages))

    def test_a_module_s_own_step_and_yours_overriding_it(self):
        env = Env(self, process=".", postprocess="calibre-add; notify")
        env.script("process", "x.sh", "true")
        for name in ("calibre-add.sh", "notify.sh"):
            (env.module / "postprocess").mkdir(exist_ok=True)
            (env.module / "postprocess" / name).write_text("#!/bin/bash\ntrue\n")
        (env.post_dir / "notify.sh").write_text("#!/bin/bash\ntrue\n")
        found = levels(checks.run(env.config(), use_docker=False))
        self.assertIn((checks.OK, "calibre-add.sh (the module's)"), found)
        self.assertTrue(any(lvl == checks.WARN and "instead of the module's own" in m
                            for lvl, m in found))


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

    def test_gotify_s_old_settings_and_step(self):
        found = self.findings(GOTIFY_URL="http://gotify.home.lan", GOTIFY_TOKEN="x")
        self.assertIn((checks.WARN, "GOTIFY_URL and GOTIFY_TOKEN are no longer read: messages go "
                       "where APPRISE_URLS says, gotify://HOST/TOKEN for Gotify "
                       "(docs/notifications.md)"), found)
        hopper = Env(self, process="copy", postprocess="cleanup; gotify")
        errors = [m for lvl, m in levels(checks.run(hopper.config(), use_docker=False),
                                         "postprocess") if lvl == checks.ERROR]
        self.assertTrue(any("the gotify step is now notify" in m for m in errors), errors)


if __name__ == "__main__":
    unittest.main()
