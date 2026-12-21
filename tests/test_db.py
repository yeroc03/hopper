"""The database: creating, upgrading, reading it read-only, numbering jobs."""
import json
import sqlite3
import unittest

from helpers import REPO, temp_root

from hopper import db as dbmod, fsops, old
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
        self.assertEqual(db.passes.counts(job), {"unprocessed": 1})
        self.assertEqual(db.jobs.find(job_ref("dry-3")).name, "dry-0003")
        [taken] = db.passes.for_job(17)
        self.assertEqual((taken.path, taken.file_id), ("Rel/a.mkv", db.files.get("Rel/a.mkv").id))
        self.assertEqual((taken.current_path, taken.removed_at), ("job-0017/Rel/a.mkv", None))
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

        self.assertEqual(shape(self.path), shape(fresh))

    def test_several_pipelines_are_refused(self):
        self.old_database(pipelines=("movies", "tv"))
        with self.assertRaisesRegex(DatabaseError, "several pipelines"):
            Database(self.path)


def shape(path):
    """Everything in a database but its rows, as it was written."""
    conn = sqlite3.connect(path)
    found = sorted(tuple(row) for row in conn.execute("SELECT type, name, sql FROM sqlite_master"))
    conn.close()
    return found


class FromVersionThreeTests(unittest.TestCase):
    """A database hopper 0.12.1 made (tests/fixtures/made_by_0_12.sql): a real manager's, with
    files ended every way there is."""

    def setUp(self):
        self.root = temp_root()
        self.addCleanup(fsops.remove_tree, self.root)
        self.path = self.root / "hopper.db"
        conn = sqlite3.connect(self.path)
        conn.executescript((REPO / "tests" / "fixtures" / "made_by_0_12.sql").read_text())
        conn.close()

    def upgrade(self, change=""):
        if change:
            conn = sqlite3.connect(self.path)
            conn.executescript(change)
            conn.close()
        db = Database(self.path)
        self.addCleanup(db.close)
        return db

    def files(self, db, job):
        found = db.passes.for_job(db.jobs.find(job).id)
        return {p.path: p for p in found}

    def test_it_s_a_fresh_one_and_nothing_points_nowhere(self):
        db = self.upgrade()
        self.assertEqual(db.all("PRAGMA foreign_key_check"), [])
        self.assertEqual(db.one("PRAGMA foreign_keys")[0], 1)
        fresh = self.root / "fresh.db"
        Database(fresh).close()
        self.assertEqual(shape(self.path), shape(fresh))

    def test_the_old_one_is_kept(self):
        self.upgrade()
        kept = sqlite3.connect(self.root / "hopper.db.v3")
        self.addCleanup(kept.close)
        self.assertEqual(kept.execute("SELECT value FROM kv WHERE key = 'schema_version'").fetchone()[0], "3")
        self.assertEqual(kept.execute("SELECT COUNT(*) FROM job_extras").fetchone()[0], 3)

    def test_every_count_is_what_it_was(self):
        """A job's counts were stored; now they're counted. (After a retry the stored ones were
        wrong: those are what the files themselves say.)"""
        before = sqlite3.connect(self.path)
        stored = dict(before.execute("SELECT name, counts FROM jobs"))
        before.close()
        db = self.upgrade()
        for name, counts in stored.items():
            found = db.passes.counts(db.jobs.find(name))
            retried = "retried" in found
            self.assertEqual(found, {"retried": 2} if retried else json.loads(counts), name)

    def test_a_file_s_reason_and_its_fate_are_apart(self):
        db = self.upgrade()
        def of(job, path):
            p = self.files(db, job)[path]
            return p.decision, p.outcome, p.reason, p.fate_note
        self.assertEqual(of("movies-0001", "Rel/d-odd.mkv"),
                         ("unprocessed", "unprocessed", "processor: TheTVDB: multiple options (a, b)", None))
        self.assertEqual(of("movies-0004", "T/by-script.txt"),
                         ("unprocessed", "trashed", "left in the job folder by processor", "deleted by sweep"))
        self.assertEqual(of("movies-0004", "T/x.nfo"), ("unprocessed", "trashed", None, "deleted by cleanup (*.nfo)"))
        self.assertEqual(of("movies-0004", "T/by-hand.txt")[:3], ("unprocessed", "cleared", None))
        self.assertEqual(of("movies-0006", "Q/q-odd.mkv"),
                         ("unprocessed", "retried", "processor: TheTVDB: multiple options (a, b)", "queued again by retry"))
        self.assertEqual(of("movies-0001", "Rel/c-enc.mov"), ("consumed", "consumed", None, "removed by processor"))
        self.assertEqual(of("movies-0002", "Again/a-keep.mkv")[:2], ("duplicate", "duplicate"))
        clash = self.files(db, "movies-0003")["Clash/a-keep.mkv"]
        self.assertEqual((clash.wanted_path, clash.current_path), ("lib/a-keep.mkv", "movies-0003/Clash/a-keep.mkv"))

    def test_a_reverted_file_says_who_and_from_where(self):
        db = self.upgrade()
        files = self.files(db, "movies-0005")
        r = files["R/r-keep.mkv"]
        self.assertEqual((r.decision, r.outcome, r.reverted_from), ("processed", "unprocessed", "lib/r-keep.mkv"))
        self.assertEqual((r.reasons[0].author, r.reasons[0].text),
                         ("doug", "reverted: was lib/r-keep.mkv in the output folder"))
        self.assertEqual(r.reason, "reverted by doug: was lib/r-keep.mkv in the output folder")     # as it's read
        self.assertEqual(r.reasons[0].at, r.reverted_at)
        made = files["enc/s-enc.mov.mp4"]
        self.assertTrue(made.made and made.reverted_at and made.inode)

    def test_a_file_is_one_row_through_every_job_that_took_it(self):
        db = self.upgrade()
        first, again = (self.files(db, job)["Q/q-odd.mkv"] for job in ("movies-0006", "movies-0007"))
        self.assertEqual(first.file_id, again.file_id)                      # queued again: the same file
        self.assertEqual([r.author for r in db.passes.said_of(first.file_id)], ["movies-0006", "movies-0007"])
        first, again = (self.files(db, job)["Q/p-odd.mkv"] for job in ("movies-0006", "movies-0007"))
        self.assertNotEqual(first.file_id, again.file_id)                   # put back: another arrival
        self.assertEqual(db.files.by_id(first.file_id).state, "gone")
        self.assertIsNotNone(self.files(db, "movies-0009")["Del/z-keep.mkv"].removed_at)
        self.assertEqual([f.path for f in db.files.waiting()], ["Left/waiting-keep.mkv"])

    def test_a_job_has_a_configuration_only_if_it_ran_it(self):
        """The hopper's snapshot is its last one: jobs from before its arguments were edited ran
        something else, and say so."""
        db = self.upgrade()
        now, before = db.jobs.find("movies-0008"), db.jobs.find("movies-0001")
        self.assertEqual((now.script, now.args), ("processor", ["--fast", "two words"]))
        self.assertEqual(now.hopper.output, "/volume2/movies/share/processed")
        self.assertIsNone(now.process)
        self.assertIsNone(before.hopper)
        self.assertEqual((before.script, before.args, before.script_label), ("processor", [], "processor"))
        dry = db.jobs.find("movies-dry-0001")
        self.assertEqual((dry.script, dry.args), ("copy", ["*.mkv"]))
        self.assertEqual(json.loads(now.item)["preprocess"]["hash"], "none")
        self.assertIsNone(db.state.get().config_id)                         # until it starts
        self.assertEqual([r["key"] for r in db.all("SELECT key FROM kv ORDER BY key")],
                         ["hopper_id", "schema_version", "started_at"])

    def test_a_dry_run_s_files_are_no_arrivals(self):
        db = self.upgrade()
        files = self.files(db, "movies-dry-0001")
        self.assertEqual({db.files.by_id(p.file_id).state for p in files.values()}, {"dry"})
        self.assertEqual((files["R/s-enc.mov"].outcome, files["R/s-enc.mov"].fate_note),
                         ("unprocessed", "copy: no rule names it (*.mkv)"))
        self.assertNotIn("dry", {f.state for f in db.files.known().values()})

    def test_jobs_cut_off_are_as_they_were(self):
        """The hopper was stopped to be upgraded: one job was placing its files, a revert was
        under way."""
        db = self.upgrade("""
            UPDATE jobs SET state = 'publishing' WHERE name = 'movies-0009';
            UPDATE job_files SET outcome = NULL, reason = NULL, removed = NULL, final_path = 'lib/z-keep.mkv'
                WHERE path = 'Del/z-keep.mkv';
            UPDATE job_files SET outcome = 'reverting', reverted_from = 'lib/n-keep.mkv',
                final_path = 'movies-0008/New/n-keep.mkv' WHERE path = 'New/n-keep.mkv' AND staged_inode IS NOT NULL
                AND outcome = 'processed'""")
        p = self.files(db, "movies-0009")["Del/z-keep.mkv"]
        self.assertEqual((p.decision, p.outcome, p.wanted_path, p.current_path), (None, None, "lib/z-keep.mkv", None))
        self.assertIsNotNone(p.inode)
        [job] = db.jobs.reverting()
        p = self.files(db, job.name)["New/n-keep.mkv"]
        self.assertEqual((p.decision, p.reverted_from, p.current_path),
                         ("processed", "lib/n-keep.mkv", "movies-0008/New/n-keep.mkv"))

    def test_a_file_that_changed_since_its_job_is_two(self):
        """Edited in place after the job took it: the job's row says what it took."""
        db = self.upgrade("UPDATE files SET size = 999 WHERE path = 'New/n-keep.mkv'")
        taken = self.files(db, "movies-0008")["New/n-keep.mkv"]
        self.assertEqual((taken.size, db.files.get("New/n-keep.mkv").size), (3, 999))
        self.assertNotEqual(taken.file_id, db.files.get("New/n-keep.mkv").id)

    def test_a_snapshot_that_can_t_be_read(self):
        """From before 0.8 a processor wasn't named by its source; a damaged one says nothing."""
        for snapshot in ('{"config": {"name": "movies", "input_dir": "/x", "process": "/no/such\'"}}', "{", "[]"):
            conn = sqlite3.connect(self.path)
            conn.execute("UPDATE kv SET value = ? WHERE key = 'config'", (snapshot,))
            conn.commit()
            conn.close()
            self.assertIsNone(old.hopper(old.snapshot(snapshot).get("config")))
        db = self.upgrade()
        job = db.jobs.find("movies-0008")
        self.assertEqual((job.hopper, job.script, job.args), (None, "processor", ["--fast", "two words"]))


if __name__ == "__main__":
    unittest.main()
