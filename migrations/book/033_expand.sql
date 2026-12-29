-- J05. The pair is one immutable result of a single accepted P07 trial.
CREATE TABLE trial_expansions (
    book_id TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    parent INTEGER NOT NULL,
    snapshot_id TEXT NOT NULL,
    chapter INTEGER NOT NULL CHECK(chapter>0),
    turn INTEGER NOT NULL CHECK(turn>0),
    scope TEXT NOT NULL CHECK(length(scope)=64),
    packet TEXT NOT NULL CHECK(length(packet)=64),
    result_ref TEXT NOT NULL CHECK(length(result_ref)=64),
    decision TEXT NOT NULL CHECK(decision IN ('pair','blocked')),
    outcome TEXT NOT NULL CHECK(json_valid(outcome)),
    digest TEXT NOT NULL CHECK(length(digest)=64),
    PRIMARY KEY(book_id,task_id),
    UNIQUE(book_id,parent,snapshot_id,chapter,turn),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,parent) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,snapshot_id) REFERENCES book_snapshots(book_id,snapshot_id)
) STRICT, WITHOUT ROWID;
