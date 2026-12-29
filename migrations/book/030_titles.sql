-- A title round references the gateway's durable receipt. W01.main lives in send_reviews.
CREATE TABLE title_steps (
    book_id TEXT NOT NULL,
    scope TEXT NOT NULL CHECK(length(scope)=64),
    turn INTEGER NOT NULL CHECK(turn>0),
    stage TEXT NOT NULL CHECK(stage IN ('input','writer','directory')),
    task_id INTEGER NOT NULL,
    result_ref TEXT CHECK(length(result_ref)=64),
    decision TEXT CHECK(decision IN ('合格','重拟','可发送','需补证','需改写')),
    title TEXT,
    PRIMARY KEY(book_id,scope,turn,stage),
    UNIQUE(book_id,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;

-- A chapter proposal remains outside the directory until the same transaction locks it.
CREATE TABLE title_approvals (
    id INTEGER PRIMARY KEY,
    book_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    scope TEXT NOT NULL CHECK(length(scope)=64),
    version INTEGER NOT NULL CHECK(version>0),
    kind TEXT NOT NULL CHECK(kind IN ('volume','chapter')),
    number INTEGER NOT NULL CHECK(number>0),
    candidate TEXT CHECK(length(candidate)=64),
    title TEXT NOT NULL CHECK(length(title)>0),
    prefix TEXT NOT NULL CHECK(length(prefix)=64),
    proof TEXT NOT NULL,
    digest TEXT NOT NULL CHECK(length(digest)=64),
    published INTEGER NOT NULL CHECK(published IN (0,1)),
    UNIQUE(book_id,scope),
    UNIQUE(book_id,digest),
    CHECK ((kind='volume')=(candidate IS NULL)),
    FOREIGN KEY(book_id,snapshot_id) REFERENCES book_snapshots(book_id,snapshot_id)
) STRICT;
CREATE UNIQUE INDEX title_order ON title_approvals(book_id,version) WHERE published=1;
CREATE UNIQUE INDEX title_slot ON title_approvals(book_id,kind,number) WHERE published=1;
