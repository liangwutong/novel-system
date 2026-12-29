-- Exactly one initial submission; later commissioned revisions get separate records.
CREATE TABLE submissions(
    book_id TEXT PRIMARY KEY NOT NULL,
    request_id TEXT NOT NULL,
    operation TEXT NOT NULL DEFAULT 'accept' CHECK(operation='accept'),
    input_sha256 TEXT NOT NULL CHECK(length(input_sha256)=64),
    manifest BLOB NOT NULL,
    budget_fen INTEGER NOT NULL CHECK(budget_fen>=0),
    task_id INTEGER NOT NULL,
    FOREIGN KEY(book_id,operation,request_id) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;

CREATE TRIGGER submissions_no_replace BEFORE INSERT ON submissions
WHEN EXISTS (SELECT 1 FROM submissions WHERE book_id=NEW.book_id)
BEGIN
    SELECT RAISE(ABORT,'submission_exists');
END;

CREATE TRIGGER submissions_no_update BEFORE UPDATE ON submissions
BEGIN
    SELECT RAISE(ABORT,'immutable_submission');
END;

CREATE TRIGGER submissions_no_delete BEFORE DELETE ON submissions
BEGIN
    SELECT RAISE(ABORT,'immutable_submission');
END;
