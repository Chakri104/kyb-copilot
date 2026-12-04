# Deploying the public demo (Fly.io + Neon)

The demo is one Docker container on Fly.io (2 GB, London, sleeps when idle) and a
free Neon Postgres with pgvector. Running cost: Fly about $5-15/month depending on
traffic; Claude spend is capped by the demo quota (20 live runs a day in total, 3 per
visitor, at most about $7/day). Cached example reports cost nothing to open.

Do every step in your own terminal. Secrets go straight from you to Fly; never paste
them into chat or commit them.

## 1. Database (Neon)

1. Sign up at neon.tech, create a project in region **AWS Europe (London)**.
2. Copy the connection string (Dashboard > Connect, with **Connection pooling off**).
   Use the direct endpoint (no `-pooler` in the host); the scripts convert it if needed. It looks like
   `postgresql://USER:PASSWORD@ep-xxx.eu-west-2.aws.neon.tech/neondb?sslmode=require`.
3. Copy the indexed filings from your local database into it (local db must be running:
   `docker compose up -d db`):

   ```bash
   read -s DEMO_DATABASE_URL && export DEMO_DATABASE_URL   # paste, press Enter (hidden)
   scripts/seed_demo_db.sh
   ```

## 2. App (Fly.io)

```bash
brew install flyctl
fly auth login                       # opens the browser; needs a card on the account
fly launch --no-deploy --copy-config # keep fly.toml; pick a free app name if asked

# Secrets go from .env to Fly over stdin: never echoed, never in the process list
{ grep -E '^(ANTHROPIC_API_KEY|COMPANIES_HOUSE_API_KEY)=' .env | tr -d '"'
  echo "DATABASE_URL=${DEMO_DATABASE_URL/-pooler./.}"   # direct endpoint, not pooled
  echo "DEMO_VISITOR_SALT=$(openssl rand -hex 16)"; } | fly secrets import --stage
fly secrets list                     # names only

fly deploy                           # builds the image (models baked in), ~5 min
fly open
```

## 3. Check it

- `https://<app>.fly.dev/` opens; the four example reports open instantly.
- `https://<app>.fly.dev/#demo=00445790` links straight to the Tesco report.
- `/quota` shows `"enabled": true`.
- Run one live report on a small company to confirm the Anthropic key works.

## Cost controls

- **Quota:** `DEMO_DAILY_LIMIT` / `DEMO_PER_VISITOR_LIMIT` in `fly.toml` (`fly deploy`
  to apply). Every live run is logged with its cost in the `live_runs` table:
  `SELECT date(started_at), count(*), sum(cost_usd) FROM live_runs GROUP BY 1;`
- **Hard cap:** set a monthly spend limit in the Anthropic Console (Settings > Limits).
- **Turn it off:** `fly scale count 0` stops the app; `fly scale count 1` restarts it.
