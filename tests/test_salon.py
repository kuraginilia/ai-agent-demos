from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import secrets
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import insert, select
from app.main import create_app
from app.salon import Salon, digest, now_utc
from app.storage import leases, occupancy
from test_mail import settings


def context(store, sid="session-a"):
    generation = store.ensure_day()
    cap = secrets.token_urlsafe(32)
    with store.transaction() as conn:
        conn.execute(
            insert(leases).values(
                id=digest(cap),
                data={"session_id": sid, "generation": generation, "expires_at": now_utc().timestamp() + 300},
            )
        )
    tomorrow = (now_utc().astimezone(store.zone).date() + timedelta(days=1)).isoformat()
    return Salon(store), cap, tomorrow


def payload(day, **changes):
    return {
        "service": "hair-w",
        "master": "anna",
        "date": day,
        "time": "10:00",
        "client_name": "Тестовое Имя",
        "phone": "+7 (999) 123-45-67",
        "confirmed": True,
        "request_id": "intent_1",
        **changes,
    }


def test_catalog_slots_book_find_move_cancel_callback(store):
    salon, cap, day = context(store)

    def run(tool, body):
        return salon.tool(tool, body, cap, "conv-a")

    catalog = run("get_services", {})
    assert len(catalog["services"]) == 8 and len(catalog["masters"]) == 3
    assert len(run("get_free_slots", {"service": "hair-w", "date": day})["slots"]) == 3
    result = run("book", payload(day))
    bid = result["booking"]["id"]
    assert "9991234567" not in str(result) and result["booking"]["client_name"] == "Т…"
    assert run("book", payload(day)) == result
    assert len(run("find_booking", {"phone": "+79991234567"})["bookings"]) == 1
    run(
        "reschedule",
        {"booking_id": bid, "date": day, "time": "12:00", "confirmed": True, "request_id": "move_1"},
    )
    run("cancel", {"booking_id": bid, "confirmed": True, "request_id": "cancel_1"})
    run("cancel", {"booking_id": bid, "confirmed": True, "request_id": "cancel_2"})
    assert run(
        "request_callback",
        {
            "client_name": "Тест",
            "phone": "+79991234567",
            "reason": "Вопрос вне компетенции",
            "confirmed": True,
            "request_id": "callback_1",
        },
    )["callback_id"]
    with store.transaction() as conn:
        assert conn.execute(select(occupancy)).first() is None


def test_conflicting_duration_rollback_and_ownership(store):
    salon, cap, day = context(store)
    first = salon.tool("book", payload(day), cap, "conv-a")["booking"]["id"]
    second = salon.tool("book", payload(day, time="12:00", request_id="intent_2"), cap, "conv-a")["booking"][
        "id"
    ]
    with pytest.raises(HTTPException) as exc:
        salon.tool(
            "reschedule",
            {"booking_id": first, "date": day, "time": "12:15", "confirmed": True, "request_id": "move"},
            cap,
            "conv-a",
        )
    assert exc.value.status_code == 409
    with store.transaction() as conn:
        assert len(list(conn.execute(select(occupancy).where(occupancy.c.booking_id == first)))) == 4
    _, other_cap, _ = context(store, "session-b")
    with pytest.raises(HTTPException) as exc:
        salon.tool(
            "cancel", {"booking_id": second, "confirmed": True, "request_id": "cancel"}, other_cap, "conv-b"
        )
    assert exc.value.status_code == 404


def test_concurrent_book_has_one_winner(store):
    salon, cap, day = context(store)
    _, cap2, _ = context(store, "session-b")

    def run(c):
        try:
            return salon.tool("book", payload(day), c, "conv-" + c[:5])["booking"]["id"]
        except HTTPException as e:
            assert e.status_code == 409
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(r is not None for r in pool.map(run, [cap, cap2])) == 1


def test_invalid_slot_master_and_unconfirmed(store):
    from pydantic import ValidationError

    salon, cap, day = context(store)
    for changes in [{"time": "17:30"}, {"master": "elena"}, {"time": "10:01"}]:
        with pytest.raises(HTTPException):
            salon.tool("book", payload(day, **changes), cap, "conv-a")
    with pytest.raises(ValidationError):
        salon.tool("book", payload(day, confirmed=False), cap, "conv-a")
    salon.tool("book", payload(day), cap, "conv-a")
    with pytest.raises(HTTPException):
        salon.tool("book", payload(day, time="14:00"), cap, "conv-a")


def test_secret_and_capability_are_required(store):
    app = create_app(settings(elevenlabs_tool_secret="private-tool"), storage=store)
    client = TestClient(app)
    assert client.post("/api/salon/tools/get_services", json={}).status_code == 401
    assert (
        client.post(
            "/api/salon/tools/get_services", json={}, headers={"X-Agent-Secret": "private-tool"}
        ).status_code
        == 401
    )
    salon, cap, _ = context(store)
    h = {"X-Agent-Secret": "private-tool", "X-Demo-Capability": cap, "X-Conversation-Id": "conv-a"}
    assert client.post("/api/salon/tools/get_services", json={}, headers=h).status_code == 200
    assert (
        client.post(
            "/api/salon/tools/get_services", json={}, headers={**h, "X-Conversation-Id": "conv-b"}
        ).status_code
        == 403
    )


def test_snapshot_is_private_and_reset_invalidates_lease(store):
    salon, cap, day = context(store)
    salon.tool("book", payload(day), cap, "conv-a")
    snapshot = salon.snapshot(secrets.token_urlsafe(32))
    assert snapshot["bookings"] == []
    with store.transaction() as conn:
        value = conn.execute(select(leases.c.data).where(leases.c.id == digest(cap))).scalar_one()
        value["generation"] = "1900-01-01"
        from sqlalchemy import update

        conn.execute(update(leases).where(leases.c.id == digest(cap)).values(data=value))
    with pytest.raises(HTTPException):
        salon.tool("get_services", {}, cap, "conv-a")
