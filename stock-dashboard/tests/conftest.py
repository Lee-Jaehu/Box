"""DB가 필요한 시험은 실제 PostgreSQL에서 돈다. TEST_DATABASE_URL은 시험용 빈 DB여야 한다."""

import os
import uuid
from contextlib import contextmanager
from datetime import datetime

import psycopg
import pytest
from fake import KEYS, FakeServers

from stockdash import db
from stockdash.config import KST, Settings
from stockdash.jobs import Collector


@pytest.fixture
def settings(tmp_path):
    return Settings(dsn="", state_dir=tmp_path, **KEYS)


@pytest.fixture
def fake():
    return FakeServers()


@pytest.fixture
def http_kw(fake):
    return {"transport": fake.transport(), "sleep": lambda s: None}


@contextmanager
def fresh_db():
    dsn = os.environ.get("TEST_DATABASE_URL")
    if not dsn:
        if os.environ.get("CI"):
            pytest.fail("자동 시험에서는 DB 시험을 건너뛰지 않습니다")
        pytest.skip("TEST_DATABASE_URL이 없습니다")
    # 시험마다 새 스키마를 만들고 지운다. 다른 표는 건드리지 않는다
    name = f"t_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(f"CREATE SCHEMA {name}")
        c = db.connect(dsn)
        c.execute(f"SET search_path = {name}")
        try:
            db.init_schema(c)
            yield c
        finally:
            c.close()
            admin.execute(f"DROP SCHEMA {name} CASCADE")


@pytest.fixture
def conn():
    with fresh_db() as c:
        yield c


@pytest.fixture
def collector(conn, settings, http_kw):
    def make(now: datetime):
        return Collector(conn, settings, now=lambda: now.replace(tzinfo=KST), http_kw=http_kw)
    return make


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    """AI 서버가 바쁠 때 쉬는 시간을 시험에서는 0으로 둔다"""
    from stockdash.brain import llm
    monkeypatch.setattr(llm, "WAITS", (0, 0))
