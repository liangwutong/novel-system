-- One immutable role binding from this chapter until its successor.
CREATE TABLE profile_bindings (
    book_id TEXT NOT NULL REFERENCES storage_identity(book_id),
    slot TEXT NOT NULL,
    first_chapter INTEGER NOT NULL CHECK(first_chapter>0),
    fingerprint TEXT NOT NULL CHECK(length(fingerprint)=64),
    mode TEXT NOT NULL CHECK(length(mode)=64),
    body TEXT NOT NULL,
    authorization TEXT CHECK(length(authorization)=64),
    PRIMARY KEY(book_id,slot,first_chapter)
) STRICT, WITHOUT ROWID;

CREATE TRIGGER profile_no_update BEFORE UPDATE ON profile_bindings
BEGIN
    SELECT RAISE(ABORT,'immutable_profile');
END;

CREATE TRIGGER profile_no_delete BEFORE DELETE ON profile_bindings
BEGIN
    SELECT RAISE(ABORT,'immutable_profile');
END;

-- The clock starts at the original committed receipt, never at reissue.
CREATE TABLE profile_capabilities (
    book_id TEXT NOT NULL,
    receipt_id INTEGER NOT NULL,
    mode TEXT NOT NULL CHECK(length(mode)=64),
    profile TEXT NOT NULL CHECK(length(profile)=64),
    packet TEXT NOT NULL CHECK(length(packet)=64),
    model TEXT NOT NULL,
    PRIMARY KEY(book_id,receipt_id),
    FOREIGN KEY(book_id,receipt_id) REFERENCES receipts(book_id,receipt_id)
) STRICT, WITHOUT ROWID;

CREATE INDEX profile_latest ON profile_capabilities(book_id,mode,receipt_id);

-- Invalidation also covers a committed probe whose issuer has not yet run.
CREATE TABLE profile_state (
    book_id TEXT NOT NULL REFERENCES storage_identity(book_id),
    mode TEXT NOT NULL CHECK(length(mode)=64),
    floor INTEGER NOT NULL DEFAULT 0 CHECK(floor>=0),
    reason TEXT,
    first_miss TEXT,
    PRIMARY KEY(book_id,mode)
) STRICT, WITHOUT ROWID;
