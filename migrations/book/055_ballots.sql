-- A02: one sealed permutation and at most one decision per chapter root.
CREATE TABLE chapter_ballots(
    book_id TEXT NOT NULL,
    parent INTEGER NOT NULL,
    basis TEXT NOT NULL CHECK(length(basis)=64),
    seed INTEGER NOT NULL,
    first INTEGER NOT NULL CHECK(first IN (0,1)),
    task_id INTEGER NOT NULL,
    deadline TEXT NOT NULL,
    packet TEXT NOT NULL CHECK(length(packet)=64),
    result_ref TEXT,
    PRIMARY KEY(book_id,parent),
    UNIQUE(book_id,task_id),
    FOREIGN KEY(book_id,parent) REFERENCES proposal_rounds(book_id,parent),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;

-- Decisions and reading may share this one integration. No raw external examples.
CREATE TABLE chapter_merges(
    book_id TEXT NOT NULL,
    parent INTEGER NOT NULL,
    basis TEXT NOT NULL CHECK(length(basis)=64),
    reviewer INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    has_example INTEGER NOT NULL CHECK(has_example IN (0,1)),
    packet TEXT NOT NULL CHECK(length(packet)=64),
    version INTEGER NOT NULL,
    PRIMARY KEY(book_id,parent),
    UNIQUE(book_id,task_id),
    FOREIGN KEY(book_id,parent) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,reviewer) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
