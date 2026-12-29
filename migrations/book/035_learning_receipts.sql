-- Book-only links. Physical receipt and reply states live in T05/U07, never inferred here.
CREATE TABLE learning_uses (
    book_id TEXT NOT NULL,
    packet TEXT NOT NULL CHECK(length(packet)=64),
    task_id INTEGER NOT NULL,
    attempt INTEGER NOT NULL CHECK(attempt>0),
    request_id TEXT NOT NULL,
    scope TEXT NOT NULL,
    decision TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    subject TEXT NOT NULL,
    manifest TEXT NOT NULL CHECK(json_valid(manifest)),
    plan TEXT CHECK(plan IS NULL OR json_valid(plan)),
    adoption TEXT CHECK(adoption IS NULL OR json_valid(adoption)),
    CHECK((plan IS NULL)=(adoption IS NULL)),
    PRIMARY KEY(book_id,packet),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,scope) REFERENCES learning_questions(book_id,scope)
) STRICT, WITHOUT ROWID;
CREATE INDEX learning_decisions ON learning_uses(book_id,decision,revision);
CREATE INDEX learning_subjects ON learning_uses(book_id,subject);
CREATE INDEX learning_plans ON learning_uses(book_id,plan) WHERE plan IS NOT NULL;

CREATE TABLE learning_materials (
    book_id TEXT NOT NULL,
    packet TEXT NOT NULL,
    version TEXT NOT NULL CHECK(length(version)=64),
    position INTEGER NOT NULL CHECK(position IN (1,2)),
    search TEXT NOT NULL CHECK(length(search)=64),
    display TEXT NOT NULL CHECK(length(display)=64),
    example TEXT NOT NULL CHECK(length(example)=64),
    comparison TEXT NOT NULL CHECK(length(comparison)=64),
    batch TEXT NOT NULL CHECK(length(batch)=64),
    evidence TEXT NOT NULL CHECK(json_valid(evidence)),
    PRIMARY KEY(book_id,packet,version),
    UNIQUE(book_id,packet,position),
    FOREIGN KEY(book_id,packet) REFERENCES learning_uses(book_id,packet)
) STRICT, WITHOUT ROWID;
CREATE INDEX learning_sources ON learning_materials(book_id,version);

-- Notices also apply to work that has not yet reached the writer.
CREATE TABLE learning_stops (
    book_id TEXT NOT NULL REFERENCES storage_identity(book_id),
    version TEXT NOT NULL CHECK(length(version)=64),
    credential TEXT NOT NULL CHECK(length(credential)=64),
    purpose TEXT NOT NULL CHECK(purpose IN ('display','compare','index')),
    PRIMARY KEY(book_id,version,credential,purpose)
) STRICT, WITHOUT ROWID;

CREATE TABLE learning_landings (
    book_id TEXT NOT NULL,
    packet TEXT NOT NULL,
    chapter_no INTEGER NOT NULL,
    evidence TEXT NOT NULL CHECK(json_valid(evidence)),
    PRIMARY KEY(book_id,packet,chapter_no),
    FOREIGN KEY(book_id,packet) REFERENCES learning_uses(book_id,packet),
    FOREIGN KEY(book_id,chapter_no) REFERENCES chapters(book_id,chapter_no)
) STRICT, WITHOUT ROWID;
CREATE INDEX learning_chapters ON learning_landings(book_id,chapter_no);

CREATE TABLE learning_holds (
    book_id TEXT NOT NULL,
    packet TEXT NOT NULL,
    issue TEXT NOT NULL CHECK(json_valid(issue)),
    resolution TEXT CHECK(resolution IS NULL OR json_valid(resolution)),
    PRIMARY KEY(book_id,packet,issue),
    FOREIGN KEY(book_id,packet) REFERENCES learning_uses(book_id,packet)
) STRICT, WITHOUT ROWID;
