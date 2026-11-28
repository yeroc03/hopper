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


if __name__ == "__main__":
    unittest.main()
