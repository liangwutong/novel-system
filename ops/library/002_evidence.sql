-- The immutable catalog digest identifies an edition. A permit stamp never spans editions.
CREATE UNIQUE INDEX permits_source ON archive.permits(catalog,stamp);
CREATE TABLE archive.evidence (
    catalog text NOT NULL,
    stamp text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('scene','name','event','process','member','link',
        'relation','awareness','disclosure','description')),
    number bigint NOT NULL CHECK (number > 0),
    verified boolean NOT NULL,
    data jsonb NOT NULL CHECK (jsonb_typeof(data)='object'),
    first_p bigint NOT NULL CHECK (first_p > 0),
    start_at bigint NOT NULL CHECK (start_at >= 0),
    last_p bigint NOT NULL,
    end_at bigint NOT NULL CHECK (end_at > 0),
    CHECK ((first_p,start_at) < (last_p,end_at)),
    PRIMARY KEY (catalog,stamp,kind,number),
    FOREIGN KEY (catalog,stamp) REFERENCES archive.permits(catalog,stamp)
);
CREATE UNIQUE INDEX members_order ON archive.evidence
    (catalog,stamp,((data->>'process')::bigint),((data->>'position')::bigint)) WHERE kind='member';
CREATE INDEX evidence_order ON archive.evidence (catalog,stamp,first_p,start_at);
CREATE INDEX evidence_person ON archive.evidence (catalog,stamp,(data->>'person'));

-- Store only code-point windows and UTF-8 digests for quotations. Fetch originals through C01.
CREATE TABLE archive.passages (
    catalog text NOT NULL,
    stamp text NOT NULL,
    kind text NOT NULL,
    number bigint NOT NULL,
    ordinal bigint NOT NULL CHECK (ordinal > 0),
    paragraph bigint NOT NULL CHECK (paragraph > 0),
    start_at bigint NOT NULL CHECK (start_at >= 0),
    end_at bigint NOT NULL CHECK (end_at > start_at),
    digest text NOT NULL CHECK (length(digest)=64),
    PRIMARY KEY (catalog,stamp,kind,number,ordinal),
    FOREIGN KEY (catalog,stamp,kind,number) REFERENCES archive.evidence
);
CREATE INDEX passages_reverse ON archive.passages (catalog,stamp,paragraph,kind,number);

-- A member refers to one process, one scene and optionally an event.
-- A directed link refers to two distinct member keys, never to another edition.
CREATE TABLE archive.dependencies (
    catalog text NOT NULL,
    stamp text NOT NULL,
    kind text NOT NULL,
    number bigint NOT NULL,
    role text NOT NULL,
    target_kind text NOT NULL,
    target bigint NOT NULL,
    PRIMARY KEY (catalog,stamp,kind,number,role),
    FOREIGN KEY (catalog,stamp,kind,number) REFERENCES archive.evidence,
    FOREIGN KEY (catalog,stamp,target_kind,target) REFERENCES archive.evidence
);
CREATE INDEX dependencies_reverse ON archive.dependencies (catalog,stamp,target_kind,target,kind,number);

CREATE VIEW archive.visible_evidence WITH (security_barrier=true) AS
    SELECT e.* FROM archive.evidence e JOIN archive.visible v USING (catalog,stamp);
CREATE VIEW archive.visible_passages WITH (security_barrier=true) AS
    SELECT p.* FROM archive.passages p JOIN archive.visible v USING (catalog,stamp);
CREATE VIEW archive.visible_dependencies WITH (security_barrier=true) AS
    SELECT d.* FROM archive.dependencies d JOIN archive.visible v USING (catalog,stamp);
GRANT SELECT, INSERT ON archive.evidence,archive.passages,archive.dependencies TO nls_stage;
GRANT SELECT ON archive.visible_evidence,archive.visible_passages,archive.visible_dependencies TO nls_query;
