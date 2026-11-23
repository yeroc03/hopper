"""The database: every SQL statement hopper runs, and nothing else.

``Database`` opens the file and hands out one small object per table
(``db.files``, ``db.jobs`` ...), so code elsewhere reads like
``db.jobs.active("movies")`` and never contains SQL.

The manager is the only writer. Everyone else (the CLI, the web UI) opens
the database read-only. It uses SQLite's classic rollback journal rather
than WAL, so a reader on a read-only mount can always open it.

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
from typing import Callable, Dict, Iterator, List, Optional

from .model import (Event, Extra, FileRow, FileState, Job, JobFile, JobState, PipelineRow,
                    PostRun)

SCHEMA_VERSION = 1
SCHEMA = (Path(__file__).with_name("schema.sql")).read_text()

# version -> function that upgrades a database from that version to the next
MIGRATIONS: Dict[int, Callable[[sqlite3.Connection], None]] = {}


class DatabaseError(Exception):
    pass


def timestamp(t: float) -> str:
    """Seconds since the epoch as local time with its offset: 2026-11-23T04:52:10-05:00."""
    return datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")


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
        self.pipelines = Pipelines(self)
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


class Pipelines(Table):
    def ensure(self, name: str) -> PipelineRow:
        self.db.execute("INSERT OR IGNORE INTO pipelines (name) VALUES (?)", (name,))
        return self.get(name)

    def get(self, name: str) -> Optional[PipelineRow]:
        row = self.db.one("SELECT * FROM pipelines WHERE name = ?", (name,))
        return PipelineRow.from_row(row) if row else None

    def all(self) -> List[PipelineRow]:
        return [PipelineRow.from_row(r) for r in self.db.all("SELECT * FROM pipelines ORDER BY name")]

    def set_paused(self, name: str, paused: bool) -> None:
        self.db.execute("UPDATE pipelines SET paused = ? WHERE name = ?", (int(paused), name))

    def set_status(self, name: str, status: str, detail: Optional[str] = None) -> bool:
        """Record what the pipeline is doing. True if that changed."""
        row = self.get(name)
        if row and row.status == status and row.status_detail == detail:
            return False
        self.db.execute("UPDATE pipelines SET status = ?, status_detail = ? WHERE name = ?",
                        (status, detail, name))
        return True

    def set_seeded(self, name: str) -> None:
        self.db.execute("UPDATE pipelines SET seeded = 1 WHERE name = ?", (name,))

    def set_reset(self, name: str, mode: str) -> None:
        self.db.execute("UPDATE pipelines SET reset_at = ?, reset_mode = ?, seeded = 1 "
                        "WHERE name = ?", (self.db.now(), mode, name))


class Files(Table):
    def known(self, pipeline: str) -> Dict[str, FileRow]:
        """Every file this pipeline remembers that isn't gone, by path."""
        rows = self.db.all("SELECT * FROM files WHERE pipeline = ? AND state != ?",
                           (pipeline, FileState.GONE))
        return {r["path"]: FileRow.from_row(r) for r in rows}

    def get(self, pipeline: str, path: str) -> Optional[FileRow]:
        row = self.db.one("SELECT * FROM files WHERE pipeline = ? AND path = ?", (pipeline, path))
        return FileRow.from_row(row) if row else None

    def arrived(self, pipeline: str, path: str, inode: int, size: int, mtime_ns: int,
                state: str = FileState.WAITING) -> None:
        """A new file, or a new one under a known path (a new inode)."""
        now = self.db.now()
        self.db.execute(
            "INSERT INTO files (pipeline, path, inode, size, mtime_ns, state, first_seen, "
            "last_change, job_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL) "
            "ON CONFLICT (pipeline, path) DO UPDATE SET inode = excluded.inode, "
            "size = excluded.size, mtime_ns = excluded.mtime_ns, state = excluded.state, "
            "first_seen = excluded.first_seen, last_change = excluded.last_change, job_id = NULL",
            (pipeline, path, inode, size, mtime_ns, state, now, now))

    def changed(self, file_id: int, size: int, mtime_ns: int) -> None:
        """Same file, still being written (or touched)."""
        self.db.execute("UPDATE files SET size = ?, mtime_ns = ?, last_change = ? WHERE id = ?",
                        (size, mtime_ns, self.db.now(), file_id))

    def set_state(self, ids: List[int], state: str, job_id: Optional[int] = None) -> None:
        for fid in ids:
            self.db.execute("UPDATE files SET state = ?, job_id = ? WHERE id = ?",
                            (state, job_id, fid))

    def gone(self, file_id: int) -> None:
        self.db.execute("UPDATE files SET state = ?, last_change = ? WHERE id = ?",
                        (FileState.GONE, self.db.now(), file_id))

    def waiting(self, pipeline: str) -> List[FileRow]:
        rows = self.db.all("SELECT * FROM files WHERE pipeline = ? AND state = ? "
                           "ORDER BY first_seen, path", (pipeline, FileState.WAITING))
        return [FileRow.from_row(r) for r in rows]

    def in_job(self, job_id: int) -> List[FileRow]:
        rows = self.db.all("SELECT * FROM files WHERE job_id = ? AND state = ?",
                           (job_id, FileState.IN_JOB))
        return [FileRow.from_row(r) for r in rows]

    def count(self, pipeline: str, state: str) -> int:
        row = self.db.one("SELECT COUNT(*) AS n FROM files WHERE pipeline = ? AND state = ?",
                          (pipeline, state))
        return row["n"]

    def handle_all(self, pipeline: str) -> int:
        """`reset now`: everything waiting counts as handled. Returns how many were waiting."""
        n = self.count(pipeline, FileState.WAITING)
        self.db.execute("UPDATE files SET state = ? WHERE pipeline = ? AND state = ?",
                        (FileState.HANDLED, pipeline, FileState.WAITING))
        return n

    def forget(self, pipeline: str) -> None:
        """`reset null`: remember nothing, so the next scan finds everything new."""
        self.db.execute("DELETE FROM files WHERE pipeline = ? AND state != ?",
                        (pipeline, FileState.IN_JOB))


