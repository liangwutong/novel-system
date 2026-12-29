-- One F04 check per independently approved candidate and evidence basis.
CREATE TABLE terminal_reviews (
    book_id TEXT NOT NULL,
    writer INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    permit TEXT NOT NULL,
    basis TEXT NOT NULL CHECK(length(basis)=64),
    packet TEXT NOT NULL CHECK(length(packet)=64),
    decision TEXT CHECK(decision IN ('passed','evidence','revision','replan','blocked')),
    digest TEXT CHECK(length(digest)=64),
    CHECK((decision IS NULL)=(digest IS NULL)),
    PRIMARY KEY(book_id,writer,basis),
    UNIQUE(book_id,task_id),
    FOREIGN KEY(book_id,writer) REFERENCES candidate_handoffs(book_id,writer),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,permit) REFERENCES terminal_permits(book_id,digest)
) STRICT, WITHOUT ROWID;
