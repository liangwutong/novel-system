CREATE EXTENSION IF NOT EXISTS vector;
REVOKE ALL ON DATABASE library_test FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE library_test TO nls_stage,nls_publish,nls_query;
CREATE SCHEMA archive;
GRANT USAGE ON SCHEMA archive TO nls_stage,nls_publish,nls_query;

-- A proposal contains source coordinates and hashes, never an object credential or the novel.
CREATE TABLE archive.staged (
    catalog text PRIMARY KEY,
    proposal text NOT NULL,
    source_id text NOT NULL,
    work_id text NOT NULL,
    revision bigint NOT NULL CHECK(revision > 0),
    edition bytea NOT NULL,
    UNIQUE (work_id, source_id, revision)
);
CREATE TABLE archive.permits (
    name text NOT NULL,
    revision bigint NOT NULL CHECK(revision > 0),
    catalog text NOT NULL REFERENCES archive.staged(catalog),
    stamp text NOT NULL UNIQUE,
    terms bytea NOT NULL,
    status text NOT NULL CHECK (status IN ('pending','active','revoked','clean')),
    PRIMARY KEY (name, revision)
);
CREATE UNIQUE INDEX archive_one_current ON archive.permits(name) WHERE status <> 'clean';
CREATE TABLE archive.receipts (
    stamp text REFERENCES archive.permits(stamp),
    reading text NOT NULL,
    PRIMARY KEY(stamp,reading)
);
CREATE VIEW archive.visible AS
    SELECT p.name,p.revision,p.catalog,p.stamp,p.terms,s.edition,s.proposal
    FROM archive.permits p JOIN archive.staged s USING (catalog)
    WHERE p.status='active';

GRANT INSERT, SELECT(catalog,proposal) ON archive.staged TO nls_stage;
GRANT SELECT ON archive.staged,archive.receipts TO nls_publish;
GRANT SELECT, INSERT, UPDATE(status) ON archive.permits TO nls_publish;
GRANT SELECT ON archive.visible TO nls_query;
GRANT INSERT ON archive.receipts TO nls_query;

