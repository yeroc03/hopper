"""Code from repositories and folders: hopper's clones (repo), putting the processor and
steps in place (setup), and the manager doing it before anything runs. Real git, against
file:// repositories."""
import base64
import json
import os
import shutil
import subprocess
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest import mock

from helpers import LIBRARY, Env, temp_root

from hopper import checks, config, repo, user
from hopper.model import JobState
from hopper.setup import SetupError, clone_folder, setup

GIT = shutil.which("git")
WHO = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@t"}
MOVE_ALL = ('#!/bin/bash\ncd "$1" && find . -type f -print0 | while IFS= read -r -d "" f; do '
            'mkdir -p "$2/$(dirname "$f")"; mv "$f" "$2/$f"; done\n')


def run(folder: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True,
                          env={**os.environ, **WHO}, check=True)
    return done.stdout.strip()


class Origin:
    """A processor's or a postprocessor's repository: a working folder to commit in, pushed
    to a bare repository (the "Gitea")."""

    def __init__(self, root: Path, name: str = "filebot"):
        self.work = root / f"{name}-work"
        self.bare = root / f"{name}.git"
        self.work.mkdir(parents=True)
        run(self.work, "init", "--quiet", "-b", "main")
        subprocess.run(["git", "init", "--quiet", "--bare", "-b", "main", str(self.bare)],
                       check=True)
        run(self.work, "remote", "add", "origin", str(self.bare))

    @property
    def url(self) -> str:
        return f"file://{self.bare}"

    def commit(self, name: str = "process", body: str = MOVE_ALL, tag: str = "") -> str:
        (self.work / name).write_text(body)
        (self.work / name).chmod(0o755)
        run(self.work, "add", "-A")
        run(self.work, "commit", "--quiet", "-m", f"{name}: {len(body)}")
        if tag:
            run(self.work, "tag", tag)
        run(self.work, "push", "--quiet", "--tags", "origin", "main")
        return run(self.work, "rev-parse", "HEAD")


@unittest.skipIf(GIT is None, "needs git")
class RepoTests(unittest.TestCase):
    """hopper's clone of one repository, at one pin."""

    def setUp(self):
        self.root = temp_root()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.origin = Origin(self.root)
        self.v1 = self.origin.commit(tag="v1")
        self.clone = self.root / "data" / "sources" / "filebot"
        self.env = repo.git_env()

    def sync(self, ref=None, url=None):
        return repo.sync(self.clone, url or self.origin.url, ref, self.env)

    def test_a_first_sync_clones(self):
        found = self.sync("v1")
        self.assertEqual((found.folder, found.commit), (self.clone, self.v1[:7]))
        self.assertEqual((self.clone / "process").read_text(), MOVE_ALL)
        self.assertFalse(self.clone.with_name("filebot.new").exists())

    def test_a_tag_stays_put_and_a_branch_moves(self):
        self.sync("v1")
        v2 = self.origin.commit("helper.sh", "echo 2\n")
        self.assertEqual(self.sync("v1").commit, self.v1[:7])
        moved = self.sync("main")
        self.assertEqual(moved.commit, v2[:7])
        self.assertIn("moved from", moved.notes[0])
        self.assertTrue((self.clone / "helper.sh").exists())
        self.assertEqual(self.sync().commit, v2[:7])                     # the default branch

    def test_a_commit_can_be_the_pin(self):
        self.origin.commit("helper.sh", "echo 2\n")
        self.assertEqual(self.sync(self.v1[:10]).commit, self.v1[:7])

    def test_a_ref_that_isn_t_there(self):
        with self.assertRaisesRegex(repo.RepoError, "v9"):
            self.sync("v9")
        self.assertFalse(self.clone.exists())

    def test_without_the_network_it_runs_what_s_checked_out(self):
        self.sync("main")
        os.rename(self.origin.bare, self.root / "gone.git")             # Gitea is down
        found = self.sync("main")
        self.assertEqual(found.commit, self.v1[:7])
        self.assertIn("can't fetch", found.notes[0])

    def test_without_the_network_and_without_a_clone_there_is_nothing(self):
        os.rename(self.origin.bare, self.root / "gone.git")
        with self.assertRaises(repo.RepoError):
            self.sync("v1")
        self.assertFalse(self.clone.exists())

    def test_describe_names_the_commit_and_uncommitted_changes(self):
        self.assertEqual(repo.describe(self.origin.work), self.v1[:7])
        (self.origin.work / "untracked.sh").write_text("echo\n")
        self.assertEqual(repo.describe(self.origin.work), self.v1[:7] + "+dirty")
        self.assertIsNone(repo.describe(self.root))


