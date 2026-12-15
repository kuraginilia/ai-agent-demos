from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import hashlib
import hmac


class QuotaGuard:
    def __init__(self, storage, settings):
        self.storage = storage
        self.settings = settings
        if settings.app_env != "local" and not settings.rate_limit_hash_secret:
            raise ValueError("RATE_LIMIT_HASH_SECRET is required outside local mode")
        self.secret = settings.rate_limit_hash_secret or storage.hash_secret()

    def ip_hash(self, ip):
        return hmac.new(self.secret.encode(), ip.encode(), hashlib.sha256).hexdigest()

    def take(self, demo, ip, models=None, grounding=False, now=None):
        now = now or datetime.now(timezone.utc)
        stamp = int(now.timestamp())
        hour = stamp // 3600
        budgets = [
            (
                f"ip:{demo}:{hour}:{self.ip_hash(ip)}",
                1,
                {"salon": 1, "niche": 3}.get(demo, 5),
                (hour + 1) * 3600,
            )
        ]
        if demo == "niche":
            day_utc = now.astimezone(timezone.utc).date().isoformat()
            budgets.append((f"niche:day:{day_utc}", 1, 30, stamp + 172800))
        if models:
            s = self.settings
            day = now.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat()
            minute = stamp // 60
            budgets.append(
                (
                    f"llm:global:{day}",
                    len(models),
                    min(s.gemini_daily_call_cap, s.gemini_rpd_limit // 2),
                    stamp + 172800,
                )
            )
            counts = {}
            tokens = {}
            for model, max_tokens in models:
                counts[model] = counts.get(model, 0) + 1
                tokens[model] = tokens.get(model, 0) + max_tokens
            for model, count in counts.items():
                budgets.extend(
                    [
                        (f"llm:{model}:day:{day}", count, s.gemini_rpd_limit // 2, stamp + 172800),
                        (f"llm:{model}:minute:{minute}", count, max(1, s.gemini_rpm_limit // 2), stamp + 120),
                        (f"tokens:{model}:{minute}", tokens[model], s.gemini_tpm_limit // 2, stamp + 120),
                    ]
                )
            if grounding:
                budgets.append(
                    (f"search:{day}", 1, min(250, s.gemini_grounding_rpd_limit // 2), stamp + 172800)
                )
        with self.storage.transaction() as conn:
            self.storage.reserve(conn, budgets)


def client_ip(request):
    # Uvicorn must only accept forwarded headers from a trusted reverse proxy.
    # Arbitrary X-Forwarded-For headers from direct clients are deliberately ignored.
    return request.client.host if request.client else "unknown"
