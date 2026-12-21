"""fsops and jobs: walking, staging, placing, tracing; no manager involved."""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from helpers import temp_root

from hopper import fsops, jobs


class FolderTests(unittest.TestCase):
    def setUp(self):
        self.root = temp_root()
        self.addCleanup(fsops.remove_tree, self.root)

    def make(self, rel: str, text: str = "x") -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path


class WalkTests(FolderTests):
    def test_what_counts_as_a_file(self):
        self.make("Rel/a.mkv")
        self.make("Rel/.hidden")
        self.make(".stfolder/x")
        self.make("Rel/@eaDir/a.mkv@SynoEAStream")
        self.make("Rel/Thumbs.db")
        self.make("Rel/.syncthing.b.mkv.tmp")
        os.symlink(self.root / "Rel" / "a.mkv", self.root / "Rel" / "link.mkv")
        files, temps = fsops.walk(self.root, (".syncthing.*.tmp",))
        self.assertEqual(sorted(files), ["Rel/a.mkv"])
        self.assertEqual(sorted(temps), ["Rel/.syncthing.b.mkv.tmp"])

    def test_unreadable_folders_are_reported(self):
        if os.getuid() == 0:
            self.skipTest("root reads everything")
        self.make("locked/a")
        (self.root / "locked").chmod(0)
        self.addCleanup((self.root / "locked").chmod, 0o755)
        errors = []
        fsops.walk(self.root, (), errors)
        self.assertTrue(errors)


class StageAndPlaceTests(FolderTests):
    def test_stage_makes_an_independent_copy(self):
        src = self.make("in/a", "original")
        inode, was_copy = fsops.stage(src, self.root / "job/input/a", "reflink-or-copy")
        copy = self.root / "job/input/a"
        self.assertEqual(copy.stat().st_ino, inode)
        self.assertNotEqual(inode, src.stat().st_ino)
        self.assertEqual(was_copy, not fsops.can_reflink(self.root / "probe"))
        copy.write_text("changed")
        self.assertEqual(src.read_text(), "original")

    def test_reflink_only_refuses_a_copy(self):
        if fsops.can_reflink(self.root / "probe"):
            self.skipTest("this filesystem makes reflinks")
        src = self.make("in/a")
        with self.assertRaises(fsops.StagingError):
            fsops.stage(src, self.root / "out/a", "reflink")

    def test_publish_never_replaces(self):
        a = self.make("a", "new")
        b = self.make("lib/b", "old")
        with self.assertRaises(FileExistsError):
            fsops.publish(a, b)
        self.assertEqual(b.read_text(), "old")
        inode = a.stat().st_ino
        fsops.publish(a, self.root / "lib/sub/c")
        self.assertEqual((self.root / "lib/sub/c").stat().st_ino, inode)
        self.assertFalse(a.exists())

    def test_place(self):
        lib = self.root / "lib"
        self.make("lib/Album/01.flac", "one")
        self.make("lib/Notes", "a file where a folder would go")
        self.assertEqual(jobs.place(self.make("o1", "one"), lib, "Album/01.flac")[0], jobs.DUPLICATE)
        self.assertEqual(jobs.place(self.make("o2", "two"), lib, "Album/01.flac")[0], jobs.CLASH)
        self.assertEqual(jobs.place(self.make("o3"), lib, "album/02.flac")[0], jobs.CLASH)   # case
        self.assertEqual(jobs.place(self.make("o4"), lib, "Notes/x")[0], jobs.CLASH)
        self.assertEqual(jobs.place(self.make("o5"), lib, "Album")[0], jobs.CLASH)           # a folder
        self.assertEqual(jobs.place(self.make("o6", "2"), lib, "Album/02.flac"), (jobs.PLACED, None))
        self.assertEqual((lib / "Album/02.flac").read_text(), "2")

    def test_a_comparison_counts_only_while_the_taken_file_is_the_same(self):
        out, lib = self.root / "out", self.root / "lib"
        self.make("out/a", "same")
        self.make("lib/a", "same")
        self.make("out/new", "n")
        compared = jobs.compare_taken(out, lib, ["a", "new"])
        self.assertEqual(list(compared), ["a"])                 # only taken names
        self.assertTrue(compared["a"][1])
        (lib / "a").unlink()                                    # replaced after the comparison
        self.make("lib/a", "different")
        self.assertEqual(jobs.place(out / "a", lib, "a", compared),
                         (jobs.CLASH, "a different file already has that name"))
        compared = jobs.compare_taken(out, lib, ["a"])
        self.assertFalse(compared["a"][1])
        self.assertEqual(jobs.place(out / "a", lib, "a", compared)[0], jobs.CLASH)

    def test_preview_sees_a_file_landing_on_itself(self):
        lib = self.root / "lib"
        itself = self.make("lib/a", "a")
        copy = self.make("job/output/a", "a")
        self.assertEqual(jobs.preview(copy, lib, "a", itself=itself)[0], jobs.UNCHANGED)
        self.assertEqual(jobs.preview(copy, lib, "a")[0], jobs.DUPLICATE)
        self.assertEqual(jobs.preview(copy, lib, "b")[0], jobs.PLACED)
        self.assertTrue(copy.exists())                     # nothing moved

    def test_a_case_index_lists_each_folder_once_and_keeps_up(self):
        lib = self.root / "lib"
        self.make("lib/Show/e1.mkv")
        names = fsops.CaseIndex()
        self.assertEqual(names.twin(lib / "show"), lib / "Show")
        self.assertIsNone(names.twin(lib / "Show"))                  # itself isn't a twin
        self.assertIsNone(names.twin(lib / "Other" / "x"))           # a folder not there yet
        self.make("job/output/Other/x", "x")
        self.assertEqual(jobs.place(self.root / "job/output/Other/x", lib, "Other/x",
                                    names=names), (jobs.PLACED, None))
        self.assertEqual(names.twin(lib / "OTHER"), lib / "Other")    # added as placed
        self.make("job/output/other/y", "y")
        self.assertEqual(jobs.place(self.root / "job/output/other/y", lib, "other/y",
                                    names=names)[0], jobs.CLASH)
        self.assertEqual(fsops.case_twin(lib / "show"), lib / "Show")  # without an index

    def test_comparing_beats_as_it_reads(self):
        a, b, c = self.root / "a", self.root / "b", self.root / "c"
        a.write_bytes(b"x" * 10)
        b.write_bytes(b"x" * 10)
        c.write_bytes(b"x" * 9 + b"y")
        beats = []
        self.assertTrue(fsops.same_content(a, b, chunk=4, beat=lambda: beats.append(1)))
        self.assertEqual(len(beats), 4)            # 4 + 4 + 2 bytes, then the end
        beats.clear()
        self.assertFalse(fsops.same_content(a, c, chunk=4, beat=lambda: beats.append(1)))
        self.assertEqual(len(beats), 3)            # stops at the chunk that differs
        self.assertEqual(jobs.compare_taken(self.root, self.root, ["b"], beat=lambda: beats.append(1))
                         ["b"][1], True)
        self.assertEqual(len(beats), 6)            # passed through to the comparison, and once a file

    def test_unique_path(self):
        self.make("movies-0001/x")
        self.assertEqual(fsops.unique_path(self.root / "movies-0001").name, "movies-0001-2")
        self.assertEqual(fsops.unique_path(self.root / "movies-0002").name, "movies-0002")


