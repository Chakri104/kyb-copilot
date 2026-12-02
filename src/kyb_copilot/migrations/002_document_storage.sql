-- 002: where each downloaded document is stored, and which period it covers.

ALTER TABLE documents
    ADD COLUMN content_type TEXT   NOT NULL,           -- application/pdf | application/xhtml+xml
    ADD COLUMN byte_size    BIGINT NOT NULL,
    ADD COLUMN storage_path TEXT   NOT NULL,           -- relative path in the document store
    ADD COLUMN made_up_date DATE;                      -- accounting period end date
