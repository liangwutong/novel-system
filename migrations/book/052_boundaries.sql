-- Only one issued planning handoff per chapter. Revisions of the same request recover that root.
CREATE TABLE chapter_boundaries (
    book_id TEXT NOT NULL,
    chapter INTEGER NOT NULL CHECK(chapter>0),
    original INTEGER NOT NULL,
    decision_id INTEGER NOT NULL REFERENCES writing_decisions(decision_id),
    root INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    operation TEXT NOT NULL DEFAULT 'chapter_boundary' CHECK(operation='chapter_boundary'),
    PRIMARY KEY(book_id,chapter),
    UNIQUE(book_id,root),
    UNIQUE(book_id,decision_id),
    FOREIGN KEY(book_id,original) REFERENCES chapter_plan_adoptions(book_id,parent),
    FOREIGN KEY(book_id,root) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,operation,request_id) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;
