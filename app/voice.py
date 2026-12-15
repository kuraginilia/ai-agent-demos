import hashlib
import hmac
import json
import re
import secrets
import time
import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import insert, select, update
from sqlalchemy.exc import SQLAlchemyError
from .config import ROOT
from .limits import client_ip
from .salon import digest, now_utc
from .storage import leases, bookings, callbacks, calls, receipts, quotas, LimitExceeded

router = APIRouter()


class VoiceError(Exception):
    pass


class ElevenLabsGateway:
    def __init__(self, key, agent_id, transport=None):
        self.key = key
        self.agent_id = agent_id
        self.transport = transport

    async def signed_url(self):
        try:
            async with httpx.AsyncClient(timeout=10, transport=self.transport) as client:
                response = await client.get(
                    "https://api.elevenlabs.io/v1/convai/conversation/get-signed-url",
                    params={"agent_id": self.agent_id},
                    headers={"xi-api-key": self.key},
                )
                response.raise_for_status()
                url = response.json()["signed_url"]
                from urllib.parse import urlsplit

                parsed = urlsplit(url)
                if parsed.scheme != "wss" or parsed.hostname != "api.elevenlabs.io":
                    raise ValueError("Unexpected websocket host")
                return url
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            raise VoiceError("Voice connection unavailable") from exc


def salon_example(reason=""):
    body = json.loads((ROOT / "fixtures/salon.json").read_text(encoding="utf-8"))
    if reason:
        body["message"] = reason + " " + body["message"]
    return body


def voice_ready(settings):
    return settings.voice_ready


