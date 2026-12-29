-- The original source tables and accepted verification turns remain immutable inputs.
CREATE TABLE memory_publications(
    book_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0),
    commission INTEGER NOT NULL CHECK(commission>0),
    snapshot_id TEXT NOT NULL,
    verify_step INTEGER NOT NULL,
    intent_step INTEGER NOT NULL,
    operation TEXT NOT NULL DEFAULT 'opening' CHECK(operation='opening'),
    request_id TEXT NOT NULL,
    plan_task INTEGER NOT NULL,
    basis TEXT NOT NULL CHECK(length(basis)=64),
    PRIMARY KEY(book_id,revision),
    UNIQUE(book_id,commission),
    FOREIGN KEY(book_id,snapshot_id) REFERENCES book_snapshots(book_id,snapshot_id)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(book_id,verify_step) REFERENCES verify_outputs(book_id,step),
    FOREIGN KEY(book_id,intent_step) REFERENCES intent_outputs(book_id,step),
    FOREIGN KEY(book_id,operation,request_id) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(book_id,plan_task) REFERENCES tasks(book_id,task_id)
        DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;

CREATE TABLE memory_entities(
    book_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    id INTEGER NOT NULL CHECK(id>0),
    kind TEXT NOT NULL CHECK(kind IN ('人物','物件','势力','规则','地点')),
    PRIMARY KEY(book_id,revision,id),
    FOREIGN KEY(book_id,revision) REFERENCES memory_publications(book_id,revision)
) STRICT, WITHOUT ROWID;

