-- Semantic advice is never an approval. Keep scope and the selected reply id, not a copy of the prose.
CREATE TABLE semantic_turns (
  book_id TEXT NOT NULL,
  scope TEXT NOT NULL CHECK(length(scope)=64),
  step INTEGER NOT NULL CHECK(step BETWEEN 1 AND 3),
  task_id INTEGER NOT NULL,
  writer INTEGER,
  query TEXT NOT NULL CHECK(json_valid(query)),
  packet TEXT NOT NULL CHECK(length(packet)=64),
  selected TEXT CHECK(length(selected)=64),
  destination TEXT CHECK(destination IN ('V02','V03')),
  PRIMARY KEY(book_id,scope,step),
  UNIQUE(book_id,task_id),
  CHECK(destination IS NULL OR (selected IS NOT NULL AND (writer IS NULL)=(destination='V03'))),
  FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id),
  FOREIGN KEY(book_id,writer) REFERENCES candidate_handoffs(book_id,writer)
) STRICT, WITHOUT ROWID;
CREATE INDEX semantic_writer ON semantic_turns(book_id,writer,step);
-- A sealed V02 evidence request remains intact when fresh evidence warrants one more comparison.
CREATE TABLE semantic_rechecks (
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
