"""Modules from git (HOPPER_PROCESS_REPO): one repo, hopper's own clone in the data
folder or your clone mounted at /process. Real git, against file:// repos."""
import base64
import json
import os
import shutil
import subprocess
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest import mock

from helpers import Env, temp_root

from hopper import config, repo
from hopper.model import JobState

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
    """A module's repo: a working folder to commit in, pushed to a bare repo (the "Gitea")."""

    def __init__(self, root: Path, name: str = "module"):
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

    def commit(self, name: str = "process.sh", body: str = MOVE_ALL, tag: str = "") -> str:
        (self.work / name).write_text(body)
        run(self.work, "add", "-A")
        run(self.work, "commit", "--quiet", "-m", f"{name}: {len(body)}")
        if tag:
            run(self.work, "tag", tag)
        run(self.work, "push", "--quiet", "--tags", "origin", "main")
        return run(self.work, "rev-parse", "HEAD")


@unittest.skipIf(GIT is None, "needs git")
class RepoTests(unittest.TestCase):
    def setUp(self):
        self.root = temp_root()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.origin = Origin(self.root)
        self.v1 = self.origin.commit(tag="v1")
        self.process = self.root / "process"          # nothing mounted: not there at all
        self.data = self.root / "data"
        self.data.mkdir()

    def cfg(self, spec: str) -> config.Config:
        return config.load({"HOPPER_NAME": "movies", "HOPPER_INPUT": str(self.root / "in"),
                            "HOPPER_DATA_DIR": str(self.data),
                            "HOPPER_PROCESS_DIR": str(self.process),
                            "HOPPER_PROCESS_REPO": spec})

    def mount(self) -> Path:
        """Your clone, at /process."""
        subprocess.run(["git", "clone", "--quiet", str(self.origin.bare), str(self.process)],
                       check=True, env={**os.environ, **WHO})
        return self.process

    # -- the setting -----------------------------------------------------------------------

    def test_the_setting_is_a_url_then_a_ref(self):
        split = config.split_repo
        self.assertEqual(split("https://gitea.lan/doug/m.git@v1.3"),
                         ("https://gitea.lan/doug/m.git", "v1.3"))
        self.assertEqual(split("https://gitea.lan/doug/m.git"), ("https://gitea.lan/doug/m.git", None))
        self.assertEqual(split("git@gitea.lan:doug/m.git"), ("git@gitea.lan:doug/m.git", None))
        self.assertEqual(split("git@gitea.lan:doug/m.git@main"), ("git@gitea.lan:doug/m.git", "main"))
        self.assertEqual(split("git@gitea:m.git"), ("git@gitea:m.git", None))
        with self.assertRaises(config.ConfigError):
            split("https://gitea.lan/doug/m.git@")

    def test_a_token_file_needs_the_repo(self):
        with self.assertRaises(config.ConfigError):
            config.load({"HOPPER_NAME": "m", "HOPPER_INPUT": "/in",
                         "HOPPER_GIT_TOKEN_FILE": "/run/secrets/t"})

    def test_the_token_goes_in_git_s_environment_not_the_url(self):
        token = self.root / "token"
        token.write_text("s3cret\n")
        cfg = config.load({"HOPPER_NAME": "m", "HOPPER_INPUT": "/in",
                           "HOPPER_PROCESS_REPO": "https://gitea.lan/doug/m.git@v1",
                           "HOPPER_GIT_TOKEN_FILE": str(token)})
        env = repo.git_env(cfg)
        self.assertEqual(env["GIT_CONFIG_KEY_1"], "http.extraHeader")
        self.assertTrue(env["GIT_CONFIG_VALUE_1"].startswith("Authorization: Basic "))
        self.assertNotIn("s3cret", env["GIT_CONFIG_VALUE_1"])          # base64, and not in argv
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")

    def test_the_token_itself_from_the_env_file_goes_in_the_header_and_nowhere_else(self):
        env = {"HOPPER_NAME": "m", "HOPPER_INPUT": "/in",
               "HOPPER_PROCESS_REPO": "https://gitea.lan/doug/m.git@v1", "HOPPER_GIT_TOKEN": " s3cret\n"}
        cfg = config.load(env)
        self.assertNotIn("s3cret", json.dumps(asdict(cfg), default=str))   # not a setting: never in the snapshot
        with mock.patch.dict(os.environ, env):
            found = repo.git_env(cfg)
        cred = base64.b64encode(b"x-access-token:s3cret").decode()
        self.assertEqual(found["GIT_CONFIG_VALUE_1"], f"Authorization: Basic {cred}")
        self.assertNotIn("HOPPER_GIT_TOKEN", found)                       # git doesn't carry it

    def test_the_token_reaches_every_hopper_but_only_one_with_a_repo_uses_it(self):
        env = {"HOPPER_NAME": "m", "HOPPER_INPUT": "/in", "HOPPER_GIT_TOKEN": "s3cret"}
        cfg = config.load(env)                                             # no error without a repo
        with mock.patch.dict(os.environ, env):
            found = repo.git_env(cfg)
        self.assertEqual(found["GIT_CONFIG_COUNT"], "1")                   # safe.directory only
        self.assertNotIn("s3cret", json.dumps(found))

    def test_the_token_and_a_token_file_are_one_too_many(self):
        with self.assertRaises(config.ConfigError) as refused:
            config.load({"HOPPER_NAME": "m", "HOPPER_INPUT": "/in",
                         "HOPPER_PROCESS_REPO": "https://gitea.lan/doug/m.git",
                         "HOPPER_GIT_TOKEN": "s3cret", "HOPPER_GIT_TOKEN_FILE": "/run/secrets/t"})
        self.assertIn("keep one", str(refused.exception))

    # -- hopper's own clone ----------------------------------------------------------------

    def test_nothing_mounted_means_hopper_clones_it_into_the_data_folder(self):
        cfg = self.cfg(f"{self.origin.url}@v1")
        self.assertEqual(repo.module_dir(cfg), self.data / "process")
        found = repo.sync(cfg)
        self.assertEqual(found.folder, self.data / "process")
        self.assertEqual(found.commit, self.v1[:7])
        self.assertFalse(found.dev)
        self.assertEqual((self.data / "process" / "process.sh").read_text(), MOVE_ALL)
        self.assertFalse((self.data / "process.new").exists())

    def test_a_tag_stays_put_and_a_branch_moves_when_the_hopper_starts(self):
        repo.sync(self.cfg(f"{self.origin.url}@v1"))
        v2 = self.origin.commit("helper.sh", "echo 2\n")
        self.assertEqual(repo.sync(self.cfg(f"{self.origin.url}@v1")).commit, self.v1[:7])
        moved = repo.sync(self.cfg(f"{self.origin.url}@main"))
        self.assertEqual(moved.commit, v2[:7])
        self.assertTrue((self.data / "process" / "helper.sh").exists())
        self.assertEqual(repo.sync(self.cfg(self.origin.url)).commit, v2[:7])   # default branch

    def test_a_commit_can_be_the_pin(self):
        self.origin.commit("helper.sh", "echo 2\n")
        self.assertEqual(repo.sync(self.cfg(f"{self.origin.url}@{self.v1[:10]}")).commit,
                         self.v1[:7])

    def test_a_ref_that_isn_t_there_is_no_module(self):
        with self.assertRaises(repo.RepoError) as caught:
            repo.sync(self.cfg(f"{self.origin.url}@v9"))
        self.assertIn("v9", str(caught.exception))
        self.assertFalse((self.data / "process").exists())

    def test_without_the_network_it_runs_what_s_checked_out(self):
        cfg = self.cfg(f"{self.origin.url}@main")
        repo.sync(cfg)
        os.rename(self.origin.bare, self.root / "gone.git")             # Gitea is down
        found = repo.sync(cfg)
        self.assertEqual(found.commit, self.v1[:7])
        self.assertIn("can't fetch", found.notes[0])

    def test_without_the_network_and_without_a_clone_there_is_no_module(self):
        cfg = self.cfg(f"{self.origin.url}@v1")
        os.rename(self.origin.bare, self.root / "gone.git")
        with self.assertRaises(repo.RepoError):
            repo.sync(cfg)
        self.assertFalse((self.data / "process").exists())

    def test_the_same_repo_at_another_url_is_kept(self):
        repo.sync(self.cfg(f"{self.origin.url}@v1"))
        marker = self.data / "process" / ".git" / "kept"
        marker.write_text("")
        mirror = self.root / "mirror.git"
        shutil.copytree(self.origin.bare, mirror)
        found = repo.sync(self.cfg(f"file://{mirror}@v1"))
        self.assertEqual(found.commit, self.v1[:7])
        self.assertTrue(marker.exists())                                # not cloned again

    def test_a_different_repo_replaces_hopper_s_own_clone(self):
        repo.sync(self.cfg(f"{self.origin.url}@v1"))
        other = Origin(self.root, "other")
        commit = other.commit("process.sh", "#!/bin/bash\necho other\n")
        found = repo.sync(self.cfg(other.url))
        self.assertEqual(found.commit, commit[:7])
        self.assertIn("different repo", " ".join(found.notes))
        self.assertIn("other", (self.data / "process" / "process.sh").read_text())

    # -- your clone, mounted ------------------------------------------------------------------

    def test_an_empty_mount_or_hopper_s_own_link_is_not_yours(self):
        cfg = self.cfg(f"{self.origin.url}@v1")
        self.process.mkdir()
        self.assertEqual(repo.module_dir(cfg), self.data / "process")
        self.process.rmdir()
        self.process.symlink_to(self.data / "process")
        self.assertEqual(repo.module_dir(cfg), self.data / "process")

    def test_a_mounted_folder_that_isn_t_a_repo_is_an_error(self):
        self.process.mkdir()
        (self.process / "process.sh").write_text(MOVE_ALL)
        cfg = self.cfg(f"{self.origin.url}@v1")
        self.assertEqual(repo.module_dir(cfg), self.process)
        with self.assertRaises(repo.RepoError) as caught:
            repo.sync(cfg)
        self.assertIn("isn't a git repo", str(caught.exception))

    def test_a_mounted_clone_of_a_different_repo_is_an_error(self):
        self.mount()
        other = Origin(self.root, "other")
        other.commit("process.sh", "#!/bin/bash\necho other\n")
        with self.assertRaises(repo.RepoError) as caught:
            repo.sync(self.cfg(other.url))
        self.assertIn("different repo", str(caught.exception))
        self.assertEqual((self.process / "process.sh").read_text(), MOVE_ALL)   # untouched

    def test_a_clean_mount_at_the_pin_just_runs(self):
        self.mount()
        found = repo.sync(self.cfg(f"{self.origin.url}@v1"))
        self.assertEqual((found.folder, found.commit, found.notes, found.dev),
                         (self.process, self.v1[:7], [], False))

    def test_a_clean_mount_behind_the_pin_is_fast_forwarded(self):
        self.mount()
        v2 = self.origin.commit("helper.sh", "echo 2\n", tag="v2")
        branches = run(self.process, "branch", "--list")
        found = repo.sync(self.cfg(f"{self.origin.url}@v2"))
        self.assertEqual(found.commit, v2[:7])
        self.assertFalse(found.dev)
        self.assertEqual(run(self.process, "rev-parse", "HEAD"), v2)
        self.assertEqual(run(self.process, "branch", "--list"), branches)   # still on main
        self.assertEqual(run(self.process, "tag", "--list"), "v1")          # your tags alone
        self.assertEqual(run(self.process, "remote"), "origin")

    def test_a_detached_mount_behind_the_pin_is_moved_too(self):
        self.mount()
        run(self.process, "checkout", "--quiet", "--detach", "HEAD")
        v2 = self.origin.commit("helper.sh", "echo 2\n")
        self.assertEqual(repo.sync(self.cfg(f"{self.origin.url}@main")).commit, v2[:7])

    def test_a_dirty_mount_runs_as_it_is_and_is_dev_code(self):
        self.mount()
        v2 = self.origin.commit("helper.sh", "echo 2\n")
        (self.process / "process.sh").write_text(MOVE_ALL + "# editing\n")
        found = repo.sync(self.cfg(f"{self.origin.url}@main"))
        self.assertTrue(found.dev)
        self.assertEqual(found.commit, self.v1[:7] + "+dirty")
        self.assertIn("behind", found.notes[0])
        self.assertNotEqual(run(self.process, "rev-parse", "HEAD"), v2)     # not moved
        self.assertIn("# editing", (self.process / "process.sh").read_text())

    def test_a_mount_ahead_of_the_pin_is_dev_code(self):
        self.mount()
        (self.process / "new.sh").write_text("echo new\n")
        run(self.process, "add", "-A")
        run(self.process, "commit", "--quiet", "-m", "new")
        found = repo.sync(self.cfg(f"{self.origin.url}@v1"))
        self.assertTrue(found.dev)
        self.assertIn("1 commit ahead of v1", found.notes[0])

    def test_a_mount_diverged_from_the_pin_is_dev_code(self):
        self.mount()
        (self.process / "mine.sh").write_text("echo mine\n")
        run(self.process, "add", "-A")
        run(self.process, "commit", "--quiet", "-m", "mine")
        self.origin.commit("theirs.sh", "echo theirs\n")
        found = repo.sync(self.cfg(f"{self.origin.url}@main"))
        self.assertTrue(found.dev)
        self.assertIn("diverged", found.notes[0])

    @unittest.skipUnless(os.getuid() == 0 and shutil.which("mount"), "needs root to bind-mount")
    def test_a_read_only_mount_is_compared_without_writing_to_it(self):
        clone = self.root / "nas-clone"
        subprocess.run(["git", "clone", "--quiet", str(self.origin.bare), str(clone)], check=True)
        self.process.mkdir()
        if subprocess.run(["mount", "--bind", str(clone), str(self.process)]).returncode != 0:
            self.skipTest("can't bind-mount here")
        self.addCleanup(subprocess.run, ["umount", str(self.process)])
        subprocess.run(["mount", "-o", "remount,bind,ro", str(self.process)], check=True)
        at_pin = repo.sync(self.cfg(f"{self.origin.url}@v1"))           # :ro, at the pin
        self.assertEqual((at_pin.commit, at_pin.notes, at_pin.dev), (self.v1[:7], [], False))
        self.origin.commit("helper.sh", "echo 2\n", tag="v2")
        behind = repo.sync(self.cfg(f"{self.origin.url}@v2"))           # :ro, behind
        self.assertTrue(behind.dev)
        self.assertIn("isn't in your clone", behind.notes[0])
        self.assertEqual(behind.commit, self.v1[:7])

    def test_a_mount_that_already_has_the_pin_is_not_fetched_into(self):
        self.mount()
        found = repo.sync(self.cfg(f"{self.origin.url}@v1"))
        self.assertFalse(found.dev)
        self.assertEqual(run(self.process, "for-each-ref", "refs/hopper"), "")   # nothing written

    def test_describe_names_the_commit_and_uncommitted_changes(self):
        self.mount()
        self.assertEqual(repo.describe(self.process), self.v1[:7])
        (self.process / "untracked.sh").write_text("echo\n")
        self.assertEqual(repo.describe(self.process), self.v1[:7] + "+dirty")
        self.assertIsNone(repo.describe(self.root))


