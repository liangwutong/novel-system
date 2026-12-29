-- Source of the public assignment is the selected P08 reply. Only W01 can grant a send.
CREATE TABLE release_steps (
    book_id TEXT NOT NULL,
    parent INTEGER NOT NULL,
    scene INTEGER NOT NULL CHECK(scene>0),
    turn INTEGER NOT NULL CHECK(turn IN (1,2)),
    task_id INTEGER NOT NULL,
    packet TEXT NOT NULL CHECK(length(packet)=64),
    context TEXT NOT NULL CHECK(length(context)=64),
    result_ref TEXT,
    response TEXT CHECK(json_valid(response)),
    reviewer INTEGER,
    writer INTEGER,
    PRIMARY KEY(book_id,parent,scene,turn),
    UNIQUE(book_id,task_id),
    UNIQUE(book_id,reviewer),
    UNIQUE(book_id,writer),
    CHECK((result_ref IS NULL)=(response IS NULL)),
    CHECK((reviewer IS NULL)=(writer IS NULL)),
    FOREIGN KEY(book_id,parent) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,reviewer) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,writer) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
