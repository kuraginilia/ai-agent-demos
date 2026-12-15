"""Salon domain: real DB operations over synthetic catalog, never LLM-invented availability."""

from datetime import datetime, timedelta, timezone, date as Date, time as Time
import hashlib
import hmac
import re
import secrets
from typing import Literal
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import Field, field_validator
from sqlalchemy import delete, insert, select, update
from .schemas import StrictModel
from .storage import (
    services,
    masters,
    shifts,
    sessions,
    bookings,
    occupancy,
    callbacks,
    calls,
    receipts,
    leases,
)

router = APIRouter()


def now_utc():
    return datetime.now(timezone.utc)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def normalize_phone(value):
    if not re.fullmatch(r"[+\d\s()\-]+", value):
        raise ValueError("Укажите телефон цифрами с кодом страны")
    digits = re.sub(r"\D", "", value)
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    if not 7 <= len(digits) <= 15:
        raise ValueError("Телефон: от 7 до 15 цифр с кодом страны")
    return "+" + digits


def masked_phone(value):
    return "+" + "•" * max(3, len(value) - 5) + value[-4:]


def public_booking(row):
    b = row["data"]
    return {
        "id": row["id"],
        "service": b["service"],
        "master": b["master"],
        "date": b["date"],
        "time": b["time"],
        "status": b["status"],
        "client_name": b["client_name"][0] + "…",
        "phone": masked_phone(b["phone"]),
    }


class FreeSlots(StrictModel):
    service: str = Field(min_length=1, max_length=40)
    date: Date
    master: str | None = Field(default=None, max_length=40)


class WriteIntent(StrictModel):
    request_id: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")


class Book(FreeSlots, WriteIntent):
    master: str = Field(min_length=1, max_length=40)
    time: Time
    client_name: str = Field(min_length=1, max_length=80)
    phone: str = Field(min_length=7, max_length=30)
    confirmed: Literal[True]

    _phone = field_validator("phone")(normalize_phone)


class Find(StrictModel):
    phone: str = Field(min_length=7, max_length=30)
    _phone = field_validator("phone")(normalize_phone)


class Reschedule(WriteIntent):
    booking_id: str = Field(min_length=1, max_length=80)
    date: Date
    time: Time
    confirmed: Literal[True]


class Cancel(WriteIntent):
    booking_id: str = Field(min_length=1, max_length=80)
    confirmed: Literal[True]


class Callback(WriteIntent):
    client_name: str = Field(min_length=1, max_length=80)
    phone: str = Field(min_length=7, max_length=30)
    reason: str = Field(min_length=3, max_length=500)
    confirmed: Literal[True]
    _phone = field_validator("phone")(normalize_phone)


TOOL_MODELS = {
    "get_services": StrictModel,
    "get_free_slots": FreeSlots,
    "book": Book,
    "find_booking": Find,
    "reschedule": Reschedule,
    "cancel": Cancel,
    "request_callback": Callback,
}


