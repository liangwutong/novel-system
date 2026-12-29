-- A planned interval becomes a send only via a confirmed T05 response.
-- No quotes or interpretations. Repetitions remain separate by task and attempt.
CREATE TABLE learning_windows (
    book_id TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    candidate INTEGER NOT NULL CHECK(candidate > 0),
    version TEXT NOT NULL CHECK(length(version) = 64),
    role TEXT NOT NULL CHECK(role IN ('L05','L06')),
    mode TEXT NOT NULL,
    receiver TEXT NOT NULL CHECK(length(receiver) = 64),
    planned TEXT NOT NULL,
    received TEXT,
    cited TEXT,
    CHECK((received IS NULL) = (cited IS NULL)),
    PRIMARY KEY(book_id,task_id,candidate),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
