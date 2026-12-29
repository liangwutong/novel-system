-- Confirmation is a distinct append-only step following the book receipt.
CREATE TABLE confirmations (
    subject TEXT NOT NULL,
    request_id TEXT NOT NULL,
    input_sha256 TEXT NOT NULL,
    book_id TEXT NOT NULL UNIQUE,
    receipt_id TEXT NOT NULL CHECK(length(receipt_id) > 0 AND instr(receipt_id, char(0)) = 0),
    PRIMARY KEY(subject, request_id),
    FOREIGN KEY(subject, request_id, input_sha256, book_id)
        REFERENCES reservations(subject, request_id, input_sha256, book_id)
) STRICT, WITHOUT ROWID;

CREATE TRIGGER confirmations_no_replace BEFORE INSERT ON confirmations
WHEN EXISTS (SELECT 1 FROM confirmations WHERE book_id = NEW.book_id
             OR (subject = NEW.subject AND request_id = NEW.request_id))
BEGIN
    SELECT RAISE(ABORT, 'already_confirmed');
END;

CREATE TRIGGER confirmations_no_update BEFORE UPDATE ON confirmations
BEGIN
    SELECT RAISE(ABORT, 'immutable_confirmation');
END;

CREATE TRIGGER confirmations_no_delete BEFORE DELETE ON confirmations
BEGIN
    SELECT RAISE(ABORT, 'immutable_confirmation');
END;
