import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock
import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from app.main import create_app
from app.openai_niche import OpenAINicheProvider, request_usage, citations_candidate
from app.providers import ProviderError
from app.schemas import NicheCandidates
from app.storage import LimitExceeded
from test_mail import settings
from test_niche import ROW, SOURCE, QUOTE


def research_response():
    return {
        "status": "completed",
        "usage": {"input_tokens": 30, "output_tokens": 20},
        "output": [
            {"type": "web_search_call", "status": "completed", "action": {"type": "search"}},
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": QUOTE,
                        "annotations": [
                            {"type": "url_citation", "url": SOURCE["url"], "title": "Registration"}
                        ],
                    }
                ],
            },
        ],
    }


def transport(requests):
    def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        assert request.url.path == "/v1/responses"
        assert request.headers["authorization"] == "Bearer secret"
        if "tools" in body:
            return httpx.Response(200, json=research_response())
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": json.dumps({"barriers": [ROW]})}],
                    }
                ],
            },
        )

    return httpx.MockTransport(respond)


def test_openai_live_pipeline_is_separate_from_gemini_and_counts_searches():
    requests, gemini = [], AsyncMock()
    app = create_app(
        settings(niche_provider="openai", openai_api_key="secret"),
        provider=gemini,
        niche_provider=OpenAINicheProvider("secret", transport(requests)),
    )
    app.state.source_reader = AsyncMock()
    app.state.source_reader.read.return_value = (QUOTE, SOURCE["url"])
    response = TestClient(app).post("/api/niche/analyze", json={"idea": "Кафе", "country": "UK"})
    events = [json.loads(line) for line in response.text.splitlines()]
    result = next(e["data"] for e in events if e["type"] == "result")
    assert not result["is_example"]
    assert result["result"]["barriers"][0]["source_url"] == SOURCE["url"]
    assert result["usage"]["search_calls"] == result["usage"]["tool_calls"] == 1
    assert result["usage"]["api_calls"] == len(requests) == 2
    assert requests[0]["tools"] == [{"type": "web_search", "search_context_size": "low"}]
    assert requests[0]["max_tool_calls"] == 3
    assert requests[0]["tool_choice"] == "required"
    assert requests[0]["parallel_tool_calls"] is False
    assert all(r["store"] is False for r in requests)
    assert "tools" not in requests[1]
    assert requests[1]["text"]["format"]["strict"] is True
    assert result["usage"]["cited_sources"] == result["usage"]["verified_sources"] == 1
    gemini.research.assert_not_called()
    gemini.structured.assert_not_called()
    # Selecting OpenAI for niche must leave mail's Gemini provider intact.
    assert app.state.provider is gemini


@pytest.mark.parametrize("status", [400, 401, 429, 500])
async def test_error_no_retry_no_provider_text_or_key(status):
    seen = []

    def respond(request):
        seen.append(request)
        return httpx.Response(status, json={"error": {"message": "secret private details"}})

    usage = request_usage("gpt-6-luna")
    with pytest.raises(ProviderError) as error:
        await OpenAINicheProvider("secret", httpx.MockTransport(respond)).research(
            "gpt-6-luna", "idea", 1, usage
        )
    assert len(seen) == 1 and usage["http_status"] == status
    assert "secret" not in str(error.value)


