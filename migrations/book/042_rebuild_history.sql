CREATE TABLE rebuild_disclosures (
    book_id TEXT NOT NULL,
    chapter INTEGER NOT NULL,
    comparison TEXT NOT NULL CHECK(length(comparison)=64),
    original_calls TEXT NOT NULL CHECK(json_valid(original_calls)),
    PRIMARY KEY(book_id,chapter),
    FOREIGN KEY(book_id,chapter) REFERENCES chapter_rebuilds(book_id,chapter)
) STRICT, WITHOUT ROWID;
