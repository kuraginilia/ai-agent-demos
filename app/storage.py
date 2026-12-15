"""Portable SQL storage. All mutations serialize in the database, across processes."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol
from zoneinfo import ZoneInfo
import secrets

from sqlalchemy import (
    JSON,
    Column,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    create_engine,
    delete,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.pool import StaticPool
from .config import ROOT

metadata = MetaData()
state = Table("demo_state", metadata, Column("key", String(80), primary_key=True), Column("value", JSON))
services = Table("services", metadata, Column("id", String(40), primary_key=True), Column("data", JSON))
masters = Table("masters", metadata, Column("id", String(40), primary_key=True), Column("data", JSON))
shifts = Table("shifts", metadata, Column("id", String(100), primary_key=True), Column("data", JSON))
sessions = Table("demo_sessions", metadata, Column("id", String(80), primary_key=True), Column("data", JSON))
bookings = Table(
    "bookings",
    metadata,
    Column("id", String(80), primary_key=True),
    Column("session_id", String(80), index=True),
    Column("data", JSON),
)
occupancy = Table(
    "slot_occupancy",
    metadata,
    Column("master_id", String(40), nullable=False),
    Column("slot_start", String(40), nullable=False),
    Column("booking_id", String(80), index=True),
    UniqueConstraint("master_id", "slot_start"),
)
callbacks = Table(
    "callback_requests",
    metadata,
    Column("id", String(80), primary_key=True),
    Column("session_id", String(80)),
    Column("data", JSON),
)
calls = Table(
    "calls",
    metadata,
    Column("id", String(100), primary_key=True),
    Column("session_id", String(80)),
    Column("data", JSON),
)
receipts = Table("receipts", metadata, Column("id", String(180), primary_key=True), Column("data", JSON))
quotas = Table(
    "quota_buckets",
    metadata,
    Column("key", String(240), primary_key=True),
    Column("used", Integer, nullable=False),
    Column("expires", Integer, index=True),
)
leases = Table("voice_leases", metadata, Column("id", String(100), primary_key=True), Column("data", JSON))


class Storage(Protocol):
    def transaction(self): ...
    def ensure_day(self, now: datetime | None = None): ...


class LimitExceeded(Exception):
    pass


class SQLStorage:
    def __init__(self, url: str, salon_timezone: str = "Europe/Moscow", initialize: bool = True):
        if url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql+psycopg://", 1)
        elif url.startswith("postgresql://"):
            url = url.replace("postgresql://", "postgresql+psycopg://", 1)
        opts = {}
        if url.startswith("sqlite"):
            opts["connect_args"] = {"check_same_thread": False, "timeout": 15}
            if ":memory:" in url:
                opts["poolclass"] = StaticPool
            else:
                filename = url.removeprefix("sqlite:///")
                if not Path(filename).is_absolute():
                    filename = str(ROOT / filename)
                    url = "sqlite:///" + filename
                Path(filename).parent.mkdir(parents=True, exist_ok=True)
        else:
            opts.update(pool_size=2, max_overflow=1, pool_pre_ping=True)
        self.engine = create_engine(url, **opts)
        self.zone = ZoneInfo(salon_timezone)
        if initialize:
            metadata.create_all(self.engine)

    @contextmanager
    def transaction(self):
        with self.engine.connect() as conn:
            try:
                if self.engine.dialect.name == "sqlite":
                    conn.exec_driver_sql("BEGIN IMMEDIATE")
                else:
                    conn.execute(text("SELECT pg_advisory_xact_lock(64002341)"))
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def state_value(self, conn, key, default=None):
        row = conn.execute(select(state.c.value).where(state.c.key == key)).first()
        return row[0] if row else default

    def set_state(self, conn, key, value):
        if conn.execute(select(state.c.key).where(state.c.key == key)).first():
            conn.execute(update(state).where(state.c.key == key).values(value=value))
        else:
            conn.execute(insert(state).values(key=key, value=value))

    def hash_secret(self):
        with self.transaction() as conn:
            value = self.state_value(conn, "hash_secret")
            if not value:
                value = secrets.token_hex(32)
                self.set_state(conn, "hash_secret", value)
            return value

    def ensure_day(self, now: datetime | None = None):
        now = now or datetime.now(timezone.utc)
        day = now.astimezone(self.zone).date()
        generation = day.isoformat()
        with self.transaction() as conn:
            if self.state_value(conn, "business_day") == generation:
                return generation
            for table in [occupancy, bookings, callbacks, calls, receipts, shifts, sessions]:
                conn.execute(delete(table))
            conn.execute(delete(services))
            conn.execute(delete(masters))
            catalog = [
                ("hair-w", "Женская стрижка", 60, 250000, ["anna", "maria"]),
                ("hair-m", "Мужская стрижка", 30, 150000, ["anna", "maria"]),
                ("styling", "Укладка", 45, 180000, ["anna", "maria"]),
                ("color", "Окрашивание", 120, 600000, ["maria"]),
                ("manicure", "Маникюр", 60, 200000, ["elena"]),
                ("pedicure", "Педикюр", 90, 280000, ["elena"]),
                ("brows", "Оформление бровей", 30, 100000, ["anna"]),
                ("makeup", "Макияж", 60, 300000, ["anna"]),
            ]
            for sid, title, duration, price, allowed in catalog:
                conn.execute(
                    insert(services).values(
                        id=sid,
                        data={
                            "id": sid,
                            "title": title,
                            "duration_min": duration,
                            "price_minor": price,
                            "currency": "RUB",
                            "masters": allowed,
                        },
                    )
                )
            for mid, name in [("anna", "Анна"), ("maria", "Мария"), ("elena", "Елена")]:
                conn.execute(insert(masters).values(id=mid, data={"id": mid, "name": name}))
                for offset in range(7):
                    date = (day + timedelta(days=offset)).isoformat()
                    start = datetime.fromisoformat(date + "T10:00").replace(tzinfo=self.zone)
                    conn.execute(
                        insert(shifts).values(
                            id=f"{mid}:{date}",
                            data={
                                "master_id": mid,
                                "date": date,
                                "starts_at": start.isoformat(),
                                "ends_at": (start + timedelta(hours=8)).isoformat(),
                                "generation": generation,
                            },
                        )
                    )
            self.set_state(conn, "business_day", generation)
            conn.execute(delete(quotas).where(quotas.c.expires < int(now.timestamp())))
        return generation

    @staticmethod
    def reserve(conn, budgets):
        """All-or-nothing budget reservation. Caller owns the transaction."""
        for key, amount, limit, expires in budgets:
            current = conn.execute(select(quotas.c.used).where(quotas.c.key == key)).scalar_one_or_none()
            used = current or 0
            if limit <= 0 or used + amount > limit:
                raise LimitExceeded()
            if current is None:
                conn.execute(insert(quotas).values(key=key, used=amount, expires=expires))
            else:
                conn.execute(update(quotas).where(quotas.c.key == key).values(used=used + amount))
