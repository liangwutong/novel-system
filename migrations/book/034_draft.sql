-- One authorized content replacement per original writer, regardless of transport attempts.
CREATE TABLE draft_retries (
    book_id TEXT NOT NULL,
    original INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    result_ref TEXT NOT NULL CHECK(length(result_ref)=64),
    prefix_end INTEGER NOT NULL CHECK(prefix_end>=0),
    prefix_sha256 TEXT NOT NULL CHECK(length(prefix_sha256)=64),
    reviewer INTEGER NOT NULL,
    writer INTEGER NOT NULL,
    PRIMARY KEY(book_id,original),
    UNIQUE(book_id,writer),
    FOREIGN KEY(book_id,original) REFERENCES release_steps(book_id,writer),
    FOREIGN KEY(book_id,original,attempt) REFERENCES dispatch_replies(book_id,task_id,attempt),
    FOREIGN KEY(book_id,reviewer) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,writer) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;

-- The local candidate source uses (writer, revision, branch). Only complete chapters appear here.
CREATE TABLE candidate_handoffs (
    book_id TEXT NOT NULL,
    parent INTEGER NOT NULL,
    original INTEGER NOT NULL,
    writer INTEGER NOT NULL,
    snapshot_id TEXT NOT NULL,
    branch TEXT NOT NULL,
    chapter INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    chars INTEGER NOT NULL CHECK(chars>0),
    text_sha256 TEXT NOT NULL CHECK(length(text_sha256)=64),
    manifest TEXT NOT NULL CHECK(json_valid(manifest)),
    extract_task INTEGER NOT NULL,
    comparison_task INTEGER NOT NULL,
    PRIMARY KEY(book_id,parent),
    UNIQUE(book_id,writer),
    FOREIGN KEY(book_id,parent) REFERENCES chapter_plan_adoptions(book_id,next_task),
    FOREIGN KEY(book_id,original) REFERENCES release_steps(book_id,writer),
    FOREIGN KEY(book_id,writer) REFERENCES writing_candidates(book_id,task_id),
    FOREIGN KEY(book_id,snapshot_id) REFERENCES book_snapshots(book_id,snapshot_id),
    FOREIGN KEY(book_id,extract_task) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,comparison_task) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
