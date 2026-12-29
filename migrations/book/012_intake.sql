-- D01: role settings are intentions, never proof of permission or an endpoint probe.
CREATE TABLE intake_analysis (
    book_id TEXT PRIMARY KEY REFERENCES submissions(book_id),
    instruction INTEGER NOT NULL CHECK(instruction>0),
    template TEXT NOT NULL CHECK(length(template)=64),
    route TEXT NOT NULL
) STRICT, WITHOUT ROWID;

-- Coordinates refer only to unmodified U04 commission paragraphs in this edition.
CREATE TABLE intake_units (
    book_id TEXT NOT NULL REFERENCES intake_analysis(book_id),
    domain TEXT NOT NULL DEFAULT 'commission' CHECK(domain='commission'),
    local_id INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    branch TEXT NOT NULL DEFAULT '' CHECK(branch=''),
    paragraph_no INTEGER NOT NULL,
    item_no INTEGER NOT NULL CHECK(item_no>0),
    kind TEXT NOT NULL CHECK(kind IN ('heading','paragraph','cell')),
    headers TEXT NOT NULL,
    subjects TEXT NOT NULL,
    sentences TEXT NOT NULL,
    PRIMARY KEY(book_id,local_id,revision,paragraph_no),
    FOREIGN KEY(book_id,domain,local_id,revision,branch,paragraph_no)
        REFERENCES source_paragraphs(book_id,domain,local_id,revision,branch,paragraph_no)
) STRICT, WITHOUT ROWID;
-- Prevent replacement even on connections with recursive triggers disabled.
CREATE TRIGGER intake_analysis_once BEFORE INSERT ON intake_analysis
WHEN EXISTS(SELECT 1 FROM intake_analysis WHERE book_id=NEW.book_id)
BEGIN
    SELECT RAISE(ABORT,'immutable_analysis');
END;

CREATE TRIGGER intake_analysis_keep BEFORE UPDATE ON intake_analysis
BEGIN
    SELECT RAISE(ABORT,'immutable_analysis');
END;

CREATE TRIGGER intake_analysis_retain BEFORE DELETE ON intake_analysis
BEGIN
    SELECT RAISE(ABORT,'immutable_analysis');
END;

CREATE TRIGGER intake_unit_once BEFORE INSERT ON intake_units
WHEN EXISTS(SELECT 1 FROM intake_units WHERE (book_id,local_id,revision,paragraph_no)
    =(NEW.book_id,NEW.local_id,NEW.revision,NEW.paragraph_no))
BEGIN
    SELECT RAISE(ABORT,'immutable_unit');
END;

CREATE TRIGGER intake_unit_keep BEFORE UPDATE ON intake_units
BEGIN
    SELECT RAISE(ABORT,'immutable_unit');
END;

CREATE TRIGGER intake_unit_retain BEFORE DELETE ON intake_units
BEGIN
    SELECT RAISE(ABORT,'immutable_unit');
END;
