"""Book storage assembly. The external corpus has no route through this factory."""

from novel.storage.material import LocalMaterialStore

from .config import RuntimeConfig


def book_store(config: RuntimeConfig, book_id: str) -> LocalMaterialStore:
    return LocalMaterialStore(config.book_dir(book_id), book_id)
