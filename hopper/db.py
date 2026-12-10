"""The database: every SQL statement hopper runs, and nothing else.

``Database`` opens the file and hands out one small object per table
(``db.files``, ``db.jobs`` ...), so code elsewhere reads like
``db.jobs.active()`` and never contains SQL.

The manager is the only writer. Everyone else (the CLI, the web UI) opens
the database read-only. It uses SQLite's classic rollback journal rather
than WAL, so a reader on a read-only mount can always open it.

Each statement outside ``transaction()`` is its own commit, and a commit
waits for the disk (an fsync, tens of milliseconds on a NAS's disks). So
code that records many files at once does it in one transaction, keeping to
the rule that what must be on record before a file moves is committed
before it moves.

Schema changes: bump SCHEMA_VERSION, add a function to MIGRATIONS that
upgrades the previous version in place, update schema.sql, and test the
upgrade. A user's live database must upgrade without being recreated.
"""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Tuple

from .model import (KIND_JOB, Event, Extra, FileRow, FileState, Job, JobFile, JobState, Outcome,
                    PostRun, StateRow, job_name)

SCHEMA_VERSION = 3
SCHEMA = (Path(__file__).with_name("schema.sql")).read_text()


class DatabaseError(Exception):
    pass


def timestamp(t: float) -> str:
    """Seconds since the epoch as local time with its offset: 2026-11-23T04:52:10-05:00."""
    return datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")


def _from_v1(conn: sqlite3.Connection) -> None:
    """0.1 -> 0.2: one hopper per database. The pipelines table becomes the one-row
    state table, the pipeline columns go, jobs get names, job_files gets `removed`.
    Jobs from 0.1 keep the names their folders already have (job-0017, dry-0003)."""
    names = [r[0] for r in conn.execute("SELECT name FROM pipelines ORDER BY name")]
    if len(names) > 1:
        raise DatabaseError(
            f"this database holds several pipelines ({', '.join(names)}); hopper 0.2 runs one "
            "folder per container, so give each its own data folder and start them afresh")
    conn.execute("""CREATE TABLE state (
        id INTEGER PRIMARY KEY CHECK (id = 1), paused INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'idle', status_detail TEXT,
        seeded INTEGER NOT NULL DEFAULT 0, reset_at TEXT, reset_mode TEXT)""")
    conn.execute("INSERT INTO state (id, paused, status, status_detail, seeded, reset_at, "
                 "reset_mode) SELECT 1, paused, status, status_detail, seeded, reset_at, "
                 "reset_mode FROM pipelines")
    conn.execute("INSERT OR IGNORE INTO state (id) VALUES (1)")
    conn.execute("DROP TABLE pipelines")

    conn.execute("ALTER TABLE files RENAME TO files_v1")
    conn.execute("DROP INDEX IF EXISTS files_state")
    conn.execute("""CREATE TABLE files (
        id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, inode INTEGER NOT NULL,
        size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, state TEXT NOT NULL,
        first_seen TEXT NOT NULL, last_change TEXT NOT NULL, job_id INTEGER)""")
    conn.execute("INSERT INTO files SELECT id, path, inode, size, mtime_ns, state, first_seen, "
                 "last_change, job_id FROM files_v1")
    conn.execute("DROP TABLE files_v1")
    conn.execute("CREATE INDEX files_state ON files (state)")

    conn.execute("ALTER TABLE jobs RENAME TO jobs_v1")
    conn.execute("""CREATE TABLE jobs (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL,
        number INTEGER NOT NULL, state TEXT NOT NULL, attempt INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL, process_script TEXT, process_args TEXT, script_sha256 TEXT,
        started_at TEXT, finished_at TEXT, exit_code INTEGER, reason TEXT, progress TEXT,
        folder TEXT, post_index INTEGER NOT NULL DEFAULT 0, counts TEXT, source TEXT,
        file_limit INTEGER, report TEXT, UNIQUE (kind, number))""")
    conn.execute("INSERT INTO jobs SELECT id, kind || '-' || printf('%04d', number), kind, "
                 "number, state, attempt, created_at, process_script, process_args, "
                 "script_sha256, started_at, finished_at, exit_code, reason, progress, folder, "
                 "post_index, counts, source, file_limit, report FROM jobs_v1")
    conn.execute("DROP TABLE jobs_v1")

    conn.execute("ALTER TABLE job_files ADD COLUMN removed TEXT")

    conn.execute("ALTER TABLE history RENAME TO history_v1")
    conn.execute("DROP INDEX IF EXISTS history_pipeline")
    conn.execute("""CREATE TABLE history (
        id INTEGER PRIMARY KEY, at TEXT NOT NULL, job TEXT, event TEXT NOT NULL, detail TEXT)""")
    conn.execute("INSERT INTO history SELECT id, at, job, event, detail FROM history_v1")
    conn.execute("DROP TABLE history_v1")
    conn.execute("CREATE INDEX history_job ON history (job, id)")