class Salon:
    def __init__(self, store):
        self.store = store

    def session(self, conn, cookie):
        sid = digest(cookie)
        row = conn.execute(select(sessions.c.data).where(sessions.c.id == sid)).scalar_one_or_none()
        generation = self.store.state_value(conn, "business_day")
        if not row:
            conn.execute(
                insert(sessions).values(
                    id=sid, data={"generation": generation, "created_at": now_utc().isoformat()}
                )
            )
        return sid

    def catalog(self, conn):
        return {
            "services": list(conn.execute(select(services.c.data)).scalars()),
            "masters": list(conn.execute(select(masters.c.data)).scalars()),
            "today": now_utc().astimezone(self.store.zone).date().isoformat(),
            "timezone": str(self.store.zone),
            "currency": "RUB",
            "is_demo_data": True,
        }

    def service(self, conn, sid, mid=None):
        item = conn.execute(select(services.c.data).where(services.c.id == sid)).scalar_one_or_none()
        if not item or (mid and mid not in item["masters"]):
            raise HTTPException(422, "Услуга или мастер недоступны")
        return item

    def schedule_slot(self, conn, service, master, date, time):
        item = self.service(conn, service, master)
        if time.tzinfo or time.second or time.microsecond or time.minute % 15:
            raise HTTPException(422, "Время должно быть кратно 15 минутам без часового пояса")
        start = datetime.combine(date, time, tzinfo=self.store.zone)
        end = start + timedelta(minutes=item["duration_min"])
        shift = conn.execute(
            select(shifts.c.data).where(shifts.c.id == f"{master}:{date.isoformat()}")
        ).scalar_one_or_none()
        if (
            not shift
            or start < now_utc()
            or start < datetime.fromisoformat(shift["starts_at"])
            or end > datetime.fromisoformat(shift["ends_at"])
        ):
            raise HTTPException(409, "Время вне доступного расписания; запросите новые окна")
        return start, end, item

    def free_slots(self, conn, data):
        item = self.service(conn, data.service, data.master)
        allowed = [data.master] if data.master else item["masters"]
        slots = []
        for master in allowed:
            shift = conn.execute(
                select(shifts.c.data).where(shifts.c.id == f"{master}:{data.date.isoformat()}")
            ).scalar_one_or_none()
            if not shift:
                continue
            start = datetime.fromisoformat(shift["starts_at"])
            end = datetime.fromisoformat(shift["ends_at"])
            taken = set(
                conn.execute(select(occupancy.c.slot_start).where(occupancy.c.master_id == master)).scalars()
            )
            count = 0
            while start + timedelta(minutes=item["duration_min"]) <= end:
                needed = self.slot_keys(start, item["duration_min"])
                if start > now_utc() and not taken.intersection(needed):
                    slots.append(
                        {
                            "master": master,
                            "date": data.date.isoformat(),
                            "time": start.strftime("%H:%M"),
                            "duration_min": item["duration_min"],
                            "price_minor": item["price_minor"],
                        }
                    )
                    count += 1
                    if count == 3:
                        break
                start += timedelta(minutes=15)
        slots.sort(key=lambda s: (s["time"], s["master"]))
        return {"slots": slots[:3], "timezone": str(self.store.zone), "service": item}

    @staticmethod
    def slot_keys(start, duration):
        return [
            (start + timedelta(minutes=i)).astimezone(timezone.utc).isoformat()
            for i in range(0, duration, 15)
        ]

    def occupy(self, conn, bid, master, start, duration):
        keys = self.slot_keys(start, duration)
        if conn.execute(
            select(occupancy.c.booking_id).where(
                occupancy.c.master_id == master, occupancy.c.slot_start.in_(keys)
            )
        ).first():
            raise HTTPException(409, "Окно уже занято; запросите новые свободные окна")
        for key in keys:
            conn.execute(insert(occupancy).values(master_id=master, slot_start=key, booking_id=bid))

    def owned_booking(self, conn, bid, sid):
        row = (
            conn.execute(select(bookings).where(bookings.c.id == bid, bookings.c.session_id == sid))
            .mappings()
            .first()
        )
        if not row:
            raise HTTPException(404, "Запись не найдена в текущей демо-сессии")
        return row

    def execute(self, conn, tool, data, sid):
        if tool == "get_services":
            return self.catalog(conn)
        if tool == "get_free_slots":
            return self.free_slots(conn, data)
        if tool == "find_booking":
            rows = conn.execute(select(bookings).where(bookings.c.session_id == sid)).mappings()
            return {"bookings": [public_booking(r) for r in rows if r["data"]["phone"] == data.phone]}
        if tool == "book":
            start, end, item = self.schedule_slot(conn, data.service, data.master, data.date, data.time)
            bid = secrets.token_urlsafe(16)
            self.occupy(conn, bid, data.master, start, item["duration_min"])
            value = {
                "service": data.service,
                "master": data.master,
                "date": data.date.isoformat(),
                "time": data.time.strftime("%H:%M"),
                "start": start.astimezone(timezone.utc).isoformat(),
                "end": end.astimezone(timezone.utc).isoformat(),
                "price_minor": item["price_minor"],
                "client_name": data.client_name,
                "phone": data.phone,
                "status": "confirmed",
                "generation": self.store.state_value(conn, "business_day"),
            }
            conn.execute(insert(bookings).values(id=bid, session_id=sid, data=value))
            return {"booking": public_booking({"id": bid, "data": value}), "message": "Запись подтверждена"}
        if tool == "reschedule":
            row = self.owned_booking(conn, data.booking_id, sid)
            value = dict(row["data"])
            if value["status"] != "confirmed":
                raise HTTPException(409, "Отменённую запись нельзя перенести")
            start, end, item = self.schedule_slot(
                conn, value["service"], value["master"], data.date, data.time
            )
            conn.execute(delete(occupancy).where(occupancy.c.booking_id == data.booking_id))
            self.occupy(conn, data.booking_id, value["master"], start, item["duration_min"])
            value.update(
                date=data.date.isoformat(),
                time=data.time.strftime("%H:%M"),
                start=start.astimezone(timezone.utc).isoformat(),
                end=end.astimezone(timezone.utc).isoformat(),
            )
            conn.execute(update(bookings).where(bookings.c.id == data.booking_id).values(data=value))
            return {
                "booking": public_booking({"id": data.booking_id, "data": value}),
                "message": "Запись перенесена",
            }
        if tool == "cancel":
            row = self.owned_booking(conn, data.booking_id, sid)
            value = {**row["data"], "status": "cancelled"}
            conn.execute(delete(occupancy).where(occupancy.c.booking_id == data.booking_id))
            conn.execute(update(bookings).where(bookings.c.id == data.booking_id).values(data=value))
            return {
                "booking": public_booking({"id": data.booking_id, "data": value}),
                "message": "Запись отменена",
            }
        if tool == "request_callback":
            cid = secrets.token_urlsafe(16)
            conn.execute(
                insert(callbacks).values(
                    id=cid,
                    session_id=sid,
                    data={
                        "client_name": data.client_name,
                        "phone": data.phone,
                        "reason": data.reason,
                        "status": "demo_pending",
                        "created_at": now_utc().isoformat(),
                    },
                )
            )
            return {
                "callback_id": cid,
                "message": "Демонстрационная заявка создана; реальный звонок не выполняется",
            }
        raise HTTPException(404, "Неизвестный инструмент")

    def tool(self, tool, payload, capability, conversation):
        if tool not in TOOL_MODELS:
            raise HTTPException(404, "Неизвестный инструмент")
        data = TOOL_MODELS[tool].model_validate(payload)
        self.store.ensure_day()
        with self.store.transaction() as conn:
            lease = conn.execute(
                select(leases.c.data).where(leases.c.id == digest(capability))
            ).scalar_one_or_none()
            if (
                not lease
                or lease["generation"] != self.store.state_value(conn, "business_day")
                or lease["expires_at"] < now_utc().timestamp()
                or lease.get("status") == "done"
            ):
                raise HTTPException(401, "Демо-сессия истекла")
            if lease.get("conversation_id") and lease["conversation_id"] != conversation:
                raise HTTPException(403, "Сессия уже привязана к другому разговору")
            lease["conversation_id"] = conversation
            if lease.get("tool_count", 0) >= 40:
                raise HTTPException(429, "Лимит инструментов разговора")
            lease["tool_count"] = lease.get("tool_count", 0) + 1
            conn.execute(update(leases).where(leases.c.id == digest(capability)).values(data=lease))
            sid = lease["session_id"]
            if hasattr(data, "request_id"):
                receipt_key = f"tool:{digest(capability)}:{data.request_id}"
                fingerprint = digest(tool + data.model_dump_json())
                receipt = conn.execute(
                    select(receipts.c.data).where(receipts.c.id == receipt_key)
                ).scalar_one_or_none()
                if receipt:
                    if receipt["fingerprint"] != fingerprint:
                        raise HTTPException(409, "request_id уже использован для другого действия")
                    return receipt["result"]
            result = self.execute(conn, tool, data, sid)
            if hasattr(data, "request_id"):
                conn.execute(
                    insert(receipts).values(
                        id=receipt_key, data={"fingerprint": fingerprint, "result": result}
                    )
                )
            return result

    def snapshot(self, cookie):
        self.store.ensure_day()
        with self.store.transaction() as conn:
            sid = self.session(conn, cookie)
            catalog = self.catalog(conn)
            schedule = []
            for row in conn.execute(select(shifts.c.data)).scalars():
                taken = list(
                    conn.execute(
                        select(occupancy.c.slot_start).where(occupancy.c.master_id == row["master_id"])
                    ).scalars()
                )
                day_start = datetime.fromisoformat(row["starts_at"])
                relevant = [
                    v
                    for v in taken
                    if datetime.fromisoformat(v).astimezone(self.store.zone).date() == day_start.date()
                ]
                schedule.append({**row, "occupied_minutes": len(relevant) * 15})
            mine = list(conn.execute(select(bookings).where(bookings.c.session_id == sid)).mappings())
            return {
                **catalog,
                "schedule": schedule,
                "bookings": [public_booking(b) for b in mine],
                "calls": list(conn.execute(select(calls.c.data).where(calls.c.session_id == sid)).scalars())[
                    -10:
                ],
            }


