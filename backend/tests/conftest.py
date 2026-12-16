"""Shared fixtures. The tests run against a real Postgres.

There is no in-memory stand-in for Postgres that has date ranges and exclusion constraints, and
those are what keep the app from double booking, so a fake would test the wrong thing. Point
LODGEZILLA_TEST_DATABASE_URL at an empty database whose name contains "test":

    docker run -d -p 5432:5432 -e POSTGRES_PASSWORD=postgres postgres:17
    docker exec <container> createdb -U postgres lodgezilla_test
    export LODGEZILLA_TEST_DATABASE_URL=\
        postgresql+psycopg://postgres:postgres@localhost:5432/lodgezilla_test
    pytest

The schema is dropped and rebuilt from the migrations at the start of every run, and every table
is emptied before every test. CI runs the same thing against a Postgres service container.

Redis is still faked (fakeredis): it only carries the activity log, and with no Redis running
every push would retry a refused connection.
"""
from __future__ import annotations

import os
from pathlib import Path

import fakeredis
import pytest
import redis
from sqlalchemy.engine import make_url

TEST_DATABASE_URL = os.environ.get("LODGEZILLA_TEST_DATABASE_URL")
if not TEST_DATABASE_URL:
    # Fail, do not skip. A suite that skips when its database is missing looks green in CI.
    raise pytest.UsageError(
        "Set LODGEZILLA_TEST_DATABASE_URL to an empty Postgres database (see tests/conftest.py)"
    )
if "test" not in (make_url(TEST_DATABASE_URL).database or ""):
    raise pytest.UsageError("Refusing to run: the test database's name must contain 'test'")

# Before app.db is imported, so its engine and Redis client are built from these.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
# Room for the concurrency tests, which hold 24 connections at once.
os.environ.setdefault("DB_POOL_SIZE", "30")
redis.StrictRedis = fakeredis.FakeStrictRedis

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.db import engine  # noqa: E402
from app.main import app  # noqa: E402

TEST_USER_ID = 1
TEST_USER_NAME = "test_user"
TEST_USER_PASSWORD = "correct horse battery staple"

_BACKEND_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session", autouse=True)
def schema():
    """A fresh schema built by the real migrations, so the tests also prove the migrations run."""
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    config = Config(str(_BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND_DIR / "migrations"))
    command.upgrade(config, "head")
    yield
    engine.dispose()


@pytest.fixture(autouse=True)
def seed_user(schema):
    """Empty every table, then add one known account.

    Its password is stored as plaintext on purpose: the first login then goes through the lazy
    upgrade to Argon2 in auth.get_user, the path a leftover seed account would take. RESTART
    IDENTITY makes it user_id 1 in every test.
    """
    with engine.begin() as connection:
        connection.execute(
            text("TRUNCATE reviews, bookings, listings, users RESTART IDENTITY CASCADE")
        )
        connection.execute(
            text("INSERT INTO users (name, password, user_type) VALUES (:n, :p, 'host')"),
            {"n": TEST_USER_NAME, "p": TEST_USER_PASSWORD},
        )


@pytest.fixture(scope="session")
def client():
    return TestClient(app)


@pytest.fixture
def access_token(client, seed_user):
    response = client.post(
        "/api/auth/token", json={"name": TEST_USER_NAME, "password": TEST_USER_PASSWORD}
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


@pytest.fixture
def auth_headers(access_token):
    return {"Authorization": f"Bearer {access_token}"}


def add_user(name: str, user_type: str = "host") -> int:
    """Insert another account straight into the database and return its user_id."""
    with engine.begin() as connection:
        return connection.execute(
            text(
                "INSERT INTO users (name, password, user_type) VALUES (:n, 'x', :t)"
                " RETURNING user_id"
            ),
            {"n": name, "t": user_type},
        ).scalar_one()


def add_listing(host: int = TEST_USER_ID, location: str = "TestLocation", **fields) -> int:
    """Insert a listing straight into the database and return its property_id."""
    row = {"title": "Test", "rating": 4.5, "summary": "s", "price": 100, **fields}
    with engine.begin() as connection:
        return connection.execute(
            text(
                "INSERT INTO listings (host, location, title, rating, summary, price)"
                " VALUES (:host, :location, :title, :rating, :summary, :price)"
                " RETURNING property_id"
            ),
            {"host": host, "location": location, **row},
        ).scalar_one()


def add_booking(property_id: int, start: str, end: str, user_id: int = TEST_USER_ID) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO bookings (property_id, user_id, stay)"
                " VALUES (:p, :u, daterange(CAST(:s AS date), CAST(:e AS date)))"
            ),
            {"p": property_id, "u": user_id, "s": start, "e": end},
        )


def bookings_of(property_id: int) -> list[tuple[str, str]]:
    """(check-in, check-out) of every booking of a listing, in date order."""
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT lower(stay), upper(stay) FROM bookings WHERE property_id = :p"
                " ORDER BY lower(stay)"
            ),
            {"p": property_id},
        ).all()
    return [(start.isoformat(), end.isoformat()) for start, end in rows]
