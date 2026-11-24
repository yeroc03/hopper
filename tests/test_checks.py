"""hopper check: what it catches before a job runs."""
import unittest

from helpers import Env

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
        self.assertIn("copy.sh (dir/ in hopper's library)", text)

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
        self.assertTrue(any(f.level == checks.WARN and "no process module" in f.message
                            for f in findings))

    def test_a_module_with_both_contracts_is_an_error(self):
        env = Env(self)
        env.script("process", "a.sh", "true")
        env.script("file", "b.sh", "true")
        findings = checks.run(env.config(), use_docker=False)
        self.assertTrue(any(f.level == checks.ERROR and "both dir/ and file/" in f.message
                            for f in findings))

    def test_output_inside_the_input_folder(self):
        env = Env(self, process="copy")
        env.env["HOPPER_OUTPUT"] = str(env.watch / "done")
        findings = checks.run(env.config(), use_docker=False)
        self.assertTrue(any("inside the input folder" in m for lvl, m in levels(findings)
                            if lvl == checks.ERROR))

    def test_a_forgotten_semicolon(self):
        env = Env(self, process="copy", postprocess="gotify jellyfin")
        findings = checks.run(env.config(), use_docker=False)
        self.assertTrue(any(f.level == checks.WARN and "(gotify; jellyfin)" in f.message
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
        env = Env(self, process="movies", postprocess="nosuch")
        env.script("process", "movies.sh", "true", shebang="#!/usr/bin/env no-such-language")
        findings = checks.run(env.config(), use_docker=False)
        messages = [m for lvl, m in levels(findings) if lvl == checks.ERROR]
        self.assertTrue(any("no-such-language" in m for m in messages))
        self.assertTrue(any("nosuch" in m for m in messages))


if __name__ == "__main__":
    unittest.main()