class TokenTests(unittest.TestCase):
    BASE = {"HOPPER_NAME": "m", "HOPPER_INPUT": "/in",
            "HOPPER_PROCESS": "https://gitea.lan/hopper-processor/m.git@v1"}

    def test_the_token_goes_in_git_s_environment_not_the_url(self):
        root = temp_root()
        self.addCleanup(shutil.rmtree, root, True)
        (root / "token").write_text("s3cret\n")
        cfg = config.load({**self.BASE, "HOPPER_GIT_TOKEN_FILE": str(root / "token")})
        env = repo.git_env(repo.token(cfg, {}))
        self.assertEqual(env["GIT_CONFIG_KEY_1"], "http.extraHeader")
        cred = base64.b64encode(b"x-access-token:s3cret").decode()
        self.assertEqual(env["GIT_CONFIG_VALUE_1"], f"Authorization: Basic {cred}")
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")

    def test_the_token_itself_from_the_env_file_goes_in_the_header_and_nowhere_else(self):
        env = {**self.BASE, "HOPPER_GIT_TOKEN": " s3cret\n"}
        cfg = config.load(env)
        self.assertNotIn("s3cret", json.dumps(asdict(cfg), default=str))   # never in the snapshot
        self.assertEqual(repo.token(cfg, env), "s3cret")
        with mock.patch.dict(os.environ, env):
            found = repo.git_env(repo.token(cfg, env))
        self.assertNotIn("HOPPER_GIT_TOKEN", found)                       # git doesn't carry it

    def test_the_token_reaches_every_hopper_but_only_one_with_a_repository_uses_it(self):
        env = {"HOPPER_NAME": "m", "HOPPER_INPUT": "/in", "HOPPER_GIT_TOKEN": "s3cret"}
        cfg = config.load(env)                                     # no error without a repository
        self.assertEqual(cfg.git_sources(), [])


