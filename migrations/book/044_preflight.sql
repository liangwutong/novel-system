-- Frozen lock intent only. A preflight cannot insert a chapter or consume a permit.
CREATE TABLE chapter_preflights (
    book_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    chapter INTEGER NOT NULL CHECK(chapter>0),
    writer INTEGER NOT NULL,
    snapshot_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL CHECK(length(fingerprint)=64),
    request BLOB NOT NULL,
    PRIMARY KEY(book_id,request_id),
    UNIQUE(book_id,task_id),
    FOREIGN KEY(book_id,writer) REFERENCES candidate_handoffs(book_id,writer),
    FOREIGN KEY(book_id,snapshot_id) REFERENCES book_snapshots(book_id,snapshot_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
