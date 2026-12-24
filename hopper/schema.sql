-- hopper's database: its memory and its record.
--
-- One database per hopper, written only by that hopper's manager. The CLI
-- and the web UI open it read-only.
--
-- SQL in a sentence: each CREATE TABLE is a spreadsheet tab with fixed
-- columns; a PRIMARY KEY is the column (or columns) that tells rows apart.
-- REFERENCES says a column holds another table's id, and SQLite refuses one
-- that isn't there; CHECK says what a column may hold.
--
-- Each fact is in one place. What can be worked out from other rows isn't
-- stored: how many files a job placed is counted, where it placed them is its
-- configuration's output folder.

-- Small facts: the schema version, the hopper's id, when it last started.
CREATE TABLE kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Every configuration the hopper has run with: a row the first time it starts with
-- one, and again when an upgrade, an edited setting or new code makes it another. So a
-- job knows for good what it ran with, and which folders it worked in.
CREATE TABLE configs (
    id         INTEGER PRIMARY KEY,
    format     INTEGER NOT NULL,                 -- of item: hopper.spec.resolved.FORMAT when it was written
    item       TEXT NOT NULL,                    -- the hopper, as JSON (docs/stack.md)
    version    TEXT,                             -- hopper's own (NULL: from before schema 4, not known)
    code       TEXT,                             -- the checksum of its processor's folder (NULL: not in place yet)
    about      TEXT,                             -- JSON: what setup found: consumes, needs_docker, commits
    first_used TEXT NOT NULL
);

-- The hopper's own state, one row: paused or not, and what it's doing in a
-- few words (idle, settling, running, paused, no script, ...) for status and the
-- web UI.
CREATE TABLE state (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    paused        INTEGER NOT NULL DEFAULT 0 CHECK (paused IN (0, 1)),
    status        TEXT NOT NULL DEFAULT 'idle',
    status_detail TEXT,
    seeded        INTEGER NOT NULL DEFAULT 0 CHECK (seeded IN (0, 1)),   -- 1 once the first scan has run
    reset_at      TEXT,
    reset_mode    TEXT CHECK (reset_mode IN ('now', 'all')),
    config_id     INTEGER REFERENCES configs (id)                        -- what it runs with now
);
INSERT INTO state (id) VALUES (1);

