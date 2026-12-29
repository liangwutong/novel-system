-- The permitted text and metering remain in the selected dispatch reply.
CREATE TABLE writing_candidates (
    book_id TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    operation TEXT NOT NULL DEFAULT 'dispatch' CHECK(operation='dispatch'),
    request_id TEXT NOT NULL,
    branch TEXT NOT NULL CHECK(length(branch)>0),
    chapter INTEGER NOT NULL CHECK(chapter>0),
    scene INTEGER NOT NULL CHECK(scene>0),
    revision INTEGER NOT NULL CHECK(revision>0),
    mode TEXT NOT NULL CHECK(mode IN ('trial','main')),
    chars INTEGER NOT NULL CHECK(chars>0),
    text_sha256 TEXT NOT NULL CHECK(length(text_sha256)=64),
    origins TEXT NOT NULL,
    PRIMARY KEY(book_id,task_id),
    UNIQUE(book_id,mode,branch,chapter,scene,revision),
    FOREIGN KEY(book_id,task_id,attempt) REFERENCES dispatch_replies(book_id,task_id,attempt),
    FOREIGN KEY(book_id,operation,request_id) REFERENCES receipts(book_id,operation,request_id)
        DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;

-- A private reading exercise must never arm another graph node, including after restart.
CREATE TRIGGER no_trial_successor BEFORE INSERT ON dependencies
WHEN EXISTS (SELECT 1 FROM tasks WHERE book_id=NEW.book_id AND task_id=NEW.prerequisite AND kind='trial')
BEGIN
    SELECT RAISE(ABORT,'isolated_trial');
END;
