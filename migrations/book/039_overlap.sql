-- Only positions and digests survive an interrupted comparison. No retained library text.
CREATE TABLE candidate_overlaps (
    id INTEGER PRIMARY KEY,
    book_id TEXT NOT NULL,
    writer INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','passed','rewrite','replan','blocked','verify')),
    digest TEXT NOT NULL CHECK(length(digest)=64),
    evidence TEXT NOT NULL CHECK(json_valid(evidence)),
    FOREIGN KEY(book_id,writer) REFERENCES candidate_handoffs(book_id,writer),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT;
CREATE INDEX overlap_latest ON candidate_overlaps(book_id,writer,id DESC);
