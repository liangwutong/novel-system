-- P02 rechecks exactly one draft. A submitted change leaves the base graphs unchanged.
CREATE TABLE switch_reviews (
    book_id TEXT NOT NULL,
    scope TEXT NOT NULL CHECK(length(scope)=64),
    draft TEXT NOT NULL CHECK(length(draft)=64),
    task_id INTEGER NOT NULL,
    packet TEXT NOT NULL CHECK(length(packet)=64),
    selected TEXT CHECK(length(selected)=64),
    publish INTEGER,
    PRIMARY KEY(book_id, scope),
    UNIQUE(book_id, task_id),
    UNIQUE(book_id, publish),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,publish) REFERENCES tasks(book_id,task_id),
    CHECK(publish IS NULL OR selected IS NOT NULL)
) STRICT, WITHOUT ROWID;
CREATE TABLE plan_switches (
    book_id TEXT NOT NULL,
    plan INTEGER NOT NULL CHECK(plan>0),
    scope TEXT NOT NULL,
    request_id TEXT NOT NULL,
    operation TEXT NOT NULL DEFAULT 'replan' CHECK(operation='replan'),
    proof TEXT NOT NULL CHECK(json_valid(proof)),
    PRIMARY KEY(book_id,plan),
    UNIQUE(book_id,scope),
    FOREIGN KEY(book_id,scope) REFERENCES switch_reviews(book_id,scope),
    FOREIGN KEY(book_id,operation,request_id) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;