@pytest.mark.parametrize(
    "body",
    [
        {"status": "incomplete", "output": []},
        {"status": "completed", "output": [{"type": "message", "content": [{"type": "refusal"}]}]},
        {
            "status": "completed",
            "output": [{"type": "message", "content": [{"type": "output_text", "text": "{}"}]}],
        },
    ],
)
async def test_invalid_or_refused_structured_output_rejected(body):
    provider = OpenAINicheProvider("secret", httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    with pytest.raises(ProviderError):
        await provider.structured(
            "gpt-6-luna", "instruction", "data", NicheCandidates, 1000, request_usage("gpt-6-luna")
        )


def test_non_citation_urls_are_not_sources():
    body = research_response()
    body["output"][1]["content"][0]["annotations"] = []
    body["output"][1]["content"][0]["text"] = "https://invented.example/mandatory"
    assert citations_candidate(body)["groundingMetadata"]["groundingChunks"] == []


def test_missing_key_and_quota_return_marked_example():
    provider = AsyncMock()
    client = TestClient(create_app(settings(niche_provider="openai"), niche_provider=provider))
    for _ in range(3):
        response = client.post("/api/niche/analyze", json={"idea": "Косметика"})
        assert response.json()["is_example"] is True
    response = client.post("/api/niche/analyze", json={"idea": "Косметика"})
    assert response.status_code == 429 and response.json()["is_example"] is True
    provider.research.assert_not_called()


def test_daily_limit_shared_across_ips_and_hourly_resets(store):
    app = create_app(settings(), storage=store)
    guard = app.state.guard
    now = datetime(2026, 12, 15, 10, tzinfo=timezone.utc)
    for index in range(30):
        guard.take("niche", f"ip-{index}", now=now)
    with pytest.raises(LimitExceeded):
        guard.take("niche", "another", now=now)
    # Daily cap cannot consume Gemini's independent mail quota.
    guard.take("mail", "another", now=now)
    guard.take("niche", "another", now=datetime(2026, 12, 16, tzinfo=timezone.utc))


def test_maximum_tool_calls_cannot_be_unbounded():
    for value in (0, 4, 100):
        with pytest.raises(ValidationError):
            settings(niche_max_tool_calls=value)


def test_hourly_limit_resets_and_failed_reservation_does_not_spend_daily(store):
    guard = create_app(settings(), storage=store).state.guard
    now = datetime(2026, 12, 15, 10, tzinfo=timezone.utc)
    for _ in range(3):
        guard.take("niche", "same-ip", now=now)
    with pytest.raises(LimitExceeded):
        guard.take("niche", "same-ip", now=now)
    guard.take("niche", "same-ip", now=datetime(2026, 12, 15, 11, tzinfo=timezone.utc))
    for index in range(26):
        guard.take("niche", str(index), now=now)
    with pytest.raises(LimitExceeded):
        guard.take("niche", "last", now=now)


def test_openai_failure_keeps_known_search_count_on_marked_example():
    requests = []

    def respond(request):
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(200, json=research_response())
        return httpx.Response(429, json={"error": {"message": "do not show this secret"}})

    app = create_app(
        settings(niche_provider="openai", openai_api_key="secret"),
        niche_provider=OpenAINicheProvider("secret", httpx.MockTransport(respond)),
    )
    app.state.source_reader = AsyncMock()
    app.state.source_reader.read.return_value = (QUOTE, SOURCE["url"])
    response = TestClient(app).post("/api/niche/analyze", json={"idea": "Кафе"})
    result = next(
        json.loads(line)["data"]
        for line in response.text.splitlines()
        if json.loads(line)["type"] == "result"
    )
    assert result["is_example"]
    assert result["usage"]["search_calls"] == 1
    assert result["usage"]["http_status"] == 429
    assert "secret" not in response.text


def test_parallel_requests_cannot_exceed_daily_cap(store):
    from concurrent.futures import ThreadPoolExecutor

    guard = create_app(settings(), storage=store).state.guard

    def reserve(index):
        try:
            guard.take("niche", str(index))
            return True
        except LimitExceeded:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        accepted = list(pool.map(reserve, range(40)))
    assert sum(accepted) == 30


async def test_provider_exceeding_requested_limit_preserves_citations_without_retry():
    body = research_response()
    body["output"].insert(0, {"type": "web_search_call", "status": "completed", "action": {"type": "search"}})
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json=body)

    provider = OpenAINicheProvider("secret", httpx.MockTransport(respond))
    usage = request_usage("gpt-6-luna")
    candidate = await provider.research("gpt-6-luna", "idea", 1, usage)
    assert candidate["groundingMetadata"]["groundingChunks"][0]["web"]["uri"] == SOURCE["url"]
    assert usage["tool_calls"] == usage["search_calls"] == 2
    assert usage["tool_limit_exceeded"] is True
    assert len(requests) == 1


