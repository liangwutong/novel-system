-- One adjudicated decision per child. Replays can reference prior evidence but never refill a pool.
CREATE TABLE tool_rounds (
    book_id TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    parent INTEGER NOT NULL,
    pool TEXT NOT NULL,
    action TEXT NOT NULL,
    charged INTEGER NOT NULL CHECK(charged IN (0,1)),
    remaining INTEGER NOT NULL CHECK(remaining>=0),
    context_hash TEXT NOT NULL CHECK(length(context_hash)=64),
    result_ref TEXT NOT NULL,
    PRIMARY KEY(book_id,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,parent) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX tool_budget ON tool_rounds(book_id,pool);

-- Keep the approved query, actual range and hashes. Display text is reread from U03.
CREATE TABLE tool_evidence (
    book_id TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    position INTEGER NOT NULL CHECK(position BETWEEN 1 AND 3),
    query_hash TEXT NOT NULL CHECK(length(query_hash)=64),
    question TEXT NOT NULL,
    bounds TEXT NOT NULL,
    permission TEXT NOT NULL CHECK(length(permission)=64),
    reuse_task INTEGER,
    reuse_position INTEGER,
    status TEXT NOT NULL CHECK(status IN ('pending','ok','empty','timeout','unavailable')),
    coverage TEXT,
    gap TEXT,
    PRIMARY KEY(book_id,task_id,position),
    UNIQUE(book_id,task_id,query_hash),
    FOREIGN KEY(book_id,task_id) REFERENCES tool_rounds(book_id,task_id),
    FOREIGN KEY(book_id,reuse_task,reuse_position)
        REFERENCES tool_evidence(book_id,task_id,position),
    CHECK((reuse_task IS NULL)=(reuse_position IS NULL)),
    CHECK((status='ok')=(coverage IS NOT NULL)),
    CHECK((status IN ('empty','timeout','unavailable'))=(gap IS NOT NULL))
) STRICT, WITHOUT ROWID;
CREATE INDEX tool_reuse ON tool_evidence(book_id,query_hash);
