"""Demo quota on a real database: daily caps hold, even under concurrent requests."""

import asyncio

import pytest

from kyb_copilot.db import create_pool, migrate
from kyb_copilot.services import quota

pytestmark = pytest.mark.integration


async def test_caps_and_no_double_booking(db_url: str) -> None:
    await migrate(db_url)
    pool = create_pool(db_url, max_size=8)
    await pool.open()
    try:
        a, b = quota.visitor_id("1.1.1.1", "s"), quota.visitor_id("2.2.2.2", "s")
        assert a != b and "1.1.1.1" not in a  # the IP itself is never stored

        r1 = await quota.reserve(pool, a, "report", "00445790", daily_limit=3, per_visitor_limit=2)
        r2 = await quota.reserve(pool, a, "ask", "00445790", daily_limit=3, per_visitor_limit=2)
        r3 = await quota.reserve(pool, a, "report", "00445790", daily_limit=3, per_visitor_limit=2)
        assert r1.ok and r2.ok and not r3.ok and "your 2 live runs" in (r3.reason or "")
        assert await quota.remaining(pool, a, 3, 2) == 0
        assert await quota.remaining(pool, b, 3, 2) == 1

        # 5 visitors race for the last global slot: exactly one gets it
        racers = [quota.visitor_id(f"9.9.9.{i}", "s") for i in range(5)]
        results = await asyncio.gather(
            *(
                quota.reserve(pool, v, "report", "1", daily_limit=3, per_visitor_limit=2)
                for v in racers
            )
        )
        assert sum(r.ok for r in results) == 1
        assert all("daily limit" in (r.reason or "") for r in results if not r.ok)

        await quota.finish(pool, r1.run_id, "completed", 0.12)
        async with pool.connection() as conn:
            cur = await conn.execute(
                "SELECT status, cost_usd FROM live_runs WHERE id = %s", (r1.run_id,)
            )
            status, cost = await cur.fetchone() or (None, None)
            assert status == "completed" and float(cost) == pytest.approx(0.12)
    finally:
        await pool.close()
