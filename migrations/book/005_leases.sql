-- One monotone fence per task. A released lease keeps its last fence.
CREATE TABLE task_leases (
    book_id TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    worker TEXT NOT NULL,
    fence INTEGER NOT NULL CHECK(fence > 0),
    expires_utc TEXT,
    config_fingerprint TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    PRIMARY KEY(book_id, task_id),
    FOREIGN KEY(book_id, task_id) REFERENCES tasks(book_id, task_id),
    FOREIGN KEY(book_id, snapshot_id) REFERENCES book_snapshots(book_id, snapshot_id)
) STRICT, WITHOUT ROWID;

-- Durable pre-send intent. The gateway owns the actual budget and provider ledger.
CREATE TABLE task_calls (
    book_id TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    attempt INTEGER NOT NULL CHECK(attempt > 0),
    call_id TEXT NOT NULL,
    worker TEXT NOT NULL,
    fence INTEGER NOT NULL CHECK(fence > 0),
    input_sha256 TEXT NOT NULL CHECK(length(input_sha256) = 64),
    reservation TEXT NOT NULL,
    deadline_utc TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('unknown','rejected','fragment','complete')),
    result_ref TEXT,
    CHECK((state IN ('fragment','complete')) = (result_ref IS NOT NULL)),
    PRIMARY KEY(book_id, task_id, attempt),
    UNIQUE(book_id, call_id),
    FOREIGN KEY(book_id, task_id) REFERENCES task_leases(book_id, task_id)
) STRICT, WITHOUT ROWID;

-- Late replies cannot become the result inspected by the task graph.
CREATE TABLE late_replies (
    book_id TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    result_ref TEXT NOT NULL,
    complete INTEGER NOT NULL CHECK(complete IN (0,1)),
    PRIMARY KEY(book_id, task_id, attempt, result_ref),
    FOREIGN KEY(book_id, task_id, attempt) REFERENCES task_calls(book_id, task_id, attempt)
) STRICT, WITHOUT ROWID;
