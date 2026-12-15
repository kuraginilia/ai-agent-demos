import hashlib
import hmac
import json
import time
from unittest.mock import AsyncMock
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select
from app.main import create_app
from app.salon import digest
from app.storage import leases, calls, quotas
from app.voice import ElevenLabsGateway, VoiceError
from scripts.agent_config import tool_configs, agent_template, render
from test_mail import settings
from fastapi import HTTPException


def voice_settings(**kw):
    values = dict(
        elevenlabs_api_key="api-secret",
        elevenlabs_agent_id="agent-real",
        elevenlabs_tool_secret="tools-secret",
        elevenlabs_post_call_secret="webhook-secret",
        live_voice_enabled=True,
        voice_safety_verified=True,
        elevenlabs_budget_period="test-period",
    )
    values.update(kw)
    return settings(**values)


def signed(payload, secret="webhook-secret", timestamp=None):
    raw = json.dumps(payload, ensure_ascii=False).encode()
    t = str(timestamp or int(time.time()))
    sig = hmac.new(secret.encode(), t.encode() + b"." + raw, hashlib.sha256).hexdigest()
    return raw, {"elevenlabs-signature": f"t={t},v0={sig}", "content-type": "application/json"}


def event(cap, conv="conv-test"):
    return {
        "type": "post_call_transcription",
        "event_timestamp": int(time.time()),
        "data": {
            "agent_id": "agent-real",
            "conversation_id": conv,
            "metadata": {"call_duration_secs": 45},
            "transcript": [
                {"role": "user", "message": "Иван +79991234567 ivan@example.com"},
                {"role": "agent", "message": "Подтверждаю телефон +7 (999) 123-45-67 и ivan@example.com"},
            ],
            "conversation_initiation_client_data": {
                "dynamic_variables": {
                    "secret__demo_capability": cap,
                    "system__future_field": {"anything": True},
                }
            },
        },
    }


def test_call_without_keys_is_an_example_and_does_not_call_gateway():
    gateway = AsyncMock()
    c = TestClient(create_app(settings(), voice_gateway=gateway))
    r = c.post("/api/salon/call", json={})
    assert r.json()["is_example"] is True
    gateway.signed_url.assert_not_called()


def test_reservation_token_and_concurrent_limit(store):
    gateway = AsyncMock()
    gateway.signed_url.return_value = "wss://api.elevenlabs.io/test"
    app = create_app(voice_settings(), storage=store, voice_gateway=gateway)
    c = TestClient(app)
    c.get("/api/salon/snapshot")
    r = c.post("/api/salon/call", json={})
    assert r.status_code == 200 and r.json()["is_example"] is False
    assert r.json()["max_seconds"] == 120 and "api-secret" not in r.text
    cap = r.json()["dynamic_variables"]["secret__demo_capability"]
    with store.transaction() as conn:
        assert conn.scalar(select(leases.c.id).where(leases.c.id == digest(cap)))
        assert conn.scalar(select(quotas.c.used).where(quotas.c.key == "voice:test-period")) == 120
    # Different browser/IP still cannot obtain an overlapping live token.
    with pytest.raises(HTTPException):
        # A second tool conversation may not borrow the first context after first binding.
        app.state.salon.tool("get_services", {}, cap, "conv-a")
        app.state.salon.tool("get_services", {}, cap, "conv-b")
    assert c.post("/api/salon/call", json={}).status_code == 429


@pytest.mark.parametrize("api_key", ["", "api-secret"])
def test_postcall_signature_dedup_privacy_and_agent_scope(store, api_key):
    app = create_app(voice_settings(elevenlabs_api_key=api_key), storage=store)
    c = TestClient(app)
    c.get("/api/salon/snapshot")
    generation = store.ensure_day()
    cap = "capability-for-test-1234567890"
    cookie = c.cookies.get("demo_session")
    with store.transaction() as conn:
        conn.execute(
            insert(leases).values(
                id=digest(cap),
                data={
                    "session_id": digest(cookie),
                    "generation": generation,
                    "expires_at": time.time() + 300,
                    "reserved_seconds": 120,
                },
            )
        )
    payload = event(cap)
    raw, headers = signed(payload)
    assert c.post("/api/salon/post-call", content=raw, headers={}).status_code == 401
    assert c.post("/api/salon/post-call", content=raw + b" ", headers=headers).status_code == 401
    assert c.post("/api/salon/post-call", content=raw, headers=headers).status_code == 200
    assert c.post("/api/salon/post-call", content=raw, headers=headers).json()["duplicate"] is True
    snapshot = c.get("/api/salon/snapshot").json()
    text = json.dumps(snapshot, ensure_ascii=False)
    assert "+79991234567" not in text and "ivan@example.com" not in text and "Иван" not in text
    assert len(snapshot["calls"]) == 1
    stranger = TestClient(app)
    assert stranger.get("/api/salon/snapshot").json()["calls"] == []
    with store.transaction() as conn:
        assert len(list(conn.execute(select(calls)))) == 1
    wrong = event(cap, "another")
    wrong["data"]["agent_id"] = "wrong"
    raw, h = signed(wrong)
    assert c.post("/api/salon/post-call", content=raw, headers=h).status_code == 403
    raw, h = signed(event(cap), timestamp=int(time.time()) - 600)
    assert c.post("/api/salon/post-call", content=raw, headers=h).status_code == 401


