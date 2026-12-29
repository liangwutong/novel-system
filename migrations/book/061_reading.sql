-- One optional reading per chapter. The original candidate and its approval are immutable.
CREATE TABLE reading_checks (
    book_id TEXT NOT NULL,
    chapter INTEGER NOT NULL CHECK(chapter>0),
    prior INTEGER NOT NULL,
    review INTEGER NOT NULL,
    overlap TEXT NOT NULL CHECK(length(overlap)=64),
    focus TEXT NOT NULL CHECK(length(focus)=64),
    swap INTEGER NOT NULL CHECK(swap IN (0,1)),
    trial INTEGER,
    status TEXT NOT NULL CHECK(status IN ('reviewing','original','recheck','verify','adopted','retired')),
    evidence TEXT CHECK(length(evidence)=64),
    PRIMARY KEY(book_id,chapter),
    UNIQUE(book_id,prior),
    UNIQUE(book_id,trial),
    CHECK(status NOT IN ('verify','adopted','retired') OR trial IS NOT NULL),
    FOREIGN KEY(book_id,prior) REFERENCES candidate_handoffs(book_id,writer),
    FOREIGN KEY(book_id,review) REFERENCES receipts(book_id,receipt_id),
    FOREIGN KEY(book_id,trial) REFERENCES candidate_repairs(book_id,writer)
) STRICT, WITHOUT ROWID;

-- U05 owns the selected response, T11 owns the approval. No second copy of either manuscript.
CREATE TABLE reading_turns (
    book_id TEXT NOT NULL,
    chapter INTEGER NOT NULL,
    card TEXT NOT NULL CHECK(card IN ('W06','W05')),
    reviewer INTEGER NOT NULL,
    task_id INTEGER NOT NULL,
    packet TEXT NOT NULL CHECK(length(packet)=64),
    selected TEXT CHECK(length(selected)=64),
    PRIMARY KEY(book_id,chapter,card),
    UNIQUE(book_id,task_id),
    UNIQUE(book_id,reviewer),
    FOREIGN KEY(book_id,chapter) REFERENCES reading_checks(book_id,chapter),
    FOREIGN KEY(book_id,reviewer) REFERENCES tasks(book_id,task_id),
    FOREIGN KEY(book_id,task_id) REFERENCES tasks(book_id,task_id)
) STRICT, WITHOUT ROWID;
