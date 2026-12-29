-- Workspace-wide endpoint quotas. Only opaque request identifiers and metering data.
CREATE TABLE model_attempts (
    call_id TEXT PRIMARY KEY CHECK(length(call_id)=64),
    book TEXT NOT NULL,
    logical TEXT NOT NULL,
    attempt INTEGER NOT NULL CHECK(attempt>0),
    channel TEXT NOT NULL,
    policy TEXT NOT NULL,
    started INTEGER NOT NULL,
    expires INTEGER NOT NULL,
    reserved INTEGER NOT NULL CHECK(reserved>0),
    consumed INTEGER CHECK(consumed>=0),
    held INTEGER NOT NULL CHECK(held>=0),
    charged INTEGER CHECK(charged>=0),
    usage TEXT,
    state TEXT NOT NULL CHECK(state IN ('active','unknown','settled','rejected')),
    rejection TEXT,
    retry_at INTEGER,
    CHECK((state='settled')=(charged IS NOT NULL AND usage IS NOT NULL)),
    UNIQUE(book,logical,attempt)
) STRICT, WITHOUT ROWID;
CREATE INDEX attempt_window ON model_attempts(channel,started);
CREATE INDEX attempt_hold ON model_attempts(book,state);
