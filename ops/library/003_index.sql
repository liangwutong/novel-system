-- C04. One immutable generation per edition, grant, use, range and representation.
CREATE TABLE archive.index_builds (
    catalog text NOT NULL,
    stamp text NOT NULL,
    build text NOT NULL CHECK (length(build)=64),
    purpose text NOT NULL,
    mode text NOT NULL CHECK (mode IN ('search','compare')),
    encoder text NOT NULL CHECK (length(encoder)=64),
    lexicon text NOT NULL CHECK (length(lexicon)=64),
    first_p bigint NOT NULL,
    start_at bigint NOT NULL,
    last_p bigint NOT NULL,
    end_at bigint NOT NULL,
    total bigint NOT NULL CHECK (total>0),
    PRIMARY KEY (catalog,stamp,build),
    FOREIGN KEY (catalog,stamp) REFERENCES archive.permits(catalog,stamp),
    CHECK (first_p>0 AND start_at>=0 AND end_at>0 AND (first_p,start_at)<(last_p,end_at))
);
CREATE TABLE archive.index_parts (
    catalog text NOT NULL,
    stamp text NOT NULL,
    build text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('original','event','scene','description')),
    number bigint NOT NULL CHECK (number>0),
    part bigint NOT NULL CHECK (part>0),
    chapter bigint NOT NULL CHECK (chapter>0),
    first_p bigint NOT NULL,
    start_at bigint NOT NULL,
    last_p bigint NOT NULL,
    end_at bigint NOT NULL,
    scenes bigint[] NOT NULL,
    tokens integer NOT NULL CHECK (tokens BETWEEN 1 AND 8192),
    digest text NOT NULL CHECK (length(digest)=64),
    terms tsvector NOT NULL,
    embedding vector(1024) NOT NULL CHECK (abs(vector_norm(embedding)-1)<0.0001),
    PRIMARY KEY (catalog,stamp,build,kind,number,part),
    FOREIGN KEY (catalog,stamp,build) REFERENCES archive.index_builds,
    CHECK (first_p>0 AND start_at>=0 AND end_at>0 AND (first_p,start_at)<(last_p,end_at))
);
CREATE INDEX index_order ON archive.index_parts(catalog,stamp,build,chapter,first_p,start_at);
CREATE INDEX index_terms ON archive.index_parts USING gin(terms);
CREATE INDEX index_scenes ON archive.index_parts USING gin(scenes);
-- Person 0 is never used. Every presence has its own visibility boundary.
CREATE TABLE archive.index_people (
    catalog text NOT NULL,
    stamp text NOT NULL,
    build text NOT NULL,
    person bigint NOT NULL CHECK (person>0),
    scene bigint NOT NULL CHECK (scene>0),
    first_p bigint NOT NULL,
    start_at bigint NOT NULL,
    last_p bigint NOT NULL,
    end_at bigint NOT NULL,
    PRIMARY KEY (catalog,stamp,build,person,scene),
    FOREIGN KEY (catalog,stamp,build) REFERENCES archive.index_builds,
    CHECK (first_p>0 AND start_at>=0 AND end_at>0 AND (first_p,start_at)<(last_p,end_at))
);
CREATE VIEW archive.visible_builds WITH (security_barrier=true) AS
    SELECT b.* FROM archive.index_builds b JOIN archive.visible v USING(catalog,stamp);
CREATE VIEW archive.visible_parts AS
    SELECT d.* FROM archive.index_parts d JOIN archive.visible v USING(catalog,stamp);
CREATE VIEW archive.visible_people WITH (security_barrier=true) AS
    SELECT p.* FROM archive.index_people p JOIN archive.visible v USING(catalog,stamp);
GRANT SELECT, INSERT ON archive.index_builds, archive.index_parts, archive.index_people TO nls_stage;
GRANT SELECT ON archive.visible_builds, archive.visible_parts, archive.visible_people TO nls_query;
