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
        self.assertIn("process: copy.sh (hopper's library)", text)

    def test_missing_watch_folder_and_script(self):
        env = Env(self)
        env.watch.rmdir()
        findings = checks.run(env.config(), use_docker=False)
        self.assertTrue(any(f.level == checks.ERROR and "doesn't exist" in f.message
                            for f in findings))

    def test_no_process_script_is_a_warning(self):
        env = Env(self)
        findings = checks.run(env.config(), use_docker=False)
        self.assertTrue(any(f.level == checks.WARN and "no process script" in f.message
                            for f in findings))

    def test_processed_inside_the_watch_folder(self):
        env = Env(self, process="copy", processed_dir=None)
        env.env["HOPPER_PROCESSED_DIR"] = str(env.watch / "done")
        findings = checks.run(env.config(), use_docker=False)
        self.assertTrue(any("inside the watch folder" in m for lvl, m in levels(findings)
                            if lvl == checks.ERROR))

    def test_a_forgotten_semicolon(self):
        env = Env(self, process="copy", postprocess="cleanup gotify")
        findings = checks.run(env.config(), use_docker=False)
        self.assertTrue(any(f.level == checks.WARN and "(cleanup; gotify)" in f.message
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