MOUNTINFO = """\
22 1 0:21 / / rw,relatime - overlay overlay rw
40 22 0:44 /movies /volume2/movies rw,relatime - btrfs /dev/md2 rw
41 22 0:44 /movies/sorted /volume2/movies/sorted rw,relatime - btrfs /dev/md2 rw
42 22 0:44 /tv /volume2/my\\040tv rw,relatime - btrfs /dev/md2 rw
"""


class LinkTests(FolderTests):
    def test_make_links(self):
        root = self.root / "root"
        root.mkdir()
        os.symlink("/somewhere/old", root / "output")          # from an earlier start
        (root / "workspace").mkdir()                            # someone mounted a folder here
        lines = fsops.make_links({"input": Path("/v/movies/_download"),
                                  "output": Path("/v/movies/sorted"),
                                  "workspace": Path("/v/movies/.hopper/movies")}, root)
        self.assertEqual(os.readlink(root / "input"), "/v/movies/_download")
        self.assertEqual(os.readlink(root / "output"), "/v/movies/sorted")
        self.assertTrue((root / "workspace").is_dir())
        self.assertIn(f"{root / 'workspace'} is already there and isn't a link: left alone", lines)
        again = fsops.make_links({"input": Path("/v/movies/_download")}, root)
        self.assertEqual(again, [f"{root / 'input'} -> /v/movies/_download"])


