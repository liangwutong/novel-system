-- A response is recovered through the original dispatch journal, not a copied verdict.
CREATE TABLE delivery_reads (
    book_id TEXT NOT NULL,
    basis TEXT NOT NULL CHECK(length(basis)=64),
    turn INTEGER NOT NULL CHECK(turn IN (1,2)),
    task_id INTEGER NOT NULL,
    manifest TEXT NOT NULL CHECK(json_valid(manifest)),
    packet TEXT NOT NULL CHECK(length(packet)=64),
    PRIMARY KEY(book_id,basis,turn),
    UNIQUE(book_id,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;

CREATE TABLE delivery_freezes (
    book_id TEXT PRIMARY KEY,
    basis TEXT NOT NULL,
    turn INTEGER NOT NULL,
    approval TEXT NOT NULL CHECK(length(approval)=64),
    comparison TEXT NOT NULL CHECK(json_valid(comparison)),
    operation TEXT NOT NULL DEFAULT 'freeze' CHECK(operation='freeze'),
    request_id TEXT NOT NULL,
    successor INTEGER NOT NULL,
    FOREIGN KEY(book_id,basis,turn) REFERENCES delivery_reads(book_id,basis,turn),
    FOREIGN KEY(book_id,operation,request_id) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(book_id,successor) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
