-- A child P08 root owns exactly one rendition of a contiguous range of scenes.
CREATE TABLE scene_units(
    book_id TEXT NOT NULL,
    root INTEGER NOT NULL,
    parent INTEGER NOT NULL,
    first_scene INTEGER NOT NULL CHECK(first_scene>0),
    last_scene INTEGER NOT NULL CHECK(last_scene>=first_scene),
    epoch INTEGER NOT NULL CHECK(epoch>0),
    chain TEXT NOT NULL CHECK(length(chain)=64),
    minimum INTEGER NOT NULL CHECK(minimum>0),
    maximum INTEGER NOT NULL CHECK(maximum>=minimum),
    active INTEGER NOT NULL CHECK(active IN (0,1)),
    writer INTEGER,
    extract_task INTEGER,
    manifest TEXT CHECK(json_valid(manifest)),
    PRIMARY KEY(book_id,parent),
    UNIQUE(book_id,writer),
    UNIQUE(book_id,extract_task),
    UNIQUE(book_id,root,first_scene,epoch),
    FOREIGN KEY(book_id,root) REFERENCES chapter_plan_adoptions(book_id,next_task),
    FOREIGN KEY(book_id,parent) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,writer) REFERENCES writing_candidates(book_id,task_id),
    FOREIGN KEY(book_id,extract_task) REFERENCES tasks(book_id,task_id),
    CHECK((writer IS NULL)=(extract_task IS NULL) AND (writer IS NULL)=(manifest IS NULL))
) STRICT, WITHOUT ROWID;
CREATE UNIQUE INDEX scene_active ON scene_units(book_id,root,first_scene) WHERE active=1;

-- Both the old whole-chapter handoff and each new scene come from a real T12 writer.
-- Keep all previous batch identities and their outputs, including historical revisions.
PRAGMA defer_foreign_keys=ON;
CREATE TEMP TABLE prior_batches AS SELECT * FROM candidate_extract_batches;
DROP TABLE candidate_extract_batches;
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
    FOREIGN KEY(book_id,writer) REFERENCES writing_candidates(book_id,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
INSERT INTO candidate_extract_batches SELECT * FROM prior_batches;
DROP TABLE prior_batches;
