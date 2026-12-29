-- One immutable version vector per snapshot. Only the live pointers move.
CREATE TABLE book_snapshots (
    book_id TEXT NOT NULL REFERENCES storage_identity(book_id) CHECK(book_id <> ''),
    snapshot_id TEXT NOT NULL CHECK(length(snapshot_id) BETWEEN 1 AND 96
        AND snapshot_id GLOB '[A-Za-z0-9一-鿿]*'
        AND snapshot_id NOT GLOB '*[^A-Za-z0-9一-鿿_-]*' AND instr(snapshot_id, char(0)) = 0),
    commission INTEGER NOT NULL CHECK(commission >= 0),
    last_chapter INTEGER NOT NULL CHECK(last_chapter >= 0),
    memory INTEGER NOT NULL CHECK(memory >= 0),
    plan INTEGER NOT NULL CHECK(plan >= 0),
    instruction INTEGER NOT NULL CHECK(instruction >= 0),
    permission INTEGER NOT NULL CHECK(permission >= 0),
    service INTEGER NOT NULL CHECK(service >= 0),
    PRIMARY KEY(book_id, snapshot_id)
) STRICT, WITHOUT ROWID;

CREATE TRIGGER snapshots_no_replace BEFORE INSERT ON book_snapshots
WHEN EXISTS (SELECT 1 FROM book_snapshots
             WHERE book_id = NEW.book_id AND snapshot_id = NEW.snapshot_id)
BEGIN
    SELECT RAISE(ABORT, 'snapshot_exists');
END;

CREATE TRIGGER snapshots_no_update BEFORE UPDATE ON book_snapshots
BEGIN
    SELECT RAISE(ABORT, 'immutable_snapshot');
END;

CREATE TRIGGER snapshots_no_delete BEFORE DELETE ON book_snapshots
BEGIN
    SELECT RAISE(ABORT, 'immutable_snapshot');
END;

CREATE TABLE book_head (
    book_id TEXT NOT NULL PRIMARY KEY,
    snapshot_id TEXT NOT NULL,
    FOREIGN KEY(book_id, snapshot_id) REFERENCES book_snapshots(book_id, snapshot_id)
) STRICT, WITHOUT ROWID;

CREATE TABLE index_watermarks (
    book_id TEXT NOT NULL,
    index_name TEXT NOT NULL CHECK(length(index_name) > 0),
    snapshot_id TEXT NOT NULL,
    PRIMARY KEY(book_id, index_name),
    FOREIGN KEY(book_id, snapshot_id) REFERENCES book_snapshots(book_id, snapshot_id)
) STRICT, WITHOUT ROWID;