@unittest.skipIf(GIT is None, "needs git")
class ManagerRepoTests(unittest.TestCase):
    def test_a_hopper_clones_its_module_and_each_job_names_the_commit(self):
        root = temp_root()
        self.addCleanup(shutil.rmtree, root, True)
        origin = Origin(root)
        v1 = origin.commit(tag="v1")
        env = Env(self, process_repo=f"{origin.url}@v1")      # env.module: empty, not mounted
        env.start()
        env.tick()
        self.assertTrue((env.data / "process" / "process.sh").exists())
        self.assertIn("module", [e.event for e in env.db.history.recent(limit=10)])
        env.drop("Rel/a.mkv", "a")
        job = env.process()
        self.assertEqual(job.state, JobState.DONE)
        self.assertEqual(env.files(env.processed), {"Rel/a.mkv": "a"})
        started = [e for e in env.db.history.recent(limit=30) if e.event == "job started"]
        self.assertIn(f"at {v1[:7]}", started[0].detail)

    def test_no_module_yet_is_alerted_and_tried_again(self):
        root = temp_root()
        self.addCleanup(shutil.rmtree, root, True)
        origin = Origin(root)
        origin.commit(tag="v1")
        gone = root / "gone.git"
        os.rename(origin.bare, gone)
        env = Env(self, process_repo=f"{origin.url}@v1")
        env.start()
        env.tick()
        self.assertTrue(any("no module from git" in title for title, _ in env.sent))
        self.assertFalse(env.manager.module_synced)
        os.rename(gone, origin.bare)                           # Gitea is back
        env.advance(env.manager.cfg.scan_seconds)
        env.tick()
        self.assertTrue(env.manager.module_synced)
        self.assertTrue((env.data / "process" / "process.sh").exists())

    def test_a_dirty_mount_is_alerted_as_dev_code(self):
        root = temp_root()
        self.addCleanup(shutil.rmtree, root, True)
        origin = Origin(root)
        origin.commit(tag="v1")
        env = Env(self, process_repo=f"{origin.url}@v1")
        env.module.rmdir()
        subprocess.run(["git", "clone", "--quiet", str(origin.bare), str(env.module)], check=True)
        (env.module / "process.sh").write_text(MOVE_ALL + "# editing\n")
        env.start()
        env.tick()
        self.assertTrue(any("running dev code" in title for title, _ in env.sent))
        env.drop("Rel/a.mkv", "a")
        env.process()
        started = [e for e in env.db.history.recent(limit=30) if e.event == "job started"]
        self.assertIn("+dirty", started[0].detail)


