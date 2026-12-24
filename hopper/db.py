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
upgrade. A user's live database must upgrade without being recreated; the
one it was is kept beside it first (``hopper.db.v3``).
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Tuple

from . import old
from .model import (KIND_DRY, KIND_JOB, Event, FileRow, FileState, Job, JobState, Outcome, Pass, PostRun, Ran,
                    Reason, StateRow, job_name)
from .spec import contract, resolved

SCHEMA_VERSION = 4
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


def _from_v3(conn: sqlite3.Connection) -> None:
    """0.12 -> 0.13: each fact in one place. Every table is made afresh and filled from the
    old ones: files get a row per arrival, which a job's files point at; the files a job took
    and the ones it made become one table; why a file was set aside goes to reasons, apart
    from what has happened to it since; and the hopper's configuration gets a table of its own.

    What was never written down isn't made up. A job is given a configuration only if it ran
    what the hopper's says; otherwise it keeps what it ran, by name (jobs.process)."""
    for index in ("files_state", "job_files_path", "job_files_final", "job_extras_final", "history_job"):
        conn.execute(f"DROP INDEX IF EXISTS {index}")
    for table in ("kv", "state", "files", "jobs", "job_files", "job_extras", "post_runs", "history"):
        conn.execute(f"ALTER TABLE {table} RENAME TO old_{table}")
    for statement in _statements(SCHEMA):               # (a schema 5 will need this one kept for here)
        conn.execute(statement)

    conn.execute("INSERT INTO kv SELECT key, value FROM old_kv WHERE key NOT IN "
                 "('config', 'processor', 'version')")
    conn.execute("DELETE FROM state")
    conn.execute("INSERT INTO state (id, paused, status, status_detail, seeded, reset_at, reset_mode) "
                 "SELECT id, paused, status, status_detail, seeded, reset_at, reset_mode FROM old_state")
    conn.execute("INSERT INTO history SELECT id, at, job, event, detail FROM old_history")
    jobs = _jobs_from_v3(conn)
    conn.execute("INSERT INTO post_runs SELECT id, job_id, position, script, started_at, finished_at, "
                 "exit_code, reason FROM old_post_runs WHERE job_id IN (SELECT id FROM jobs)")
    _files_from_v3(conn, jobs)
    for table in ("kv", "state", "files", "jobs", "job_files", "job_extras", "post_runs", "history"):
        conn.execute(f"DROP TABLE old_{table}")


def _statements(script: str) -> Iterator[str]:
    """A script's statements, one by one: executescript would commit first, and an upgrade is
    one transaction."""
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            yield statement
            statement = ""


def _jobs_from_v3(conn: sqlite3.Connection) -> Dict[int, sqlite3.Row]:
    """The jobs, each with the configuration it ran with where that can be told: its processor
    and arguments are the hopper's. A row of configs for each version of the code that ran."""
    raw = conn.execute("SELECT value FROM old_kv WHERE key = 'config'").fetchone()
    hopper = old.hopper(old.snapshot(raw[0] if raw else None).get("config"))
    item = None
    if hopper is not None:
        try:                                            # nothing was hashed before schema 4
            item = resolved.line(resolved.item(replace(hopper, settings={**hopper.settings, "HOPPER_HASH": "none"})))
        except contract.ContractError:
            pass
    runs = (hopper.process if hopper else None) or contract.read_process(contract.MOVE)
    own = [runs.written or runs.name, *runs.words[1:]]
    configs: Dict[Optional[str], int] = {}              # the code's checksum -> its row
    jobs = {row["id"]: row for row in conn.execute("SELECT * FROM old_jobs ORDER BY id")}
    for job in jobs.values():
        ran = [job["process_script"], *json.loads(job["process_args"] or "[]")] if job["process_script"] else None
        config_id = process = None
        if item is not None and ran == own:
            code = job["script_sha256"]
            if code not in configs:
                about = json.dumps({"written": runs.written})
                configs[code] = conn.execute(
                    "INSERT INTO configs (format, item, code, about, first_used) VALUES (?, ?, ?, ?, ?)",
                    (resolved.FORMAT, item, code, about, job["created_at"])).lastrowid
            config_id = configs[code]
        elif ran:
            process = " ".join(contract.quote(word) for word in ran)
        conn.execute("INSERT INTO jobs (id, name, kind, number, config_id, process, state, attempt, created_at, "
                     "started_at, finished_at, exit_code, reason, progress, folder, post_index, source, file_limit, "
                     "report) SELECT id, name, kind, number, ?, ?, state, attempt, created_at, started_at, "
                     "finished_at, exit_code, reason, progress, folder, post_index, source, file_limit, report "
                     "FROM old_jobs WHERE id = ?", (config_id, process, job["id"]))
    return jobs


