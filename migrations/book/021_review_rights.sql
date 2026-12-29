-- One task may depend on both a local comparison grant and a different joint-reading grant.
CREATE TABLE review_sources (
    book_id TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    stamp TEXT NOT NULL CHECK(length(stamp)=64),
    PRIMARY KEY(book_id,task_id,stamp),
    FOREIGN KEY(book_id,task_id) REFERENCES originality_reviews(book_id,task_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX review_by_stamp ON review_sources(book_id,stamp,task_id);
CREATE TABLE revoked_sources (
    book_id TEXT NOT NULL REFERENCES storage_identity(book_id),
    stamp TEXT NOT NULL CHECK(length(stamp)=64),
    PRIMARY KEY(book_id,stamp)
) STRICT, WITHOUT ROWID;

-- The withdrawal and a reply can be serialized in either order. Keep the immutable digest for
-- accounting and late-call reconciliation. No response body may survive the transaction.
CREATE TRIGGER redact_late_review AFTER INSERT ON dispatch_replies
WHEN EXISTS(SELECT 1 FROM review_sources s JOIN revoked_sources r USING(book_id,stamp)
    WHERE s.book_id=NEW.book_id AND s.task_id=NEW.task_id)
BEGIN
    UPDATE dispatch_replies SET status='revoked',content=NULL
    WHERE (book_id,task_id,attempt)=(NEW.book_id,NEW.task_id,NEW.attempt);
END;
