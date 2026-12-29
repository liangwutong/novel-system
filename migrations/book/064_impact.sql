-- Result numbers are local to each adopted action graph. Only FINAL events are linked.
CREATE TABLE chapter_result_events (
    book_id TEXT NOT NULL,
    chapter INTEGER NOT NULL CHECK(chapter>0),
    version INTEGER NOT NULL CHECK(version>0),
    action_id INTEGER NOT NULL CHECK(action_id>0),
    result_no INTEGER NOT NULL CHECK(result_no>0),
    event_id INTEGER NOT NULL CHECK(event_id>0),
    PRIMARY KEY(book_id,chapter,version,action_id,result_no,event_id),
    FOREIGN KEY(book_id,version) REFERENCES action_bindings(book_id,version),
    FOREIGN KEY(book_id,chapter,event_id) REFERENCES chapter_events(book_id,chapter,event_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX chapter_result_users ON chapter_result_events(book_id,version,action_id,result_no);