@unittest.skipIf(GIT is None, "needs git")
class SetupTests(unittest.TestCase):
    """The processor and steps put in place, from repositories, folders and the library."""

    def setUp(self):
        self.root = temp_root()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.filebot = Origin(self.root)
        self.v1 = self.filebot.commit(tag="v1")
        self.print = Origin(self.root, "print")
        self.print.commit("postprocess", "#!/bin/bash\necho printed\n", tag="v1")
        self.data = self.root / "data"

    def cfg(self, process=None, postprocess="none"):
        env = {"HOPPER_NAME": "movies", "HOPPER_INPUT": str(self.root / "in"),
               "HOPPER_DATA_DIR": str(self.data), "HOPPER_LIBRARY_DIR": str(LIBRARY),
               "HOPPER_POSTPROCESS": postprocess}
        if process:
            env["HOPPER_PROCESS"] = process
        return config.load(env)

    def test_a_processor_and_a_step_from_repositories(self):
        cfg = self.cfg(f"{self.filebot.url}@v1 TheMovieDB", f"{self.print.url}@v1 x; notify; delete")
        done = setup(cfg, {})
        clone = clone_folder(cfg, cfg.process.source)
        self.assertTrue(clone.name.startswith("filebot-"))
        self.assertEqual(cfg.process_dir.resolve(), clone.resolve())
        self.assertEqual(sorted(p.name for p in cfg.postprocess_dir.iterdir()), ["notify", "print"])
        self.assertEqual((cfg.postprocess_dir / "print" / "postprocess").read_text(),
                         "#!/bin/bash\necho printed\n")
        self.assertEqual((cfg.postprocess_dir / "notify").resolve(),
                         (LIBRARY / "postprocessors" / "notify").resolve())
        self.assertEqual(done.commits[f"{self.filebot.url}@v1"], self.v1[:7])
        self.assertEqual(len(done.notes), 2)

    def test_hopper_s_own_and_folders(self):
        mine = self.root / "tv"
        mine.mkdir()
        (mine / "process").write_text(MOVE_ALL)
        step = self.root / "steps" / "stash"
        step.mkdir(parents=True)
        (step / "postprocess").write_text("#!/usr/bin/env python3\n")
        cfg = self.cfg(str(mine), f"{step} /data")
        setup(cfg, {})
        self.assertEqual(cfg.process_dir.resolve(), mine.resolve())
        self.assertEqual((cfg.postprocess_dir / "stash").resolve(), step.resolve())
        cfg = self.cfg("copy")
        setup(cfg, {})
        self.assertEqual(cfg.process_dir.resolve(), (LIBRARY / "processors" / "move").resolve())
        self.assertEqual(list(cfg.postprocess_dir.iterdir()), [])     # made afresh: stash gone
        self.assertTrue((step / "postprocess").is_file())             # only the link to it went

    def test_what_isn_t_there_is_refused_and_nothing_changes(self):
        setup(self.cfg("copy"), {})
        for process, postprocess, message in (
                (str(self.root / "nowhere"), "none", "isn't a folder"),
                (str(self.root), "none", "has no process"),
                (f"{self.filebot.url}@v9", "none", "v9"),
                ("copy", str(self.root / "steps" / "nope"), "isn't a folder"),
                ("copy", f"{self.filebot.url}", "has no postprocess at its top")):
            with self.subTest(process=process, postprocess=postprocess):
                cfg = self.cfg(process, postprocess)
                with self.assertRaisesRegex(SetupError, message):
                    setup(cfg, {})
                self.assertEqual(cfg.process_dir.resolve(), (LIBRARY / "processors" / "move").resolve())

    def test_a_step_from_before_0_11_is_refused_saying_what_to_rename(self):
        old = Origin(self.root, "ntfy")
        old.commit("ntfy", "#!/bin/bash\n")
        with self.assertRaisesRegex(SetupError, "rename its ntfy to postprocess"):
            setup(self.cfg("copy", old.url), {})
        script = self.root / "steps" / "stash.py"
        script.parent.mkdir()
        script.write_text("#!/usr/bin/env python3\n")
        with self.assertRaisesRegex(SetupError, "stash.py is a file.*"
                                    f"{self.root / 'steps' / 'stash' / 'postprocess'}"):
            setup(self.cfg("copy", str(script)), {})

    def test_clones_no_source_names_are_removed(self):
        cfg = self.cfg(f"{self.filebot.url}@v1")
        setup(cfg, {})
        old = clone_folder(cfg, cfg.process.source)
        cfg = self.cfg(f"{self.filebot.url}@main")                   # a changed setting: its own clone
        setup(cfg, {})
        self.assertFalse(old.exists())
        self.assertTrue(clone_folder(cfg, cfg.process.source).is_dir())

    def test_what_a_processor_says_about_itself(self):
        self.filebot.commit("hopper.toml", "consumes = true\n[needs]\ndocker = true\n", tag="v2")
        done = setup(self.cfg(f"{self.filebot.url}@v2"), {})
        self.assertEqual((done.processor.consumes, done.processor.needs_docker), (True, True))
        self.filebot.commit("hopper.toml", "consumes = \n", tag="v3")
        done = setup(self.cfg(f"{self.filebot.url}@v3"), {})
        self.assertIsNone(done.processor.consumes)
        self.assertIn("hopper.toml", done.notes[-1])