def _from_v2(conn: sqlite3.Connection) -> None:
    """0.2 -> 0.3: revert. Each input and extra remembers when revert took it out of the
    output folder and where it had been; extras keep their identity as placed (inputs
    already had theirs: staged_inode). Indexes for following a file between hoppers."""
    for column in ("reverted TEXT", "reverted_from TEXT"):
        conn.execute(f"ALTER TABLE job_files ADD COLUMN {column}")
    for column in ("inode INTEGER", "gen INTEGER", "reverted TEXT", "reverted_from TEXT"):
        conn.execute(f"ALTER TABLE job_extras ADD COLUMN {column}")
    conn.execute("CREATE INDEX job_files_path ON job_files (path)")
    conn.execute("CREATE INDEX job_files_final ON job_files (final_path)")
    conn.execute("CREATE INDEX job_extras_final ON job_extras (final_path)")


# version -> function that upgrades a database from that version to the next
MIGRATIONS: Dict[int, Callable[[sqlite3.Connection], None]] = {1: _from_v1, 2: _from_v2}


class Database:
    def __init__(self, path: Path, readonly: bool = False,
                 clock: Callable[[], float] = time.time):
        self.path = Path(path)
        self.readonly = readonly
        self.clock = clock
        if readonly:
            if not self.path.exists():
                raise DatabaseError(f"no database at {self.path} yet: has the hopper started?")
            uri = f"file:{self.path}?mode=ro"
            self.conn = sqlite3.connect(uri, uri=True, timeout=10, isolation_level=None)
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA busy_timeout = 10000")
        if not readonly:
            try:
                self.conn.execute("PRAGMA journal_mode = DELETE")
                self._create_or_upgrade()
            except BaseException:
                self.conn.close()
                raise
        self.kv = KV(self)
        self.state = State(self)
        self.files = Files(self)
        self.jobs = Jobs(self)
        self.job_files = JobFiles(self)
        self.extras = Extras(self)
        self.post_runs = PostRuns(self)
        self.history = History(self)

    # -- plumbing --------------------------------------------------------------------------

    def now(self) -> str:
        return timestamp(self.clock())

    def execute(self, sql: str, args=()) -> sqlite3.Cursor:
        return self.conn.execute(sql, args)

    def all(self, sql: str, args=()) -> List[sqlite3.Row]:
        return self.conn.execute(sql, args).fetchall()

    def one(self, sql: str, args=()) -> Optional[sqlite3.Row]:
        return self.conn.execute(sql, args).fetchone()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Several statements that must all happen, or none."""
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        self.conn.execute("COMMIT")

    def close(self) -> None:
        self.conn.close()

    def version(self) -> int:
        row = self.one("SELECT value FROM kv WHERE key = 'schema_version'")
        return int(row["value"]) if row else 0

    def _create_or_upgrade(self) -> None:
        exists = self.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='kv'")
        if not exists:
            self.conn.executescript(SCHEMA)
            self.execute("INSERT INTO kv (key, value) VALUES ('schema_version', ?)",
                         (str(SCHEMA_VERSION),))
            return
        version = self.version()
        if version > SCHEMA_VERSION:
            raise DatabaseError(f"{self.path} is schema version {version}, newer than this "
                                f"hopper ({SCHEMA_VERSION}). Upgrade hopper.")
        while version < SCHEMA_VERSION:
            with self.transaction():
                MIGRATIONS[version](self.conn)
                version += 1
                self.execute("UPDATE kv SET value = ? WHERE key = 'schema_version'",
                             (str(version),))


class Table:
    def __init__(self, db: Database):
        self.db = db


class KV(Table):
    def get(self, key: str) -> Optional[str]:
        row = self.db.one("SELECT value FROM kv WHERE key = ?", (key,))
        return row["value"] if row else None

    def set(self, key: str, value: str) -> None:
        self.db.execute("INSERT INTO kv (key, value) VALUES (?, ?) "
                        "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, value))


class State(Table):
    """The hopper's own state: one row."""

    def get(self) -> StateRow:
        row = self.db.one("SELECT * FROM state WHERE id = 1")
        return StateRow.from_row(row) if row else StateRow(paused=0, status="idle")

    def set_paused(self, paused: bool) -> None:
        self.db.execute("UPDATE state SET paused = ? WHERE id = 1", (int(paused),))

    def set_status(self, status: str, detail: Optional[str] = None) -> bool:
        """Record what the hopper is doing. True if that changed."""
        row = self.get()
        if row.status == status and row.status_detail == detail:
            return False
        self.db.execute("UPDATE state SET status = ?, status_detail = ? WHERE id = 1",
                        (status, detail))
        return True

    def set_seeded(self) -> None:
        self.db.execute("UPDATE state SET seeded = 1 WHERE id = 1")

    def set_reset(self, mode: str) -> None:
        self.db.execute("UPDATE state SET reset_at = ?, reset_mode = ?, seeded = 1 WHERE id = 1",
                        (self.db.now(), mode))


