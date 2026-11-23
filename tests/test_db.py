"""The database: creating, upgrading, reading it read-only, numbering jobs."""
import sqlite3
import unittest

from helpers import temp_root

from hopper import db as dbmod, fsops
from hopper.db import Database, DatabaseError
from hopper.model import KIND_DRY, KIND_JOB


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.root = temp_root()
        self.addCleanup(fsops.remove_tree, self.root)
        self.path = self.root / "hopper.db"

    def test_fresh_database_and_numbering_per_kind(self):
        db = Database(self.path)
        self.assertEqual(db.version(), dbmod.SCHEMA_VERSION)
        self.assertEqual(db.one("PRAGMA journal_mode")[0], "delete")   # readable read-only
        a = db.jobs.create(KIND_JOB, "movies")
        b = db.jobs.create(KIND_DRY, "movies")
        c = db.jobs.create(KIND_JOB, "movies")
        self.assertEqual([a.name, b.name, c.name], ["job-0001", "dry-0001", "job-0002"])
        db.close()

    def test_read_only(self):
        with self.assertRaisesRegex(DatabaseError, "no database"):
            Database(self.path, readonly=True)
        Database(self.path).close()
        ro = Database(self.path, readonly=True)
        with self.assertRaises(sqlite3.OperationalError):
            ro.history.add("nope")
        ro.close()

    def test_a_newer_database_is_refused(self):
        db = Database(self.path)
        db.kv.set("schema_version", str(dbmod.SCHEMA_VERSION + 1))
        db.close()
        with self.assertRaisesRegex(DatabaseError, "newer"):
            Database(self.path)

    def test_upgrades_run_in_order(self):
        """How a schema change ships: the live database upgrades in place."""
        db = Database(self.path)
        db.history.add("before")
        db.close()
        old_version, old_migrations = dbmod.SCHEMA_VERSION, dict(dbmod.MIGRATIONS)
        try:
            dbmod.SCHEMA_VERSION = old_version + 1
            dbmod.MIGRATIONS[old_version] = lambda conn: conn.execute(
                "ALTER TABLE history ADD COLUMN extra TEXT")
            db = Database(self.path)
            self.assertEqual(db.version(), old_version + 1)
            self.assertEqual(db.one("SELECT event FROM history")[0], "before")
            db.execute("UPDATE history SET extra = 'kept'")
            db.close()
        finally:
            dbmod.SCHEMA_VERSION = old_version
            dbmod.MIGRATIONS.clear()
            dbmod.MIGRATIONS.update(old_migrations)


if __name__ == "__main__":
    unittest.main()