-- A directed, evidence-bound assertion. Unknown names remain mentions and never become zero IDs.
CREATE TABLE memory_records(
    book_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    id INTEGER NOT NULL CHECK(id>0),
    candidate INTEGER NOT NULL CHECK(candidate>0),
    category TEXT NOT NULL CHECK(category IN ('设定','前史','开场','未来硬要求','禁令','偏好','可选办法','明确留白')),
    kind TEXT NOT NULL CHECK(kind IN ('事实','事件','关系','说法','认知','授权','行使','承诺','要求','禁令','偏好','可选办法','明确留白','未决')),
    state TEXT NOT NULL CHECK(state IN ('已核','待办','生效','参考','待证','已替代')),
    subject INTEGER,
    target INTEGER,
    speaker INTEGER,
    name TEXT NOT NULL,
    action TEXT NOT NULL,
    content TEXT NOT NULL,
    speaker_name TEXT NOT NULL,
    nature TEXT NOT NULL,
    negative TEXT NOT NULL CHECK(negative IN ('是','否','未说明')),
    activation TEXT NOT NULL,
    story TEXT NOT NULL,
    day INTEGER,
    position TEXT NOT NULL,
    chapter INTEGER CHECK(chapter>=0),
    disclosure TEXT NOT NULL,
    visible_at INTEGER CHECK(visible_at>=0),
    access TEXT NOT NULL CHECK(access IN ('规划','限场')),
    replaced_by INTEGER,
    first_proof INTEGER NOT NULL DEFAULT 1 CHECK(first_proof=1),
    PRIMARY KEY(book_id,revision,id),
    UNIQUE(book_id,revision,candidate),
    FOREIGN KEY(book_id,revision) REFERENCES memory_publications(book_id,revision),
    FOREIGN KEY(book_id,revision,subject) REFERENCES memory_entities(book_id,revision,id),
    FOREIGN KEY(book_id,revision,target) REFERENCES memory_entities(book_id,revision,id),
    FOREIGN KEY(book_id,revision,speaker) REFERENCES memory_entities(book_id,revision,id),
    FOREIGN KEY(book_id,revision,replaced_by) REFERENCES memory_records(book_id,revision,id)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(book_id,revision,id,first_proof) REFERENCES memory_evidence(book_id,revision,record_id,ordinal)
        DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;
CREATE INDEX memory_by_subject ON memory_records(book_id,subject,day,revision);
CREATE INDEX memory_by_target ON memory_records(book_id,target,day,revision);
CREATE INDEX memory_visibility ON memory_records(book_id,access,visible_at,chapter,revision);

CREATE TABLE memory_evidence(
    book_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    record_id INTEGER NOT NULL,
    ordinal INTEGER NOT NULL CHECK(ordinal>0),
    material INTEGER NOT NULL,
    commission INTEGER NOT NULL,
    paragraph INTEGER NOT NULL,
    start_cp INTEGER NOT NULL CHECK(start_cp>=0),
    end_cp INTEGER NOT NULL CHECK(end_cp>start_cp),
    quote TEXT NOT NULL CHECK(length(quote)>0),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    PRIMARY KEY(book_id,revision,record_id,ordinal),
    FOREIGN KEY(book_id,revision,record_id) REFERENCES memory_records(book_id,revision,id),
    FOREIGN KEY(book_id,material,commission,paragraph) REFERENCES intake_units(book_id,local_id,revision,paragraph_no)
) STRICT, WITHOUT ROWID;
CREATE INDEX memory_origin ON memory_evidence(book_id,material,commission,paragraph,record_id);

-- Occurrence aliases may be shared by several independent assertions.
CREATE TABLE memory_mentions(
    book_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    id INTEGER NOT NULL CHECK(id>0),
    record_id INTEGER NOT NULL,
    ordinal INTEGER NOT NULL,
    start_cp INTEGER NOT NULL CHECK(start_cp>=0),
    end_cp INTEGER NOT NULL CHECK(end_cp>start_cp),
    spelling TEXT NOT NULL,
    listener TEXT NOT NULL,
    occasion TEXT NOT NULL,
    term TEXT NOT NULL,
    identity TEXT NOT NULL,
    PRIMARY KEY(book_id,revision,id,record_id),
    FOREIGN KEY(book_id,revision,record_id,ordinal)
        REFERENCES memory_evidence(book_id,revision,record_id,ordinal)
) STRICT, WITHOUT ROWID;
CREATE INDEX memory_spelling ON memory_mentions(book_id,spelling,term,revision);
CREATE TABLE memory_choices(
    book_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    record_id INTEGER NOT NULL,
    possible INTEGER NOT NULL,
    PRIMARY KEY(book_id,revision,record_id,possible),
    FOREIGN KEY(book_id,revision,record_id) REFERENCES memory_records(book_id,revision,id),
    FOREIGN KEY(book_id,revision,possible) REFERENCES memory_records(book_id,revision,id)
) STRICT, WITHOUT ROWID;

CREATE TABLE memory_conditions(
    book_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    owner INTEGER NOT NULL,
    position INTEGER NOT NULL CHECK(position>0),
    lhs INTEGER NOT NULL,
    rhs INTEGER,
    relation TEXT NOT NULL CHECK(relation IN ('先于','差值','取值')),
    low_state TEXT NOT NULL CHECK(low_state IN ('整数','无界','待查')),
    low INTEGER,
    high_state TEXT NOT NULL CHECK(high_state IN ('整数','无界','待查')),
    high INTEGER,
    unit TEXT NOT NULL,
    activation TEXT NOT NULL,
    anchor TEXT NOT NULL,
    PRIMARY KEY(book_id,revision,owner,position),
    CHECK((relation='取值')=(rhs IS NULL)),
    CHECK((low_state='整数')=(low IS NOT NULL) AND (high_state='整数')=(high IS NOT NULL)),
    CHECK(low<=high),
    FOREIGN KEY(book_id,revision,owner) REFERENCES memory_records(book_id,revision,id),
    FOREIGN KEY(book_id,revision,lhs) REFERENCES memory_records(book_id,revision,id),
    FOREIGN KEY(book_id,revision,rhs) REFERENCES memory_records(book_id,revision,id)
) STRICT, WITHOUT ROWID;
CREATE INDEX memory_lhs ON memory_conditions(book_id,lhs,revision);
CREATE INDEX memory_rhs ON memory_conditions(book_id,rhs,revision);

CREATE TABLE memory_knowledge(
    book_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    record_id INTEGER NOT NULL,
    person INTEGER,
    observer TEXT NOT NULL,
    stance TEXT NOT NULL CHECK(stance IN ('听闻','采信','存疑','否认','知情','待证')),
    at_day INTEGER,
    PRIMARY KEY(book_id,revision,record_id,observer),
    FOREIGN KEY(book_id,revision,record_id) REFERENCES memory_records(book_id,revision,id),
    FOREIGN KEY(book_id,revision,person) REFERENCES memory_entities(book_id,revision,id)
) STRICT, WITHOUT ROWID;
CREATE INDEX memory_observer ON memory_knowledge(book_id,person,at_day,revision);

CREATE TABLE memory_grants(
    book_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    record_id INTEGER NOT NULL,
    limit_count INTEGER CHECK(limit_count>=0),
    delegation TEXT NOT NULL CHECK(delegation IN ('允许','禁止','待证')),
    PRIMARY KEY(book_id,revision,record_id),
    FOREIGN KEY(book_id,revision,record_id) REFERENCES memory_records(book_id,revision,id)
) STRICT, WITHOUT ROWID;
CREATE TABLE memory_exercise(
    book_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    grant_id INTEGER NOT NULL,
    event_id INTEGER NOT NULL,
    PRIMARY KEY(book_id,revision,grant_id,event_id),
    UNIQUE(book_id,revision,event_id),
    FOREIGN KEY(book_id,revision,grant_id) REFERENCES memory_grants(book_id,revision,record_id),
    FOREIGN KEY(book_id,revision,event_id) REFERENCES memory_records(book_id,revision,id)
) STRICT, WITHOUT ROWID;
