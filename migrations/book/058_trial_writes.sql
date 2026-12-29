-- Isolated trial manuscripts are never graph predecessors or adopted chapter plans.
CREATE TABLE trial_writes (
    book_id TEXT NOT NULL,
    parent INTEGER NOT NULL,
    branch TEXT NOT NULL,
    root INTEGER NOT NULL,
    approval TEXT NOT NULL CHECK(length(approval)=64),
    context TEXT NOT NULL CHECK(length(context)=64),
    probe INTEGER,
    PRIMARY KEY(book_id,branch),
    UNIQUE(book_id,root),
    UNIQUE(book_id,probe),
    FOREIGN KEY(book_id,parent) REFERENCES trial_rounds(book_id,parent),
    FOREIGN KEY(book_id,branch) REFERENCES trial_branches(book_id,branch),
    FOREIGN KEY(book_id,root) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,probe) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
