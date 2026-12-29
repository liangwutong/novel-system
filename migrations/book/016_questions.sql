-- Private book-side ledger. Only the approved projection may cross to the library.
CREATE TABLE learning_questions(
    book_id TEXT NOT NULL,
    scope TEXT NOT NULL CHECK(length(scope)=64),
    topic TEXT NOT NULL,
    quota TEXT NOT NULL,
    parent INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    chapter INTEGER NOT NULL CHECK(chapter>=0),
    packet TEXT NOT NULL CHECK(length(packet)=64),
    outcome TEXT,
    anonymous TEXT NOT NULL UNIQUE,
    review_task INTEGER,
    review_packet TEXT,
    released BLOB,
    PRIMARY KEY(book_id,scope),
    UNIQUE(book_id,task_id),
    UNIQUE(book_id,review_task),
    CHECK((review_packet IS NULL)=(review_task IS NULL)),
    CHECK(released IS NULL OR (outcome IS NOT NULL AND review_packet IS NOT NULL)),
    FOREIGN KEY(book_id,parent) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,review_task) REFERENCES tasks(book_id,task_id)
) STRICT;
CREATE INDEX learning_history ON learning_questions(book_id,chapter) WHERE released IS NOT NULL;
