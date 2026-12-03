"""Daily caps on live (paid) runs, so a public demo cannot run up the API bill.

Two limits, both per UTC day: a total across all visitors and one per visitor. A
visitor is a salted SHA-256 of the client IP: enough to tell visitors apart, without
storing an IP address. The check and the insert run under one transaction-level
advisory lock, so concurrent requests cannot both take the last slot.
"""

import hashlib
from dataclasses import dataclass

from psycopg_pool import AsyncConnectionPool

_LOCK_KEY = 4_242_001  # any constant: serialises reservations


@dataclass(frozen=True)
class Reservation:
    ok: bool
    run_id: int | None
    reason: str | None = None
    remaining_today: int = 0


def visitor_id(ip: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{ip}".encode()).hexdigest()[:16]


async def reserve(
    pool: AsyncConnectionPool,
    visitor: str,
    kind: str,
    company_number: str,
    daily_limit: int,
    per_visitor_limit: int,
) -> Reservation:
    async with pool.connection() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_KEY,))
        cur = await conn.execute(
            "SELECT count(*), count(*) FILTER (WHERE visitor = %s) FROM live_runs"
            " WHERE started_at >= date_trunc('day', now() AT TIME ZONE 'utc') AT TIME ZONE 'utc'",
            (visitor,),
        )
        row = await cur.fetchone()
        total, mine = (row[0], row[1]) if row else (0, 0)
        if total >= daily_limit:
            return Reservation(
                False,
                None,
                "The demo's daily limit of live runs is used up. "
                "The cached example reports are still available.",
            )
        if mine >= per_visitor_limit:
            return Reservation(
                False,
                None,
                f"You have used your {per_visitor_limit} live runs "
                "for today. The cached example reports are still available.",
            )
        cur = await conn.execute(
            "INSERT INTO live_runs (visitor, kind, company_number) VALUES (%s, %s, %s)"
            " RETURNING id",
            (visitor, kind, company_number),
        )
        new = await cur.fetchone()
        remaining = min(daily_limit - total, per_visitor_limit - mine) - 1
        return Reservation(True, new[0] if new else None, remaining_today=remaining)


async def finish(
    pool: AsyncConnectionPool, run_id: int | None, status: str, cost_usd: float | None
) -> None:
    if run_id is None:
        return
    async with pool.connection() as conn:
        await conn.execute(
            "UPDATE live_runs SET status = %s, cost_usd = %s WHERE id = %s",
            (status, cost_usd, run_id),
        )


async def remaining(
    pool: AsyncConnectionPool, visitor: str, daily_limit: int, per_visitor_limit: int
) -> int:
    """Live runs this visitor can still start today."""
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT count(*), count(*) FILTER (WHERE visitor = %s) FROM live_runs"
            " WHERE started_at >= date_trunc('day', now() AT TIME ZONE 'utc') AT TIME ZONE 'utc'",
            (visitor,),
        )
        row = await cur.fetchone()
    total, mine = (row[0], row[1]) if row else (0, 0)
    return max(0, min(daily_limit - total, per_visitor_limit - mine))
