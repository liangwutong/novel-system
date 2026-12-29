-- Request IDs, parent links and scope are local. Only the public item ordinal goes to P04.
CREATE TABLE split_turns (
    book_id TEXT NOT NULL,
    parent INTEGER NOT NULL,
    ticket TEXT NOT NULL,
    card TEXT NOT NULL CHECK(card IN ('B03','P04')),
    task_id INTEGER NOT NULL,
    context_hash TEXT NOT NULL CHECK(length(context_hash)=64),
    packet TEXT NOT NULL CHECK(length(packet)=64),
    slots INTEGER NOT NULL CHECK(slots BETWEEN 0 AND 6),
    lookups INTEGER NOT NULL CHECK(lookups BETWEEN 0 AND 2),
    reusable TEXT NOT NULL,
    PRIMARY KEY(book_id,parent,ticket,card),
    UNIQUE(book_id,task_id),
    FOREIGN KEY(book_id,parent) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;

-- The task graph owns status, quota and dependency edges. These rows recover the input contract.
CREATE TABLE split_items (
    book_id TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    turn_id INTEGER NOT NULL,
    ordinal INTEGER NOT NULL CHECK(ordinal BETWEEN 0 AND 6),
    objective TEXT NOT NULL,
    basis TEXT NOT NULL CHECK(length(basis)=64),
    work TEXT NOT NULL,
    PRIMARY KEY(book_id,task_id),
    UNIQUE(book_id,turn_id,ordinal),
    FOREIGN KEY(book_id,turn_id) REFERENCES split_turns(book_id,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX split_reuse ON split_items(book_id,basis);