async def test_gateway_contract_and_safe_errors():
    def respond(r):
        assert r.headers["xi-api-key"] == "private"
        assert r.url.params["agent_id"] == "agent-1"
        return httpx.Response(200, json={"signed_url": "wss://api.elevenlabs.io/v1/test"})

    g = ElevenLabsGateway("private", "agent-1", httpx.MockTransport(respond))
    assert (await g.signed_url()).startswith("wss://")
    g = ElevenLabsGateway("private", "agent-1", httpx.MockTransport(lambda r: httpx.Response(429)))
    with pytest.raises(VoiceError):
        await g.signed_url()


def test_agent_config_is_safe_and_tools_have_secret_context():
    agent = agent_template()
    assert agent["conversation_config"]["conversation"]["max_duration_seconds"] == 120
    assert agent["platform_settings"]["auth"]["enable_auth"] is False
    assert agent["platform_settings"]["call_limits"]["bursting_enabled"] is False
    assert agent["conversation_config"]["agent"]["prompt"]["backup_llm_config"]["preference"] == "disabled"
    for name, tool in tool_configs().items():
        headers = tool["tool_config"]["api_schema"]["request_headers"]
        assert headers["X-Demo-Capability"]["variable_name"] == "secret__demo_capability"
        assert headers["X-Conversation-Id"]["variable_name"] == "system__conversation_id"
        assert "secret_id" in headers["X-Agent-Secret"]
    with pytest.raises(ValueError):
        render({})


def test_monthly_budget_blocks_gateway_and_global_concurrency(store):
    gateway = AsyncMock()
    app = create_app(voice_settings(salon_monthly_seconds_cap=120), storage=store, voice_gateway=gateway)
    client = TestClient(app)
    client.get("/api/salon/snapshot")
    with store.transaction() as conn:
        store.reserve(conn, [("voice:test-period", 120, 120, int(time.time()) + 86400)])
    response = client.post("/api/salon/call", json={})
    assert response.status_code == 429 and response.json()["is_example"] is True
    gateway.signed_url.assert_not_called()


def test_failed_gateway_keeps_conservative_reservation(store):
    gateway = AsyncMock()
    gateway.signed_url.side_effect = VoiceError("private-details")
    client = TestClient(create_app(voice_settings(), storage=store, voice_gateway=gateway))
    client.get("/api/salon/snapshot")
    response = client.post("/api/salon/call", json={})
    assert response.status_code == 503 and "private-details" not in response.text
    with store.transaction() as conn:
        assert conn.scalar(select(quotas.c.used).where(quotas.c.key == "voice:test-period")) == 120


def test_overlong_call_freezes_voice_and_accounts_extra_seconds(store):
    app = create_app(voice_settings(), storage=store)
    client = TestClient(app)
    client.get("/api/salon/snapshot")
    cap = "capability-overlong-test-12345"
    generation = store.ensure_day()
    with store.transaction() as conn:
        store.reserve(conn, [("voice:test-period", 120, 600, int(time.time()) + 86400)])
        conn.execute(
            insert(leases).values(
                id=digest(cap),
                data={
                    "session_id": digest(client.cookies.get("demo_session")),
                    "generation": generation,
                    "budget_key": "voice:test-period",
                    "expires_at": time.time() + 300,
                },
            )
        )
    payload = event(cap)
    payload["data"]["metadata"]["call_duration_secs"] = 130
    raw, headers = signed(payload)
    assert client.post("/api/salon/post-call", content=raw, headers=headers).status_code == 200
    with store.transaction() as conn:
        assert store.state_value(conn, "voice_frozen") is True
        assert conn.scalar(select(quotas.c.used).where(quotas.c.key == "voice:test-period")) == 130


def test_generated_tool_templates_match_repository():
    from app.config import ROOT

    for name, value in tool_configs().items():
        assert json.loads((ROOT / f"agent_configs/tools/{name}.json").read_text(encoding="utf-8")) == value