class Files(Table):
    def known(self) -> Dict[str, FileRow]:
        """Every file remembered that isn't gone, by path."""
        rows = self.db.all("SELECT * FROM files WHERE state != ?", (FileState.GONE,))
        return {r["path"]: FileRow.from_row(r) for r in rows}

    def get(self, path: str) -> Optional[FileRow]:
        row = self.db.one("SELECT * FROM files WHERE path = ?", (path,))
        return FileRow.from_row(row) if row else None

    def arrived(self, path: str, inode: int, size: int, mtime_ns: int,
                state: str = FileState.WAITING) -> None:
        """A new file, or a new one under a known path (a new inode)."""
        now = self.db.now()
        self.db.execute(
            "INSERT INTO files (path, inode, size, mtime_ns, state, first_seen, last_change, "
            "job_id) VALUES (?, ?, ?, ?, ?, ?, ?, NULL) "
            "ON CONFLICT (path) DO UPDATE SET inode = excluded.inode, "
            "size = excluded.size, mtime_ns = excluded.mtime_ns, state = excluded.state, "
            "first_seen = excluded.first_seen, last_change = excluded.last_change, job_id = NULL",
            (path, inode, size, mtime_ns, state, now, now))

    def changed(self, file_id: int, size: int, mtime_ns: int) -> None:
        """Same file, still being written (or touched)."""
        self.db.execute("UPDATE files SET size = ?, mtime_ns = ?, last_change = ? WHERE id = ?",
                        (size, mtime_ns, self.db.now(), file_id))

    def set_state(self, ids: List[int], state: str, job_id: Optional[int] = None) -> None:
        self.db.conn.executemany("UPDATE files SET state = ?, job_id = ? WHERE id = ?",
                                 [(state, job_id, fid) for fid in ids])

    def gone(self, file_id: int) -> None:
        self.db.execute("UPDATE files SET state = ?, last_change = ? WHERE id = ?",
                        (FileState.GONE, self.db.now(), file_id))

    def waiting(self) -> List[FileRow]:
        rows = self.db.all("SELECT * FROM files WHERE state = ? ORDER BY first_seen, path",
                           (FileState.WAITING,))
        return [FileRow.from_row(r) for r in rows]

    def count(self, state: str) -> int:
        return self.db.one("SELECT COUNT(*) AS n FROM files WHERE state = ?", (state,))["n"]

    def handle_all(self) -> int:
        """`reset now`: everything waiting counts as handled. Returns how many were waiting."""
        n = self.count(FileState.WAITING)
        self.db.execute("UPDATE files SET state = ? WHERE state = ?",
                        (FileState.HANDLED, FileState.WAITING))
        return n

    def forget(self) -> None:
        """`reset all`: remember nothing, so the next scan finds everything new."""
        self.db.execute("DELETE FROM files WHERE state != ?", (FileState.IN_JOB,))