class Jobs(Table):
    def create(self, kind: str, pipeline: str, **fields) -> Job:
        row = self.db.one("SELECT COALESCE(MAX(number), 0) + 1 AS n FROM jobs WHERE kind = ?",
                          (kind,))
        cols = {"kind": kind, "number": row["n"], "pipeline": pipeline,
                "state": JobState.STAGING, "created_at": self.db.now(), **fields}
        names = ", ".join(cols)
        marks = ", ".join("?" for _ in cols)
        cur = self.db.execute(f"INSERT INTO jobs ({names}) VALUES ({marks})", tuple(cols.values()))
        return self.get(cur.lastrowid)

    def get(self, job_id: int) -> Optional[Job]:
        row = self.db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
        return Job.from_row(row) if row else None

    def find(self, kind: str, number: int) -> Optional[Job]:
        row = self.db.one("SELECT * FROM jobs WHERE kind = ? AND number = ?", (kind, number))
        return Job.from_row(row) if row else None

    def update(self, job_id: int, **fields) -> None:
        if "counts" in fields and isinstance(fields["counts"], dict):
            fields["counts"] = json.dumps(fields["counts"], sort_keys=True)
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(f"UPDATE jobs SET {sets} WHERE id = ?", (*fields.values(), job_id))

    def active(self, pipeline: str) -> Optional[Job]:
        marks = ", ".join("?" for _ in JobState.ACTIVE)
        row = self.db.one(f"SELECT * FROM jobs WHERE pipeline = ? AND state IN ({marks}) "
                          "ORDER BY id LIMIT 1", (pipeline, *JobState.ACTIVE))
        return Job.from_row(row) if row else None

    def recent(self, kind: Optional[str] = None, limit: int = 20, before: Optional[int] = None,
               pipeline: Optional[str] = None) -> List[Job]:
        where, args = [], []
        if kind:
            where.append("kind = ?"), args.append(kind)
        if before:
            where.append("id < ?"), args.append(before)
        if pipeline:
            where.append("pipeline = ?"), args.append(pipeline)
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        rows = self.db.all(f"SELECT * FROM jobs {clause} ORDER BY id DESC LIMIT ?",
                           (*args, limit))
        return [Job.from_row(r) for r in rows]

    def with_leftovers(self, limit: int = 50, pipeline: Optional[str] = None) -> List[Job]:
        """Finished real jobs that sent files to their unprocessed folder, newest first."""
        extra = "AND j.pipeline = ?" if pipeline else ""
        args = (pipeline,) if pipeline else ()
        rows = self.db.all(
            "SELECT DISTINCT j.* FROM jobs j JOIN job_files f ON f.job_id = j.id "
            f"WHERE j.kind = 'job' AND f.outcome = 'unprocessed' {extra} "
            "ORDER BY j.id DESC LIMIT ?", (*args, limit))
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

    def clear_outcomes(self, job_id: int) -> None:
        """Forget what an interrupted attempt decided, except for files already lost."""
        self.db.execute("UPDATE job_files SET outcome = NULL, final_path = NULL, reason = NULL, "
                        "staged_inode = NULL, staged_gen = NULL WHERE job_id = ? AND "
                        "(outcome IS NULL OR outcome != 'lost')", (job_id,))


class Extras(Table):
    def add(self, job_id: int, path: str, outcome: str, reason: Optional[str] = None,
            final_path: Optional[str] = None) -> None:
        self.db.execute("INSERT OR REPLACE INTO job_extras (job_id, path, outcome, final_path, "
                        "reason) VALUES (?, ?, ?, ?, ?)",
                        (job_id, path, outcome, final_path, reason))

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


class History(Table):
    def add(self, event: str, pipeline: Optional[str] = None, job: Optional[str] = None,
            detail: Optional[str] = None) -> None:
        self.db.execute("INSERT INTO history (at, pipeline, job, event, detail) "
                        "VALUES (?, ?, ?, ?, ?)", (self.db.now(), pipeline, job, event, detail))

    def recent(self, limit: int = 50, before: Optional[int] = None,
               pipeline: Optional[str] = None, job: Optional[str] = None) -> List[Event]:
        where, args = [], []
        if before:
            where.append("id < ?"), args.append(before)
        if pipeline:
            where.append("pipeline = ?"), args.append(pipeline)
        if job:
            where.append("job = ?"), args.append(job)
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        rows = self.db.all(f"SELECT * FROM history {clause} ORDER BY id DESC LIMIT ?",
                           (*args, limit))
        return [Event.from_row(r) for r in rows]
