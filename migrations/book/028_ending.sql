-- One request per frozen round. Approval needs both a selected F03 and a selected P02.
CREATE TABLE closing_steps (
    book_id TEXT NOT NULL,
    parent INTEGER NOT NULL,
    step INTEGER NOT NULL CHECK(step IN (1,2)),
    task_id INTEGER NOT NULL,
    scope TEXT NOT NULL CHECK(json_valid(scope)),
    packet TEXT NOT NULL CHECK(length(packet)=64),
    attempt INTEGER,
    result_ref TEXT,
    response TEXT CHECK(json_valid(response)),
    decision TEXT CHECK(json_valid(decision)),
    PRIMARY KEY(book_id,parent,step),
    UNIQUE(book_id,task_id),
    FOREIGN KEY(book_id,parent) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,task_id,attempt) REFERENCES dispatch_replies(book_id,task_id,attempt),
    CHECK((attempt IS NULL)=(result_ref IS NULL) AND
          (response IS NULL)=(result_ref IS NULL) AND (decision IS NULL)=(result_ref IS NULL))
) STRICT, WITHOUT ROWID;

CREATE TABLE terminal_permits (
    book_id TEXT NOT NULL,
    digest TEXT NOT NULL CHECK(length(digest)=64),
    chapter INTEGER NOT NULL CHECK(chapter>0),
    snapshot_id TEXT NOT NULL,
    binding TEXT NOT NULL CHECK(json_valid(binding)),
    state TEXT NOT NULL CHECK(state IN ('active','revoked','consumed')),
    PRIMARY KEY(book_id,digest),
    UNIQUE(book_id,snapshot_id),
    FOREIGN KEY(book_id,snapshot_id) REFERENCES book_snapshots(book_id,snapshot_id)
        DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;
CREATE UNIQUE INDEX terminal_active ON terminal_permits(book_id) WHERE state='active';
