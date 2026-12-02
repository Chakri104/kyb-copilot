-- 004: track indexing, and weight section titles in keyword search.

ALTER TABLE documents ADD COLUMN indexed_at TIMESTAMPTZ;  -- NULL until chunked + embedded

-- Rebuild the keyword index so a match in the section title ("Principal risks")
-- counts more (weight A) than a match in the body text (weight B).
DROP INDEX chunks_tsv_idx;
ALTER TABLE chunks DROP COLUMN tsv;
ALTER TABLE chunks ADD COLUMN tsv tsvector GENERATED ALWAYS AS (
    setweight(to_tsvector('english', coalesce(section, '')), 'A')
    || setweight(to_tsvector('english', content), 'B')
) STORED;
CREATE INDEX chunks_tsv_idx ON chunks USING gin (tsv);
