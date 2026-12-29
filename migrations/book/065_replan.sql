-- One adjudication per input. A bounded reading decision may precede F01.
CREATE TABLE replan_turns (
    book_id TEXT NOT NULL,
    scope TEXT NOT NULL CHECK(length(scope)=64),
    step INTEGER NOT NULL CHECK(step IN (1,2)),
    root INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    packet TEXT NOT NULL CHECK(length(packet)=64),
    selected TEXT CHECK(length(selected)=64),
    PRIMARY KEY(book_id,scope,step),
    UNIQUE(book_id,task_id),
    FOREIGN KEY(book_id,root) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
