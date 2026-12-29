-- A reserved business operation is distinct from its U07 physical attempts.
CREATE TABLE writing_operations(
    book_id TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    business TEXT NOT NULL CHECK(length(business)=64),
    pool TEXT,
    state TEXT NOT NULL CHECK(state IN ('reserved','ready','running','obtained','done','stale')),
    started TEXT,
    obtained TEXT,
    result_ref TEXT,
    PRIMARY KEY(book_id,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id),
    CHECK((obtained IS NULL)=(result_ref IS NULL))
) STRICT, WITHOUT ROWID;
CREATE UNIQUE INDEX writing_one_operation ON writing_operations(book_id,business) WHERE state<>'stale';
CREATE INDEX writing_reservations ON writing_operations(book_id,pool);

-- An answer and its physical dispatch receipt commit together. Preserve prior revisions.
CREATE TABLE writing_decisions(
    decision_id INTEGER PRIMARY KEY,
    book_id TEXT NOT NULL,
    unit TEXT NOT NULL,
    revision INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    operation TEXT NOT NULL DEFAULT 'dispatch' CHECK(operation='dispatch'),
    packet TEXT NOT NULL CHECK(length(packet)=64),
    reply_ref TEXT NOT NULL CHECK(length(reply_ref)=64),
    review_id INTEGER NOT NULL REFERENCES send_reviews(review_id),
    proof TEXT NOT NULL CHECK(length(proof)=64),
    question_id INTEGER,
    action TEXT NOT NULL,
    params TEXT NOT NULL CHECK(json_valid(params)),
    destination TEXT NOT NULL,
    task_id INTEGER,
    reused INTEGER NOT NULL CHECK(reused IN (0,1)),
    status TEXT NOT NULL CHECK(status IN ('accepted','recheck','closed','held','stale')),
    resolution TEXT CHECK(json_valid(resolution)),
    UNIQUE(book_id,request_id),
    UNIQUE(book_id,unit,revision),
    FOREIGN KEY(book_id,unit,revision) REFERENCES question_batches(book_id,unit,revision),
    FOREIGN KEY(book_id,request_id) REFERENCES question_batches(book_id,request_id),
    FOREIGN KEY(book_id,request_id,question_id)
        REFERENCES question_entries(book_id,request_id,question_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,operation,request_id) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED
) STRICT;
CREATE UNIQUE INDEX one_active_writing_decision ON writing_decisions(book_id,unit) WHERE status<>'stale';
