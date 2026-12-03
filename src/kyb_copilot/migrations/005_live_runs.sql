-- 005: every live (paid) run from the public demo, for the daily caps and the cost log.

CREATE TABLE live_runs (
    id             BIGSERIAL PRIMARY KEY,
    started_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    visitor        TEXT        NOT NULL,          -- salted hash of the client IP, never the IP
    kind           TEXT        NOT NULL CHECK (kind IN ('report', 'ask')),
    company_number TEXT        NOT NULL,
    status         TEXT        NOT NULL DEFAULT 'running',
    cost_usd       NUMERIC
);
CREATE INDEX live_runs_day_idx ON live_runs (started_at);
