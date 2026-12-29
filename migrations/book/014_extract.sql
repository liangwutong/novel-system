-- A task owns exactly one disjoint run of paragraph aliases in the submitted edition.
CREATE TABLE extract_batches (
    book_id TEXT NOT NULL REFERENCES intake_analysis(book_id),
    batch INTEGER NOT NULL CHECK(batch>0),
    task_id INTEGER NOT NULL,
    first_no INTEGER NOT NULL CHECK(first_no>0),
    last_no INTEGER NOT NULL CHECK(last_no>=first_no),
    manifest TEXT NOT NULL,
    packet TEXT NOT NULL CHECK(length(packet)=64),
    PRIMARY KEY(book_id,batch),
    UNIQUE(book_id,task_id),
    UNIQUE(book_id,batch,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;

-- Accepted responsibility coverage appears atomically with the selected model response.
CREATE TABLE extract_outputs (
    book_id TEXT NOT NULL,
    batch INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    operation TEXT NOT NULL DEFAULT 'dispatch' CHECK(operation='dispatch'),
    result_ref TEXT NOT NULL CHECK(length(result_ref)=64),
    coverage TEXT NOT NULL,
    questions TEXT NOT NULL,
    PRIMARY KEY(book_id,batch),
    FOREIGN KEY(book_id,batch,task_id) REFERENCES extract_batches(book_id,batch,task_id),
    FOREIGN KEY(book_id,task_id,attempt) REFERENCES dispatch_replies(book_id,task_id,attempt),
    FOREIGN KEY(book_id,operation,request_id) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;

-- No promotion, publication or entity assignment here.
CREATE TABLE extract_candidates (
    book_id TEXT NOT NULL,
    batch INTEGER NOT NULL,
    local_no INTEGER NOT NULL CHECK(local_no>0),
    category TEXT NOT NULL,
    item TEXT NOT NULL,
    evidence TEXT NOT NULL,
    PRIMARY KEY(book_id,batch,local_no),
    FOREIGN KEY(book_id,batch) REFERENCES extract_outputs(book_id,batch)
) STRICT, WITHOUT ROWID;