def _files_from_v3(conn: sqlite3.Connection, jobs: Mapping[int, sqlite3.Row]) -> None:
    """The files, and what each job did with its own."""
    conn.execute("INSERT INTO files (id, path, inode, size, mtime_ns, state, first_seen, last_change) "
                 "SELECT id, path, inode, size, mtime_ns, state, first_seen, last_change FROM old_files")
    tape = ("path", "inode", "size", "mtime_ns")
    known = {tuple(row[key] for key in tape): row["id"] for row in conn.execute("SELECT * FROM files")}

    def file_of(row: sqlite3.Row, job: sqlite3.Row) -> int:
        """The file a job took: the one the hopper remembers, if it's still as it was then; else
        a row for it as it was, which is gone."""
        key = tuple(row[name] for name in tape)
        is_dry = job["kind"] == KIND_DRY
        if is_dry or key not in known:
            state = FileState.DRY if is_dry else FileState.GONE
            found = conn.execute(
                "INSERT INTO files (path, inode, size, mtime_ns, state, first_seen, last_change) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (*key, state, job["created_at"], row["removed"] or job["created_at"])).lastrowid
            if is_dry:
                return found
            known[key] = found
        if row["removed"]:
            conn.execute("UPDATE files SET removed_at = ? WHERE id = ?", (row["removed"], known[key]))
        return known[key]

    def add(row: sqlite3.Row, job: sqlite3.Row, file_id: Optional[int], made: Optional[str],
            inode: Optional[int], generation: Optional[int]) -> None:
        if job["kind"] == KIND_DRY:
            now = old.dry(row["outcome"], row["final_path"], row["reason"], made)
        else:
            now = old.became(row["outcome"], row["final_path"], row["reason"], row["reverted"],
                             row["reverted_from"], made)
        found = conn.execute(
            "INSERT INTO job_files (job_id, file_id, inode, generation, wanted_path, decision, outcome, "
            "current_path, fate_note, reverted_at, reverted_from) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (job["id"], file_id, inode, generation, now.wanted_path, now.decision, now.outcome, now.current_path,
             now.fate_note, row["reverted"], row["reverted_from"])).lastrowid
        if now.reason:
            at = (now.author and row["reverted"]) or job["finished_at"] or job["created_at"]
            conn.execute("INSERT INTO reasons (job_file_id, author, at, text) VALUES (?, ?, ?, ?)",
                         (found, now.author or job["name"], at, now.reason))

    for row in conn.execute("SELECT * FROM old_job_files ORDER BY job_id, path").fetchall():
        job = jobs.get(row["job_id"])
        if job is not None:
            add(row, job, file_of(row, job), None, row["staged_inode"], row["staged_gen"])
    for row in conn.execute("SELECT * FROM old_job_extras ORDER BY job_id, path").fetchall():
        job = jobs.get(row["job_id"])
        if job is not None:
            add(row, job, None, row["path"], row["inode"], row["gen"])


# version -> function that upgrades a database from that version to the next
MIGRATIONS: Dict[int, Callable[[sqlite3.Connection], None]] = {1: _from_v1, 2: _from_v2, 3: _from_v3}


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
                self.conn.execute("PRAGMA foreign_keys = ON")       # what REFERENCES says is held to
            except BaseException:
                self.conn.close()
                raise
        self.kv = KV(self)
        self.configs = Configs(self)
        self.state = State(self)
        self.files = Files(self)
        self.jobs = Jobs(self)
        self.passes = Passes(self)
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
        if version == SCHEMA_VERSION:
            return
        self._keep(version)
        while version < SCHEMA_VERSION:
            with self.transaction():
                MIGRATIONS[version](self.conn)
                version += 1
                self.execute("UPDATE kv SET value = ? WHERE key = 'schema_version'",
                             (str(version),))
        try:
            self.execute("VACUUM")                      # give the old tables' room back
        except sqlite3.OperationalError:
            pass                                        # no room to do it in: it's only space

    def _keep(self, version: int) -> None:
        """A copy of the database as it was before an upgrade, beside it (hopper.db.v3): it's
        the only record of what was filed where, and an older hopper can still read it."""
        kept = self.path.with_name(f"{self.path.name}.v{version}")
        kept.unlink(missing_ok=True)
        copy = sqlite3.connect(kept)
        try:
            self.conn.backup(copy)
        finally:
            copy.close()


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


