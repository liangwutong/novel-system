-- K01. Each ordinal belongs to one immutable division of the actual volume.
-- Replies stay in the dispatch journal; a receipt, not the cached summary, opens P03.
CREATE TABLE handoff_ranges (
    book_id TEXT NOT NULL,
    root INTEGER NOT NULL,
    volume INTEGER NOT NULL CHECK(volume >= 1),
    basis TEXT NOT NULL CHECK(length(basis)=64),
    ends TEXT NOT NULL CHECK(json_valid(ends)),
    PRIMARY KEY(book_id,root),
    FOREIGN KEY(book_id,root) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;

CREATE TABLE handoff_turns (
    book_id TEXT NOT NULL,
    root INTEGER NOT NULL,
    step INTEGER NOT NULL CHECK(step >= 0),
    scope TEXT NOT NULL CHECK(length(scope)=64),
    task_id INTEGER NOT NULL,
    packet TEXT NOT NULL CHECK(length(packet)=64),
    selected TEXT CHECK(length(selected)=64),
    PRIMARY KEY(book_id,root,step),
    UNIQUE(book_id,task_id),
    FOREIGN KEY(book_id,root) REFERENCES handoff_ranges(book_id,root),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX handoff_reuse ON handoff_turns(book_id,scope) WHERE selected IS NOT NULL;
