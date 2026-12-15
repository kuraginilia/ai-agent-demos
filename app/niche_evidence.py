"""OpenAI citations are the admission criterion; fetching only adds confidence/warnings."""

import asyncio
import httpx
from .sources import normalize


async def inspect_citations(sources, reader):
    async def inspect(index, source):
        # All cited links remain eligible. Only the first three are fetched to bound time/context.
        if index >= 3:
            return {
                **source,
                "source_text": "",
                "page_status": "not_checked",
                "page_reason": "Лимит автоматической проверки страниц",
            }
        try:
            text, _ = await reader.read(source["url"])
            if len(text.strip()) < 50:
                return {
                    **source,
                    "source_text": "",
                    "page_status": "unavailable",
                    "page_reason": "Страница не содержит достаточно доступного текста",
                }
            return {**source, "source_text": text[:5000], "page_status": "opened", "page_reason": ""}
        except httpx.HTTPStatusError as exc:
            reason = f"HTTP {exc.response.status_code}"
        except (ValueError, httpx.HTTPError, TimeoutError, OSError):
            reason = "Не удалось безопасно загрузить страницу (сеть, формат или ограничение доступа)"
        return {**source, "source_text": "", "page_status": "unavailable", "page_reason": reason}

    return await asyncio.gather(*(inspect(i, source) for i, source in enumerate(sources)))


def citation_barriers(candidates, sources):
    by_id = {source["id"]: source for source in sources}
    kept, audit = [], []
    for candidate in candidates.barriers:
        source = by_id.get(candidate.source_id)
        entry = {"title": candidate.title, "source_id": candidate.source_id}
        if source is None:
            audit.append({**entry, "kept": False, "reason": "Нет ссылки из url_citation поиска"})
            continue
        quote_found = bool(
            source["source_text"]
            and normalize(candidate.evidence_excerpt) in normalize(source["source_text"])
        )
        if source["page_status"] == "unavailable":
            warning = "Источник не удалось открыть автоматически"
        elif source["page_status"] == "not_checked":
            warning = "Источник из поиска; автоматическая проверка страницы не выполнялась"
        elif not quote_found:
            warning = "Источник открыт, но фрагмент не удалось автоматически сверить с текстом страницы"
        else:
            warning = ""
        kept.append(
            {
                **candidate.model_dump(exclude={"source_id"}),
                "source_url": source["url"],
                "source_title": source["title"],
                "source_warning": warning,
                "evidence_verified": quote_found,
            }
        )
        audit.append(
            {
                **entry,
                "kept": True,
                "reason": warning or "Ссылка из поиска; фрагмент найден",
                "source_url": source["url"],
                "page_status": source["page_status"],
                "page_reason": source["page_reason"],
                "quote_found": quote_found,
            }
        )
    return kept, audit
