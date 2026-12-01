"""Shared pytest fixtures for the backend test suite.

Swaps the app's MongoDB connection for an in-memory mongomock instance
before any test runs, so the suite needs no real database and never
touches production data. Run with: `pytest` from the `backend/` directory
(or `pytest backend/tests` from the repo root).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient
from mongomock_motor import AsyncMongoMockClient

import server


@pytest.fixture(scope="session", autouse=True)
def _mock_database():
    """Point the app at an isolated in-memory database for the whole
    test session. audit_service/forecast_service each captured the real
    db object at import time (before this fixture runs), so they need to
    be repointed too, or any action that logs an audit entry or reads a
    forecast tries to reach a real MongoDB that isn't there."""
    server.db = AsyncMongoMockClient()["test_db"]
    server.audit_service.db = server.db
    server.forecast_service.db = server.db
    server.scan_credit_service.db = server.db
    server.AI_FEATURES_ENABLED = False
    # The second step required of owners and accountants is tested on its
    # own (test_two_factor_required) - elsewhere it would turn every owner
    # without it away once its day passed.
    server.TWO_FACTOR_REQUIRED = False
    yield


@pytest.fixture(scope="session")
def client():
    with TestClient(server.app) as c:
        yield c


def auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def pin_business_day(monkeypatch, day) -> None:
    """Holds the business's clock at `day` (10:00 local) wherever the
    program reads it - in every module that took today_local or now_local
    from services.business_calendar, not only in server. Held in server
    alone, a router reading its own copy still saw the real day, and the
    test broke as the real calendar moved on."""
    from datetime import datetime

    from services import business_calendar

    moment = datetime(day.year, day.month, day.day, 10, tzinfo=business_calendar.BUSINESS_TZ)
    held = {
        "today_local": (business_calendar.today_local, lambda: day),
        "now_local": (business_calendar.now_local, lambda: moment),
    }
    for module in list(sys.modules.values()):
        names = getattr(module, "__dict__", None) or {}
        for name, (real, fake) in held.items():
            if names.get(name) is real:
                monkeypatch.setattr(module, name, fake)