@unittest.skipIf(GIT is None, "needs git")
class ManagerSetupTests(unittest.TestCase):
    def test_a_hopper_clones_its_processor_and_each_job_names_the_commit(self):
        root = temp_root()
        self.addCleanup(shutil.rmtree, root, True)
        origin = Origin(root)
        v1 = origin.commit(tag="v1")
        env = Env(self, process=f"{origin.url}@v1")
        env.start()
        env.tick()
        self.assertTrue((env.data / "process" / "process").exists())
        self.assertIn("set up", [e.event for e in env.db.history.recent(limit=10)])
        env.drop("Rel/a.mkv", "a")
        job = env.process()
        self.assertEqual(job.state, JobState.DONE)
        self.assertEqual(env.files(env.processed), {"Rel/a.mkv": "a"})
        started = [e for e in env.db.history.recent(limit=30) if e.event == "job started"]
        self.assertIn(f"filebot at {v1[:7]}", started[0].detail)
        self.assertEqual(json.loads(env.db.kv.get("processor"))["commits"],
                         {f"{origin.url}@v1": v1[:7]})

    def test_until_setup_works_nothing_runs_and_it_s_tried_again(self):
        root = temp_root()
        self.addCleanup(shutil.rmtree, root, True)
        origin = Origin(root)
        origin.commit(tag="v1")
        gone = root / "gone.git"
        os.rename(origin.bare, gone)
        env = Env(self, process=f"{origin.url}@v1")
        env.start()
        env.tick()
        self.assertTrue(any("can't put the code in place" in title for title, _ in env.sent))
        self.assertFalse(env.manager.ready)
        self.assertEqual(env.db.state.get().status, "no script")
        os.rename(gone, origin.bare)                           # Gitea is back
        env.advance(env.manager.cfg.scan_seconds)
        env.tick()
        self.assertTrue(env.manager.ready)
        self.assertTrue((env.data / "process" / "process").exists())

    def test_your_own_checkout_with_changes_is_named_dirty(self):
        root = temp_root()
        self.addCleanup(shutil.rmtree, root, True)
        origin = Origin(root)
        origin.commit(tag="v1")
        (origin.work / "process").write_text(MOVE_ALL + "# editing\n")
        env = Env(self, process=str(origin.work))
        env.start()
        env.tick()
        env.drop("Rel/a.mkv", "a")
        env.process()
        started = [e for e in env.db.history.recent(limit=30) if e.event == "job started"]
        self.assertIn("+dirty", started[0].detail)


class CheckAndLinkTests(unittest.TestCase):
    def setUp(self):
        self.root = temp_root()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.env = {"HOPPER_NAME": "movies", "HOPPER_INPUT": str(self.root / "in"),
                    "HOPPER_DATA_DIR": str(self.root / "data"),
                    "HOPPER_PROCESS": "https://gitea.lan/hopper-processor/filebot.git@v1"}

    def test_process_and_postprocess_link_to_where_setup_puts_the_code(self):
        cfg = config.load(self.env)
        self.assertEqual(user.code_links(cfg, self.root), [])
        self.assertEqual(os.readlink(self.root / "process"), str(self.root / "data" / "process"))
        self.assertEqual(os.readlink(self.root / "postprocess"),
                         str(self.root / "data" / "postprocess"))
        self.assertEqual(user.code_links(cfg, self.root), [])      # again: the same links
        (self.root / "process").unlink()
        (self.root / "process").mkdir()                           # someone's mount: left alone
        self.assertIn("a folder of its own", user.code_links(cfg, self.root)[0])

    def test_check_says_what_will_run(self):
        found = checks.check_process(config.load(self.env))
        self.assertEqual(found[0].level, checks.WARN)
        self.assertIn("isn't cloned yet", found[0].message)
        mine = self.root / "tv"
        mine.mkdir()
        found = checks.check_process(config.load({**self.env, "HOPPER_PROCESS": str(mine)}))
        self.assertEqual(found[0].level, checks.ERROR)
        self.assertIn("has no process", found[0].message)


if __name__ == "__main__":
    unittest.main()
