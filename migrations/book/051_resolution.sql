-- Keep the selected question, successor and review on the same book decision.
-- No source text or unapproved drafts are persisted here.
CREATE TABLE writing_resolutions(
    book_id TEXT NOT NULL,
    decision_id INTEGER NOT NULL REFERENCES writing_decisions(decision_id),
    request_id TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    evidence TEXT NOT NULL CHECK(json_valid(evidence)),
    result_ref TEXT NOT NULL CHECK(length(result_ref)=64),
    reviewer INTEGER,
    packet TEXT CHECK(length(packet)=64),
    PRIMARY KEY(book_id,decision_id),
    UNIQUE(book_id,request_id),
    UNIQUE(book_id,reviewer),
    FOREIGN KEY(book_id,request_id) REFERENCES writing_decisions(book_id,request_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,reviewer) REFERENCES tasks(book_id,task_id),
    CHECK((reviewer IS NULL)=(packet IS NULL))
) STRICT, WITHOUT ROWID;
