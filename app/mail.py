import asyncio
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from .examples import mail_example
from .limits import client_ip
from .providers import MAIL_INSTRUCTION, ProviderError
from .schemas import MailInput, MailResult
from .storage import LimitExceeded

router = APIRouter()


@router.post("/api/mail/analyze")
async def analyze(data: MailInput, request: Request):
    s = request.app.state.settings
    ready = s.llm_ready
    try:
        # Reserve a conservative upper bound: UTF-8 bytes + instruction/schema + output.
        # A token cannot contain less than one byte; leave room for provider overhead.
        tokens = len(data.text.encode()) + len(MAIL_INSTRUCTION.encode()) + 5000
        request.app.state.guard.take(
            "mail", client_ip(request), [(s.gemini_mail_model, tokens)] if ready else None
        )
    except LimitExceeded:
        return JSONResponse(
            mail_example("Лимит запросов исчерпан. Это сохранённый пример другого письма."),
            status_code=429,
            headers={"Retry-After": "3600"},
        )
    except SQLAlchemyError:
        return JSONResponse(
            mail_example("Хранилище лимитов недоступно. Живой запрос не выполнен."), status_code=503
        )
    if not ready:
        return mail_example(
            "Живой разбор выключен до проверки ключа и квот. Ниже сохранённый пример другого письма."
        )
    try:
        async with asyncio.timeout(20):
            result = await request.app.state.provider.structured(
                s.gemini_mail_model, MAIL_INSTRUCTION, data.text, MailResult, 1000
            )
            result = MailResult.model_validate(result)
        return {"is_example": False, "result": result.model_dump()}
    except (ProviderError, TimeoutError, ValueError):
        return JSONResponse(
            mail_example("Провайдер не вернул корректный разбор. Показан сохранённый пример."),
            status_code=503,
        )
