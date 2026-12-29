-- One immutable dispatch mapping per revision of a writing unit. Empty = W01 writer only.
CREATE TABLE question_batches (
    book_id TEXT NOT NULL,
    unit TEXT NOT NULL CHECK(length(unit)=64),
    revision INTEGER NOT NULL CHECK(revision>0),
    scope TEXT NOT NULL CHECK(json_valid(scope)),
    snapshot_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    original BLOB NOT NULL,
    packet TEXT NOT NULL CHECK(length(packet)=64),
    writer_packet TEXT NOT NULL CHECK(length(writer_packet)=64),
    inputs TEXT NOT NULL CHECK(length(inputs)=64),
    prefix TEXT,
    decision_task INTEGER,
    writer INTEGER NOT NULL,
    reviewer INTEGER NOT NULL,
    review_request TEXT NOT NULL,
    operation TEXT NOT NULL DEFAULT 'question_freeze' CHECK(operation='question_freeze'),
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
    PRIMARY KEY(book_id,unit,revision),
    UNIQUE(book_id,request_id),
    UNIQUE(book_id,prefix),
    UNIQUE(book_id,decision_task),
    UNIQUE(book_id,review_request),
    CHECK((decision_task IS NULL)=(prefix IS NULL)),
    FOREIGN KEY(book_id,snapshot_id) REFERENCES book_snapshots(book_id,snapshot_id),
    FOREIGN KEY(book_id,decision_task) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,writer) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,reviewer) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,operation,review_request) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;
CREATE UNIQUE INDEX current_questions ON question_batches(book_id,unit) WHERE active=1;

CREATE TABLE question_entries (
    book_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    question_id INTEGER NOT NULL,
    representative INTEGER NOT NULL,
    ordinal INTEGER,
    alias TEXT,
    detail TEXT NOT NULL CHECK(json_valid(detail)),
    disposition TEXT NOT NULL,
    PRIMARY KEY(book_id,request_id,question_id),
    UNIQUE(book_id,request_id,ordinal),
    UNIQUE(book_id,request_id,alias),
    CHECK((ordinal IS NULL)=(alias IS NULL)),
    CHECK(alias IS NULL OR (ordinal>0 AND question_id=representative)),
    FOREIGN KEY(book_id,request_id) REFERENCES question_batches(book_id,request_id),
    FOREIGN KEY(book_id,question_id) REFERENCES chapter_questions(book_id,question_id),
    FOREIGN KEY(book_id,request_id,representative)
        REFERENCES question_entries(book_id,request_id,question_id) DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;
