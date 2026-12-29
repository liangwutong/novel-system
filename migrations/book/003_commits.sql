-- Results and the two immutable versions used to produce them belong to this book.
CREATE TABLE receipts (
    receipt_id INTEGER PRIMARY KEY,
    book_id TEXT NOT NULL,
    operation TEXT NOT NULL,
    request_id TEXT NOT NULL,
    input_sha256 TEXT NOT NULL CHECK(length(input_sha256)=64),
    space TEXT NOT NULL,
    subject TEXT NOT NULL,
    config_fingerprint TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    expected TEXT NOT NULL,
    previous TEXT NOT NULL,
    actual TEXT NOT NULL,
    logical_key TEXT NOT NULL,
    outputs TEXT NOT NULL,
    mapping TEXT NOT NULL,
    successor_count INTEGER NOT NULL,
    effect_count INTEGER NOT NULL,
    committed_utc TEXT NOT NULL,
    UNIQUE(book_id, operation, request_id),
    UNIQUE(book_id, logical_key),
    UNIQUE(book_id, receipt_id),
    FOREIGN KEY(book_id, expected) REFERENCES book_snapshots(book_id, snapshot_id),
    FOREIGN KEY(book_id, previous) REFERENCES book_snapshots(book_id, snapshot_id),
    FOREIGN KEY(book_id, actual) REFERENCES book_snapshots(book_id, snapshot_id)
) STRICT;

CREATE TRIGGER receipts_no_replace BEFORE INSERT ON receipts
WHEN EXISTS (SELECT 1 FROM receipts WHERE receipt_id=NEW.receipt_id
    OR (book_id=NEW.book_id AND ((operation,request_id)=(NEW.operation,NEW.request_id)
    OR logical_key=NEW.logical_key)))
BEGIN
    SELECT RAISE(ABORT,'receipt_exists');
END;

CREATE TRIGGER receipts_no_update BEFORE UPDATE ON receipts
BEGIN
    SELECT RAISE(ABORT,'immutable_receipt');
END;

CREATE TRIGGER receipts_no_delete BEFORE DELETE ON receipts
BEGIN
    SELECT RAISE(ABORT,'immutable_receipt');
END;

CREATE TABLE successors (
    book_id TEXT NOT NULL,
    receipt_id INTEGER NOT NULL,
    position INTEGER NOT NULL,
    task_id INTEGER NOT NULL CHECK(task_id>0),
    PRIMARY KEY(book_id, receipt_id, position),
    UNIQUE(book_id, receipt_id, task_id),
    FOREIGN KEY(book_id, receipt_id) REFERENCES receipts(book_id, receipt_id)
) STRICT, WITHOUT ROWID;

CREATE TABLE outbox (
    book_id TEXT NOT NULL,
    id TEXT NOT NULL,
    receipt_id INTEGER NOT NULL,
    position INTEGER NOT NULL,
    kind TEXT NOT NULL,
    ref TEXT NOT NULL,
    ack TEXT,
    PRIMARY KEY(book_id, id),
    UNIQUE(book_id, receipt_id, position),
    UNIQUE(book_id, receipt_id, kind, ref),
    FOREIGN KEY(book_id, receipt_id) REFERENCES receipts(book_id, receipt_id)
) STRICT, WITHOUT ROWID;

CREATE INDEX outbox_pending ON outbox(book_id, receipt_id, position) WHERE ack IS NULL;

-- Ranges are fixed when the receipt is inserted. They are fully populated in that transaction.
CREATE TRIGGER successors_insert BEFORE INSERT ON successors
WHEN NOT EXISTS (SELECT 1 FROM receipts WHERE (book_id, receipt_id)=(NEW.book_id, NEW.receipt_id)
    AND NEW.position>=0 AND NEW.position<successor_count)
    OR EXISTS (SELECT 1 FROM successors WHERE (book_id, receipt_id)=(NEW.book_id, NEW.receipt_id)
    AND (position=NEW.position OR task_id=NEW.task_id))
BEGIN
    SELECT RAISE(ABORT,'invalid_successor');
END;

CREATE TRIGGER successors_no_update BEFORE UPDATE ON successors
BEGIN
    SELECT RAISE(ABORT,'immutable_successor');
