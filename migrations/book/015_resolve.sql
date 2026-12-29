-- I02 IDs are candidate aliases, never published entity IDs.
CREATE TABLE resolve_batches(
    book_id TEXT NOT NULL REFERENCES intake_analysis(book_id),
    part INTEGER NOT NULL CHECK(part>0),
    task_id INTEGER NOT NULL,
    packet TEXT NOT NULL CHECK(length(packet)=64),
    PRIMARY KEY(book_id,part),
    UNIQUE(book_id,task_id),
    UNIQUE(book_id,part,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
CREATE TABLE resolve_candidates(
    book_id TEXT NOT NULL,
    candidate INTEGER NOT NULL CHECK(candidate>0),
    part INTEGER NOT NULL,
    batch INTEGER NOT NULL,
    local_no INTEGER NOT NULL,
    PRIMARY KEY(book_id,candidate),
    UNIQUE(book_id,batch,local_no),
    UNIQUE(book_id,part,candidate),
    FOREIGN KEY(book_id,part) REFERENCES resolve_batches(book_id,part),
    FOREIGN KEY(book_id,batch,local_no) REFERENCES extract_candidates(book_id,batch,local_no)
) STRICT, WITHOUT ROWID;

-- The same literal occurrence may support several separate claims.
CREATE TABLE resolve_mentions(
    book_id TEXT NOT NULL,
    candidate INTEGER NOT NULL,
    mention INTEGER NOT NULL CHECK(mention>0),
    paragraph INTEGER NOT NULL CHECK(paragraph>0),
    start INTEGER NOT NULL CHECK(start>=0),
    end INTEGER NOT NULL CHECK(end>start),
    spelling TEXT NOT NULL,
    PRIMARY KEY(book_id,candidate,mention),
    FOREIGN KEY(book_id,candidate) REFERENCES resolve_candidates(book_id,candidate)
) STRICT, WITHOUT ROWID;
CREATE INDEX resolve_occurrence ON resolve_mentions(book_id,mention);

-- The checked proposal and the dispatch receipt are committed together.
CREATE TABLE resolve_outputs(
    book_id TEXT NOT NULL,
    part INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    operation TEXT NOT NULL DEFAULT 'dispatch' CHECK(operation='dispatch'),
    result_ref TEXT NOT NULL CHECK(length(result_ref)=64),
    proposal TEXT NOT NULL,
    PRIMARY KEY(book_id,part),
    FOREIGN KEY(book_id,part,task_id) REFERENCES resolve_batches(book_id,part,task_id),
    FOREIGN KEY(book_id,task_id,attempt) REFERENCES dispatch_replies(book_id,task_id,attempt),
    FOREIGN KEY(book_id,operation,request_id) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;

-- Normalized for reverse lookup. A missing bound has a state, never an implied zero.
CREATE TABLE resolve_conditions(
    book_id TEXT NOT NULL,
    part INTEGER NOT NULL,
    ordinal INTEGER NOT NULL CHECK(ordinal>0),
    owner INTEGER NOT NULL,
    position INTEGER NOT NULL CHECK(position>0),
    lhs INTEGER,
    rhs INTEGER,
    relation TEXT NOT NULL CHECK(relation IN ('取值','差值','先于')),
    low_state TEXT NOT NULL CHECK(low_state IN ('整数','无界','待查')),
    low INTEGER,
    high_state TEXT NOT NULL CHECK(high_state IN ('整数','无界','待查')),
    high INTEGER,
    unit TEXT NOT NULL,
    activation TEXT NOT NULL,
    anchor TEXT NOT NULL,
    PRIMARY KEY(book_id,part,ordinal),
    UNIQUE(book_id,owner,position),
    CHECK((low_state='整数')=(low IS NOT NULL) AND (high_state='整数')=(high IS NOT NULL)),
    CHECK(low<=high),
    FOREIGN KEY(book_id,part) REFERENCES resolve_outputs(book_id,part),
    FOREIGN KEY(book_id,part,owner) REFERENCES resolve_candidates(book_id,part,candidate),
    FOREIGN KEY(book_id,part,lhs) REFERENCES resolve_candidates(book_id,part,candidate),
    FOREIGN KEY(book_id,part,rhs) REFERENCES resolve_candidates(book_id,part,candidate)
) STRICT, WITHOUT ROWID;
CREATE INDEX resolve_lhs ON resolve_conditions(book_id,lhs);
CREATE INDEX resolve_rhs ON resolve_conditions(book_id,rhs);
