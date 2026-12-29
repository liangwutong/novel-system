CREATE TABLE reading_rechecks (
  book_id TEXT NOT NULL,
  writer INTEGER NOT NULL,
  start_after INTEGER NOT NULL CHECK(start_after>0),
  task_id INTEGER NOT NULL,
  status TEXT,
  digest TEXT,
  effective TEXT,
  PRIMARY KEY(book_id,writer),
  UNIQUE(book_id,task_id),
  FOREIGN KEY(book_id,writer) REFERENCES candidate_reviews(book_id,writer),
  FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
