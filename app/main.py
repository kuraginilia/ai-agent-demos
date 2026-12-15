from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from .config import ROOT, Settings
from .examples import mail_examples
from .storage import SQLStorage
from .limits import QuotaGuard
from .providers import GeminiProvider
from .openai_niche import OpenAINicheProvider
from .mail import router as mail_router
from .niche import router as niche_router
from .sources import SafeSourceReader
from .salon import Salon, router as salon_router
from .voice import ElevenLabsGateway, router as voice_router
from .body_limit import BodyLimit


def create_app(
    settings: Settings | None = None, provider=None, storage=None, voice_gateway=None, niche_provider=None
):
    app = FastAPI(title="AI Agent Demos")
    app.add_middleware(BodyLimit)
    app.state.settings = settings or Settings()
    s = app.state.settings
    app.state.storage = storage or SQLStorage(
        s.database_url, s.salon_timezone, initialize=s.app_env == "local"
    )
    app.state.guard = QuotaGuard(app.state.storage, s)
    app.state.provider = provider or GeminiProvider(s.gemini_api_key)
    app.state.niche_provider = niche_provider or OpenAINicheProvider(
        s.openai_api_key,
        raw_audit_dir=ROOT / "work/niche-raw" if s.app_env == "local" and s.niche_debug_audit else None,
    )
    app.state.source_reader = SafeSourceReader()
    app.state.salon = Salon(app.state.storage)
    app.state.voice_gateway = voice_gateway or ElevenLabsGateway(s.elevenlabs_api_key, s.elevenlabs_agent_id)
    app.include_router(mail_router)
    app.include_router(niche_router)
    app.include_router(salon_router)
    app.include_router(voice_router)
    templates = Jinja2Templates(directory=ROOT / "templates")

    @app.middleware("http")
    async def security(request: Request, call_next):
        if (
            request.headers.get("content-length", "").isdigit()
            and int(request.headers["content-length"]) > 65536
        ):
            return JSONResponse({"message": "Слишком большой запрос"}, status_code=413)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Permissions-Policy"] = "microphone=(self)"
        if request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/mail/examples")
    def examples():
        return {"is_example": True, "examples": mail_examples()}

    @app.get("/", response_class=HTMLResponse)
    @app.get("/mail", response_class=HTMLResponse)
    @app.get("/niche", response_class=HTMLResponse)
    @app.get("/salon", response_class=HTMLResponse)
    def page(request: Request):
        return templates.TemplateResponse(
            request=request, name="index.html", context={"page": request.url.path}
        )

    # Vercel serves public/ itself. Standard ASGI servers use these mounts.
    if not app.state.settings.vercel:
        app.mount("/assets", StaticFiles(directory=ROOT / "public/assets"), name="assets")
    return app
