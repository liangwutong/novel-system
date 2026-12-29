-- A run groups related tasks. Task numbers remain unique across the entire book.
CREATE TABLE runs (
    book_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    initial_snapshot TEXT NOT NULL,
    PRIMARY KEY(book_id,run_id),
    FOREIGN KEY(book_id,initial_snapshot) REFERENCES book_snapshots(book_id,snapshot_id)
        DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;

CREATE TABLE tasks (
    book_id TEXT NOT NULL,
    task_id INTEGER NOT NULL CHECK(task_id>0),
    run_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    basis TEXT NOT NULL,
    scope TEXT NOT NULL,
    acceptance TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    depends TEXT NOT NULL,
    optional INTEGER NOT NULL CHECK(optional IN (0,1)),
    chapter INTEGER CHECK(chapter>0),
    parent INTEGER,
    root INTEGER NOT NULL,
    depth INTEGER NOT NULL CHECK(depth>=0),
    state TEXT NOT NULL CHECK(state IN ('waiting','ready','running','review','done','blocked','stale')),
    reason TEXT,
    resume_when TEXT,
    retry_utc TEXT,
    outcome TEXT CHECK(outcome IN ('value','empty','limit')),
    result_ref TEXT,
    corrections INTEGER NOT NULL DEFAULT 0 CHECK(corrections BETWEEN 0 AND 1),
    sealed INTEGER NOT NULL DEFAULT 0 CHECK(sealed IN (0,1)),
    PRIMARY KEY(book_id,task_id),
    UNIQUE(book_id,run_id,task_id,revision),
    FOREIGN KEY(book_id,run_id) REFERENCES runs(book_id,run_id),
    FOREIGN KEY(book_id,parent) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,root) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,snapshot_id) REFERENCES book_snapshots(book_id,snapshot_id)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(book_id,basis) REFERENCES book_snapshots(book_id,snapshot_id)
        DEFERRABLE INITIALLY DEFERRED,
    CHECK(kind<>'write' OR chapter IS NOT NULL),
    CHECK(sealed=0 OR state='done'),
    CHECK(outcome NOT IN ('empty','limit') OR optional=1),
    CHECK(state<>'done' OR outcome IS NOT NULL)
) STRICT, WITHOUT ROWID;

CREATE UNIQUE INDEX one_open_writer ON tasks(book_id)
    WHERE kind='write' AND state NOT IN ('done','stale');
CREATE INDEX task_state ON tasks(book_id,state,run_id);
CREATE INDEX task_tree ON tasks(book_id,root,kind);

CREATE TABLE dependencies (
    book_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    prerequisite INTEGER NOT NULL,
    required_revision INTEGER NOT NULL,
    required INTEGER NOT NULL CHECK(required IN (0,1)),
    consumed TEXT CHECK(consumed IN ('value','empty','limit')),
    PRIMARY KEY(book_id,task_id,prerequisite),
    CHECK(task_id<>prerequisite),
    FOREIGN KEY(book_id,run_id,task_id,revision)
        REFERENCES tasks(book_id,run_id,task_id,revision),
    FOREIGN KEY(book_id,run_id,prerequisite,required_revision)
        REFERENCES tasks(book_id,run_id,task_id,revision)
) STRICT, WITHOUT ROWID;

CREATE INDEX required_by ON dependencies(book_id,prerequisite,task_id);
