-- A P07 root belongs to the one chapter dispatched by the approved volume.
CREATE TABLE chapter_plan_steps (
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

CREATE TABLE chapter_plan_outputs (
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
    FOREIGN KEY(book_id,parent,step,task_id) REFERENCES chapter_plan_steps(book_id,parent,step,task_id),
    FOREIGN KEY(book_id,task_id,attempt) REFERENCES dispatch_replies(book_id,task_id,attempt),
    FOREIGN KEY(book_id,version) REFERENCES action_candidates(book_id,version),
    FOREIGN KEY(book_id,operation,request_id) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;

-- The model can never assign a question ID. Source order belongs to one scene.
CREATE TABLE chapter_questions (
    book_id TEXT NOT NULL,
    question_id INTEGER NOT NULL CHECK(question_id>0),
    parent INTEGER NOT NULL,
    branch TEXT NOT NULL,
    scene INTEGER NOT NULL CHECK(scene>0),
    source_kind TEXT NOT NULL,
    source_id INTEGER NOT NULL,
    source_version INTEGER NOT NULL CHECK(source_version>0),
    ordinal INTEGER NOT NULL CHECK(ordinal>0),
    version INTEGER NOT NULL,
    category TEXT NOT NULL CHECK(category IN ('写法选择','前情疑点','范围争议')),
    origin TEXT NOT NULL CHECK(json_valid(origin)),
    question TEXT NOT NULL,
    impact TEXT NOT NULL,
    digest TEXT NOT NULL CHECK(length(digest)=64),
    state TEXT NOT NULL CHECK(state IN ('待核','可选','已解决','无效','硬缺口')),
    judgment TEXT CHECK(json_valid(judgment)),
    PRIMARY KEY(book_id,question_id),
    UNIQUE(book_id,parent,branch,scene,source_kind,source_id,source_version,ordinal),
    FOREIGN KEY(book_id,parent) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,version) REFERENCES action_candidates(book_id,version)
) STRICT, WITHOUT ROWID;
CREATE INDEX chapter_questions_plan ON chapter_questions(book_id,version,scene,ordinal);

-- A first approval changes the plan head; the same transaction may issue the final permit.
CREATE TABLE chapter_plan_adoptions (
    book_id TEXT NOT NULL,
    parent INTEGER NOT NULL,
    volume_version INTEGER NOT NULL,
    branch TEXT NOT NULL,
    permit TEXT CHECK(permit IS NULL OR length(permit)=64),
    version INTEGER NOT NULL,
    proposal INTEGER NOT NULL,
    review INTEGER NOT NULL CHECK(review>proposal),
    snapshot_id TEXT NOT NULL,
    digest TEXT NOT NULL CHECK(length(digest)=64),
    trial TEXT NOT NULL CHECK(json_valid(trial)),
    comparison TEXT NOT NULL CHECK(json_valid(comparison)),
    request_id TEXT NOT NULL,
    operation TEXT NOT NULL DEFAULT 'adopt_chapter' CHECK(operation='adopt_chapter'),
    chapter INTEGER NOT NULL CHECK(chapter>0),
    next_task INTEGER NOT NULL,
    PRIMARY KEY(book_id,parent),
    UNIQUE(book_id,version),
    UNIQUE(book_id,snapshot_id),
    UNIQUE(book_id,next_task),
    FOREIGN KEY(book_id,volume_version) REFERENCES volume_adoptions(book_id,version),
    FOREIGN KEY(book_id,version) REFERENCES action_bindings(book_id,version),
    FOREIGN KEY(book_id,parent,proposal) REFERENCES chapter_plan_outputs(book_id,parent,step),
    FOREIGN KEY(book_id,parent,review) REFERENCES chapter_plan_outputs(book_id,parent,step),
    FOREIGN KEY(book_id,snapshot_id) REFERENCES book_snapshots(book_id,snapshot_id)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(book_id,operation,request_id) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(book_id,next_task) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
