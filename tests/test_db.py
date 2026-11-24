"""The database: creating, upgrading, reading it read-only, numbering jobs."""
import sqlite3
import unittest

from helpers import REPO, temp_root

from hopper import db as dbmod, fsops
from hopper.db import Database, DatabaseError
from hopper.model import KIND_DRY, KIND_JOB, job_ref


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
        self.assertEqual([a.name, b.name, c.name], ["movies-0001", "movies-dry-0001", "movies-0002"])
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


class FromVersionOneTests(unittest.TestCase):
    """0.1's database, one pipeline in it, upgraded to 0.2's in place."""

    def setUp(self):
        self.root = temp_root()
        self.addCleanup(fsops.remove_tree, self.root)
        self.path = self.root / "hopper.db"

    def old_database(self, pipelines=("movies",)):
        conn = sqlite3.connect(self.path)
        conn.executescript((REPO / "tests" / "fixtures" / "schema_v1.sql").read_text())
        conn.execute("INSERT INTO kv VALUES ('schema_version', '1')")
        for name in pipelines:
            conn.execute("INSERT INTO pipelines (name, paused, status, seeded) VALUES (?, 1, 'on', 1)",
                         (name,))
        conn.execute("INSERT INTO files VALUES (5, 'movies', 'Rel/a.mkv', 11, 3, 4, 'handled', "
                     "'2026-11-01T10:00:00', '2026-11-01T10:00:00', 17)")
        conn.execute("INSERT INTO jobs (id, kind, number, pipeline, state, created_at, counts) "
                     "VALUES (17, 'job', 17, 'movies', 'done', '2026-11-01T10:05:00', "
                     "'{\"unprocessed\": 1}')")
        conn.execute("INSERT INTO jobs (id, kind, number, pipeline, state, created_at) "
                     "VALUES (18, 'dry', 3, 'movies', 'done', '2026-11-01T11:00:00')")
        conn.execute("INSERT INTO job_files (job_id, path, inode, size, mtime_ns, outcome, "
                     "final_path) VALUES (17, 'Rel/a.mkv', 11, 3, 4, 'unprocessed', "
                     "'job-0017/Rel/a.mkv')")
        conn.execute("INSERT INTO history (at, pipeline, job, event) "
                     "VALUES ('2026-11-01T10:05:00', 'movies', 'job-0017', 'job started')")
        conn.commit()
        conn.close()

    def test_upgrade(self):
        self.old_database()
        db = Database(self.path)
        self.addCleanup(db.close)
        self.assertEqual(db.version(), dbmod.SCHEMA_VERSION)
        state = db.state.get()
        self.assertEqual((state.paused, state.seeded), (True, True))
        job = db.jobs.find(job_ref("17"))
        self.assertEqual(job.name, "job-0017")               # matches _unprocessed/job-0017
        self.assertEqual(job.counts_dict, {"unprocessed": 1})
        self.assertEqual(db.jobs.find(job_ref("dry-3")).name, "dry-0003")
        self.assertEqual(db.files.get("Rel/a.mkv").job_id, 17)
        jf = db.job_files.for_job(17)[0]
        self.assertEqual((jf.final_path, jf.removed), ("job-0017/Rel/a.mkv", None))
        self.assertEqual(db.history.recent()[0].job, "job-0017")
        # New jobs carry on the numbering, under 0.2's names.
        new = db.jobs.create("job", "movies", state="queued")
        self.assertEqual(new.name, "movies-0018")

    def test_an_upgraded_database_is_a_fresh_one(self):
        """Same tables, same columns, same indexes: no difference left from 0.1."""
        self.old_database()
        Database(self.path).close()
        fresh = self.root / "fresh.db"
        Database(fresh).close()

        def shape(path):
            conn = sqlite3.connect(path)
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
            out = {t: [r[1:] for r in conn.execute(f"PRAGMA table_info({t})")] for t in tables}
            out["indexes"] = sorted(r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND name NOT LIKE 'sqlite_%'"))
            conn.close()
            return out
        self.assertEqual(shape(self.path), shape(fresh))

    def test_several_pipelines_are_refused(self):
        self.old_database(pipelines=("movies", "tv"))
        with self.assertRaisesRegex(DatabaseError, "several pipelines"):
            Database(self.path)


if __name__ == "__main__":
    unittest.main()
