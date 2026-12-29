-- Candidate-local numbers are reconstructed from the immutable ordered document.
CREATE TABLE action_candidates (
    book_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version>0),
    snapshot_id TEXT NOT NULL,
    payload TEXT NOT NULL CHECK(json_valid(payload)),
    digest TEXT NOT NULL CHECK(length(digest)=64),
    PRIMARY KEY(book_id,version),
    FOREIGN KEY(book_id,snapshot_id) REFERENCES book_snapshots(book_id,snapshot_id)
) STRICT, WITHOUT ROWID;

-- Written by the plan adoption transaction, never by candidate creation.
CREATE TABLE action_bindings (
    book_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    scope TEXT NOT NULL CHECK(length(scope)>0),
    snapshot_id TEXT NOT NULL,
    PRIMARY KEY(book_id,version),
    UNIQUE(book_id,scope,snapshot_id),
    FOREIGN KEY(book_id,version) REFERENCES action_candidates(book_id,version),
    FOREIGN KEY(book_id,snapshot_id) REFERENCES book_snapshots(book_id,snapshot_id)
        DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;

CREATE TABLE action_parents (
    book_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    parent INTEGER NOT NULL CHECK(parent<version),
    PRIMARY KEY(book_id,version,parent),
    FOREIGN KEY(book_id,version) REFERENCES action_candidates(book_id,version),
    FOREIGN KEY(book_id,parent) REFERENCES action_bindings(book_id,version)
) STRICT, WITHOUT ROWID;
CREATE INDEX action_downstream ON action_parents(book_id,parent,version);
