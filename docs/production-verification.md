# Проверка production — 15.12.2026

Сайт: https://ai-agent-demos-liart.vercel.app. Vercel Hobby; Neon Free, отдельная база ai-agent-demos-db в Frankfurt. Миграция Alembic выполнена в build. В ресурсах deployment подтверждены Python 3.13, FRA1, maxDuration=120, bundle 29.9 MB.

## Проверки

- Главная, /mail, /niche, /salon, /health и пять статических assets: HTTP 200.
- /mail: ровно один живой Gemini-разбор синтетического английского письма с вопросом об обзоре продукта и цене. Результат: question, EN, normal, русская суть и английский черновик с плейсхолдерами. Это не сохранённый пример.
- /niche: открыта страница и сохранённый пример кафе в Англии с явной пометкой. Платный OpenAI-анализ на production не запускался.
- /salon: три мастера и семь дней расписания загружены из Neon; интерфейс отмечает демо-данные. Agent ID не настроен, поэтому живой звонок выключен; без post-call secret расшифровки недоступны.
- Все семь POST /api/salon/tools/* без X-Agent-Secret: HTTP 401.
- /api/mail/analyze с 8001 символом: 422; тело свыше 64 KiB: 413.
- Валидный ввод с резервом токенов выше настроенного TPM: 429, Retry-After=3600 и is_example=true. Отклонён до Gemini; дополнительного реального разбора не было. Исчерпание часовой/суточной квоты покрыто моками CI, а не дополнительными live-запросами.
- /.env, /.env.production.local, /data/demo.sqlite3 и путь локального сырого API-журнала: 404. Известные локальные секреты в HTML/assets/API snapshot не обнаружены.

Production содержит серверные GEMINI_API_KEY и OPENAI_API_KEY, NICHE_PROVIDER=openai, свежие независимые секреты инструмента и хеширования IP. Значения не публикуются. Переменные и Neon подключены только к Production; сырые API-журналы выключены. PUBLIC_BASE_URL установлен фактическим origin сайта.

## ElevenLabs

Точные семь URL и заголовки: [salon-tool-urls.md](salon-tool-urls.md). Основной секретный заголовок X-Agent-Secret; его значение — ELEVENLABS_TOOL_SECRET, хранится в Production variables Vercel и локальном игнорируемом `.env.production.local`. Дополнительно необходимы X-Demo-Capability и X-Conversation-Id.

Чтобы включить голос, создайте агента по [инструкции](elevenlabs-setup.md), добавьте ELEVENLABS_AGENT_ID в Vercel Production и выполните Redeploy. API-ключ ElevenLabs необязателен для публичного агента. Реальный звонок не выполнялся и голосовые минуты не расходовались.