class MountTests(FolderTests):
    def test_which_mount_a_path_is_on(self):
        points = fsops.mount_points(MOUNTINFO)
        self.assertEqual(points, ["/", "/volume2/movies", "/volume2/movies/sorted", "/volume2/my tv"])
        self.assertEqual(fsops.mount_of(Path("/volume2/movies/_download/a.mkv"), points),
                         "/volume2/movies")
        self.assertEqual(fsops.mount_of(Path("/volume2/movies/sorted/a.mkv"), points),
                         "/volume2/movies/sorted")
        self.assertEqual(fsops.mount_of(Path("/volume2/moviesX/a"), points), "/")
        self.assertEqual(fsops.mount_of(Path("/volume2/my tv/a"), points), "/volume2/my tv")

    def test_one_share_mounted_twice_is_two_mounts(self):
        # Both are on the same disk, so only the mount table can tell them apart.
        points = ["/", str(self.root)]
        a, b = self.root / "a", self.root / "b"
        a.mkdir(), b.mkdir()
        self.assertTrue(fsops.same_mount(a, b, points=points))
        self.assertFalse(fsops.same_mount(a, b, points=points + [str(b)]))

    @unittest.skipUnless(os.getuid() == 0 and shutil.which("mount"), "needs root to bind-mount")
    def test_renames_fail_between_two_bind_mounts_of_one_disk(self):
        disk_a, disk_b = self.root / "disk" / "a", self.root / "disk" / "b"
        mount_a, mount_b = self.root / "A", self.root / "B"
        for d in (disk_a, disk_b, mount_a, mount_b):
            d.mkdir(parents=True)
        for src, dst in ((disk_a, mount_a), (disk_b, mount_b)):
            if subprocess.run(["mount", "--bind", str(src), str(dst)]).returncode != 0:
                self.skipTest("can't bind-mount here")
            self.addCleanup(subprocess.run, ["umount", str(dst)])
        (mount_a / "f").write_text("x")
        self.assertTrue(fsops.same_filesystem(mount_a, mount_b))    # same disk...
        self.assertFalse(fsops.same_mount(mount_a, mount_b))        # ...but two mounts
        with self.assertRaises(OSError):
            os.rename(mount_a / "f", mount_b / "f")
        fsops.move(mount_a / "f", mount_b / "f")                    # a copy, then a delete
        self.assertEqual((mount_b / "f").read_text(), "x")
        self.assertFalse((mount_a / "f").exists())
        self.assertEqual(os.listdir(mount_b), ["f"])                # no temp file left
        (mount_a / "g").write_text("y")
        with self.assertRaises(FileExistsError):
            fsops.move(mount_a / "g", mount_b / "f")                # never over anything
        self.assertEqual((mount_b / "f").read_text(), "x")


class TraceTests(FolderTests):
    def test_classify_by_inode_and_generation(self):
        folder = jobs.Folder(self.root / "job")
        folder.create()
        moved = self.make("job/input/a")
        left = self.make("job/input/b")
        gone = self.make("job/input/c")
        ids = {name: jobs.identity(p) for name, p in (("a", moved), ("b", left), ("c", gone))}
        os.rename(moved, folder.output / "A.mkv")
        gone.unlink()
        (folder.output / "new.jpg").write_text("made by the script")   # may reuse c's inode
        (folder.root / ".progress").write_text("50%")
        t = jobs.trace(folder)
        self.assertEqual(jobs.classify(ids["a"], t), (jobs.PROCESSED, "A.mkv"))
        self.assertEqual(jobs.classify(ids["b"], t), (jobs.LEFTOVER, "input/b"))
        self.assertEqual(jobs.classify(ids["c"], t), (jobs.CONSUMED, None))
        self.assertEqual(jobs.extras(ids.values(), t), ["new.jpg"])

    def test_raw_source_prefers_an_untouched_copy(self):
        folder = jobs.Folder(self.root / "job")
        folder.create()
        original = self.make("watch/a", "raw")
        copy = folder.input / "a"
        fsops.stage(original, copy, "reflink-or-copy")
        ident = jobs.identity(copy)
        st = original.stat()
        t = jobs.trace(folder)
        src, how = jobs.raw_source(ident, st.st_size, st.st_mtime_ns, t, folder, original,
                                   st.st_ino, include_output=True)
        self.assertEqual((src, how), (copy, jobs.RAW_COPY))
        copy.write_text("tagged!")
        t = jobs.trace(folder)
        src, how = jobs.raw_source(ident, st.st_size, st.st_mtime_ns, t, folder, original,
                                   st.st_ino, include_output=True)
        self.assertEqual((src, how), (original, jobs.FRESH))
        original.unlink()
        src, how = jobs.raw_source(ident, st.st_size, st.st_mtime_ns, t, folder, original,
                                   st.st_ino, include_output=True)
        self.assertEqual((src, how), (copy, jobs.CHANGED_COPY))
        copy.unlink()
        t = jobs.trace(folder)
        src, _how = jobs.raw_source(ident, st.st_size, st.st_mtime_ns, t, folder, original,
                                    st.st_ino, include_output=True)
        self.assertIsNone(src)


if __name__ == "__main__":
    unittest.main()
