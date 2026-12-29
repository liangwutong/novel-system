-- One disposition per selected public assignment. The optional reading is never a local fact.
CREATE TABLE writer_examples (
    book_id TEXT NOT NULL,
    writer INTEGER NOT NULL,
    reviewer INTEGER NOT NULL,
    topic TEXT NOT NULL CHECK(length(topic)=64),
    scope TEXT,
    status TEXT NOT NULL CHECK(status IN
        ('inactive','unavailable','local','lookup','select','empty','chosen','withdrawn')),
    packet TEXT,
    PRIMARY KEY(book_id,writer),
    FOREIGN KEY(book_id,writer) REFERENCES release_steps(book_id,writer),
    FOREIGN KEY(book_id,reviewer) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,scope) REFERENCES learning_questions(book_id,scope),
    FOREIGN KEY(book_id,packet) REFERENCES learning_uses(book_id,packet),
    CHECK(status NOT IN ('select','chosen','lookup') OR scope IS NOT NULL),
    CHECK((packet IS NOT NULL)=(status IN ('chosen','withdrawn')))
) STRICT, WITHOUT ROWID;
