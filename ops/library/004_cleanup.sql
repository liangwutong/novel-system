-- Only a live transition into revoked purges the exact grant's derivatives.
-- Keep permits, source catalogs and reading receipts. Do not backfill history.
CREATE FUNCTION archive.clear_revoked_derivatives() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    DELETE FROM archive.index_people WHERE (catalog,stamp)=(NEW.catalog,NEW.stamp);
    DELETE FROM archive.index_parts WHERE (catalog,stamp)=(NEW.catalog,NEW.stamp);
    DELETE FROM archive.index_builds WHERE (catalog,stamp)=(NEW.catalog,NEW.stamp);
    DELETE FROM archive.dependencies WHERE (catalog,stamp)=(NEW.catalog,NEW.stamp);
    DELETE FROM archive.passages WHERE (catalog,stamp)=(NEW.catalog,NEW.stamp);
    DELETE FROM archive.evidence WHERE (catalog,stamp)=(NEW.catalog,NEW.stamp);
    RETURN NEW;
END;
$$;

REVOKE ALL ON FUNCTION archive.clear_revoked_derivatives() FROM PUBLIC;
CREATE TRIGGER purge_on_revocation AFTER UPDATE OF status ON archive.permits
FOR EACH ROW WHEN (NEW.status='revoked' AND OLD.status IN ('pending','active'))
EXECUTE FUNCTION archive.clear_revoked_derivatives();