async def test_ignored_attempt_is_not_counted_as_completed_search():
    body = research_response()
    body["output"].insert(0, {"type": "web_search_call", "status": "failed", "action": {"type": "search"}})
    provider = OpenAINicheProvider("secret", httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    usage = request_usage("gpt-6-luna")
    candidate = await provider.research("gpt-6-luna", "idea", 1, usage)
    assert usage["search_calls"] == usage["tool_calls"] == 1
    assert usage["search_attempts"] == usage["tool_attempts"] == 2
    assert usage["unconfirmed_tool_calls"] == 1
    assert usage["tool_statuses"] == {"failed": 1, "completed": 1}
    assert usage["tool_limit_exceeded"] is False
    assert candidate["research_text"] == QUOTE


@pytest.mark.parametrize(
    "fetch_error",
    [
        httpx.HTTPStatusError(
            "blocked", request=httpx.Request("GET", SOURCE["url"]), response=httpx.Response(403)
        ),
        TimeoutError(),
    ],
)
def test_unavailable_page_does_not_discard_search_cited_barrier(fetch_error):
    requests = []
    app = create_app(
        settings(niche_provider="openai", openai_api_key="secret"),
        niche_provider=OpenAINicheProvider("secret", transport(requests)),
    )
    app.state.source_reader = AsyncMock()
    app.state.source_reader.read.side_effect = fetch_error
    response = TestClient(app).post("/api/niche/analyze", json={"idea": "Кафе"})
    result = next(
        json.loads(line)["data"]
        for line in response.text.splitlines()
        if json.loads(line)["type"] == "result"
    )
    assert not result["is_example"]
    assert len(result["result"]["barriers"]) == 1
    barrier = result["result"]["barriers"][0]
    assert barrier["source_warning"] == "Источник не удалось открыть автоматически"
    assert barrier["evidence_verified"] is False
    assert result["diagnostics"]["candidate_count"] == result["diagnostics"]["kept_count"] == 1
    assert result["diagnostics"]["dropped_count"] == 0
    assert len(requests) == 2  # Formatting still runs after a failed page fetch.


async def test_citation_filter_only_drops_candidate_without_search_link():
    from app.niche_evidence import inspect_citations, citation_barriers

    sources = await inspect_citations(
        [SOURCE],
        AsyncMock(
            read=AsyncMock(
                return_value=(
                    "A different page text with no matching excerpt or mandatory words, but readable.",
                    SOURCE["url"],
                )
            )
        ),
    )
    candidates = NicheCandidates(barriers=[ROW, {**ROW, "source_id": "invented", "title": "Без ссылки"}])
    barriers, audit = citation_barriers(candidates, sources)
    assert len(barriers) == 1
    assert barriers[0]["evidence_verified"] is False
    assert "сверить" in barriers[0]["source_warning"]
    assert audit[1]["kept"] is False
    assert "url_citation" in audit[1]["reason"]


async def test_citations_after_page_fetch_limit_still_eligible():
    from app.niche_evidence import inspect_citations, citation_barriers

    reader = AsyncMock()
    reader.read.return_value = (QUOTE, SOURCE["url"])
    sources = await inspect_citations([{**SOURCE, "id": str(i)} for i in range(5)], reader)
    barriers, audit = citation_barriers(NicheCandidates(barriers=[{**ROW, "source_id": "4"}]), sources)
    assert reader.read.await_count == 3
    assert len(barriers) == 1 and audit[0]["page_status"] == "not_checked"


def test_local_audit_preserves_search_candidates_and_reasons_without_credentials(tmp_path, monkeypatch):
    import app.niche

    monkeypatch.setattr(app.niche, "ROOT", tmp_path)
    requests = []
    app = create_app(
        settings(niche_provider="openai", openai_api_key="secret", niche_debug_audit=True),
        niche_provider=OpenAINicheProvider("secret", transport(requests)),
    )
    app.state.source_reader = AsyncMock()
    app.state.source_reader.read.side_effect = TimeoutError()
    response = TestClient(app).post("/api/niche/analyze", json={"idea": "Кафе"})
    assert response.status_code == 200
    raw = (tmp_path / "work/niche-last-run.json").read_text(encoding="utf-8")
    audit = json.loads(raw)
    assert audit["stage"] == "completed"
    assert audit["research"]["research_text"] == QUOTE
    assert audit["candidates"]["barriers"] == [ROW]
    assert audit["diagnostics"]["barriers"][0]["kept"] is True
    assert audit["usage"]["kept_barriers"] == 1
    assert "secret" not in raw and "Authorization" not in raw


async def test_raw_response_saved_before_incomplete_check_or_citation_filter(tmp_path):
    body = research_response()
    body["status"] = "incomplete"
    body["output"].extend(
        [{"type": "web_search_call", "status": "failed", "action": {"type": "search"}} for _ in range(3)]
    )
    provider = OpenAINicheProvider(
        "private-key", httpx.MockTransport(lambda r: httpx.Response(200, json=body)), raw_audit_dir=tmp_path
    )
    with pytest.raises(ProviderError):
        await provider.research("gpt-6-luna", "idea", 3, request_usage("gpt-6-luna"))
    logs = list(tmp_path.glob("*-research.json"))
    assert len(logs) == 1
    raw = json.loads(logs[0].read_text(encoding="utf-8"))
    assert raw["stage"] == "received"
    assert json.loads(raw["response_text"]) == body
    assert len([x for x in body["output"] if x["type"] == "web_search_call"]) == 4


async def test_raw_structured_candidates_saved_before_schema_rejection(tmp_path):
    body = {
        "status": "completed",
        "output": [
            {
                "type": "message",
                "content": [{"type": "output_text", "text": '{"barriers":[{"title":"invalid candidate"}]}'}],
            }
        ],
    }
    provider = OpenAINicheProvider(
        "private-key", httpx.MockTransport(lambda r: httpx.Response(200, json=body)), raw_audit_dir=tmp_path
    )
    with pytest.raises(ProviderError):
        await provider.structured(
            "gpt-6-luna", "instruction", "data", NicheCandidates, 3000, request_usage("gpt-6-luna")
        )
    raw = json.loads(next(tmp_path.glob("*-structured.json")).read_text(encoding="utf-8"))
    assert json.loads(raw["response_text"]) == body


async def test_raw_audit_redacts_key_even_if_provider_echoes_it(tmp_path):
    key = "sk-test-do-not-write-this-secret"
    provider = OpenAINicheProvider(
        key,
        httpx.MockTransport(lambda r: httpx.Response(401, json={"error": {"message": key}})),
        raw_audit_dir=tmp_path,
    )
    with pytest.raises(ProviderError):
        await provider.research("gpt-6-luna", "idea", 3, request_usage("gpt-6-luna"))
    text = next(tmp_path.glob("*.json")).read_text(encoding="utf-8")
    assert key not in text and "Authorization" not in text
    assert "[REDACTED]" in text


async def test_unwritable_audit_prevents_paid_request(tmp_path):
    path = tmp_path / "not-a-directory"
    path.write_text("occupied", encoding="utf-8")
    requests = []
    provider = OpenAINicheProvider(
        "private-key", httpx.MockTransport(lambda request: requests.append(request)), raw_audit_dir=path
    )
    with pytest.raises(ProviderError):
        await provider.research("gpt-6-luna", "idea", 3, request_usage("gpt-6-luna"))
    assert requests == []


async def test_raw_audit_survives_failure_in_first_tool_counters(tmp_path):
    body = research_response()
    provider = OpenAINicheProvider(
        "private-key", httpx.MockTransport(lambda r: httpx.Response(200, json=body)), raw_audit_dir=tmp_path
    )
    usage = request_usage("gpt-6-luna")
    del usage["tool_calls"]  # Simulate downstream accounting failing before citation extraction.
    with pytest.raises(KeyError):
        await provider.research("gpt-6-luna", "idea", 3, usage)
    raw = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))
    assert json.loads(raw["response_text"]) == body
