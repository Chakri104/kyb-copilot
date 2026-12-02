"""Shared fixtures for integration tests (real Postgres)."""

import os
import uuid
from collections.abc import AsyncIterator

import psycopg
import pytest

ADMIN_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://kyb:kyb@localhost:5432/kyb")


@pytest.fixture
async def db_url() -> AsyncIterator[str]:
    try:
        admin = await psycopg.AsyncConnection.connect(ADMIN_URL, autocommit=True)
    except psycopg.OperationalError:
        pytest.skip("Postgres not reachable; run `docker compose up -d db`")
    name = f"kyb_test_{uuid.uuid4().hex[:8]}"
    await admin.execute(f'CREATE DATABASE "{name}"')
    try:
        yield ADMIN_URL.rsplit("/", 1)[0] + f"/{name}"
    finally:
        await admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
        await admin.close()
