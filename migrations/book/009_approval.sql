-- One W01 decision per proposed wire packet. The U05 receipt and all siblings commit together.
CREATE TABLE send_reviews (
    review_id INTEGER PRIMARY KEY,
    book_id TEXT NOT NULL,
    operation TEXT NOT NULL DEFAULT 'dispatch' CHECK(operation='dispatch'),
    request_id TEXT NOT NULL,
    review_ref TEXT NOT NULL CHECK(length(review_ref)=64),
    position INTEGER NOT NULL CHECK(position>0),
    chapter INTEGER NOT NULL CHECK(chapter>=0),
    target_task INTEGER NOT NULL,
    packet TEXT NOT NULL CHECK(length(packet)=64),
    history TEXT NOT NULL CHECK(length(history)=64),
    decision TEXT NOT NULL CHECK(decision IN ('可发送','需改写','需补证')),
    revoked INTEGER NOT NULL DEFAULT 0 CHECK(revoked IN (0,1)),
    UNIQUE(book_id,request_id,position),
    UNIQUE(book_id,request_id,target_task),
    FOREIGN KEY(book_id,target_task) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,operation,request_id) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED
) STRICT;

CREATE INDEX send_reviews_by_task ON send_reviews(book_id,target_task,review_id);
CREATE INDEX send_reviews_by_chapter ON send_reviews(book_id,chapter,packet);
