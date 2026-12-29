-- One lock per immutable chapter. U05 inserts chapters and the new snapshot after the business write.
CREATE TABLE chapter_locks(
    book_id TEXT NOT NULL,
    chapter INTEGER NOT NULL CHECK(chapter>0),
    request_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    heading TEXT NOT NULL,
    volume_title TEXT NOT NULL,
    volume INTEGER NOT NULL CHECK(volume>0),
    moment INTEGER,
    chars INTEGER NOT NULL CHECK(chars>0),
    permit TEXT,
    successor INTEGER NOT NULL,
    event_count INTEGER NOT NULL CHECK(event_count>=0),
    events_digest TEXT NOT NULL CHECK(length(events_digest)=64),
    PRIMARY KEY(book_id,chapter),
    UNIQUE(book_id,request_id),
    UNIQUE(book_id,successor),
    FOREIGN KEY(book_id,chapter) REFERENCES chapters(book_id,chapter_no) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(book_id,request_id) REFERENCES chapter_preflights(book_id,request_id),
    FOREIGN KEY(book_id,snapshot_id) REFERENCES book_snapshots(book_id,snapshot_id) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(book_id,heading) REFERENCES title_approvals(book_id,digest),
    FOREIGN KEY(book_id,volume_title) REFERENCES title_approvals(book_id,digest),
    FOREIGN KEY(book_id,permit) REFERENCES terminal_permits(book_id,digest),
    FOREIGN KEY(book_id,successor) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
CREATE UNIQUE INDEX last_lock ON chapter_locks(book_id) WHERE permit IS NOT NULL;
CREATE TRIGGER lock_closed BEFORE INSERT ON chapters
WHEN EXISTS(SELECT 1 FROM chapter_locks WHERE book_id=NEW.book_id AND permit IS NOT NULL AND chapter<NEW.chapter_no)
BEGIN SELECT RAISE(ABORT,'book_finished'); END;
CREATE TRIGGER end_dispatch BEFORE INSERT ON tasks
WHEN NEW.kind='write' AND EXISTS(SELECT 1 FROM chapter_locks WHERE book_id=NEW.book_id AND permit IS NOT NULL)
BEGIN SELECT RAISE(ABORT,'book_finished'); END;
-- Allocate stable book-local IDs in the order of the corrected extraction, never by quotation.
CREATE TABLE chapter_events (
    book_id TEXT NOT NULL,
    event_id INTEGER NOT NULL CHECK(event_id>0),
    chapter INTEGER NOT NULL CHECK(chapter>0),
    memory INTEGER NOT NULL CHECK(memory>0),
    category TEXT NOT NULL CHECK(category IN ('change','doubt','pending')),
    batch INTEGER NOT NULL CHECK(batch>0),
    item_no INTEGER NOT NULL CHECK(item_no>0),
    payload TEXT NOT NULL,
    story_time TEXT CHECK((story_time IS NOT NULL)=(category='change')),
    PRIMARY KEY(book_id,event_id),
    UNIQUE(book_id,chapter,event_id),
    UNIQUE(book_id,chapter,category,batch,item_no),
    FOREIGN KEY(book_id,chapter) REFERENCES chapter_locks(book_id,chapter)
        DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;

CREATE INDEX chapter_event_times ON chapter_events(book_id,story_time,chapter)
    WHERE story_time IS NOT NULL;

-- An ordered set of intervals identifies each verbatim quote, condition or mention.
CREATE TABLE chapter_event_spans (
    book_id TEXT NOT NULL,
    event_id INTEGER NOT NULL,
    chapter INTEGER NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision=1),
    domain TEXT NOT NULL DEFAULT 'final' CHECK(domain='final'),
    branch TEXT NOT NULL DEFAULT '' CHECK(branch=''),
    role TEXT NOT NULL CHECK(role IN ('quote','requirement','mention')),
    quote_no INTEGER NOT NULL CHECK(quote_no>0),
    segment_no INTEGER NOT NULL CHECK(segment_no>0),
    paragraph_no INTEGER NOT NULL,
    start_cp INTEGER NOT NULL CHECK(start_cp>=0),
    end_cp INTEGER NOT NULL CHECK(end_cp>=start_cp),
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    PRIMARY KEY(book_id,event_id,role,quote_no,segment_no),
    FOREIGN KEY(book_id,chapter,event_id) REFERENCES chapter_events(book_id,chapter,event_id),
    FOREIGN KEY(book_id,domain,chapter,revision,branch,paragraph_no)
        REFERENCES source_paragraphs(book_id,domain,local_id,revision,branch,paragraph_no)
) STRICT, WITHOUT ROWID;
-- One permanent number space per book. A local number only names a confirmed
-- object in the candidate bound by this chapter's lock.
CREATE TABLE chapter_entities(
    book_id TEXT NOT NULL,
    entity_id INTEGER NOT NULL CHECK(entity_id>0),
    kind TEXT NOT NULL CHECK(kind IN ('人物','势力','物件','地点','规则')),
    opening_revision INTEGER,
    chapter INTEGER,
    local_id INTEGER CHECK(local_id>0),
    proposal TEXT,
    PRIMARY KEY(book_id,entity_id),
    UNIQUE(book_id,chapter,local_id),
    UNIQUE(book_id,chapter,proposal),
    CHECK((opening_revision IS NULL)=(chapter IS NOT NULL)
          AND (local_id IS NULL)=(chapter IS NULL)
          AND (proposal IS NULL)=(chapter IS NULL)),
    FOREIGN KEY(book_id,opening_revision,entity_id)
        REFERENCES memory_entities(book_id,revision,id),
    FOREIGN KEY(book_id,chapter) REFERENCES chapter_locks(book_id,chapter)
        DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;

-- Point at the first exact occurrence. Its full ordered spans are already registered.
CREATE TABLE chapter_mentions(
    book_id TEXT NOT NULL,
    chapter INTEGER NOT NULL,
    mention_id INTEGER NOT NULL CHECK(mention_id>0),
    event_id INTEGER NOT NULL,
    role TEXT NOT NULL DEFAULT 'mention' CHECK(role='mention'),
    quote_no INTEGER NOT NULL,
    segment_no INTEGER NOT NULL DEFAULT 1 CHECK(segment_no=1),
    spelling TEXT NOT NULL,
    entity_id INTEGER,
    basis TEXT NOT NULL,
    PRIMARY KEY(book_id,mention_id),
    UNIQUE(book_id,chapter,mention_id),
    FOREIGN KEY(book_id,chapter,event_id) REFERENCES chapter_events(book_id,chapter,event_id),
    FOREIGN KEY(book_id,event_id,role,quote_no,segment_no)
        REFERENCES chapter_event_spans(book_id,event_id,role,quote_no,segment_no),
    FOREIGN KEY(book_id,entity_id) REFERENCES chapter_entities(book_id,entity_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX chapter_mentions_entity ON chapter_mentions(book_id,entity_id,chapter);
CREATE INDEX chapter_mentions_label ON chapter_mentions(book_id,spelling,chapter);

CREATE TABLE chapter_mention_options(
    book_id TEXT NOT NULL,
    mention_id INTEGER NOT NULL,
    entity_id INTEGER NOT NULL,
    PRIMARY KEY(book_id,mention_id,entity_id),
    FOREIGN KEY(book_id,mention_id) REFERENCES chapter_mentions(book_id,mention_id),
    FOREIGN KEY(book_id,entity_id) REFERENCES chapter_entities(book_id,entity_id)
) STRICT, WITHOUT ROWID;

CREATE TABLE event_participants(
    book_id TEXT NOT NULL,
    chapter INTEGER NOT NULL,
    event_id INTEGER NOT NULL,
    ordinal INTEGER NOT NULL CHECK(ordinal>0),
    role TEXT NOT NULL,
    spelling TEXT NOT NULL,
    mention_id INTEGER,
    observation TEXT NOT NULL,
    path TEXT NOT NULL,
    stance TEXT NOT NULL,
    PRIMARY KEY(book_id,event_id,ordinal),
    FOREIGN KEY(book_id,chapter,event_id) REFERENCES chapter_events(book_id,chapter,event_id),
    FOREIGN KEY(book_id,chapter,mention_id) REFERENCES chapter_mentions(book_id,chapter,mention_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX event_by_mention ON event_participants(book_id,mention_id,role,event_id);
-- Only a positive result backed by this chapter's observations discharges an obligation.
CREATE TABLE chapter_duties (
    book_id TEXT NOT NULL,
    chapter INTEGER NOT NULL,
    opening INTEGER NOT NULL,
    requirement INTEGER NOT NULL,
    plan_version INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('fulfilled','preparation','ban_checked')),
    action_id INTEGER CHECK(action_id>0),
    result_no INTEGER CHECK(result_no>0),
    CHECK((action_id IS NOT NULL)=(status='fulfilled')),
    CHECK((result_no IS NOT NULL)=(status='fulfilled')),
    PRIMARY KEY(book_id,chapter,requirement),
    FOREIGN KEY(book_id,chapter) REFERENCES chapter_locks(book_id,chapter)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(book_id,opening,requirement) REFERENCES memory_records(book_id,revision,id),
    FOREIGN KEY(book_id,plan_version) REFERENCES book_plan_adoptions(book_id,version)
) STRICT, WITHOUT ROWID;

CREATE TABLE chapter_duty_events (
    book_id TEXT NOT NULL,
    chapter INTEGER NOT NULL,
    requirement INTEGER NOT NULL,
    event_id INTEGER NOT NULL,
    PRIMARY KEY(book_id,chapter,requirement,event_id),
    FOREIGN KEY(book_id,chapter,requirement)
        REFERENCES chapter_duties(book_id,chapter,requirement),
    FOREIGN KEY(book_id,chapter,event_id) REFERENCES chapter_events(book_id,chapter,event_id)
) STRICT, WITHOUT ROWID;

-- Pointers to residual questions in the accepted verdicts. V01 doubt/pending rows stay in chapter_events.
CREATE TABLE chapter_review_items (
    book_id TEXT NOT NULL,
    chapter INTEGER NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('V02','F04')),
    item_no INTEGER NOT NULL CHECK(item_no>0),
    receipt_id INTEGER NOT NULL,
    PRIMARY KEY(book_id,chapter,source,item_no),
    FOREIGN KEY(book_id,chapter) REFERENCES chapter_locks(book_id,chapter)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(book_id,receipt_id) REFERENCES receipts(book_id,receipt_id)
) STRICT, WITHOUT ROWID;