class Jobs(Table):
    def create(self, kind: str, hopper: str, **fields) -> Job:
        """A new job or dry run, numbered after the last of its kind, named after its hopper."""
        number = self.db.one("SELECT COALESCE(MAX(number), 0) + 1 AS n FROM jobs WHERE kind = ?",
                             (kind,))["n"]
        cols = {"name": job_name(hopper, kind, number), "kind": kind, "number": number,
                "state": JobState.STAGING, "created_at": self.db.now(), **fields}
        names = ", ".join(cols)
        marks = ", ".join("?" for _ in cols)
        cur = self.db.execute(f"INSERT INTO jobs ({names}) VALUES ({marks})", tuple(cols.values()))
        return self.get(cur.lastrowid)

    def get(self, job_id: int) -> Optional[Job]:
        row = self.db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
        return Job.from_row(row) if row else None

    def find(self, ref) -> Optional[Job]:
        """A job by what it's called: (kind, number), or its full name."""
        if isinstance(ref, tuple):
            row = self.db.one("SELECT * FROM jobs WHERE kind = ? AND number = ?", ref)
        else:
            row = self.db.one("SELECT * FROM jobs WHERE name = ?", (ref,))
        return Job.from_row(row) if row else None

    def update(self, job_id: int, **fields) -> None:
        if "counts" in fields and isinstance(fields["counts"], dict):
            fields["counts"] = json.dumps(fields["counts"], sort_keys=True)
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(f"UPDATE jobs SET {sets} WHERE id = ?", (*fields.values(), job_id))

    def active(self) -> Optional[Job]:
        marks = ", ".join("?" for _ in JobState.ACTIVE)
        row = self.db.one(f"SELECT * FROM jobs WHERE state IN ({marks}) ORDER BY id LIMIT 1",
                          JobState.ACTIVE)
        return Job.from_row(row) if row else None

    def queued(self) -> Optional[Job]:
        """The dry run waiting longest for the hopper to be free."""
        row = self.db.one("SELECT * FROM jobs WHERE state = ? ORDER BY id LIMIT 1",
                          (JobState.QUEUED,))
        return Job.from_row(row) if row else None

    def recent(self, kind: Optional[str] = None, limit: int = 20,
               before: Optional[int] = None) -> List[Job]:
        where, args = [], []
        if kind:
            where.append("kind = ?"), args.append(kind)
        if before:
            where.append("id < ?"), args.append(before)
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        rows = self.db.all(f"SELECT * FROM jobs {clause} ORDER BY id DESC LIMIT ?",
                           (*args, limit))
        return [Job.from_row(r) for r in rows]

    def with_leftovers(self, limit: int = 50) -> List[Job]:
        """Real jobs with files still waiting in the unprocessed folder (inputs, or files
        their processor made), newest first."""
        rows = self.db.all(
            "SELECT * FROM jobs WHERE kind = ? AND id IN (SELECT job_id FROM job_files "
            "WHERE outcome = ? UNION SELECT job_id FROM job_extras WHERE outcome = ?) "
            "ORDER BY id DESC LIMIT ?",
            (KIND_JOB, Outcome.UNPROCESSED, Outcome.UNPROCESSED, limit))
        return [Job.from_row(r) for r in rows]

    def reverting(self) -> List[Job]:
        """Jobs a revert was carrying out when it was cut off."""
        rows = self.db.all(
            "SELECT * FROM jobs WHERE id IN (SELECT job_id FROM job_files WHERE outcome = ? "
            "UNION SELECT job_id FROM job_extras WHERE outcome = ?) ORDER BY id",
            (Outcome.REVERTING, Outcome.REVERTING))
        return [Job.from_row(r) for r in rows]


