#!/usr/bin/env bash
# Copy the indexed filings (documents, pages, chunks with embeddings, iXBRL facts)
# from the local database into the demo database. Live-run logs are not copied.
# Safe to re-run: it refuses if the demo database already holds documents.
#   export DEMO_DATABASE_URL=...   (DEPLOY.md step 1), then: scripts/seed_demo_db.sh
set -euo pipefail
: "${DEMO_DATABASE_URL:?export DEMO_DATABASE_URL first (see DEPLOY.md step 1)}"
URL="$(printf '%s' "$DEMO_DATABASE_URL" | sed -e "s/^psql //" -e "s/^['\"]//" -e "s/['\"]$//")"
# Use Neon's direct endpoint, not the pooled one (-pooler): pg_dump output empties
# search_path, and through the transaction pooler that setting leaks to later sessions.
URL="${URL/-pooler./.}"
LOCAL_URL="${LOCAL_DATABASE_URL:-postgresql://kyb:kyb@localhost:5432/kyb}"
DOCKER="$(command -v docker || echo /Applications/Docker.app/Contents/Resources/bin/docker)"
psql_demo() { "$DOCKER" compose exec -T db psql -X -v ON_ERROR_STOP=1 "$@" "$URL"; }

host="$(printf '%s' "$URL" | sed -E 's#^[a-z]+://[^@]*@([^/:?]+).*#\1#')"
echo "Target host: $host"

DATABASE_URL="$URL" .venv/bin/python -m kyb_copilot.db migrate

existing="$(psql_demo -At -c 'SELECT count(*) FROM public.documents')"
if [ "$existing" != "0" ]; then
  echo "The demo database already has $existing documents: not copying again."
  echo "Check it with scripts/check_demo_db.sh"
  exit 0
fi

# Data only, into the schema that migrate just created; pg_dump runs inside the local
# Postgres container, so no local Postgres client install is needed.
"$DOCKER" compose exec -T db pg_dump --data-only --no-owner \
  -t documents -t document_pages -t chunks -t financial_facts "$LOCAL_URL" \
  | psql_demo -q

echo "Seeded. Row counts in the demo database:"
psql_demo -At -c "SELECT 'documents=' || (SELECT count(*) FROM public.documents)
  || '  document_pages=' || (SELECT count(*) FROM public.document_pages)
  || '  chunks=' || (SELECT count(*) FROM public.chunks)
  || '  financial_facts=' || (SELECT count(*) FROM public.financial_facts)"
echo "Expected (local):  documents=6  document_pages=728  chunks=3033  financial_facts=48"
