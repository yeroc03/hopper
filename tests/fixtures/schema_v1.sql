-- hopper's database: its memory and its record.
--
-- One database per hopper container, written only by that container's
-- manager. The CLI and the web UI open it read-only.
--
-- SQL in a sentence: each CREATE TABLE is a spreadsheet tab with fixed
-- columns; a PRIMARY KEY is the column (or columns) that tells rows apart.

-- Small facts: the schema version, a snapshot of the config for the web UI.
CREATE TABLE kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- One row per pipeline: paused or not, and what it's doing in a few words
-- (on, paused, waiting for a script, locked, ...) for status and the web UI.
CREATE TABLE pipelines (
    name          TEXT PRIMARY KEY,
    paused        INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'on',
    status_detail TEXT,
    seeded        INTEGER NOT NULL DEFAULT 0,   -- 1 once the first scan has run
    reset_at      TEXT,
    reset_mode    TEXT                           -- now | null
);

-- A pipeline's memory: every file seen in its watch folder. A file is known
-- by its path and its inode; a new inode under a known path is a new file.
CREATE TABLE files (
    id          INTEGER PRIMARY KEY,
    pipeline    TEXT NOT NULL,
    path        TEXT NOT NULL,                   -- relative to the watch folder
    inode       INTEGER NOT NULL,
    size        INTEGER NOT NULL,
    mtime_ns    INTEGER NOT NULL,
    state       TEXT NOT NULL,                   -- waiting | in_job | handled | gone
    first_seen  TEXT NOT NULL,
    last_change TEXT NOT NULL,
    job_id      INTEGER,
    UNIQUE (pipeline, path)
);
CREATE INDEX files_state ON files (pipeline, state);

-- Jobs and dry runs. Each kind has its own numbering: job-0017, dry-0003.
CREATE TABLE jobs (
    id             INTEGER PRIMARY KEY,
    kind           TEXT NOT NULL,                -- job | dry
    number         INTEGER NOT NULL,
    pipeline       TEXT NOT NULL,
    state          TEXT NOT NULL,                -- queued | staging | running | publishing | reporting | post | done | failed
    attempt        INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT NOT NULL,
    process_script TEXT,                         -- the script's file name: movies.sh
    process_args   TEXT,                         -- JSON: its own arguments, ["_%Y%m%d"]
    script_sha256  TEXT,                         -- the exact script that ran
    started_at     TEXT,
    finished_at    TEXT,
    exit_code      INTEGER,
    reason         TEXT,
    progress       TEXT,                         -- the script's .progress line
    folder         TEXT,                         -- the job folder, while it exists
    post_index     INTEGER NOT NULL DEFAULT 0,   -- postprocess scripts finished so far
    counts         TEXT,                         -- JSON: {"processed": 3, ...}
    source         TEXT,                         -- dry runs: the folder read
    file_limit     INTEGER,                      -- dry runs: at most this many files
    report         TEXT,                         -- dry runs: the report's path
    UNIQUE (kind, number)
);

-- What each job did with each input file.
CREATE TABLE job_files (
    job_id       INTEGER NOT NULL,
    path         TEXT NOT NULL,                  -- relative to the watch folder (or a dry run's source)
    inode        INTEGER NOT NULL,               -- the original's
    size         INTEGER NOT NULL,
    mtime_ns     INTEGER NOT NULL,
    staged_inode INTEGER,                        -- the copy in the job folder: how it's followed
    staged_gen   INTEGER,                        -- its inode's generation (inode numbers get reused)
    outcome      TEXT,                           -- processed | duplicate | unprocessed | trashed | consumed | lost | retried
    final_path   TEXT,                           -- where it is now, relative to the folder its outcome names
    reason       TEXT,
    PRIMARY KEY (job_id, path)
);

-- Files a process script made that didn't come from input/ (artwork, an encode).
CREATE TABLE job_extras (
    job_id     INTEGER NOT NULL,
    path       TEXT NOT NULL,                    -- relative to output/
    outcome    TEXT NOT NULL,                    -- processed | duplicate | unprocessed | trashed
    final_path TEXT,                             -- as in job_files
    reason     TEXT,
    PRIMARY KEY (job_id, path)
);

-- Each postprocess script run. A rerun adds rows.
CREATE TABLE post_runs (
    id          INTEGER PRIMARY KEY,
    job_id      INTEGER NOT NULL,
    position    INTEGER NOT NULL,
    script      TEXT NOT NULL,
    started_at  TEXT,
    finished_at TEXT,
    exit_code   INTEGER,
    reason      TEXT
);

-- The timeline `hopper history` shows.
CREATE TABLE history (
    id       INTEGER PRIMARY KEY,
    at       TEXT NOT NULL,
    pipeline TEXT,
    job      TEXT,
    event    TEXT NOT NULL,
    detail   TEXT
);
CREATE INDEX history_pipeline ON history (pipeline, id);