@router.get("/api/salon/snapshot")
def snapshot(request: Request):
    cookie = request.cookies.get("demo_session")
    if not cookie or not re.fullmatch(r"[A-Za-z0-9_-]{32,100}", cookie):
        cookie = secrets.token_urlsafe(32)
    result = request.app.state.salon.snapshot(cookie)
    settings = request.app.state.settings
    result["transcripts_available"] = bool(settings.elevenlabs_post_call_secret)
    result["voice_available"] = settings.voice_ready
    if not result["transcripts_available"]:
        result["calls"] = []
        result["transcripts_message"] = "Расшифровки недоступны"
    response = JSONResponse(result)
    response.set_cookie(
        "demo_session",
        cookie,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
        max_age=86400,
    )
    return response


@router.post("/api/salon/tools/{tool}")
async def tool(tool: str, request: Request):
    s = request.app.state.settings
    secret = request.headers.get("x-agent-secret", "")
    if not s.elevenlabs_tool_secret or not hmac.compare_digest(secret, s.elevenlabs_tool_secret):
        raise HTTPException(401, "Неверный секрет инструмента")
    capability = request.headers.get("x-demo-capability", "")
    conversation = request.headers.get("x-conversation-id", "")
    if not capability or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", conversation):
        raise HTTPException(401, "Отсутствует контекст разговора")
    from pydantic import ValidationError

    try:
        payload = await request.json()
        return request.app.state.salon.tool(tool, payload, capability, conversation)
    except (ValidationError, ValueError):
        # Do not echo incoming values: these may contain client contact data.
        raise HTTPException(422, "Неверные параметры инструмента") from None
