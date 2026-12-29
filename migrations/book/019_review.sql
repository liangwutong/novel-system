-- L07 binds each review to one candidate and one approved source edition.
-- The accepted response remains in the gateway journal selected by U05/U07.
CREATE TABLE originality_reviews(
    book_id TEXT NOT NULL,
    issue TEXT NOT NULL CHECK(length(issue)>0),
    version TEXT NOT NULL CHECK(length(version)=64),
    candidate TEXT NOT NULL CHECK(length(candidate)=64),
    supplement INTEGER NOT NULL CHECK(supplement IN (0,1)),
    task_id INTEGER NOT NULL,
    packet TEXT NOT NULL CHECK(length(packet)=64),
    PRIMARY KEY(book_id,issue,version,candidate,supplement),
    UNIQUE(book_id,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;

CREATE UNIQUE INDEX originality_once ON originality_reviews(book_id,issue,version)
    WHERE supplement=1;
