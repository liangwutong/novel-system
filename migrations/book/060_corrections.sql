-- One frozen question, one selected V03 result. Only a published change has a revision.
CREATE TABLE memory_reviews (
    book_id TEXT NOT NULL,
    scope TEXT NOT NULL CHECK(length(scope)=64),
    task_id INTEGER NOT NULL,
    query TEXT NOT NULL CHECK(json_valid(query)),
    packet TEXT NOT NULL CHECK(length(packet)=64),
    evidence TEXT NOT NULL CHECK(length(evidence)=64),
    effect TEXT CHECK(json_valid(effect)),
    revision INTEGER CHECK(revision>0),
    PRIMARY KEY(book_id,scope),
    UNIQUE(book_id,task_id),
    UNIQUE(book_id,revision),
    CHECK(revision IS NULL OR effect IS NOT NULL),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
CREATE UNIQUE INDEX memory_evidence_once ON memory_reviews(book_id,evidence) WHERE effect IS NOT NULL;
