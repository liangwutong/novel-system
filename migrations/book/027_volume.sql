-- A volume window is anchored to its actual planner root, never just its ordinal.
CREATE TABLE volume_steps (
    book_id TEXT NOT NULL,
    parent INTEGER NOT NULL,
    step INTEGER NOT NULL CHECK(step>0),
    task_id INTEGER NOT NULL,
    scope TEXT NOT NULL CHECK(json_valid(scope)),
    packet TEXT NOT NULL CHECK(length(packet)=64),
    PRIMARY KEY(book_id,parent,step),
    UNIQUE(book_id,task_id),
    UNIQUE(book_id,parent,step,task_id),
    FOREIGN KEY(book_id,parent) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;

CREATE TABLE volume_outputs (
    book_id TEXT NOT NULL,
    parent INTEGER NOT NULL,
    step INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    operation TEXT NOT NULL DEFAULT 'dispatch' CHECK(operation='dispatch'),
    result_ref TEXT NOT NULL CHECK(length(result_ref)=64),
    response TEXT NOT NULL CHECK(json_valid(response)),
    decision TEXT NOT NULL CHECK(json_valid(decision)),
    version INTEGER,
    PRIMARY KEY(book_id,parent,step),
    FOREIGN KEY(book_id,parent,step,task_id) REFERENCES volume_steps(book_id,parent,step,task_id),
    FOREIGN KEY(book_id,task_id,attempt) REFERENCES dispatch_replies(book_id,task_id,attempt),
    FOREIGN KEY(book_id,version) REFERENCES action_candidates(book_id,version),
    FOREIGN KEY(book_id,operation,request_id) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;

-- Only approved windows dispatch a single successor. No projected ending is a handoff.
CREATE TABLE volume_adoptions (
    book_id TEXT NOT NULL,
    parent INTEGER NOT NULL,
    volume INTEGER NOT NULL CHECK(volume>0),
    book_version INTEGER NOT NULL,
    version INTEGER NOT NULL,
    proposal INTEGER NOT NULL,
    review INTEGER NOT NULL CHECK(review>proposal),
    snapshot_id TEXT NOT NULL,
    digest TEXT NOT NULL CHECK(length(digest)=64),
    trial TEXT NOT NULL CHECK(json_valid(trial)),
    comparison TEXT NOT NULL CHECK(json_valid(comparison)),
    request_id TEXT NOT NULL,
    operation TEXT NOT NULL DEFAULT 'adopt_volume' CHECK(operation='adopt_volume'),
    chapter INTEGER NOT NULL CHECK(chapter>0),
    next_task INTEGER NOT NULL,
    PRIMARY KEY(book_id,parent),
    UNIQUE(book_id,version),
    UNIQUE(book_id,snapshot_id),
    UNIQUE(book_id,next_task),
    FOREIGN KEY(book_id,book_version) REFERENCES book_plan_adoptions(book_id,version),
    FOREIGN KEY(book_id,version) REFERENCES action_bindings(book_id,version),
    FOREIGN KEY(book_id,parent,proposal) REFERENCES volume_outputs(book_id,parent,step),
    FOREIGN KEY(book_id,parent,review) REFERENCES volume_outputs(book_id,parent,step),
    FOREIGN KEY(book_id,snapshot_id) REFERENCES book_snapshots(book_id,snapshot_id)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(book_id,operation,request_id) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(book_id,next_task) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
