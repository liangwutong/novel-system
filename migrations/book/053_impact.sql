-- Exact dispatch following a verified impact. Reuse the accepted plan for an intact tail.
CREATE TABLE chapter_impacts (
    book_id TEXT NOT NULL,
    chapter INTEGER NOT NULL CHECK(chapter>1),
    version INTEGER NOT NULL,
    start TEXT NOT NULL CHECK(json_valid(start)),
    role TEXT NOT NULL CHECK(role IN ('P03.rolling','P07')),
    root INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    operation TEXT NOT NULL DEFAULT 'impact' CHECK(operation='impact'),
    PRIMARY KEY(book_id,chapter),
    UNIQUE(book_id,root),
    FOREIGN KEY(book_id,version) REFERENCES volume_adoptions(book_id,version),
    FOREIGN KEY(book_id,root) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,operation,request_id) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;
