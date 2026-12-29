-- A single scan of this draft, bound to the exact input change set and optional book questions.
CREATE TABLE candidate_reviews (
    book_id TEXT NOT NULL,
    writer INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    original TEXT NOT NULL CHECK(length(original)=64),
    questions TEXT NOT NULL CHECK(json_valid(questions)),
    status TEXT CHECK(status IN ('passed','evidence','revision','blocked','disputed')),
    digest TEXT CHECK(length(digest)=64),
    effective TEXT CHECK(length(effective)=64),
    PRIMARY KEY(book_id,writer),
    UNIQUE(book_id,task_id),
    CHECK((status IS NULL)=(digest IS NULL) AND (digest IS NULL)=(effective IS NULL)),
    FOREIGN KEY(book_id,writer) REFERENCES candidate_handoffs(book_id,writer),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;

-- Only selected dispatch replies are authoritative. Do not keep a second copy of the text.
CREATE TABLE candidate_review_turns (
    book_id TEXT NOT NULL,
    writer INTEGER NOT NULL,
    step INTEGER NOT NULL CHECK(step>0),
    task_id INTEGER NOT NULL,
    mode TEXT NOT NULL CHECK(mode IN ('independent','compare')),
    basis TEXT NOT NULL CHECK(length(basis)=64),
    packet TEXT NOT NULL CHECK(length(packet)=64),
    PRIMARY KEY(book_id,writer,step),
    UNIQUE(book_id,task_id),
    FOREIGN KEY(book_id,writer) REFERENCES candidate_reviews(book_id,writer),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
