-- One optional B03.V03 turn per inconclusive review. The next V03 gets its own scope.
CREATE TABLE memory_lookups (
    book_id TEXT NOT NULL,
    scope TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    reserve TEXT NOT NULL CHECK(length(reserve)=64),
    packet TEXT NOT NULL CHECK(length(packet)=64),
    selected TEXT CHECK(length(selected)=64),
    expanded TEXT CHECK(length(expanded)=64 AND expanded<>scope),
    PRIMARY KEY(book_id,scope),
    UNIQUE(book_id,task_id),
    FOREIGN KEY(book_id,scope) REFERENCES memory_reviews(book_id,scope),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id),
    CHECK(expanded IS NULL OR selected IS NOT NULL)
) STRICT, WITHOUT ROWID;
CREATE INDEX memory_followup ON memory_lookups(book_id,expanded) WHERE expanded IS NOT NULL;
