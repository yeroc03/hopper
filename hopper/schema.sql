-- hopper's database: its memory and its record.
--
-- One database per hopper, written only by that hopper's manager. The CLI
-- and the web UI open it read-only.
--
-- SQL in a sentence: each CREATE TABLE is a spreadsheet tab with fixed
-- columns; a PRIMARY KEY is the column (or columns) that tells rows apart.

-- Small facts: the schema version, the hopper's id, a snapshot of its config.
CREATE TABLE kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- The hopper's own state, one row: paused or not, and what it's doing in a
-- few words (idle, settling, running, paused, no script, ...) for status and the
-- web UI.
CREATE TABLE state (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    paused        INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'idle',
    status_detail TEXT,
    seeded        INTEGER NOT NULL DEFAULT 0,   -- 1 once the first scan has run
    reset_at      TEXT,
    reset_mode    TEXT                           -- now | all
);
INSERT INTO state (id) VALUES (1);

-- The hopper's memory: every file seen in its input folder. A file is known
-- by its path and its inode; a new inode under a known path is a new file.
CREATE TABLE files (
    id          INTEGER PRIMARY KEY,
    path        TEXT NOT NULL UNIQUE,            -- relative to the input folder
    inode       INTEGER NOT NULL,
    size        INTEGER NOT NULL,
    mtime_ns    INTEGER NOT NULL,
    state       TEXT NOT NULL,                   -- waiting | in_job | handled | gone
    first_seen  TEXT NOT NULL,
    last_change TEXT NOT NULL,
    job_id      INTEGER
);
CREATE INDEX files_state ON files (state);

-- Jobs and dry runs. Each kind has its own numbering, and a job's name
-- carries the hopper's: movies-0017, movies-dry-0003.
CREATE TABLE jobs (
    id             INTEGER PRIMARY KEY,
    name           TEXT NOT NULL UNIQUE,
    kind           TEXT NOT NULL,                -- job | dry
    number         INTEGER NOT NULL,
    state          TEXT NOT NULL,                -- queued | staging | running | publishing | reporting | post | done | failed
    attempt        INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT NOT NULL,
    process_script TEXT,                         -- what ran, by name: filebot, move, copy, none
    process_args   TEXT,                         -- JSON: its own arguments, ["TheMovieDB", "{ny}"]
    script_sha256  TEXT,                         -- the checksum of the processor (its folder) that ran
    started_at     TEXT,
    finished_at    TEXT,
    exit_code      INTEGER,
    reason         TEXT,
    progress       TEXT,                         -- the last line the processor wrote to .progress
    folder         TEXT,                         -- the job folder, while it exists
    post_index     INTEGER NOT NULL DEFAULT 0,   -- postprocess steps finished so far
    counts         TEXT,                         -- JSON: {"processed": 3, ...}
    source         TEXT,                         -- dry runs: the folder read
    file_limit     INTEGER,                      -- dry runs: at most this many files
    report         TEXT,                         -- dry runs: the report's path
    UNIQUE (kind, number)
);

-- What each job did with each input file.
CREATE TABLE job_files (
    job_id       INTEGER NOT NULL,
    path         TEXT NOT NULL,                  -- relative to the input folder (or a dry run's source)
    inode        INTEGER NOT NULL,               -- the original's
    size         INTEGER NOT NULL,
    mtime_ns     INTEGER NOT NULL,
    staged_inode INTEGER,                        -- the copy in the job folder: how it's followed
    staged_gen   INTEGER,                        -- its inode's generation (inode numbers get reused)
    outcome      TEXT,                           -- processed | duplicate | unprocessed | trashed | cleared | consumed | lost | retried | reverting
                                                 -- (reverting: while revert moves it)
    final_path   TEXT,                           -- where it is now, relative to the folder its outcome names
    reason       TEXT,
    removed      TEXT,                           -- when the built-in delete removed its original
    reverted     TEXT,                           -- when revert took it out of the output folder
    reverted_from TEXT,                          -- where it was there, relative to the output folder
    PRIMARY KEY (job_id, path)
);
-- Following a file from one hopper to the next (the web UI's trail): by its path
-- where it arrived, and by where it was placed.
CREATE INDEX job_files_path ON job_files (path);
CREATE INDEX job_files_final ON job_files (final_path);

-- Files a processor made that didn't come from input/ (artwork, an encode): extras.
CREATE TABLE job_extras (
    job_id     INTEGER NOT NULL,
    path       TEXT NOT NULL,                    -- relative to output/
    outcome    TEXT NOT NULL,                    -- processed | duplicate | unprocessed | trashed | cleared | reverting
    final_path TEXT,                             -- as in job_files
    reason     TEXT,
    inode      INTEGER,                          -- its identity, as placed (revert checks it)
    gen        INTEGER,                          -- its inode's generation
    reverted   TEXT,                             -- as in job_files
    reverted_from TEXT,
    PRIMARY KEY (job_id, path)
);
CREATE INDEX job_extras_final ON job_extras (final_path);

-- Each postprocess step run, built-in or script. A rerun adds rows.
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

-- The timeline `hopper history` and the web UI show.
CREATE TABLE history (
    id       INTEGER PRIMARY KEY,
    at       TEXT NOT NULL,
    job      TEXT,
    event    TEXT NOT NULL,
    detail   TEXT
);
CREATE INDEX history_job ON history (job, id);
