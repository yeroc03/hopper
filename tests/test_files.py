"""fsops and jobs: walking, staging, placing, tracing; no manager involved."""
import os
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

    def test_preview_sees_a_file_landing_on_itself(self):
        lib = self.root / "lib"
        itself = self.make("lib/a", "a")
        copy = self.make("job/output/a", "a")
        self.assertEqual(jobs.preview(copy, lib, "a", itself=itself)[0], jobs.UNCHANGED)
        self.assertEqual(jobs.preview(copy, lib, "a")[0], jobs.DUPLICATE)
        self.assertEqual(jobs.preview(copy, lib, "b")[0], jobs.PLACED)
        self.assertTrue(copy.exists())                     # nothing moved

    def test_unique_path(self):
        self.make("job-0001/x")
        self.assertEqual(fsops.unique_path(self.root / "job-0001").name, "job-0001-2")
        self.assertEqual(fsops.unique_path(self.root / "job-0002").name, "job-0002")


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
