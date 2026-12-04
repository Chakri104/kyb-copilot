#!/usr/bin/env bash
# Read-only check of the demo database: where the URL points, which schema the tables
# are in, and row counts. Prints no credentials and changes nothing.
#   scripts/check_demo_db.sh        (DEMO_DATABASE_URL must be exported)
set -euo pipefail
: "${DEMO_DATABASE_URL:?export DEMO_DATABASE_URL first (see DEPLOY.md step 1)}"
DOCKER="$(command -v docker || echo /Applications/Docker.app/Contents/Resources/bin/docker)"

URL="$(printf '%s' "$DEMO_DATABASE_URL" | sed -e "s/^psql //" -e "s/^['\"]//" -e "s/['\"]$//")"
URL="${URL/-pooler./.}"   # direct endpoint (see seed_demo_db.sh)

echo "== URL shape (password hidden)"
DEMO_DATABASE_URL="$URL" python3 - <<'PY'
import os, urllib.parse as u
raw = os.environ["DEMO_DATABASE_URL"]
if raw != raw.strip() or raw[:1] in "'\"" or raw.startswith("psql"):
    print("PROBLEM: the value has quotes, spaces or a 'psql' prefix; paste only postgresql://...")
p = u.urlsplit(raw.strip().strip("'\""))
print(f"scheme={p.scheme} user={p.username} host={p.hostname} database={p.path.lstrip('/') or '(none: defaults to user name)'}")
print(f"options={p.query or '(none)'}  (direct endpoint, not pooled)")
PY

echo "== Connected database"
"$DOCKER" compose exec -T db psql -X -At "$URL" -v ON_ERROR_STOP=1 <<'SQL'
SELECT 'database=' || current_database() || '  user=' || current_user
       || '  search_path=' || current_setting('search_path');
SELECT 'migrations applied: ' || coalesce(string_agg(version, ', ' ORDER BY version), '(none)')
  FROM public.schema_migrations;
SELECT 'table ' || table_schema || '.' || table_name FROM information_schema.tables
 WHERE table_name IN ('documents','document_pages','chunks','financial_facts','live_runs')
 ORDER BY 1;
SQL

echo "== Row counts (schema-qualified)"
"$DOCKER" compose exec -T db psql -X -At "$URL" -v ON_ERROR_STOP=1 <<'SQL'
SELECT 'documents='       || (SELECT count(*) FROM public.documents)
    || '  document_pages=' || (SELECT count(*) FROM public.document_pages)
    || '  chunks='          || (SELECT count(*) FROM public.chunks)
    || '  financial_facts=' || (SELECT count(*) FROM public.financial_facts);
SQL
echo "== Local database, for comparison"
"$DOCKER" compose exec -T db psql -X -At -U kyb kyb <<'SQL'
SELECT 'documents='       || (SELECT count(*) FROM public.documents)
    || '  document_pages=' || (SELECT count(*) FROM public.document_pages)
    || '  chunks='          || (SELECT count(*) FROM public.chunks)
    || '  financial_facts=' || (SELECT count(*) FROM public.financial_facts);
SQL
