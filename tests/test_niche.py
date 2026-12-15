import json
from unittest.mock import AsyncMock
import httpx
import pytest
from fastapi.testclient import TestClient
from app.main import create_app
from app.schemas import NicheCandidates
from app.niche import finalize, grounded_sources
from app.sources import SafeSourceReader, UnsafeSource
from test_mail import settings, live_settings

QUOTE = "You must register with your local authority to run a food business."
SOURCE = {
    "id": "0",
    "url": "https://www.gov.uk/guidance/food-business-registration",
    "title": "Registration",
    "source_text": QUOTE,
    "supported_claims": QUOTE,
}
ROW = {
    "title": "Регистрация кафе",
    "required_by": "Local authority",
    "action": "Зарегистрировать бизнес",
    "difficulty": 2,
    "source_id": "0",
    "evidence_excerpt": QUOTE,
    "applicability": "Кафе в Англии",
    "service_idea": "Гипотеза: помощь с регистрацией",
}
CANDIDATE = {
    "groundingMetadata": {
        "groundingChunks": [{"web": {"uri": SOURCE["url"], "title": "Registration"}}],
        "groundingSupports": [{"segment": {"text": QUOTE}, "groundingChunkIndices": [0]}],
    }
}


def test_fallback_is_not_a_russian_result():
    c = TestClient(create_app(settings()))
    b = c.post("/api/niche/analyze", json={"idea": "Продажа одежды", "country": "Россия"}).json()
    assert b["is_example"] and b["result"]["country"] != "Россия"
    assert "Англи" in b["message"]


def test_fabricated_missing_or_descriptive_sources_are_dropped():
    for change in [
        {"source_id": "invented"},
        {"evidence_excerpt": "You must do a completely fabricated thing immediately."},
    ]:
        r = finalize(NicheCandidates(barriers=[{**ROW, **change}]), [SOURCE], "UK")
        assert r["barriers"] == []
    assert (
        grounded_sources(
            {"groundingMetadata": {"groundingChunks": CANDIDATE["groundingMetadata"]["groundingChunks"]}}
        )
        == []
    )


def test_live_pipeline_stages_and_server_owned_link():
    p = AsyncMock()
    p.research.return_value = CANDIDATE
    p.structured.return_value = NicheCandidates(barriers=[ROW])
    app = create_app(live_settings(grounding_verified=True, gemini_grounding_rpd_limit=100), provider=p)
    app.state.source_reader = AsyncMock()
    app.state.source_reader.read.return_value = (QUOTE, SOURCE["url"])
    response = TestClient(app).post("/api/niche/analyze", json={"idea": "Кафе", "country": "UK"})
    events = [json.loads(line) for line in response.text.splitlines()]
    assert [e["data"] for e in events if e["type"] == "stage"] == [
        "Ищу требования…",
        "Проверяю источники…",
        "Готово",
    ]
    result = next(e["data"] for e in events if e["type"] == "result")
    assert result["is_example"] is False
    assert result["result"]["barriers"][0]["source_url"] == SOURCE["url"]


def test_unavailable_source_does_not_create_barrier():
    p = AsyncMock()
    p.research.return_value = CANDIDATE
    app = create_app(live_settings(grounding_verified=True, gemini_grounding_rpd_limit=100), provider=p)
    app.state.source_reader = AsyncMock()
    app.state.source_reader.read.side_effect = UnsafeSource()
    response = TestClient(app).post("/api/niche/analyze", json={"idea": "Кафе", "country": "UK"})
    result = next(
        json.loads(line)["data"]
        for line in response.text.splitlines()
        if json.loads(line)["type"] == "result"
    )
    assert result["result"]["barriers"] == []
    p.structured.assert_not_called()


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "https://127.0.0.1",
        "https://[::1]",
        "https://169.254.169.254",
        "https://user:pass@example.com",
        "https://example.com:8443",
    ],
)
async def test_ssrf_rejected_before_fetch(url):
    with pytest.raises(UnsafeSource):
        await SafeSourceReader().read(url)


async def test_dns_rebinding_is_pinned_and_html_scripts_removed():
    resolver = AsyncMock(return_value="93.184.216.34")

    def respond(r):
        assert r.url.host == "93.184.216.34"
        assert r.headers["host"] == "example.com"
        assert r.extensions["sni_hostname"] == "example.com"
        return httpx.Response(
            200, headers={"content-type": "text/html"}, text="<p>Mandatory rule</p><script>stolen()</script>"
        )

    reader = SafeSourceReader(resolver, httpx.MockTransport(respond))
    text, _ = await reader.read("https://example.com/rule")
    assert "Mandatory rule" in text and "stolen" not in text


async def test_redirect_to_private_ip_rejected():
    reader = SafeSourceReader(
        AsyncMock(return_value="93.184.216.34"),
        httpx.MockTransport(lambda r: httpx.Response(302, headers={"location": "https://127.0.0.1/private"})),
    )
    with pytest.raises(UnsafeSource):
        await reader.read("https://example.com")
