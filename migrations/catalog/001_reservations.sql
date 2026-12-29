-- The directory reserves routing keys only. The book database owns acceptance.
CREATE TABLE reservations (
    subject TEXT NOT NULL CHECK(length(subject) > 0),
    request_id TEXT NOT NULL CHECK(length(request_id) BETWEEN 1 AND 96
        AND request_id GLOB '[A-Za-z0-9一-鿿]*'
        AND request_id NOT GLOB '*[^A-Za-z0-9一-鿿_-]*' AND instr(request_id, char(0)) = 0),
    input_sha256 TEXT NOT NULL CHECK(length(input_sha256) = 64
        AND input_sha256 NOT GLOB '*[^0-9a-f]*' AND instr(input_sha256, char(0)) = 0),
    book_id TEXT NOT NULL UNIQUE CHECK(length(book_id) BETWEEN 1 AND 96
        AND book_id GLOB '[A-Za-z0-9一-鿿]*'
        AND book_id NOT GLOB '*[^A-Za-z0-9一-鿿_-]*' AND instr(book_id, char(0)) = 0),
    PRIMARY KEY(subject, request_id),
    UNIQUE(subject, request_id, input_sha256, book_id)
) STRICT, WITHOUT ROWID;

CREATE TRIGGER reservations_insert BEFORE INSERT ON reservations
BEGIN
    SELECT RAISE(ABORT, 'wrong_subject') WHERE NOT EXISTS (
        SELECT 1 FROM storage_identity
        WHERE singleton = 1 AND subject = NEW.subject AND book_id = ''
    );
    SELECT RAISE(ABORT, 'already_reserved') WHERE EXISTS (
        SELECT 1 FROM reservations WHERE book_id = NEW.book_id
            OR (subject = NEW.subject AND request_id = NEW.request_id)
    );
END;

CREATE TRIGGER reservations_no_update BEFORE UPDATE ON reservations
BEGIN
    SELECT RAISE(ABORT, 'immutable_reservation');
END;

CREATE TRIGGER reservations_no_delete BEFORE DELETE ON reservations
BEGIN
    SELECT RAISE(ABORT, 'immutable_reservation');
END;
