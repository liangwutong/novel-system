-- A planning work unit belongs to the opening receipt, not the later adoption.
CREATE TABLE book_plan_steps (
    book_id TEXT NOT NULL,
    step INTEGER NOT NULL CHECK(step>0),
    opening INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    scope TEXT NOT NULL CHECK(json_valid(scope)),
    packet TEXT NOT NULL CHECK(length(packet)=64),
    PRIMARY KEY(book_id,step),
    UNIQUE(book_id,task_id),
    UNIQUE(book_id,step,task_id),
    FOREIGN KEY(book_id,opening) REFERENCES memory_publications(book_id,revision),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;

-- P01 proposals and P02 decisions remain private, each bound to one selected dispatch.
CREATE TABLE book_plan_outputs (
    book_id TEXT NOT NULL,
    step INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    operation TEXT NOT NULL DEFAULT 'dispatch' CHECK(operation='dispatch'),
    result_ref TEXT NOT NULL CHECK(length(result_ref)=64),
    response TEXT NOT NULL CHECK(json_valid(response)),
    decision TEXT NOT NULL CHECK(json_valid(decision)),
    version INTEGER,
    PRIMARY KEY(book_id,step),
    FOREIGN KEY(book_id,step,task_id) REFERENCES book_plan_steps(book_id,step,task_id),
    FOREIGN KEY(book_id,task_id,attempt) REFERENCES dispatch_replies(book_id,task_id,attempt),
    FOREIGN KEY(book_id,version) REFERENCES action_candidates(book_id,version),
    FOREIGN KEY(book_id,operation,request_id) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;

-- Only an actual adoption makes one version available to volume planning.
CREATE TABLE book_plan_adoptions (
    book_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    proposal INTEGER NOT NULL,
    review INTEGER NOT NULL CHECK(review>proposal),
    snapshot_id TEXT NOT NULL,
    digest TEXT NOT NULL CHECK(length(digest)=64),
    trial TEXT NOT NULL CHECK(json_valid(trial)),
    comparison TEXT NOT NULL CHECK(json_valid(comparison)),
    request_id TEXT NOT NULL,
    operation TEXT NOT NULL DEFAULT 'adopt_book' CHECK(operation='adopt_book'),
    next_task INTEGER NOT NULL,
    PRIMARY KEY(book_id,version),
    UNIQUE(book_id,snapshot_id),
    FOREIGN KEY(book_id,version) REFERENCES action_bindings(book_id,version),
    FOREIGN KEY(book_id,proposal) REFERENCES book_plan_outputs(book_id,step),
    FOREIGN KEY(book_id,review) REFERENCES book_plan_outputs(book_id,step),
    FOREIGN KEY(book_id,snapshot_id) REFERENCES book_snapshots(book_id,snapshot_id)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(book_id,operation,request_id) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(book_id,next_task) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
