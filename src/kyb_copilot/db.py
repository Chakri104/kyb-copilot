"""Postgres access: connection pool and a minimal SQL migration runner.

Migrations are plain .sql files in kyb_copilot/migrations, applied in filename order and
recorded in schema_migrations, so each runs exactly once per database.

Usage: python -m kyb_copilot.db migrate
"""

import asyncio
import sys
from pathlib import Path

import psycopg
from pgvector.psycopg import register_vector_async
from psycopg_pool import AsyncConnectionPool

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def _load_migrations(migrations_dir: Path) -> list[tuple[str, str]]:
    """(version, sql) pairs in filename order."""
    return [(p.stem, p.read_text()) for p in sorted(migrations_dir.glob("*.sql"))]


async def migrate(database_url: str, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply pending migrations; return the versions applied."""
    migrations = await asyncio.to_thread(_load_migrations, migrations_dir)
    applied_now: list[str] = []
    async with await psycopg.AsyncConnection.connect(database_url) as conn:
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
        await conn.commit()
        cur = await conn.execute("SELECT version FROM schema_migrations")
        done = {row[0] for row in await cur.fetchall()}

        for version, sql in migrations:
            if version in done:
                continue
            # One transaction per migration: it applies completely or not at all.
            async with conn.transaction():
                await conn.execute(sql)
                await conn.execute(
                    "INSERT INTO schema_migrations (version) VALUES (%s)", (version,)
                )
            applied_now.append(version)
    return applied_now


async def _configure(conn: psycopg.AsyncConnection) -> None:
    await register_vector_async(conn)  # numpy arrays <-> pgvector columns


def create_pool(database_url: str, min_size: int = 1, max_size: int = 10) -> AsyncConnectionPool:
    """Pool of connections with pgvector types registered. Call `await pool.open()`."""
    return AsyncConnectionPool(
        database_url, min_size=min_size, max_size=max_size, configure=_configure, open=False
    )


def main() -> None:
    from kyb_copilot.config import get_settings

    if sys.argv[1:] != ["migrate"]:
        sys.exit("usage: python -m kyb_copilot.db migrate")
    applied = asyncio.run(migrate(get_settings().database_url))
    print(f"Applied: {', '.join(applied)}" if applied else "Database already up to date.")


if __name__ == "__main__":
    main()
