-- The preparation stays fixed. Each subsequent writer owns a distinct provisional source.
-- Migrate within U04's backed up transaction. Reinserting into the original name also
-- settles the deferred references from existing extraction and review rows in SQLite.
PRAGMA defer_foreign_keys=ON;
CREATE TEMP TABLE old_candidates AS SELECT * FROM candidate_handoffs;
DROP TABLE candidate_handoffs;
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
    PRIMARY KEY(book_id,writer),
    UNIQUE(book_id,parent,revision),
    FOREIGN KEY(book_id,parent) REFERENCES chapter_plan_adoptions(book_id,next_task),
    FOREIGN KEY(book_id,original) REFERENCES release_steps(book_id,writer),
    FOREIGN KEY(book_id,writer) REFERENCES writing_candidates(book_id,task_id),
    FOREIGN KEY(book_id,snapshot_id) REFERENCES book_snapshots(book_id,snapshot_id),
    FOREIGN KEY(book_id,extract_task) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,comparison_task) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
INSERT INTO candidate_handoffs SELECT * FROM old_candidates;
DROP TABLE old_candidates;

CREATE TABLE candidate_repairs (
    book_id TEXT NOT NULL,
    chapter INTEGER NOT NULL CHECK(chapter>0),
    turn INTEGER NOT NULL CHECK(turn IN (1,2)),
    prior INTEGER NOT NULL,
    review INTEGER NOT NULL,
    overlap TEXT NOT NULL CHECK(length(overlap)=64),
    targets TEXT NOT NULL CHECK(json_valid(targets)),
    patch TEXT NOT NULL CHECK(length(patch)=64),
    reviewer INTEGER NOT NULL,
    writer INTEGER NOT NULL,
    assembly INTEGER NOT NULL,
    outcome TEXT CHECK(outcome IN ('replaced','unchanged','invalid')),
    disclosure TEXT,
    CHECK((outcome IS NULL)=(disclosure IS NULL)),
    PRIMARY KEY(book_id,chapter,turn),
    UNIQUE(book_id,writer),
    UNIQUE(book_id,assembly),
    FOREIGN KEY(book_id,prior) REFERENCES candidate_handoffs(book_id,writer),
    FOREIGN KEY(book_id,review) REFERENCES receipts(book_id,receipt_id),
    FOREIGN KEY(book_id,reviewer) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,writer) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,assembly) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;

CREATE TABLE chapter_rebuilds (
    book_id TEXT NOT NULL,
    chapter INTEGER NOT NULL CHECK(chapter>0),
    original INTEGER NOT NULL,
    prior INTEGER NOT NULL,
    root INTEGER NOT NULL,
    targets TEXT NOT NULL CHECK(json_valid(targets)),
    evidence TEXT NOT NULL CHECK(length(evidence)=64),
    PRIMARY KEY(book_id,chapter),
    UNIQUE(book_id,root),
    FOREIGN KEY(book_id,original) REFERENCES chapter_plan_adoptions(book_id,parent),
    FOREIGN KEY(book_id,prior) REFERENCES candidate_handoffs(book_id,writer),
    FOREIGN KEY(book_id,root) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
