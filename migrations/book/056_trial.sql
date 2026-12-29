-- A trial occupies the original P07 root without making either proposal a live plan.
CREATE TABLE trial_rounds (
    book_id TEXT NOT NULL,
    parent INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    basis TEXT NOT NULL CHECK(length(basis)=64),
    scope TEXT NOT NULL CHECK(length(scope)=64),
    packet TEXT NOT NULL CHECK(length(packet)=64),
    status TEXT NOT NULL CHECK(status IN ('opening','checking','ready','original','blocked')),
    reviewer INTEGER,
    review_packet TEXT CHECK(length(review_packet)=64),
    reason TEXT,
    PRIMARY KEY(book_id,parent),
    UNIQUE(book_id,task_id),
    UNIQUE(book_id,reviewer),
    FOREIGN KEY(book_id,parent) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,reviewer) REFERENCES tasks(book_id,task_id),
    CHECK((reviewer IS NULL)=(review_packet IS NULL))
) STRICT, WITHOUT ROWID;

CREATE TABLE trial_branches (
    book_id TEXT NOT NULL,
    parent INTEGER NOT NULL,
    branch TEXT NOT NULL,
    alias TEXT NOT NULL CHECK(alias IN ('甲','乙')),
    version INTEGER NOT NULL,
    digest TEXT NOT NULL CHECK(length(digest)=64),
    witness TEXT NOT NULL CHECK(json_valid(witness)),
    evidence TEXT NOT NULL CHECK(json_valid(evidence)),
    PRIMARY KEY(book_id,branch),
    UNIQUE(book_id,parent,alias),
    UNIQUE(book_id,version),
    FOREIGN KEY(book_id,parent) REFERENCES trial_rounds(book_id,parent),
    FOREIGN KEY(book_id,version) REFERENCES action_candidates(book_id,version)
) STRICT, WITHOUT ROWID;
