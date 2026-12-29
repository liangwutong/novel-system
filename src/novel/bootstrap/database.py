"""Open one catalog or book through the authenticated workspace configuration."""

from novel.storage.sqlite import Database

from .config import RuntimeConfig


def catalog_database(config: RuntimeConfig) -> Database:
    return Database(config.catalog_db, subject=config.subject)


def book_database(config: RuntimeConfig, book_id: str) -> Database:
    return Database(
        config.book_dir(book_id) / "book.sqlite3", subject=config.subject, book_id=book_id
    )