class Configs(Table):
    """Every configuration the hopper has run with."""

    def get(self, config_id: Optional[int]) -> Optional[Ran]:
        row = self.db.one("SELECT * FROM configs WHERE id = ?", (config_id,))
        return Ran.from_row(row) if row else None

    def current(self) -> Optional[Ran]:
        """What it runs with now."""
        return self.get(self.db.state.get().config_id)

    def started_with(self, item: str, version: str, written: str) -> Ran:
        """The hopper has started, as this item. Its code isn't in place yet, so until ``in_place``
        says, it's taken to be what it was the last time."""
        for row in self.db.all("SELECT * FROM configs WHERE item = ? AND version = ? ORDER BY id DESC",
                               (item, version)):
            if Ran.from_row(row).said.get("written", "") == written:
                return self._use(row["id"])
        return self._use(self._add(item, version, None, {"written": written}))

    def in_place(self, code: Optional[str], found: Optional[Mapping[str, Any]] = None) -> Ran:
        """The hopper's code is in place: its checksum, and what setup found (None: as it was).
        Another configuration, if that isn't what the last one ran."""
        now = self.current()
        about = now.said if found is None else {"written": now.said.get("written", ""), **found}
        if now.code is None:                            # new, and no job has run with it yet
            self.db.execute("UPDATE configs SET code = ?, about = ? WHERE id = ?",
                            (code, _json(about), now.id))
            return self._use(now.id)
        same = self.db.one("SELECT id FROM configs WHERE item = ? AND version IS ? AND code IS ? AND about = ? "
                           "ORDER BY id DESC", (now.item, now.version, code, _json(about)))
        return self._use(same["id"] if same else self._add(now.item, now.version, code, about))

    def _add(self, item: str, version: str, code: Optional[str], about: Mapping[str, Any]) -> int:
        return self.db.execute(
            "INSERT INTO configs (format, item, version, code, about, first_used) VALUES (?, ?, ?, ?, ?, ?)",
            (resolved.FORMAT, item, version, code, _json(about), self.db.now())).lastrowid

    def _use(self, config_id: int) -> Ran:
        self.db.execute("UPDATE state SET config_id = ? WHERE id = 1", (config_id,))
        return self.get(config_id)


HERE = "state IN ('waiting', 'in_job', 'handled')"      # as the index files_here has it