def verify_signature(raw, header, secret, clock=time.time):
    if not secret:
        raise HTTPException(503, "Webhook не настроен")
    try:
        fields = {}
        for item in header.split(","):
            key, value = item.strip().split("=", 1)
            fields.setdefault(key, []).append(value)
        timestamp = fields["t"][0]
        if abs(clock() - int(timestamp)) > 300:
            raise ValueError("Expired")
        expected = hmac.new(secret.encode(), timestamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
        if not any(hmac.compare_digest(expected, v) for v in fields.get("v0", [])):
            raise ValueError("Invalid signature")
    except (ValueError, KeyError, IndexError):
        raise HTTPException(401, "Неверная подпись webhook") from None


def redact_transcript(turns, private_values):
    """Never retain customer utterances. Minimize and redact assistant utterances too."""
    clean = []
    number_words = r"ноль|нуль|один|одна|два|две|три|четыре|пять|шесть|семь|восемь|девять|десять|сто|двести|триста|четыреста|пятьсот|шестьсот|семьсот|восемьсот|девятьсот|двадцать|тридцать|сорок|пятьдесят|шестьдесят|семьдесят|восемьдесят|девяносто"
    for turn in turns[:100]:
        role = turn.get("role")
        if role not in {"agent", "user"}:
            continue
        if role == "user":
            message = "[Реплика клиента скрыта: может содержать персональные данные]"
        else:
            message = str(turn.get("message") or "")[:3000]
            for value in sorted(private_values, key=len, reverse=True):
                if len(value) > 1:
                    message = re.sub(re.escape(value), "[скрыто]", message, flags=re.IGNORECASE)
            message = re.sub(r"\+?\d[\d\s()\-]{5,}\d", "[номер скрыт]", message)
            message = re.sub(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b", "[email скрыт]", message)
            message = re.sub(rf"\b(?:{number_words})\b", "[число]", message, flags=re.IGNORECASE)
        clean.append({"role": role, "message": message})
    return clean


@router.get("/api/salon/example")
def example():
    return salon_example()


@router.post("/api/salon/call")
async def start_call(request: Request):
    s = request.app.state.settings
    if not voice_ready(s):
        return salon_example("Живые звонки выключены. Укажите Agent ID и проверьте настройки агента.")
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") != s.public_base_url.rstrip("/"):
        raise HTTPException(403, "Недопустимый источник запроса")
    cookie = request.cookies.get("demo_session", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,100}", cookie):
        raise HTTPException(409, "Обновите расписание перед звонком")
    store = request.app.state.storage
    capability = secrets.token_urlsafe(32)
    now = now_utc()
    try:
        request.app.state.guard.take("salon", client_ip(request))
        generation = store.ensure_day()
        with store.transaction() as conn:
            if store.state_value(conn, "voice_frozen", False):
                raise LimitExceeded()
            # Keep token leases locked for their whole potential validity, even after a call ends.
            for lease in conn.execute(select(leases.c.data)).scalars():
                if lease.get("token_window_until", 0) > now.timestamp():
                    raise LimitExceeded()
            sid = request.app.state.salon.session(conn, cookie)
            # With only an Agent ID configured, keep a fixed conservative budget.
            # The operator may change its period only after the actual quota renews.
            budget_key = f"voice:{s.elevenlabs_budget_period or 'demo'}"
            store.reserve(
                conn,
                [
                    (
                        budget_key,
                        120,
                        min(600, s.salon_monthly_seconds_cap),
                        int(now.timestamp()) + 370 * 86400,
                    )
                ],
            )
            conn.execute(
                insert(leases).values(
                    id=digest(capability),
                    data={
                        "session_id": sid,
                        "generation": generation,
                        "expires_at": now.timestamp() + 1020,
                        "token_window_until": now.timestamp() + 1020,
                        "status": "reserved",
                        "budget_key": budget_key,
                        "reserved_seconds": 120,
                        "issued_at": now.isoformat(),
                    },
                )
            )
        connection = {
            "is_example": False,
            "connection_mode": s.voice_mode,
            "dynamic_variables": {"secret__demo_capability": capability},
            "max_seconds": 120,
            "transcripts_available": bool(s.elevenlabs_post_call_secret),
        }
        if s.voice_mode == "private":
            connection["signed_url"] = await request.app.state.voice_gateway.signed_url()
        else:
            connection["agent_id"] = s.elevenlabs_agent_id
        return connection
    except LimitExceeded:
        return JSONResponse(
            salon_example("Лимит звонков исчерпан или другой звонок ещё активен."),
            status_code=429,
            headers={"Retry-After": "3600"},
        )
    except (VoiceError, SQLAlchemyError):
        # A failed request may have reached provider. Reserve conservatively; never auto refund/retry.
        return JSONResponse(
            salon_example("Не удалось подключиться. Новое подключение автоматически не создаётся."),
            status_code=503,
        )


@router.post("/api/salon/post-call")
async def post_call(request: Request):
    s = request.app.state.settings
    if not s.elevenlabs_post_call_secret:
        raise HTTPException(503, "Расшифровки недоступны")
    raw = await request.body()
    verify_signature(raw, request.headers.get("elevenlabs-signature", ""), s.elevenlabs_post_call_secret)
    try:
        payload = json.loads(raw)
        if payload["type"] != "post_call_transcription":
            raise HTTPException(400, "Поддерживается только transcription webhook")
        data = payload["data"]
        conversation = data["conversation_id"]
        if not isinstance(conversation, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", conversation):
            raise ValueError("Invalid conversation")
        if not s.elevenlabs_agent_id or data["agent_id"] != s.elevenlabs_agent_id:
            raise HTTPException(403, "Неизвестный агент")
        cap = data["conversation_initiation_client_data"]["dynamic_variables"]["secret__demo_capability"]
        if not isinstance(cap, str) or not 20 <= len(cap) <= 100:
            raise ValueError("Missing capability")
        duration = int(data["metadata"]["call_duration_secs"])
        turns = data["transcript"]
        if (
            not 0 <= duration <= 7200
            or not isinstance(turns, list)
            or any(not isinstance(t, dict) for t in turns)
        ):
            raise ValueError("Invalid transcript")
    except (ValueError, KeyError, TypeError):
        raise HTTPException(400, "Неверный формат webhook") from None
    store = request.app.state.storage
    store.ensure_day()
    with store.transaction() as conn:
        lease = conn.execute(select(leases.c.data).where(leases.c.id == digest(cap))).scalar_one_or_none()
        if not lease:
            raise HTTPException(403, "Неизвестная демо-сессия")
        if lease["generation"] != store.state_value(conn, "business_day"):
            return {"received": True, "ignored": "expired demo generation"}
        if lease.get("conversation_id") and lease["conversation_id"] != conversation:
            raise HTTPException(403, "Разговор не соответствует сессии")
        receipt_key = "post-call:" + conversation
        fingerprint = hashlib.sha256(raw).hexdigest()
        receipt = conn.execute(
            select(receipts.c.data).where(receipts.c.id == receipt_key)
        ).scalar_one_or_none()
        if receipt:
            if receipt["hash"] != fingerprint:
                raise HTTPException(409, "Изменённый повтор webhook")
            return {"received": True, "duplicate": True}
        private_values = []
        for table in [bookings, callbacks]:
            for row in conn.execute(
                select(table.c.data).where(table.c.session_id == lease["session_id"])
            ).scalars():
                private_values.extend([row["client_name"], row["phone"], *row["client_name"].split()])
        conn.execute(
            insert(calls).values(
                id=conversation,
                session_id=lease["session_id"],
                data={
                    "created_at": now_utc().isoformat(),
                    "duration_s": duration,
                    "status": "done",
                    "transcript": redact_transcript(turns, private_values),
                    "privacy_notice": "Реплики клиента скрыты; расшифровка доступна только текущей сессии.",
                },
            )
        )
        conn.execute(insert(receipts).values(id=receipt_key, data={"hash": fingerprint}))
        lease.update(status="done", conversation_id=conversation, duration_s=duration)
        conn.execute(update(leases).where(leases.c.id == digest(cap)).values(data=lease))
        if duration > 120:
            conn.execute(
                update(quotas)
                .where(quotas.c.key == lease.get("budget_key", ""))
                .values(used=quotas.c.used + duration - 120)
            )
            store.set_state(conn, "voice_frozen", True)
    return {"received": True}