-- The hopper's memory: a row for every arrival in its input folder. A file is
-- known by its path and its inode; a new inode under a known path is another
-- arrival, with a row of its own, and the one before is gone.
--
-- Once a job takes a file its row stays as it was then: that's the version the job
-- worked on, and an original that has changed since is never deleted.
CREATE TABLE files (
    id          INTEGER PRIMARY KEY,
    path        TEXT NOT NULL,                   -- relative to the input folder (or a dry run's source)
    inode       INTEGER NOT NULL,
    generation  INTEGER,                         -- its inode's generation (inode numbers get reused)
    size        INTEGER NOT NULL,
    mtime_ns    INTEGER NOT NULL,
    ctime_ns    INTEGER,
    fingerprint TEXT,                            -- the sha256 of its first and last MiB, from when a job takes it
    sha256      TEXT,                            -- of all of it, once hopper has read all of it
    state       TEXT NOT NULL CHECK (state IN ('waiting', 'in_job', 'handled', 'gone', 'dry')),
                                                 -- dry: a dry run read it, wherever it was
    first_seen  TEXT NOT NULL,
    last_change TEXT NOT NULL,
    removed_at  TEXT                             -- when the built-in delete removed it
);
CREATE INDEX files_state ON files (state);
-- Only one file can be at a path at a time.
CREATE UNIQUE INDEX files_here ON files (path) WHERE state IN ('waiting', 'in_job', 'handled');
-- Following a file from one hopper to the next (the web UI's trail): by its path and inode
-- where it arrived.
CREATE INDEX files_path ON files (path, inode);

-- Jobs and dry runs. Each kind has its own numbering, and a job's name
-- carries the hopper's: movies-0017, movies-dry-0003.
CREATE TABLE jobs (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    kind        TEXT NOT NULL CHECK (kind IN ('job', 'dry')),
    number      INTEGER NOT NULL,
    config_id   INTEGER REFERENCES configs (id), -- what it ran with (NULL: from before schema 4, not known)
    process     TEXT,                            -- what it ran, as written, when that isn't its configuration's
                                                 -- processor: a dry run trying another, a job from before schema 4
    state       TEXT NOT NULL CHECK (state IN ('queued', 'staging', 'running', 'publishing', 'reporting',
                                               'post', 'done', 'failed')),
    attempt     INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL,
    started_at  TEXT,
    finished_at TEXT,
    exit_code   INTEGER,
    reason      TEXT,
    progress    TEXT,                            -- the last line the processor wrote to .progress
    folder      TEXT,                            -- the job folder, while it exists
    post_index  INTEGER NOT NULL DEFAULT 0,      -- postprocess steps finished so far
    source      TEXT,                            -- dry runs: the folder read
    file_limit  INTEGER,                         -- dry runs: at most this many files
    report      TEXT,                            -- dry runs: the report's path
    UNIQUE (kind, number)
);

-- What can become of a file, and what each word means: SELECT * FROM outcomes.
CREATE TABLE outcomes (
    word  TEXT PRIMARY KEY,
    means TEXT NOT NULL
);
INSERT INTO outcomes (word, means) VALUES
    ('processed',   'placed in the output folder'),
    ('duplicate',   'nothing placed: an identical file was already there'),
    ('unprocessed', 'raw, in the unprocessed folder'),
    ('trashed',     'deleted from the unprocessed folder, by cleanup or a step'),
    ('cleared',     'taken out of the unprocessed folder since: by you, or by the next hopper'),
    ('consumed',    'the processor made something new from it, then deleted it'),
    ('lost',        'there is no copy of it anywhere'),
    ('retried',     'sent through again'),
    ('reverting',   'being taken back out of the output folder'),
    ('process',     'a dry run: it would be placed'),
    ('unchanged',   'a dry run: it would land where it already is'),
    ('clash',       'a dry run: a different file has its name'),
    ('extra',       'a dry run: a file the processor made, which would be placed');

-- Passes: one row each time a job takes a file, or makes one. The same file through two
-- jobs (a retry) is two passes. The first half is what happened, written once; the second
-- is where the file is now, which steps, revert, retry and you can change.
CREATE TABLE job_files (
    id            INTEGER PRIMARY KEY,
    job_id        INTEGER NOT NULL REFERENCES jobs (id),
    file_id       INTEGER REFERENCES files (id), -- the file it took (NULL: the processor made this one)
    inode         INTEGER,                       -- the job's copy (or the file made): how it's followed
    generation    INTEGER,                       -- its inode's generation
    wanted_path   TEXT,                          -- where the processor put it in output/, so where it was to go
    decision      TEXT REFERENCES outcomes (word),   -- what the job decided
    sha256        TEXT,                          -- of the copy as it was placed, once that's known

    outcome       TEXT REFERENCES outcomes (word),   -- where things stand
    current_path  TEXT,                          -- where it is, relative to the folder its outcome names
    fate_note     TEXT,                          -- how it came to that, when there's something to say
    reverted_at   TEXT,                          -- when revert took it out of the output folder
    reverted_from TEXT,                          -- where it was there, relative to the output folder
    CHECK (file_id IS NOT NULL OR wanted_path IS NOT NULL),
    UNIQUE (job_id, file_id)
);
CREATE UNIQUE INDEX job_files_made ON job_files (job_id, wanted_path) WHERE file_id IS NULL;
CREATE INDEX job_files_file ON job_files (file_id);
CREATE INDEX job_files_inode ON job_files (inode);
CREATE INDEX job_files_outcome ON job_files (outcome);

-- Why a file was set aside: a row for each thing said about it, by a job or by a person.
-- Only ever added to: whatever happens to the file later, what was said stays.
CREATE TABLE reasons (
    id          INTEGER PRIMARY KEY,
    job_file_id INTEGER NOT NULL REFERENCES job_files (id),
    author      TEXT NOT NULL,                   -- movies-0017, or who reverted it
    at          TEXT NOT NULL,
    text        TEXT NOT NULL
);
CREATE INDEX reasons_job_file ON reasons (job_file_id);

-- A job's files with where they came from: SELECT * FROM manifest WHERE job_id = 17.
CREATE VIEW manifest AS
    SELECT p.id, p.job_id, p.file_id,
           coalesce(f.path, p.wanted_path) AS path,      -- where it arrived; a file made: in output/
           f.inode AS original_inode, f.generation AS original_generation,
           f.size, f.mtime_ns, f.fingerprint, f.sha256 AS original_sha256, f.removed_at,
           p.inode, p.generation, p.wanted_path, p.decision, p.sha256,
           p.outcome, p.current_path, p.fate_note, p.reverted_at, p.reverted_from
    FROM job_files p LEFT JOIN files f ON f.id = p.file_id;

-- Each postprocess step run, built-in or script. A rerun adds rows.
CREATE TABLE post_runs (
    id          INTEGER PRIMARY KEY,
    job_id      INTEGER NOT NULL REFERENCES jobs (id),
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
