-- W02 decision child and the immutable H01 receipt used by its successor.
CREATE TABLE inquiry_steps (
    book_id TEXT NOT NULL,
    parent INTEGER NOT NULL,
    ticket TEXT NOT NULL,
    step INTEGER NOT NULL CHECK(step BETWEEN 1 AND 4),
    context_hash TEXT NOT NULL CHECK(length(context_hash)=64),
    task_id INTEGER NOT NULL,
    remaining INTEGER NOT NULL CHECK(remaining BETWEEN 0 AND 2),
    fingerprint TEXT NOT NULL CHECK(length(fingerprint)=64),
    readings TEXT,
    PRIMARY KEY(book_id,parent,ticket,step),
    UNIQUE(book_id,task_id),
    FOREIGN KEY(book_id,parent) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