class JobFiles(Table):
    def add(self, job_id: int, path: str, inode: int, size: int, mtime_ns: int) -> None:
        self.db.execute("INSERT OR REPLACE INTO job_files (job_id, path, inode, size, mtime_ns) "
                        "VALUES (?, ?, ?, ?, ?)", (job_id, path, inode, size, mtime_ns))

    def staged(self, job_id: int, path: str, staged_inode: Optional[int],
               staged_gen: Optional[int] = None) -> None:
        self.db.execute("UPDATE job_files SET staged_inode = ?, staged_gen = ? "
                        "WHERE job_id = ? AND path = ?", (staged_inode, staged_gen, job_id, path))

    def remove(self, job_id: int, path: str) -> None:
        self.db.execute("DELETE FROM job_files WHERE job_id = ? AND path = ?", (job_id, path))

    def for_job(self, job_id: int) -> List[JobFile]:
        rows = self.db.all("SELECT * FROM job_files WHERE job_id = ? ORDER BY path", (job_id,))
        return [JobFile.from_row(r) for r in rows]

    def decide(self, job_id: int, path: str, outcome: Optional[str],
               final_path: Optional[str] = None, reason: Optional[str] = None) -> None:
        self.db.execute("UPDATE job_files SET outcome = ?, final_path = ?, reason = ? "
                        "WHERE job_id = ? AND path = ?",
                        (outcome, final_path, reason, job_id, path))

    def mark_removed(self, job_id: int, path: str) -> None:
        """The built-in delete removed this input's original from the input folder."""
        self.db.execute("UPDATE job_files SET removed = ? WHERE job_id = ? AND path = ?",
                        (self.db.now(), job_id, path))

    def set_reverting(self, job_id: int, path: str, final_path: str,
                      reverted_from: Optional[str]) -> None:
        """Revert is about to move it: to final_path (in the unprocessed folder), from
        reverted_from (in the output folder; None for a consumed input)."""
        self.db.execute("UPDATE job_files SET outcome = ?, final_path = ?, reverted_from = ? "
                        "WHERE job_id = ? AND path = ?",
                        (Outcome.REVERTING, final_path, reverted_from, job_id, path))

    def set_reverted(self, job_id: int, path: str, reason: str) -> None:
        """Revert moved it: it's in the unprocessed folder now, raw."""
        self.db.execute("UPDATE job_files SET outcome = ?, reason = ?, reverted = ? "
                        "WHERE job_id = ? AND path = ?",
                        (Outcome.UNPROCESSED, reason, self.db.now(), job_id, path))

    def unrevert(self, job_id: int, path: str, outcome: str, final_path: Optional[str]) -> None:
        """Revert couldn't move it after all: back to what it was."""
        self.db.execute("UPDATE job_files SET outcome = ?, final_path = ?, reverted_from = NULL "
                        "WHERE job_id = ? AND path = ?", (outcome, final_path, job_id, path))

    def taking(self, path: str, inode: int) -> List[Tuple[Job, JobFile]]:
        """The jobs that took this file (by its path in the input folder and its inode)."""
        rows = self.db.all("SELECT * FROM job_files WHERE path = ? AND inode = ? ORDER BY job_id",
                           (path, inode))
        return _with_jobs(self.db, rows, JobFile)

    def placing(self, final_path: str, inode: int) -> List[Tuple[Job, JobFile]]:
        """The jobs that placed this file in the output folder (as final_path, still there
        or reverted since)."""
        rows = self.db.all(
            "SELECT * FROM job_files WHERE staged_inode = ? AND ((final_path = ? AND outcome = ?) "
            "OR reverted_from = ?) ORDER BY job_id",
            (inode, final_path, Outcome.PROCESSED, final_path))
        return _with_jobs(self.db, rows, JobFile)

    def waiting(self) -> List[JobFile]:
        """Inputs of finished real jobs still recorded in the unprocessed folder, oldest
        job first. (Not a running job's: it's still deciding, and its postprocess steps
        may yet delete some.)"""
        rows = self.db.all(
            "SELECT f.* FROM job_files f JOIN jobs j ON j.id = f.job_id "
            "WHERE f.outcome = ? AND f.final_path IS NOT NULL AND j.kind = ? "
            "AND j.state IN (?, ?) ORDER BY f.job_id, f.path",
            (Outcome.UNPROCESSED, KIND_JOB, *JobState.FINISHED))
        return [JobFile.from_row(r) for r in rows]

    def leftovers(self) -> Tuple[int, int]:
        """How many files are waiting in the unprocessed folder (inputs, and files processors
        made, in _extras/), and from how many jobs. Real jobs only: a dry run's
        "unprocessed" is what it would have left."""
        row = self.db.one(
            "SELECT COUNT(*) AS files, COUNT(DISTINCT w.job_id) AS jobs FROM ("
            "SELECT job_id FROM job_files WHERE outcome = ? UNION ALL "
            "SELECT job_id FROM job_extras WHERE outcome = ?) w "
            "JOIN jobs j ON j.id = w.job_id WHERE j.kind = ?",
            (Outcome.UNPROCESSED, Outcome.UNPROCESSED, KIND_JOB))
        return row["files"], row["jobs"]

    def clear_outcomes(self, job_id: int) -> None:
        """Forget what an interrupted attempt decided, except for files already lost."""
        self.db.execute("UPDATE job_files SET outcome = NULL, final_path = NULL, reason = NULL, "
                        "staged_inode = NULL, staged_gen = NULL WHERE job_id = ? AND "
                        "(outcome IS NULL OR outcome != 'lost')", (job_id,))


