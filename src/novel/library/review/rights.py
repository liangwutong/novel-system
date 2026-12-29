"""Bind the exact permissions used by a review. Serialize cancellation with U07 writes."""

from novel.core.rights.policy import digest, require


def bind(c, book, task_id, stamps, *, existing=False):
    expected = set(stamps)
    require(bool(expected), "missing_grant")
    for stamp in expected:
        digest(stamp)
        require(
            not c.execute(
                "SELECT 1 FROM revoked_sources WHERE book_id=? AND stamp=?", (book, stamp)
            ).fetchone(),
            "revoked",
        )
    if existing:
        saved = {
            r[0]
            for r in c.execute(
                "SELECT stamp FROM review_sources WHERE book_id=? AND task_id=?", (book, task_id)
            )
        }
        require(saved == expected, "unbound_review")
    else:
        c.executemany(
            "INSERT INTO review_sources VALUES(?,?,?)",
            ((book, task_id, s) for s in sorted(expected)),
        )


def withdraw(db, book, stamp) -> tuple[int, ...]:
    """Stop affected workers and redact all physical attempts, including rejected repairs."""
    digest(stamp)
    require(book == db.identity.book_id, "wrong_book")

    def apply(c):
        c.execute("INSERT INTO revoked_sources VALUES(?,?) ON CONFLICT DO NOTHING", (book, stamp))
        rows = tuple(
            c.execute(
                "SELECT book_id,task_id FROM review_sources WHERE book_id=? AND stamp=? ORDER BY task_id",
                (book, stamp),
            )
        )
        c.executemany(
            "UPDATE tasks SET state='stale',reason='revoked' WHERE book_id=? AND task_id=? AND sealed=0",
            rows,
        )
        c.executemany("UPDATE task_leases SET expires_utc=NULL WHERE book_id=? AND task_id=?", rows)
        c.executemany(
            "UPDATE dispatch_replies SET content=NULL,status='revoked' WHERE book_id=? AND task_id=?",
            rows,
        )
        return tuple(row[1] for row in rows)

    return db.write(apply)
