"""Content: fingerprints, the hash a file carries, and comparing without reading twice."""
import hashlib
import os
import unittest
from unittest import mock

import helpers

from hopper import content, fsops

MIB = 1 << 20


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Case(unittest.TestCase):
    def setUp(self):
        self.root = helpers.temp_root()
        self.addCleanup(fsops.remove_tree, self.root)

    def file(self, name: str, data: bytes, mtime_ns: int = 1_700_000_000_123_456_789):
        path = self.root / name
        path.write_bytes(data)
        os.utime(path, ns=(mtime_ns, mtime_ns))
        return path


BIG = b"a" * MIB + b"middle" * 200_000 + b"z" * MIB         # more than its two ends


class FingerprintTests(Case):
    def test_a_small_file_s_is_its_whole_hash(self):
        for data in (b"", b"x", b"y" * (2 * MIB)):
            path = self.file("f", data)
            self.assertEqual(content.fingerprint(path), sha(data))
            self.assertEqual(content.known(path), sha(data))        # so there's nothing to keep

    def test_a_big_file_s_is_its_ends(self):
        path = self.file("f", BIG)
        self.assertEqual(content.fingerprint(path), sha(BIG[:MIB] + BIG[-MIB:]))
        self.assertIsNone(content.known(path))


class MarkTests(Case):
    def test_a_file_carries_its_hash(self):
        path = self.file("f", BIG)
        self.assertTrue(content.mark(path, sha(BIG)))
        self.assertEqual(content.known(path), sha(BIG))
        moved = path.rename(self.root / "elsewhere")
        self.assertEqual(content.known(moved), sha(BIG))
        fsops.stage(moved, self.root / "job" / "f", "reflink-or-copy")      # a copy has it too
        self.assertEqual(content.known(self.root / "job" / "f"), sha(BIG))

    def test_until_it_changes(self):
        path = self.file("f", BIG)
        content.mark(path, sha(BIG))
        changed = {"its time": lambda: os.utime(path, ns=(1, 1)),
                   "its size": lambda: self.file("f", BIG + b"!"),
                   "a tag at its start, its size and time put back": lambda: self.file("f", b"T" + BIG[1:]),
                   "a tag at its end": lambda: self.file("f", BIG[:-1] + b"T")}
        for what, change in changed.items():
            with self.subTest(what):
                self.file("f", BIG)
                content.mark(path, sha(BIG))
                change()
                self.assertIsNone(content.known(path))

    def test_a_damaged_mark_is_no_mark(self):
        path = self.file("f", BIG)
        for value in (b"", b"x", b"\xff\xfe", b"a b c d", sha(BIG).encode(), b" ".join([sha(BIG).encode()] * 4)):
            os.setxattr(path, content.ATTRIBUTE, value)
            self.assertIsNone(content.known(path), value)

    def test_a_filesystem_without_attributes(self):
        path = self.file("f", BIG)
        with mock.patch("os.setxattr", side_effect=OSError(95, "Operation not supported")):
            self.assertFalse(content.mark(path, sha(BIG)))
        with mock.patch("os.getxattr", side_effect=OSError(95, "Operation not supported")):
            self.assertIsNone(content.known(path))
        self.assertIsNone(content.known(self.root / "not there"))

    def test_a_small_file_is_left_unmarked(self):
        path = self.file("f", b"small")
        content.mark(path, sha(b"small"))
        self.assertEqual(os.listxattr(path), [])


class CopyTests(Case):
    def test_a_copy_and_its_hash_in_one_reading(self):
        beats = []
        src = self.file("f", BIG)
        os.chmod(src, 0o640)
        found = content.copy(src, self.root / "copy", beat=lambda: beats.append(1))
        self.assertEqual(found, sha(BIG))
        self.assertEqual((self.root / "copy").read_bytes(), BIG)
        a, b = src.stat(), (self.root / "copy").stat()
        self.assertEqual((a.st_mtime_ns, a.st_mode), (b.st_mtime_ns, b.st_mode))
        self.assertGreaterEqual(len(beats), 3)


class CompareTests(Case):
    def test_neither_known_both_are_read_once_and_kept(self):
        a, b = self.file("a", BIG), self.file("b", BIG)
        self.assertIs(content.compare(a, b), True)
        self.assertEqual((content.known(a), content.known(b)), (sha(BIG), sha(BIG)))
        other = BIG[:MIB + 5] + b"!" + BIG[MIB + 6:]                # the same ends, not the same file
        c = self.file("c", other)
        self.assertIs(content.compare(a, c), False)
        self.assertEqual(content.known(c), sha(other))

    def test_both_known_nothing_is_read_but_the_ends(self):
        a, b = self.file("a", BIG), self.file("b", BIG)
        for path in (a, b):
            content.mark(path, sha(BIG))
        with mock.patch.object(content.Reading, "step", side_effect=AssertionError("read")):
            self.assertIs(content.compare(a, b), True)

    def test_one_known_the_other_is_read(self):
        a, b = self.file("a", BIG), self.file("b", BIG)
        content.mark(b, sha(BIG))
        read = []
        step = content.Reading.step
        with mock.patch.object(content.Reading, "step", autospec=True,
                               side_effect=lambda r, *k, **w: (read.append(r.path), step(r, *k, **w))[1]):
            self.assertIs(content.compare(a, b), True)
        self.assertEqual(set(read), {a})

    def test_different_sizes_are_never_read(self):
        a, b = self.file("a", BIG), self.file("b", BIG + b"!")
        with mock.patch("builtins.open", side_effect=AssertionError("read")):
            self.assertIs(content.compare(a, b), False)

    def test_hashing_off_the_bytes_are_compared(self):
        a, b, c = self.file("a", BIG), self.file("b", BIG), self.file("c", b"!" + BIG[1:])
        self.assertIs(content.compare(a, b, keep=False), True)
        self.assertIs(content.compare(a, c, keep=False), False)
        self.assertIsNone(content.known(a))

    def test_a_file_that_goes_is_nobody_s_duplicate(self):
        self.assertIs(content.compare(self.file("a", BIG), self.root / "gone"), False)


class ReadingTests(Case):
    def test_in_slices(self):
        path = self.file("f", BIG)
        reading = content.Reading(path)
        steps = 1
        while not reading.step(most=MIB):
            steps += 1
        self.assertEqual(steps, -(-len(BIG) // MIB))
        self.assertEqual(reading.digest(), sha(BIG))

    def test_a_file_deleted_meanwhile_is_still_read(self):
        path = self.file("f", BIG)
        reading = content.Reading(path)
        reading.step(most=MIB)
        path.unlink()
        while not reading.step(most=MIB):
            pass
        self.assertEqual(reading.digest(), sha(BIG))

    def test_a_hash_is_the_file_s_as_it_was_read(self):
        """Changed after the last byte was read, but before the hash was put on it."""
        path = self.file("f", BIG)
        reading = content.Reading(path)
        reading.step()
        found = reading.digest()
        with open(path, "r+b") as fh:
            fh.seek(MIB + 5)                    # not in its ends: only its time shows it
            fh.write(b"changed")
        content.mark(path, found, was=reading.was)
        self.assertIsNone(content.known(path))

    def test_a_file_changed_meanwhile_has_no_hash(self):
        path = self.file("f", BIG)
        reading = content.Reading(path)
        reading.step(most=MIB)
        with open(path, "r+b") as fh:
            fh.seek(2 * MIB)
            fh.write(b"changed")
        while not reading.step(most=MIB):
            pass
        self.assertIsNone(reading.digest())


if __name__ == "__main__":
    unittest.main()