class Extras(Table):
    def add(self, job_id: int, path: str, outcome: str, reason: Optional[str] = None,
            final_path: Optional[str] = None) -> None:
        """Record (or update) a file the script made; its identity and revert columns stay."""
        self.db.execute("INSERT INTO job_extras (job_id, path, outcome, final_path, reason) "
                        "VALUES (?, ?, ?, ?, ?) ON CONFLICT (job_id, path) DO UPDATE SET "
                        "outcome = excluded.outcome, final_path = excluded.final_path, "
                        "reason = excluded.reason",
                        (job_id, path, outcome, final_path, reason))

    def identify(self, job_id: int, path: str, inode: Optional[int], gen: Optional[int]) -> None:
        self.db.execute("UPDATE job_extras SET inode = ?, gen = ? WHERE job_id = ? AND path = ?",
                        (inode, gen, job_id, path))

    def set_reverting(self, job_id: int, path: str, final_path: str, reverted_from: str) -> None:
        self.db.execute("UPDATE job_extras SET outcome = ?, final_path = ?, reverted_from = ? "
                        "WHERE job_id = ? AND path = ?",
                        (Outcome.REVERTING, final_path, reverted_from, job_id, path))

    def set_reverted(self, job_id: int, path: str, reason: str) -> None:
        self.db.execute("UPDATE job_extras SET outcome = ?, reason = ?, reverted = ? "
                        "WHERE job_id = ? AND path = ?",
                        (Outcome.UNPROCESSED, reason, self.db.now(), job_id, path))

    def unrevert(self, job_id: int, path: str, final_path: str) -> None:
        self.db.execute("UPDATE job_extras SET outcome = ?, final_path = ?, reverted_from = NULL "
                        "WHERE job_id = ? AND path = ?",
                        (Outcome.PROCESSED, final_path, job_id, path))

    def waiting(self) -> List[Extra]:
        """Files processors made that wait in the unprocessed folder (_extras/), as
        ``JobFiles.waiting`` has it for inputs."""
        rows = self.db.all(
            "SELECT x.* FROM job_extras x JOIN jobs j ON j.id = x.job_id "
            "WHERE x.outcome = ? AND x.final_path IS NOT NULL AND j.kind = ? "
            "AND j.state IN (?, ?) ORDER BY x.job_id, x.path",
            (Outcome.UNPROCESSED, KIND_JOB, *JobState.FINISHED))
        return [Extra.from_row(r) for r in rows]

    def placing(self, final_path: str, inode: int) -> List[Tuple[Job, Extra]]:
        """The jobs whose script made this file and placed it as final_path."""
        rows = self.db.all(
            "SELECT * FROM job_extras WHERE inode = ? AND ((final_path = ? AND outcome = ?) "
            "OR reverted_from = ?) ORDER BY job_id",
            (inode, final_path, Outcome.PROCESSED, final_path))
        return _with_jobs(self.db, rows, Extra)

    def for_job(self, job_id: int) -> List[Extra]:
        rows = self.db.all("SELECT * FROM job_extras WHERE job_id = ? ORDER BY path", (job_id,))
        return [Extra.from_row(r) for r in rows]


