-- A candidate is durable before U07 selects a reference. Only U07 advances the task.
CREATE TABLE dispatch_replies (
    book_id TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    result_ref TEXT NOT NULL CHECK(length(result_ref) = 64),
    status TEXT NOT NULL CHECK(length(status) > 0),
    fingerprint TEXT NOT NULL CHECK(length(fingerprint) = 64),
    metadata TEXT NOT NULL,
    content TEXT,
    CHECK(status <> 'accepted' OR content IS NOT NULL),
    CHECK(status <> 'revoked' OR content IS NULL),
    PRIMARY KEY(book_id, task_id, attempt),
    FOREIGN KEY(book_id, task_id, attempt) REFERENCES task_calls(book_id, task_id, attempt)
) STRICT, WITHOUT ROWID;