END;

CREATE TRIGGER successors_no_delete BEFORE DELETE ON successors
BEGIN
    SELECT RAISE(ABORT,'immutable_successor');
END;

CREATE TRIGGER outbox_insert BEFORE INSERT ON outbox
WHEN NEW.ack IS NOT NULL OR NOT EXISTS (
    SELECT 1 FROM receipts WHERE (book_id, receipt_id)=(NEW.book_id, NEW.receipt_id)
    AND NEW.position>=0 AND NEW.position<effect_count)
    OR EXISTS (SELECT 1 FROM outbox WHERE (book_id,id)=(NEW.book_id,NEW.id))
    OR EXISTS (SELECT 1 FROM outbox WHERE (book_id, receipt_id)=(NEW.book_id, NEW.receipt_id)
    AND (position=NEW.position OR (kind,ref)=(NEW.kind,NEW.ref)))
BEGIN
    SELECT RAISE(ABORT,'invalid_effect');
END;

CREATE TRIGGER outbox_ack_once BEFORE UPDATE ON outbox
WHEN OLD.ack IS NOT NULL OR NEW.ack IS NULL OR length(trim(NEW.ack))=0
    OR (NEW.book_id,NEW.id,NEW.receipt_id,NEW.position,NEW.kind,NEW.ref)
    <> (OLD.book_id,OLD.id,OLD.receipt_id,OLD.position,OLD.kind,OLD.ref)
BEGIN
    SELECT RAISE(ABORT,'immutable_effect');
END;

CREATE TRIGGER outbox_no_delete BEFORE DELETE ON outbox
BEGIN
    SELECT RAISE(ABORT,'immutable_effect');
END;

-- Only a lock receipt referencing a nonempty, registered final version advances the chain.
CREATE TABLE chapters (
    book_id TEXT NOT NULL,
    chapter_no INTEGER NOT NULL CHECK(chapter_no>0),
    receipt_id INTEGER NOT NULL,
    domain TEXT NOT NULL DEFAULT 'final' CHECK(domain='final'),
    local_id INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    branch TEXT NOT NULL DEFAULT '' CHECK(branch=''),
    PRIMARY KEY(book_id, chapter_no),
    UNIQUE(book_id, receipt_id),
    UNIQUE(book_id, local_id, revision),
    FOREIGN KEY(book_id, receipt_id) REFERENCES receipts(book_id, receipt_id),
    FOREIGN KEY(book_id,domain,local_id,revision,branch)
        REFERENCES sources(book_id,domain,local_id,revision,branch)
) STRICT, WITHOUT ROWID;

CREATE TRIGGER chapters_insert BEFORE INSERT ON chapters
BEGIN
    SELECT RAISE(ABORT,'chapter_exists') WHERE EXISTS (
        SELECT 1 FROM chapters WHERE book_id=NEW.book_id AND
            (chapter_no=NEW.chapter_no OR receipt_id=NEW.receipt_id
             OR (local_id,revision)=(NEW.local_id,NEW.revision))
    );
    SELECT RAISE(ABORT,'chapter_order') WHERE NOT EXISTS (
        SELECT 1 FROM receipts r
        JOIN book_snapshots a ON a.book_id=r.book_id AND a.snapshot_id=r.actual
        JOIN book_snapshots p ON p.book_id=r.book_id AND p.snapshot_id=r.previous
        WHERE r.book_id=NEW.book_id AND r.receipt_id=NEW.receipt_id AND r.operation='lock'
        AND a.last_chapter=NEW.chapter_no AND p.last_chapter=NEW.chapter_no-1
        AND (NEW.chapter_no=1 OR EXISTS (SELECT 1 FROM chapters
            WHERE book_id=NEW.book_id AND chapter_no=NEW.chapter_no-1))
    );
END;

CREATE TRIGGER chapters_no_update BEFORE UPDATE ON chapters
BEGIN
    SELECT RAISE(ABORT,'immutable_chapter');
END;

CREATE TRIGGER chapters_no_delete BEFORE DELETE ON chapters
BEGIN
    SELECT RAISE(ABORT,'immutable_chapter');
END;
