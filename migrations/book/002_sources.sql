-- The same local number in two domains or branches denotes two separate sources.
CREATE TABLE sources (
    book_id TEXT NOT NULL REFERENCES storage_identity(book_id) CHECK(book_id <> ''),
    domain TEXT NOT NULL CHECK(domain IN ('commission', 'candidate', 'final')),
    local_id INTEGER NOT NULL CHECK(local_id >= 1),
    revision INTEGER NOT NULL CHECK(revision >= 0),
    branch TEXT NOT NULL DEFAULT '',
    original_address TEXT NOT NULL CHECK(length(original_address) > 0),
    original_sha256 TEXT NOT NULL CHECK(length(original_sha256) = 64
        AND original_sha256 NOT GLOB '*[^0-9a-f]*' AND instr(original_sha256, char(0)) = 0),
    original_size INTEGER NOT NULL CHECK(original_size >= 0),
    text_address TEXT NOT NULL CHECK(length(text_address) > 0 AND text_address <> original_address),
    text_sha256 TEXT NOT NULL CHECK(length(text_sha256) = 64
        AND text_sha256 NOT GLOB '*[^0-9a-f]*' AND instr(text_sha256, char(0)) = 0),
    text_size INTEGER NOT NULL CHECK(text_size >= 0),
    extractor TEXT NOT NULL CHECK(length(extractor) > 0),
    last_paragraph INTEGER CHECK(last_paragraph > 0),
    CHECK((domain <> 'candidate' AND branch = '') OR
          (domain = 'candidate' AND length(branch) BETWEEN 1 AND 96
           AND branch GLOB '[A-Za-z0-9一-鿿]*'
           AND branch NOT GLOB '*[^A-Za-z0-9一-鿿_-]*' AND instr(branch, char(0)) = 0)),
    CHECK((last_paragraph IS NULL) = (text_size = 0)),
    PRIMARY KEY(book_id, domain, local_id, revision, branch),
    -- The tail must be present at commit. Each paragraph requires its predecessor.
    FOREIGN KEY(book_id, domain, local_id, revision, branch, last_paragraph)
        REFERENCES source_paragraphs(book_id, domain, local_id, revision, branch, paragraph_no)
        DEFERRABLE INITIALLY DEFERRED
) STRICT, WITHOUT ROWID;

CREATE TABLE source_paragraphs (
    book_id TEXT NOT NULL,
    domain TEXT NOT NULL,
    local_id INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    branch TEXT NOT NULL DEFAULT '',
    paragraph_no INTEGER NOT NULL CHECK(paragraph_no >= 1),
    start_cp INTEGER NOT NULL CHECK(start_cp >= 0),
    end_cp INTEGER NOT NULL CHECK(end_cp >= start_cp),
    location TEXT NOT NULL CHECK(length(location) > 0),
    sha256 TEXT NOT NULL CHECK(length(sha256) = 64
        AND sha256 NOT GLOB '*[^0-9a-f]*' AND instr(sha256, char(0)) = 0),
    PRIMARY KEY(book_id, domain, local_id, revision, branch, paragraph_no),
    FOREIGN KEY(book_id, domain, local_id, revision, branch)
        REFERENCES sources(book_id, domain, local_id, revision, branch)
) STRICT, WITHOUT ROWID;

-- Do not rely on DELETE triggers for INSERT OR REPLACE when recursive_triggers is off.
CREATE TRIGGER sources_no_replace BEFORE INSERT ON sources
WHEN EXISTS (SELECT 1 FROM sources
             WHERE (book_id, domain, local_id, revision, branch) =
                   (NEW.book_id, NEW.domain, NEW.local_id, NEW.revision, NEW.branch))
BEGIN
    SELECT RAISE(ABORT, 'source_exists');
END;

CREATE TRIGGER sources_no_update BEFORE UPDATE ON sources
BEGIN
    SELECT RAISE(ABORT, 'immutable_source');
END;

CREATE TRIGGER sources_no_delete BEFORE DELETE ON sources
BEGIN
    SELECT RAISE(ABORT, 'immutable_source');
END;

CREATE TRIGGER paragraphs_insert BEFORE INSERT ON source_paragraphs
BEGIN
    SELECT RAISE(ABORT, 'invalid_paragraph_scope') WHERE NOT EXISTS (
        SELECT 1 FROM sources
        WHERE (book_id, domain, local_id, revision, branch) =
              (NEW.book_id, NEW.domain, NEW.local_id, NEW.revision, NEW.branch)
              AND NEW.paragraph_no <= last_paragraph AND NEW.end_cp <= text_size
    );
    SELECT RAISE(ABORT, 'paragraph_exists') WHERE EXISTS (
        SELECT 1 FROM source_paragraphs
        WHERE (book_id, domain, local_id, revision, branch, paragraph_no) =
              (NEW.book_id, NEW.domain, NEW.local_id, NEW.revision, NEW.branch, NEW.paragraph_no)
    );
    SELECT RAISE(ABORT, 'discontinuous_paragraph') WHERE
        (NEW.paragraph_no = 1 AND NEW.start_cp <> 0) OR
        (NEW.paragraph_no > 1 AND NOT EXISTS (
            SELECT 1 FROM source_paragraphs
            WHERE (book_id, domain, local_id, revision, branch, paragraph_no) =
                  (NEW.book_id, NEW.domain, NEW.local_id, NEW.revision, NEW.branch, NEW.paragraph_no - 1)
                  AND NEW.start_cp - end_cp IN (1, 2)
        ));
END;

CREATE TRIGGER paragraphs_no_update BEFORE UPDATE ON source_paragraphs
BEGIN
    SELECT RAISE(ABORT, 'immutable_paragraph');
END;

CREATE TRIGGER paragraphs_no_delete BEFORE DELETE ON source_paragraphs
BEGIN
    SELECT RAISE(ABORT, 'immutable_paragraph');
END;