def test_agent_id_alone_uses_public_mode_without_gateway(store):
    gateway = AsyncMock()
    app = create_app(settings(elevenlabs_agent_id="public-agent"), storage=store, voice_gateway=gateway)
    client = TestClient(app)
    snapshot = client.get("/api/salon/snapshot").json()
    assert snapshot["voice_available"] is True
    assert snapshot["transcripts_available"] is False
    assert snapshot["transcripts_message"] == "Расшифровки недоступны"
    body = client.post("/api/salon/call", json={}).json()
    assert body["is_example"] is False
    assert body["connection_mode"] == "public" and body["agent_id"] == "public-agent"
    assert body["max_seconds"] == 120 and body["transcripts_available"] is False
    assert "signed_url" not in body and "api_key" not in body
    gateway.signed_url.assert_not_called()
    with store.transaction() as conn:
        assert conn.scalar(select(quotas.c.used).where(quotas.c.key == "voice:demo")) == 120


@pytest.mark.parametrize("api_key", ["", "private-key"])
def test_optional_postcall_secret_does_not_block_either_call_mode(store, api_key):
    gateway = AsyncMock()
    gateway.signed_url.return_value = "wss://api.elevenlabs.io/test"
    app = create_app(
        settings(elevenlabs_agent_id="agent-real", elevenlabs_api_key=api_key),
        storage=store,
        voice_gateway=gateway,
    )
    client = TestClient(app)
    client.get("/api/salon/snapshot")
    response = client.post("/api/salon/call", json={})
    assert response.status_code == 200 and response.json()["is_example"] is False
    assert response.json()["connection_mode"] == ("private" if api_key else "public")
    assert gateway.signed_url.await_count == (1 if api_key else 0)
    if api_key:
        assert "agent_id" not in response.json() and api_key not in response.text


def test_disabled_postcall_rejects_even_signed_data_and_hides_existing_calls(store):
    app = create_app(settings(elevenlabs_agent_id="agent-real"), storage=store)
    client = TestClient(app)
    client.get("/api/salon/snapshot")
    with store.transaction() as conn:
        conn.execute(
            insert(calls).values(
                id="previous-call",
                session_id=digest(client.cookies.get("demo_session")),
                data={"transcript": [], "duration_s": 10},
            )
        )
    raw, headers = signed(event("capability-test-123456789"))
    assert client.post("/api/salon/post-call", content=raw, headers=headers).status_code == 503
    assert client.post("/api/salon/post-call", content=b"invalid-json").status_code == 503
    snapshot = client.get("/api/salon/snapshot").json()
    assert snapshot["calls"] == [] and snapshot["transcripts_available"] is False
    with store.transaction() as conn:
        assert len(list(conn.execute(select(calls)))) == 1


def test_public_connection_preserves_server_tool_authentication(store):
    app = create_app(
        settings(elevenlabs_agent_id="agent-real", elevenlabs_tool_secret="tools-secret"), storage=store
    )
    client = TestClient(app)
    client.get("/api/salon/snapshot")
    body = client.post("/api/salon/call", json={}).json()
    cap = body["dynamic_variables"]["secret__demo_capability"]
    headers = {"X-Demo-Capability": cap, "X-Conversation-Id": "public-conversation"}
    assert client.post("/api/salon/tools/get_services", json={}, headers=headers).status_code == 401
    headers["X-Agent-Secret"] = "tools-secret"
    assert client.post("/api/salon/tools/get_services", json={}, headers=headers).status_code == 200
    headers["X-Demo-Capability"] = "unissued-capability"
    assert client.post("/api/salon/tools/get_services", json={}, headers=headers).status_code == 401


def test_explicit_voice_switch_can_disable_public_mode():
    gateway = AsyncMock()
    client = TestClient(
        create_app(
            settings(elevenlabs_agent_id="agent-real", live_voice_enabled=False), voice_gateway=gateway
        )
    )
    assert client.post("/api/salon/call", json={}).json()["is_example"] is True
    gateway.signed_url.assert_not_called()


def test_render_selects_authentication_without_copying_api_key():
    values = {
        "PUBLIC_BASE_URL": "https://example.com",
        "ELEVENLABS_VOICE_ID": "voice-id",
        "ELEVENLABS_TOOL_SECRET_ID": "secret-id",
    }
    public_agent, public_tools = render(values)
    private_agent, private_tools = render({**values, "ELEVENLABS_API_KEY": "private-key"})
    assert public_agent["platform_settings"]["auth"]["enable_auth"] is False
    assert public_agent["platform_settings"]["auth"]["allowlist"] == [{"hostname": "example.com"}]
    assert private_agent["platform_settings"]["auth"]["enable_auth"] is True
    assert public_tools == private_tools
    assert "private-key" not in json.dumps(private_agent)
