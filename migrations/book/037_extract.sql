-- Each decision belongs to one branch's frozen chapter. The D14 task joins all batches.
CREATE TABLE candidate_extract_batches (
    book_id TEXT NOT NULL,
    writer INTEGER NOT NULL,
    batch INTEGER NOT NULL CHECK(batch>0),
    task_id INTEGER NOT NULL,
    first_no INTEGER NOT NULL CHECK(first_no>0),
    manifest TEXT NOT NULL CHECK(json_valid(manifest)),
    packet TEXT NOT NULL CHECK(length(packet)=64),
    PRIMARY KEY(book_id,writer,batch),
    UNIQUE(book_id,task_id),
    UNIQUE(book_id,writer,batch,task_id),
    FOREIGN KEY(book_id,writer) REFERENCES candidate_handoffs(book_id,writer),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;

-- Local coordinates and the four original V01 columns remain auditable by physical attempt.
CREATE TABLE candidate_extract_outputs (
    book_id TEXT NOT NULL,
    writer INTEGER NOT NULL,
    batch INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    result_ref TEXT NOT NULL CHECK(length(result_ref)=64),
    response TEXT NOT NULL CHECK(json_valid(response)),
    anchors TEXT NOT NULL CHECK(json_valid(anchors)),
    digest TEXT NOT NULL CHECK(length(digest)=64),
    PRIMARY KEY(book_id,writer,batch),
    FOREIGN KEY(book_id,writer,batch,task_id) REFERENCES candidate_extract_batches(book_id,writer,batch,task_id),
    FOREIGN KEY(book_id,task_id,attempt) REFERENCES dispatch_replies(book_id,task_id,attempt)
) STRICT, WITHOUT ROWID;
