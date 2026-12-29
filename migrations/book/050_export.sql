-- Store an ordered list of public file fingerprints. The directory is bound by the submission.
CREATE TABLE delivery_exports (
    book_id TEXT PRIMARY KEY REFERENCES delivery_freezes(book_id),
    operation TEXT NOT NULL DEFAULT 'export' CHECK(operation='export'),
    request_id TEXT NOT NULL,
    freeze_id INTEGER NOT NULL,
    version TEXT NOT NULL CHECK(length(version)=64),
    files TEXT NOT NULL CHECK(json_valid(files)),
    FOREIGN KEY(book_id,operation,request_id) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(book_id,freeze_id) REFERENCES receipts(book_id,receipt_id)
) STRICT, WITHOUT ROWID;
