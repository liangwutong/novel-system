-- Anonymous learning workspace only. Reopen source passages from their live grant.
CREATE TABLE library_reads (
    anonymous TEXT NOT NULL CHECK(length(anonymous)=32),
    request TEXT NOT NULL CHECK(length(request)=64),
    scope TEXT NOT NULL CHECK(length(scope)=64),
    operation TEXT NOT NULL CHECK(length(operation)=64),
    kind TEXT NOT NULL CHECK(kind IN ('initial','requery','expand')),
    status TEXT NOT NULL CHECK(status IN ('pending','interrupted','ok','empty')),
    result TEXT,
    CHECK((status IN ('ok','empty'))=(result IS NOT NULL)),
    UNIQUE(anonymous,operation)
) STRICT;
CREATE UNIQUE INDEX read_start ON library_reads(anonymous,kind) WHERE kind<>'expand';
CREATE UNIQUE INDEX read_inflight ON library_reads(anonymous)
    WHERE status IN ('pending','interrupted');
