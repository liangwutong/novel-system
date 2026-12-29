-- U06 owns readiness and the lifetime split quota. A revoked proposal stays in history.
CREATE TABLE design_work (
    book_id TEXT NOT NULL,
    node INTEGER NOT NULL,
    generation INTEGER NOT NULL CHECK(generation>0),
    inputs TEXT NOT NULL CHECK(length(inputs)=64),
    result TEXT,
    digest TEXT CHECK(length(digest)=64),
    retired TEXT,
    PRIMARY KEY(book_id,node,generation),
    CHECK((result IS NULL)=(digest IS NULL)),
    FOREIGN KEY(book_id,node) REFERENCES split_items(book_id,task_id)
) STRICT, WITHOUT ROWID;
CREATE UNIQUE INDEX current_design ON design_work(book_id,node) WHERE retired IS NULL;

-- Each model turn uses the ordinary dispatch journal, including its accepted reply.
CREATE TABLE design_calls (
    book_id TEXT NOT NULL,
    node INTEGER NOT NULL,
    generation INTEGER NOT NULL,
    step TEXT NOT NULL CHECK(step IN ('main','merge')),
    task_id INTEGER NOT NULL,
    packet TEXT NOT NULL CHECK(length(packet)=64),
    PRIMARY KEY(book_id,node,generation,step),
    UNIQUE(book_id,task_id),
    FOREIGN KEY(book_id,node,generation) REFERENCES design_work(book_id,node,generation),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
