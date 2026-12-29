-- One independent attempt per original root. Accepted proposals remain in
-- book_plan_outputs / volume_outputs and the actual choice in their adoption.
CREATE TABLE alternative_rounds (
    book_id TEXT NOT NULL,
    parent INTEGER NOT NULL,
    scope TEXT NOT NULL,
    source INTEGER NOT NULL CHECK(source>0),
    origin TEXT NOT NULL CHECK(length(origin)=64),
    reviewer INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    packet TEXT NOT NULL CHECK(length(packet)=64),
    version INTEGER NOT NULL CHECK(version>0),
    PRIMARY KEY(book_id,parent),
    UNIQUE(book_id,task_id),
    FOREIGN KEY(book_id,parent) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,scope) REFERENCES learning_questions(book_id,scope),
    FOREIGN KEY(book_id,reviewer) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;

-- Frozen before P09. Mapping and citations are private even after adoption.
CREATE TABLE alternative_ballots (
    book_id TEXT NOT NULL,
    parent INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    first INTEGER NOT NULL CHECK(first IN (0,1)),
    basis TEXT NOT NULL CHECK(length(basis)=64),
    packet TEXT NOT NULL CHECK(length(packet)=64),
    response TEXT CHECK(json_valid(response)),
    result_ref TEXT CHECK(length(result_ref)=64),
    CHECK((response IS NULL)=(result_ref IS NULL)),
    PRIMARY KEY(book_id,parent),
    UNIQUE(book_id,task_id),
    FOREIGN KEY(book_id,parent) REFERENCES alternative_rounds(book_id,parent),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
