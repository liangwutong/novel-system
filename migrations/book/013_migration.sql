-- A service revision points only at newly frozen bindings of the affected roles.
CREATE TABLE profile_switches (
    book_id TEXT NOT NULL,
    service INTEGER NOT NULL CHECK(service>0),
    slot TEXT NOT NULL,
    first_chapter INTEGER NOT NULL CHECK(first_chapter>0),
    binding TEXT NOT NULL,
    previous TEXT NOT NULL CHECK(length(previous)=64),
    reason TEXT NOT NULL,
    evidence TEXT NOT NULL CHECK(length(evidence)=64),
    request_id TEXT NOT NULL,
    operation TEXT NOT NULL DEFAULT 'switch' CHECK(operation='switch'),
    PRIMARY KEY(book_id,slot,service),
    FOREIGN KEY(book_id,binding,first_chapter)
        REFERENCES profile_bindings(book_id,slot,first_chapter),
    FOREIGN KEY(book_id,operation,request_id)
        REFERENCES receipts(book_id,operation,request_id) DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;

CREATE TRIGGER switches_no_update BEFORE UPDATE ON profile_switches
BEGIN
    SELECT RAISE(ABORT,'immutable_switch');
END;

CREATE TRIGGER switches_no_delete BEFORE DELETE ON profile_switches
BEGIN
    SELECT RAISE(ABORT,'immutable_switch');
END;
