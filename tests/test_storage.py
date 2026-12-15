from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy import insert, select, func
from app.config import Settings
from app.limits import QuotaGuard
from app.storage import LimitExceeded, shifts, services, masters, bookings, quotas


def test_seed_and_reset_keep_budget(store):
    now = datetime.now(timezone.utc)
    store.ensure_day(now)
    guard = QuotaGuard(store, Settings(_env_file=None))
    guard.take("mail", "127.0.0.1", now=now)
    with store.transaction() as conn:
        assert conn.scalar(select(func.count()).select_from(shifts)) == 21
        assert conn.scalar(select(func.count()).select_from(services)) == 8
        assert conn.scalar(select(func.count()).select_from(masters)) == 3
        conn.execute(insert(bookings).values(id="example", session_id="example", data={}))
        store.reserve(conn, [("voice:period", 120, 600, int(now.timestamp()) + 40 * 86400)])
    store.ensure_day(now)
    with store.transaction() as conn:
        assert conn.scalar(select(func.count()).select_from(bookings)) == 1
    store.ensure_day(now + timedelta(days=1))
    with store.transaction() as conn:
        assert conn.scalar(select(func.count()).select_from(bookings)) == 0
        assert conn.scalar(select(quotas.c.used).where(quotas.c.key == "voice:period")) == 120


def test_parallel_limit_is_atomic(store):
    guard = QuotaGuard(store, Settings(_env_file=None))

    def run(_):
        try:
            guard.take("mail", "one-ip")
            return True
        except LimitExceeded:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(run, range(16))) == 5


def test_failed_reservation_rolls_back(store):
    with pytest.raises(LimitExceeded):
        with store.transaction() as conn:
            store.reserve(conn, [("first", 1, 5, 9999999999), ("second", 2, 1, 9999999999)])
    with store.transaction() as conn:
        assert conn.scalar(select(quotas.c.used).where(quotas.c.key == "first")) is None


def test_global_model_rpm_tpm_and_search_limits(store):
    settings = Settings(
        _env_file=None,
        gemini_rpd_limit=100,
        gemini_rpm_limit=4,
        gemini_tpm_limit=1000,
        gemini_grounding_rpd_limit=4,
    )
    guard = QuotaGuard(store, settings)
    guard.take("niche", "ip-1", [("research", 100), ("format", 100)], grounding=True)
    guard.take("niche", "ip-2", [("research", 100), ("format", 100)], grounding=True)
    with pytest.raises(LimitExceeded):
        guard.take("niche", "ip-3", [("research", 100), ("format", 100)], grounding=True)
