-- 001: documents and chunks for retrieval over Companies House filings.

CREATE EXTENSION IF NOT EXISTS vector;

-- One row per downloaded filing document (e.g. one set of annual accounts).
CREATE TABLE documents (
    id              BIGSERIAL PRIMARY KEY,
    company_number  TEXT        NOT NULL,
    ch_document_id  TEXT        NOT NULL UNIQUE,  -- Companies House document API id
    transaction_id  TEXT,                          -- filing-history transaction id
    filing_date     DATE,
    filing_type     TEXT,                          -- e.g. AA (accounts)
    description     TEXT,
    source_format   TEXT        NOT NULL CHECK (source_format IN ('ixbrl', 'pdf')),
    page_count      INT,
    content_sha256  TEXT        NOT NULL,          -- detects re-filed / changed documents
    ingested_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX documents_company_idx ON documents (company_number, filing_date DESC);

-- Retrieval units. company_number is copied from documents on purpose:
-- every query is scoped to one company, so we filter on it without a join.
CREATE TABLE chunks (
    id              BIGSERIAL PRIMARY KEY,
    document_id     BIGINT      NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    company_number  TEXT        NOT NULL,
    chunk_index     INT         NOT NULL,
    section         TEXT,                          -- e.g. "Balance sheet"
    page_start      INT,
    page_end        INT,
    content         TEXT        NOT NULL,
    token_count     INT,
    embedding       vector(384) NOT NULL,          -- BAAI/bge-small-en-v1.5
    embedding_model TEXT        NOT NULL,
    tsv             tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
    UNIQUE (document_id, chunk_index)
);
CREATE INDEX chunks_company_idx ON chunks (company_number);
-- Keyword (BM25-style) search.
CREATE INDEX chunks_tsv_idx ON chunks USING gin (tsv);
-- Approximate nearest-neighbour search across companies; per-company queries are
-- small enough that Postgres may choose an exact scan via chunks_company_idx instead.
CREATE INDEX chunks_embedding_idx ON chunks USING hnsw (embedding vector_cosine_ops);
