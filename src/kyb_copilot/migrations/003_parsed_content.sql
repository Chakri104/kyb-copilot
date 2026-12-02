-- 003: parsed output. Text per page (from OCR or iXBRL) and tagged financial facts.

ALTER TABLE documents ADD COLUMN parsed_at TIMESTAMPTZ;  -- NULL until fully parsed

-- One row per page. Written page by page, so an interrupted run resumes where it stopped.
CREATE TABLE document_pages (
    document_id   BIGINT  NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    page_number   INT     NOT NULL,                 -- 1-based position in the document
    text          TEXT    NOT NULL,                 -- Markdown
    method        TEXT    NOT NULL,                 -- e.g. ocr:claude-haiku-5-5, ixbrl-html, blank
    input_tokens  INT,
    output_tokens INT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (document_id, page_number)
);

-- Exact figures from iXBRL tags. Queried directly, never via an LLM.
CREATE TABLE financial_facts (
    id             BIGSERIAL PRIMARY KEY,
    document_id    BIGINT  NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    company_number TEXT    NOT NULL,
    concept        TEXT    NOT NULL,                -- e.g. uk-core:NetAssetsLiabilities
    value          NUMERIC NOT NULL,                -- NUMERIC, not float: money must be exact
    unit           TEXT,                            -- e.g. GBP
    period_start   DATE,                            -- NULL for point-in-time (balance sheet) facts
    period_end     DATE    NOT NULL,
    dimensions     JSONB   NOT NULL DEFAULT '{}',   -- e.g. a fact about one director, not the company
    decimals       TEXT,
    -- The same fact is often shown twice in one document; store it once.
    UNIQUE NULLS NOT DISTINCT (document_id, concept, period_start, period_end, dimensions)
);
CREATE INDEX financial_facts_lookup_idx ON financial_facts (company_number, concept, period_end);
