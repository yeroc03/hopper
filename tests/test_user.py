"""Who hopper runs as: started as root with PUID, it sets up and becomes that user.

Becoming a user can't be undone, so those tests do it in a child process
(os.fork) and report back through its exit code. They need root.
"""
import os
import socket
import unittest

from helpers import Env, temp_root

from hopper import fsops, user

ROOT = os.getuid() == 0
UID, GID = 54321, 54322            # a user and group nobody has


def in_child(test) -> int:
    """Run test() in a forked child; its return value (0 for good) is the exit code."""
    pid = os.fork()
    if pid == 0:
        try:
            code = test()
        except BaseException:
            import traceback
            traceback.print_exc()
            code = 99
        os._exit(code)
    _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status)


class WantedTests(unittest.TestCase):
    def test_puid_and_pgid(self):
        self.assertIsNone(user.wanted({}))
        self.assertEqual(user.wanted({"PUID": "1026", "PGID": "100"}), (1026, 100))
        self.assertEqual(user.wanted({"PUID": "1026"}), (1026, 1026))      # PGID: PUID's
        with self.assertRaisesRegex(user.UserError, "must be numbers"):
            user.wanted({"PUID": "douglas"})

    def test_the_sockets_group_is_added(self):
        root = temp_root()
        self.addCleanup(fsops.remove_tree, root)
        path = root / "docker.sock"
        sock = socket.socket(socket.AF_UNIX)
        self.addCleanup(sock.close)
        sock.bind(str(path))
        self.assertEqual(user.groups(GID, root / "nothing"), [GID])
        self.assertEqual(user.groups(GID, path), [GID, path.stat().st_gid])
        self.assertEqual(user.groups(path.stat().st_gid, path), [path.stat().st_gid])
        (root / "file").write_text("")
        self.assertEqual(user.groups(GID, root / "file"), [GID])           # not a socket


@unittest.skipUnless(ROOT, "needs root")
class StartTests(unittest.TestCase):
    def test_not_root_changes_nothing(self):
        def test():
            os.setgid(GID)
            os.setuid(UID)
            notes = user.start("status", {"PUID": "1", "PGID": "1"})
            return 0 if notes == [] and os.getuid() == UID else 1
        self.assertEqual(in_child(test), 0)

    def test_run_sets_up_then_becomes_the_user(self):
        env = Env(self, process="copy")
        links = env.root / "links"
        links.mkdir()
        env.data.mkdir(exist_ok=True)
        (env.data / "old.db").write_text("from a hopper that ran as root")
        sock_path = env.root / "docker.sock"
        sock = socket.socket(socket.AF_UNIX)
        self.addCleanup(sock.close)
        sock.bind(str(sock_path))
        os.chown(sock_path, 0, 4242)

        def test():
            notes = user.start("run", {**env.env, "PUID": str(UID), "PGID": str(GID)},
                               root=links, socket=sock_path)
            if notes:
                print(notes)
                return 1
            if (os.getuid(), os.getgid()) != (UID, GID) or 4242 not in os.getgroups():
                return 2
            if os.environ["HOME"] == "/root":
                return 3
            try:
                os.setuid(0)                  # for good: no way back
                return 4
            except PermissionError:
                pass
            return 0
        self.assertEqual(in_child(test), 0)
        self.assertEqual(os.readlink(links / "input"), str(env.watch))
        self.assertEqual(os.readlink(links / "workspace"), str(env.scratch))
        for path in (env.data, env.data / "old.db"):
            st = path.stat()
            self.assertEqual((st.st_uid, st.st_gid), (UID, GID), path)

    def test_without_puid_run_stays_root_and_says_so(self):
        env = Env(self, process="copy")
        links = env.root / "links"
        links.mkdir()

        def test():
            notes = user.start("run", env.env, root=links)
            return 0 if os.getuid() == 0 and any("PUID isn't set" in n for n in notes) else 1
        self.assertEqual(in_child(test), 0)

    def test_other_commands_only_become_the_user(self):
        env = Env(self, process="copy")
        links = env.root / "links"
        links.mkdir()

        def test():
            notes = user.start("status", {**env.env, "PUID": str(UID)}, root=links)
            return 0 if notes == [] and os.getuid() == UID else 1
        self.assertEqual(in_child(test), 0)
        self.assertEqual(list(links.iterdir()), [])          # no links: not hopper run
        self.assertFalse(env.data.exists())                   # data left alone


if __name__ == "__main__":
    unittest.main()
