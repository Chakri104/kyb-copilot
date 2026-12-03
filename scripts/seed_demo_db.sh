#!/usr/bin/env bash
# Copy the indexed filings (documents, pages, chunks with embeddings, iXBRL facts)
# from the local database into the demo database. Live-run logs are not copied.
#   DEMO_DATABASE_URL='postgresql://...neon.tech/kyb?sslmode=require' scripts/seed_demo_db.sh
set -euo pipefail
: "${DEMO_DATABASE_URL:?set DEMO_DATABASE_URL to the Neon connection string}"
LOCAL_URL="${LOCAL_DATABASE_URL:-postgresql://kyb:kyb@localhost:5432/kyb}"

DATABASE_URL="$DEMO_DATABASE_URL" .venv/bin/python -m kyb_copilot.db migrate
# Data only, into the schema that migrate just created; pg_dump runs inside the local
# Postgres container, so no local Postgres client install is needed.
docker compose exec -T db pg_dump --data-only --no-owner \
  -t documents -t document_pages -t chunks -t financial_facts "$LOCAL_URL" \
  | docker compose exec -T db psql -v ON_ERROR_STOP=1 -q "$DEMO_DATABASE_URL"
echo "Seeded. Row counts in the demo database:"
docker compose exec -T db psql -At "$DEMO_DATABASE_URL" -c \
  "SELECT 'documents', count(*) FROM documents UNION ALL SELECT 'chunks', count(*) FROM chunks
   UNION ALL SELECT 'financial_facts', count(*) FROM financial_facts"
