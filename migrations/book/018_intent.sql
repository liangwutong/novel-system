-- The actual request fingerprint fixes the commission scope, reader and approved wording.
CREATE TABLE intent_steps(
    book_id TEXT NOT NULL REFERENCES intake_analysis(book_id),
    step INTEGER NOT NULL CHECK(step>0),
    task_id INTEGER NOT NULL,
    mode TEXT NOT NULL CHECK(mode IN ('main','batch','merge','independent','compare')),
    scope TEXT NOT NULL,
    packet TEXT NOT NULL CHECK(length(packet)=64),
    PRIMARY KEY(book_id,step),
    UNIQUE(book_id,task_id),
    UNIQUE(book_id,step,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;

-- Private I04 interpretations and I03 approvals. Unaccepted text has no public row.
CREATE TABLE intent_outputs(
    book_id TEXT NOT NULL,
    step INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    operation TEXT NOT NULL DEFAULT 'dispatch' CHECK(operation='dispatch'),
    result_ref TEXT NOT NULL CHECK(length(result_ref)=64),
    response TEXT NOT NULL,
    decision TEXT NOT NULL,
    PRIMARY KEY(book_id,step),
    FOREIGN KEY(book_id,step,task_id) REFERENCES intent_steps(book_id,step,task_id),
    FOREIGN KEY(book_id,task_id,attempt) REFERENCES dispatch_replies(book_id,task_id,attempt),
    FOREIGN KEY(book_id,operation,request_id) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;

-- Only projected, verified public lines. Never store private explanations in this table.
CREATE TABLE intent_short(
    book_id TEXT NOT NULL,
    step INTEGER NOT NULL,
    ordinal INTEGER NOT NULL CHECK(ordinal>0),
    recipient TEXT NOT NULL,
    sentence TEXT NOT NULL,
    scope_hash TEXT NOT NULL CHECK(length(scope_hash)=64),
    PRIMARY KEY(book_id,step,ordinal),
    FOREIGN KEY(book_id,step) REFERENCES intent_outputs(book_id,step)
) STRICT, WITHOUT ROWID;