@unittest.skipIf(GIT is None, "needs git")
class CheckAndLinkTests(unittest.TestCase):
    def setUp(self):
        self.root = temp_root()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.env = {"HOPPER_NAME": "movies", "HOPPER_INPUT": str(self.root / "in"),
                    "HOPPER_DATA_DIR": str(self.root / "data"),
                    "HOPPER_PROCESS_DIR": "/process",
                    "HOPPER_PROCESS_REPO": "https://gitea.lan/doug/m.git@v1"}

    def test_process_is_linked_to_hopper_s_clone_when_nothing_is_mounted(self):
        from hopper import user
        cfg = config.load(self.env)
        self.assertEqual(user.process_link(cfg, self.root), [])
        self.assertEqual(os.readlink(self.root / "process"), str(self.root / "data" / "process"))
        (self.root / "process").unlink()
        (self.root / "process").mkdir()                       # a mount: left alone
        self.assertEqual(user.process_link(cfg, self.root), [])
        self.assertTrue((self.root / "process").is_dir())

    def test_check_says_which_copy_will_run(self):
        from hopper import checks
        self.env["HOPPER_PROCESS_DIR"] = str(self.root / "process")
        cfg = config.load(self.env)
        found = checks.check_repo(cfg)
        self.assertEqual(found[0].level, checks.WARN)
        self.assertIn("not cloned yet", found[0].message)
        (self.root / "process").mkdir()
        (self.root / "process" / "process.sh").write_text(MOVE_ALL)
        found = checks.check_repo(cfg)
        self.assertEqual(found[0].level, checks.ERROR)
        self.assertIn("isn't a git repo", found[0].message)


if __name__ == "__main__":
    unittest.main()