class Files(Table):
    """The files in the input folder, and the ones that were: a row per arrival."""

    def known(self) -> Dict[str, FileRow]:
        """Every file there now, by path."""
        return {row["path"]: FileRow.from_row(row) for row in self.db.all(f"SELECT * FROM files WHERE {HERE}")}

    def get(self, path: str) -> Optional[FileRow]:
        """The file at a path now."""
        row = self.db.one(f"SELECT * FROM files WHERE path = ? AND {HERE}", (path,))
        return FileRow.from_row(row) if row else None

    def by_id(self, file_id: Optional[int]) -> Optional[FileRow]:
        row = self.db.one("SELECT * FROM files WHERE id = ?", (file_id,))
        return FileRow.from_row(row) if row else None

    def arrived(self, path: str, inode: int, size: int, mtime_ns: int, ctime_ns: Optional[int] = None,
                state: str = FileState.WAITING) -> int:
        """A new file, or a new one under a known path: what was there before is gone."""
        now = self.db.now()
        self.db.execute(f"UPDATE files SET state = ?, last_change = ? WHERE path = ? AND {HERE}",
                        (FileState.GONE, now, path))
        return self.db.execute(
            "INSERT INTO files (path, inode, size, mtime_ns, ctime_ns, state, first_seen, last_change) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (path, inode, size, mtime_ns, ctime_ns, state, now, now)).lastrowid

    def changed(self, row: FileRow, size: int, mtime_ns: int, ctime_ns: Optional[int]) -> None:
        """A waiting file is still being written (or touched). One a job has taken before (it was
        sent through again) keeps its row as that job knew it: this is another version, so
        another arrival."""
        if self.db.one("SELECT 1 FROM job_files WHERE file_id = ? LIMIT 1", (row.id,)):
            self.arrived(row.path, row.inode, size, mtime_ns, ctime_ns, row.state)
            return
        self.db.execute("UPDATE files SET size = ?, mtime_ns = ?, ctime_ns = ?, sha256 = NULL, last_change = ? "
                        "WHERE id = ?", (size, mtime_ns, ctime_ns, self.db.now(), row.id))

    def touched(self, file_id: int, ctime_ns: Optional[int]) -> None:
        """Something about a waiting file changed that its size and time don't show: whatever was
        known of its content isn't any more."""
        self.db.execute("UPDATE files SET ctime_ns = ?, sha256 = NULL WHERE id = ?", (ctime_ns, file_id))

    def discard(self, file_id: int) -> None:
        """A dry run's file that left before it was read."""
        self.db.execute("DELETE FROM files WHERE id = ? AND state = ?", (file_id, FileState.DRY))

    def settled(self, file_id: int, generation: Optional[int], fingerprint: Optional[str]) -> None:
        """A job is taking it: who and what it is, for good."""
        self.db.execute("UPDATE files SET generation = ?, fingerprint = ? WHERE id = ?",
                        (generation, fingerprint, file_id))

    def hashed(self, file_id: int, sha256: str) -> None:
        self.db.execute("UPDATE files SET sha256 = ? WHERE id = ?", (sha256, file_id))

    def unhashed(self, bigger_than: int, still_since: float, limit: int) -> List[FileRow]:
        """Files waiting or in a job, not changed since a time, whose hash isn't known: longest
        there first."""
        rows = self.db.all("SELECT * FROM files WHERE state IN (?, ?) AND sha256 IS NULL AND size > ? "
                           "AND last_change <= ? ORDER BY id LIMIT ?",
                           (FileState.WAITING, FileState.IN_JOB, bigger_than, timestamp(still_since), limit))
        return [FileRow.from_row(row) for row in rows]

    def set_state(self, ids: Iterable[int], state: str) -> None:
        self.db.conn.executemany("UPDATE files SET state = ? WHERE id = ?", [(state, fid) for fid in ids])

    def again(self, row: FileRow, st: os.stat_result) -> None:
        """A file goes through again: as the arrival it is, or as another one if it has been
        changed since a job took it."""
        if (st.st_size, st.st_mtime_ns) == (row.size, row.mtime_ns):
            self.set_state([row.id], FileState.WAITING)
        else:
            self.arrived(row.path, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)

    def handled(self, job_id: int) -> None:
        """A job is done with the files it took."""
        self.db.execute("UPDATE files SET state = ? WHERE state = ? AND id IN "
                        "(SELECT file_id FROM job_files WHERE job_id = ?)",
                        (FileState.HANDLED, FileState.IN_JOB, job_id))

    def gone(self, file_id: int, removed: bool = False) -> None:
        """No longer there. removed: hopper's own delete did it."""
        now = self.db.now()
        self.db.execute("UPDATE files SET state = ?, last_change = ?, removed_at = coalesce(?, removed_at) "
                        "WHERE id = ?", (FileState.GONE, now, now if removed else None, file_id))

    def dry(self, path: str, inode: int, size: int, mtime_ns: int) -> int:
        """A file a dry run reads."""
        now = self.db.now()
        return self.db.execute("INSERT INTO files (path, inode, size, mtime_ns, state, first_seen, last_change) "
                               "VALUES (?, ?, ?, ?, ?, ?, ?)",
                               (path, inode, size, mtime_ns, FileState.DRY, now, now)).lastrowid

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
        """`reset all`: the next scan finds everything new. What a job took stays on record, as
        gone; the rest needn't."""
        with self.db.transaction():
            self.db.execute("DELETE FROM files WHERE state NOT IN (?, ?) AND id NOT IN "
                            "(SELECT file_id FROM job_files WHERE file_id IS NOT NULL)",
                            (FileState.IN_JOB, FileState.DRY))
            self.db.execute("UPDATE files SET state = ?, last_change = ? WHERE state IN (?, ?)",
                            (FileState.GONE, self.db.now(), FileState.WAITING, FileState.HANDLED))


JOBS = "SELECT j.*, c.item, c.about FROM jobs j LEFT JOIN configs c ON c.id = j.config_id"


class Jobs(Table):
    def create(self, kind: str, hopper: str, **fields) -> Job:
        """A new job or dry run, numbered after the last of its kind, named after its hopper,
        run with the configuration the hopper has now."""
        number = self.db.one("SELECT COALESCE(MAX(number), 0) + 1 AS n FROM jobs WHERE kind = ?",
                             (kind,))["n"]
        cols = {"name": job_name(hopper, kind, number), "kind": kind, "number": number,
                "state": JobState.STAGING, "created_at": self.db.now(),
                "config_id": self.db.state.get().config_id, **fields}
        names = ", ".join(cols)
        marks = ", ".join("?" for _ in cols)
        cur = self.db.execute(f"INSERT INTO jobs ({names}) VALUES ({marks})", tuple(cols.values()))
        return self.get(cur.lastrowid)

    def get(self, job_id: int) -> Optional[Job]:
        return self._one("WHERE j.id = ?", (job_id,))

    def find(self, ref) -> Optional[Job]:
        """A job by what it's called: (kind, number), or its full name."""
        if isinstance(ref, tuple):
            return self._one("WHERE j.kind = ? AND j.number = ?", ref)
        return self._one("WHERE j.name = ?", (ref,))

    def _one(self, clause: str, args=()) -> Optional[Job]:
        row = self.db.one(f"{JOBS} {clause}", args)
        return Job.from_row(row) if row else None

    def _all(self, clause: str, args=()) -> List[Job]:
        return [Job.from_row(row) for row in self.db.all(f"{JOBS} {clause}", args)]

    def update(self, job_id: int, **fields) -> None:
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(f"UPDATE jobs SET {sets} WHERE id = ?", (*fields.values(), job_id))

    def active(self) -> Optional[Job]:
        marks = ", ".join("?" for _ in JobState.ACTIVE)
        return self._one(f"WHERE j.state IN ({marks}) ORDER BY j.id LIMIT 1", JobState.ACTIVE)

    def queued(self) -> Optional[Job]:
        """The dry run waiting longest for the hopper to be free."""
        return self._one("WHERE j.state = ? ORDER BY j.id LIMIT 1", (JobState.QUEUED,))

    def recent(self, kind: Optional[str] = None, limit: int = 20,
               before: Optional[int] = None) -> List[Job]:
        where, args = [], []
        if kind:
            where.append("j.kind = ?"), args.append(kind)
        if before:
            where.append("j.id < ?"), args.append(before)
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        return self._all(f"{clause} ORDER BY j.id DESC LIMIT ?", (*args, limit))

    def with_leftovers(self, limit: int = 50) -> List[Job]:
        """Real jobs with files still waiting in the unprocessed folder (inputs, or files
        their processor made), newest first."""
        return self._all("WHERE j.kind = ? AND j.id IN (SELECT job_id FROM job_files WHERE outcome = ?) "
                         "ORDER BY j.id DESC LIMIT ?", (KIND_JOB, Outcome.UNPROCESSED, limit))

    def reverting(self) -> List[Job]:
        """Jobs a revert was carrying out when it was cut off."""
        return self._all("WHERE j.id IN (SELECT job_id FROM job_files WHERE outcome = ?) ORDER BY j.id",
                         (Outcome.REVERTING,))


class Passes(Table):
    """What each job did with each file: the ones it took, and the ones its processor made."""

    # -- reading ---------------------------------------------------------------------------------

    def for_job(self, job_id: int) -> List[Pass]:
        """A job's files: the ones it took, by path, then the ones its processor made."""
        found = self._passes("WHERE job_id = ? ORDER BY file_id IS NULL, path", (job_id,))
        by_id = {p.id: p for p in found}
        for row in self.db.all("SELECT r.* FROM reasons r JOIN job_files p ON p.id = r.job_file_id "
                               "WHERE p.job_id = ? ORDER BY r.id", (job_id,)):
            by_id[row["job_file_id"]].reasons.append(Reason.from_row(row))
        return found

    def taken(self, job_id: int) -> List[Pass]:
        return [p for p in self.for_job(job_id) if not p.made]

    def made(self, job_id: int) -> List[Pass]:
        return [p for p in self.for_job(job_id) if p.made]

    def _passes(self, clause: str, args=()) -> List[Pass]:
        return [Pass.from_row(row) for row in self.db.all(f"SELECT * FROM manifest {clause}", args)]

    def counts(self, job: Job) -> Dict[str, int]:
        """How many of a job's files ended up where: {"processed": 3, "extra processed": 1, ...}.
        A dry run's words say which are extras by themselves."""
        rows = self.db.all("SELECT outcome, file_id IS NULL AS made, COUNT(*) AS n FROM job_files "
                           "WHERE job_id = ? AND outcome IS NOT NULL GROUP BY outcome, made", (job.id,))
        found: Dict[str, int] = {}
        for row in rows:
            word = f"extra {row['outcome']}" if row["made"] and job.kind == KIND_JOB else row["outcome"]
            found[word] = found.get(word, 0) + row["n"]
        return found

    def said_of(self, file_id: int) -> List[Reason]:
        """Everything said about a file by every job that has taken it, oldest first."""
        rows = self.db.all("SELECT r.* FROM reasons r JOIN job_files p ON p.id = r.job_file_id "
                           "WHERE p.file_id = ? ORDER BY r.id", (file_id,))
        return [Reason.from_row(row) for row in rows]

    # -- a job's own work ------------------------------------------------------------------------

    def take(self, job_id: int, file_id: int) -> int:
        """A job takes a file."""
        return self.db.execute("INSERT INTO job_files (job_id, file_id) VALUES (?, ?)",
                               (job_id, file_id)).lastrowid

    def drop(self, pass_id: int) -> None:
        """A file that changed or left before it was copied: the job never had it."""
        self.db.execute("DELETE FROM job_files WHERE id = ?", (pass_id,))

    def staged(self, pass_id: int, inode: Optional[int], generation: Optional[int]) -> None:
        """Its copy in the job folder: how it's followed."""
        self.db.execute("UPDATE job_files SET inode = ?, generation = ? WHERE id = ?",
                        (inode, generation, pass_id))

    def start_over(self, job_id: int) -> None:
        """Forget what an interrupted attempt did, except for files already lost."""
        self.db.execute("UPDATE job_files SET inode = NULL, generation = NULL, wanted_path = NULL "
                        "WHERE job_id = ? AND file_id IS NOT NULL AND outcome IS NOT ?", (job_id, Outcome.LOST))

    def wants(self, pass_id: int, path: str) -> None:
        """Where it's about to be placed: on record before it moves."""
        self.db.execute("UPDATE job_files SET wanted_path = ? WHERE id = ?", (path, pass_id))

    def make(self, job_id: int, path: str, inode: Optional[int] = None,
             generation: Optional[int] = None) -> int:
        """A file the processor made, by its path in output/ (once: a job carried on after an
        interruption finds the same ones)."""
        self.db.execute("INSERT INTO job_files (job_id, wanted_path, inode, generation) VALUES (?, ?, ?, ?) "
                        "ON CONFLICT (job_id, wanted_path) WHERE file_id IS NULL DO UPDATE SET "
                        "inode = coalesce(excluded.inode, inode), "
                        "generation = coalesce(excluded.generation, generation)",
                        (job_id, path, inode, generation))
        return self.db.one("SELECT id FROM job_files WHERE job_id = ? AND wanted_path = ? AND file_id IS NULL",
                           (job_id, path))["id"]

    def decide(self, pass_id: int, decision: str, current_path: Optional[str] = None,
               note: Optional[str] = None) -> None:
        """What the job decided, for good; and so where the file stands, for now."""
        self.db.execute("UPDATE job_files SET decision = ?, outcome = ?, current_path = ?, fate_note = ? "
                        "WHERE id = ?", (decision, decision, current_path, note, pass_id))

    def because(self, pass_id: int, author: str, text: str) -> None:
        """Why it was set aside, and who says so."""
        self.db.execute("INSERT INTO reasons (job_file_id, author, at, text) VALUES (?, ?, ?, ?)",
                        (pass_id, author, self.db.now(), text))

    def hashed(self, pass_id: int, sha256: str) -> None:
        self.db.execute("UPDATE job_files SET sha256 = ? WHERE id = ?", (sha256, pass_id))

    # -- what happens to it later ------------------------------------------------------------------

    def moved(self, pass_id: int, outcome: str, current_path: Optional[str], note: Optional[str] = None) -> None:
        """Where the file is now, and how it came to be there. What was decided and what was said
        stay as they were."""
        self.db.execute("UPDATE job_files SET outcome = ?, current_path = ?, fate_note = ? WHERE id = ?",
                        (outcome, current_path, note, pass_id))

    def reverting(self, pass_id: int, to: str, was: Optional[str]) -> None:
        """Revert is about to move it: to a place in the unprocessed folder, from where it was in
        the output folder (None for one the processor consumed)."""
        self.db.execute("UPDATE job_files SET outcome = ?, current_path = ?, reverted_from = ? WHERE id = ?",
                        (Outcome.REVERTING, to, was, pass_id))

    def reverted(self, pass_id: int, by: str, text: str) -> None:
        """Revert moved it: it's in the unprocessed folder now, raw."""
        self.db.execute("UPDATE job_files SET outcome = ?, fate_note = NULL, reverted_at = ? WHERE id = ?",
                        (Outcome.UNPROCESSED, self.db.now(), pass_id))
        self.because(pass_id, by, text)

    def not_reverted(self, pass_id: int, outcome: str, current_path: Optional[str]) -> None:
        """Revert couldn't move it after all: back to what it was."""
        self.db.execute("UPDATE job_files SET outcome = ?, current_path = ?, reverted_from = NULL WHERE id = ?",
                        (outcome, current_path, pass_id))

    # -- across jobs -------------------------------------------------------------------------------

    def waiting(self) -> List[Pass]:
        """Files of finished real jobs still recorded in the unprocessed folder, oldest job
        first. (Not a running job's: it's still deciding, and its steps may yet delete some.)"""
        return self._passes("WHERE outcome = ? AND current_path IS NOT NULL AND job_id IN "
                            "(SELECT id FROM jobs WHERE kind = ? AND state IN (?, ?)) "
                            "ORDER BY job_id, file_id IS NULL, path",
                            (Outcome.UNPROCESSED, KIND_JOB, *JobState.FINISHED))

    def leftovers(self) -> Tuple[int, int]:
        """How many files are waiting in the unprocessed folder, and from how many jobs. Real
        jobs only: a dry run's "unprocessed" is what it would have left."""
        row = self.db.one("SELECT COUNT(*) AS files, COUNT(DISTINCT p.job_id) AS jobs FROM job_files p "
                          "JOIN jobs j ON j.id = p.job_id WHERE p.outcome = ? AND j.kind = ?",
                          (Outcome.UNPROCESSED, KIND_JOB))
        return row["files"], row["jobs"]

    def taking(self, path: str, inode: int) -> List[Tuple[Job, Pass]]:
        """The jobs that took this file (by its path in the input folder and its inode)."""
        return self._with_jobs("WHERE file_id IN (SELECT id FROM files WHERE path = ? AND inode = ?) "
                               "ORDER BY job_id", (path, inode))

    def placing(self, path: str, inode: int) -> List[Tuple[Job, Pass]]:
        """The jobs that placed this file in the output folder (as path, still there or reverted
        since)."""
        return self._with_jobs("WHERE inode = ? AND ((current_path = ? AND outcome = ?) OR reverted_from = ?) "
                               "ORDER BY job_id", (inode, path, Outcome.PROCESSED, path))

    def setting_aside(self, path: str, inode: int) -> List[Tuple[Job, Pass]]:
        """The jobs that set this file aside (as path in the unprocessed folder), wherever it has
        gone since: the next hopper of a fallback takes it from there."""
        return self._with_jobs("WHERE inode = ? AND current_path = ? AND outcome IN (?, ?, ?) ORDER BY job_id",
                               (inode, path, Outcome.UNPROCESSED, Outcome.CLEARED, Outcome.TRASHED))

    def placed_unhashed(self, after: int, limit: int) -> List[Pass]:
        """Files placed by jobs that ran with greedy hashing, and not hashed yet, in order from
        the one after this."""
        return self._passes("WHERE id > ? AND outcome = ? AND sha256 IS NULL AND job_id IN "
                            "(SELECT j.id FROM jobs j JOIN configs c ON c.id = j.config_id WHERE j.kind = ? "
                            "AND json_extract(c.item, '$.preprocess.hash') = 'greedy') ORDER BY id LIMIT ?",
                            (after, Outcome.PROCESSED, KIND_JOB, limit))

    def last(self) -> int:
        return self.db.one("SELECT COALESCE(MAX(id), 0) AS last FROM job_files")["last"]

    def _with_jobs(self, clause: str, args) -> List[Tuple[Job, Pass]]:
        """Each with its job: real jobs only, not dry runs."""
        found = [(self.db.jobs.get(p.job_id), p) for p in self._passes(clause, args)]
        return [(job, p) for job, p in found if job.kind == KIND_JOB]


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


def _json(value: Mapping[str, Any]) -> str:
    return json.dumps(value, sort_keys=True)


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
