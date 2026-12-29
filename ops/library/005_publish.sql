-- G04. Immutable source-local snapshots share identical records by record digest.
CREATE TABLE archive.releases (
    catalog text NOT NULL, stamp text NOT NULL, batch text NOT NULL CHECK(length(batch)=64),
    manifest jsonb NOT NULL CHECK(jsonb_typeof(manifest)='object'),
    PRIMARY KEY(catalog,stamp,batch),
    FOREIGN KEY(catalog,stamp) REFERENCES archive.permits(catalog,stamp)
);
CREATE TABLE archive.release_rows (
    LIKE archive.evidence INCLUDING CONSTRAINTS,
    digest text NOT NULL CHECK(length(digest)=64),
    PRIMARY KEY(catalog,stamp,kind,number,digest),
    FOREIGN KEY(catalog,stamp) REFERENCES archive.permits(catalog,stamp)
);
CREATE TABLE archive.release_passages (
    LIKE archive.passages INCLUDING CONSTRAINTS,
    revision text NOT NULL,
    PRIMARY KEY(catalog,stamp,kind,number,revision,ordinal),
    FOREIGN KEY(catalog,stamp,kind,number,revision) REFERENCES archive.release_rows ON DELETE CASCADE
);
CREATE INDEX release_paragraph ON archive.release_passages (catalog,stamp,paragraph);
CREATE TABLE archive.release_edges (
    LIKE archive.dependencies INCLUDING CONSTRAINTS,
    revision text NOT NULL,
    PRIMARY KEY(catalog,stamp,kind,number,revision,role),
    FOREIGN KEY(catalog,stamp,kind,number,revision) REFERENCES archive.release_rows ON DELETE CASCADE
);
CREATE INDEX release_reverse ON archive.release_edges(catalog,stamp,target_kind,target);
CREATE TABLE archive.release_members (
    catalog text NOT NULL, stamp text NOT NULL, batch text NOT NULL,
    kind text NOT NULL, number bigint NOT NULL, revision text NOT NULL,
    PRIMARY KEY(catalog,stamp,batch,kind,number),
    FOREIGN KEY(catalog,stamp,batch) REFERENCES archive.releases ON DELETE CASCADE,
    FOREIGN KEY(catalog,stamp,kind,number,revision) REFERENCES archive.release_rows
);
CREATE TABLE archive.release_indexes (
    catalog text NOT NULL, stamp text NOT NULL, batch text NOT NULL, build text NOT NULL,
    PRIMARY KEY(catalog,stamp,batch,build),
    UNIQUE(catalog,stamp,build),
    FOREIGN KEY(catalog,stamp,batch) REFERENCES archive.releases ON DELETE CASCADE,
    FOREIGN KEY(catalog,stamp,build) REFERENCES archive.index_builds ON DELETE CASCADE
);
CREATE TABLE archive.release_ready (
    catalog text NOT NULL, stamp text NOT NULL, batch text NOT NULL,
    PRIMARY KEY(catalog,stamp,batch),
    FOREIGN KEY(catalog,stamp,batch) REFERENCES archive.releases ON DELETE CASCADE
);
CREATE TABLE archive.release_heads (
    catalog text NOT NULL, stamp text NOT NULL, batch text NOT NULL,
    PRIMARY KEY(catalog,stamp),
    FOREIGN KEY(catalog,stamp,batch) REFERENCES archive.release_ready ON DELETE CASCADE
);
CREATE INDEX release_part_reuse ON archive.index_parts(catalog,stamp,digest);

-- Existing C03/C04 data are readable until a managed batch replaces them.
CREATE VIEW archive.visible_releases WITH (security_barrier=true) AS
    SELECT r.* FROM archive.releases r JOIN archive.release_heads h USING(catalog,stamp,batch)
    JOIN archive.visible v USING(catalog,stamp);
CREATE VIEW archive.unmanaged AS
    SELECT v.catalog,v.stamp FROM archive.visible v WHERE NOT EXISTS
    (SELECT FROM archive.release_heads h WHERE (h.catalog,h.stamp)=(v.catalog,v.stamp));
CREATE VIEW archive.chosen_members AS
    SELECT m.* FROM archive.release_members m JOIN archive.visible_releases r USING(catalog,stamp,batch);
CREATE OR REPLACE VIEW archive.visible_evidence WITH (security_barrier=true) AS
    SELECT e.* FROM archive.evidence e JOIN archive.unmanaged v USING(catalog,stamp)
    UNION ALL
    SELECT e.catalog,e.stamp,e.kind,e.number,e.verified,e.data,e.first_p,e.start_at,e.last_p,e.end_at
    FROM archive.release_rows e JOIN archive.chosen_members m
    USING(catalog,stamp,kind,number) WHERE m.revision=e.digest;
CREATE OR REPLACE VIEW archive.visible_passages WITH (security_barrier=true) AS
    SELECT p.* FROM archive.passages p JOIN archive.unmanaged v USING(catalog,stamp)
    UNION ALL
    SELECT p.catalog,p.stamp,p.kind,p.number,p.ordinal,p.paragraph,p.start_at,p.end_at,p.digest
    FROM archive.release_passages p JOIN archive.chosen_members m USING(catalog,stamp,kind,number,revision);
CREATE OR REPLACE VIEW archive.visible_dependencies WITH (security_barrier=true) AS
    SELECT d.* FROM archive.dependencies d JOIN archive.unmanaged v USING(catalog,stamp)
    UNION ALL
    SELECT d.catalog,d.stamp,d.kind,d.number,d.role,d.target_kind,d.target
    FROM archive.release_edges d JOIN archive.chosen_members m USING(catalog,stamp,kind,number,revision);
CREATE OR REPLACE VIEW archive.visible_builds WITH (security_barrier=true) AS
    SELECT b.* FROM archive.index_builds b JOIN archive.visible v USING(catalog,stamp)
    LEFT JOIN archive.release_heads h USING(catalog,stamp)
    LEFT JOIN archive.release_indexes i ON (i.catalog,i.stamp,i.build)=(b.catalog,b.stamp,b.build)
    WHERE h.batch IS NOT DISTINCT FROM i.batch;
CREATE OR REPLACE VIEW archive.visible_parts AS
    SELECT d.* FROM archive.index_parts d JOIN archive.visible_builds b USING(catalog,stamp,build);
CREATE OR REPLACE VIEW archive.visible_people WITH (security_barrier=true) AS
    SELECT p.* FROM archive.index_people p JOIN archive.visible_builds b USING(catalog,stamp,build);

GRANT SELECT, INSERT ON archive.releases,archive.release_rows,archive.release_passages,
    archive.release_edges,archive.release_members,archive.release_indexes,archive.release_ready TO nls_stage;
GRANT SELECT ON archive.visible_releases TO nls_query;
GRANT SELECT ON archive.releases,archive.release_ready TO nls_publish;
GRANT SELECT, INSERT, UPDATE(batch) ON archive.release_heads TO nls_publish;

-- Clear both staged and published derivatives before C08 purges the shared index tables.
CREATE FUNCTION archive.clear_releases() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    DELETE FROM archive.releases WHERE (catalog,stamp)=(NEW.catalog,NEW.stamp);
    DELETE FROM archive.release_rows WHERE (catalog,stamp)=(NEW.catalog,NEW.stamp);
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION archive.clear_releases() FROM PUBLIC;
CREATE TRIGGER purge_releases BEFORE UPDATE OF status ON archive.permits
FOR EACH ROW WHEN (NEW.status='revoked' AND OLD.status IN ('pending','active'))
EXECUTE FUNCTION archive.clear_releases();