class PostRuns(Table):
    def start(self, job_id: int, position: int, script: str) -> int:
        cur = self.db.execute("INSERT INTO post_runs (job_id, position, script, started_at) "
                              "VALUES (?, ?, ?, ?)", (job_id, position, script, self.db.now()))
        return cur.lastrowid

    def finish(self, run_id: int, exit_code: Optional[int], reason: Optional[str] = None) -> None:
        self.db.execute("UPDATE post_runs SET finished_at = ?, exit_code = ?, reason = ? "
                        "WHERE id = ?", (self.db.now(), exit_code, reason, run_id))

    def for_job(self, job_id: int) -> List[PostRun]:
        rows = self.db.all("SELECT * FROM post_runs WHERE job_id = ? ORDER BY id", (job_id,))
        return [PostRun.from_row(r) for r in rows]


def _with_jobs(db: Database, rows, cls) -> list:
    """Each row (of job_files or job_extras) with its job: real jobs only, not dry runs."""
    found = []
    for r in rows:
        job = db.jobs.get(r["job_id"])
        if job is not None and job.kind == KIND_JOB:
            found.append((job, cls.from_row(r)))
    return found


class History(Table):
    def add(self, event: str, job: Optional[str] = None, detail: Optional[str] = None) -> None:
        self.db.execute("INSERT INTO history (at, job, event, detail) VALUES (?, ?, ?, ?)",
                        (self.db.now(), job, event, detail))

    def recent(self, limit: int = 50, before: Optional[int] = None,
               job: Optional[str] = None) -> List[Event]:
        where, args = [], []
        if before:
            where.append("id < ?"), args.append(before)
        if job:
            where.append("job = ?"), args.append(job)
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        rows = self.db.all(f"SELECT * FROM history {clause} ORDER BY id DESC LIMIT ?",
                           (*args, limit))
        return [Event.from_row(r) for r in rows]
