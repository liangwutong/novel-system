-- One first comparison per chapter parent. Each role has its own dispatch journal.
CREATE TABLE proposal_rounds (
    book_id TEXT NOT NULL,
    parent INTEGER NOT NULL,
    basis TEXT NOT NULL,
    action INTEGER NOT NULL CHECK(action>0),
    manifest TEXT NOT NULL CHECK(length(manifest)=64),
    deadline TEXT NOT NULL,
    original INTEGER NOT NULL,
    alternate INTEGER NOT NULL CHECK(alternate<>original),
    original_packet TEXT NOT NULL,
    alternate_packet TEXT NOT NULL,
    PRIMARY KEY(book_id,parent),
    FOREIGN KEY(book_id,parent) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,original) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,alternate) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;

CREATE TABLE proposal_outputs (
    book_id TEXT NOT NULL,
    parent INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    result_ref TEXT NOT NULL,
    response TEXT NOT NULL CHECK(json_valid(response)),
    PRIMARY KEY(book_id,task_id),
    FOREIGN KEY(book_id,parent) REFERENCES proposal_rounds(book_id,parent),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
