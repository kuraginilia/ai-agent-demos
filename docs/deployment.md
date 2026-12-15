# Публикация: GitHub, Vercel Hobby, Neon Free

## Vercel

1. Войдите в Vercel, выберите личный Hobby workspace. Add New → Project → Import Git Repository → `kuraginilia/ai-agent-demos`.
2. Framework: FastAPI, Root Directory: корень репозитория. Точка входа `main:app` задана в pyproject.toml; `main.py` имеет maxDuration=120 в vercel.json. Python 3.13 задан в .python-version. Статика находится в public/assets и раздаётся CDN.
3. Environment Variables, Production: импортируйте локальный **игнорируемый** `.env.production.local`. Он содержит серверные API-ключи и новые независимые ELEVENLABS_TOOL_SECRET/RATE_LIMIT_HASH_SECRET. Значения не публикуются и не копируются в JS. NICHE_DEBUG_AUDIT=false; APP_ENV=production. Не используйте production-секреты в Preview.
4. Подключите Neon Free из Storage → Create Database → Neon → Free, регион Frankfurt рядом с fra1. Если потребуется аккаунт, принятие условий или подтверждение — владелец выполняет этот шаг сам. Карту и платный тариф не подключать. Выберите именно этот проект и Production; не переиспользуйте базу другого проекта.
5. Проверьте появление DATABASE_URL с pooled Neon URL (TLS/sslmode=require). Не публикуйте его. При нескольких Neon переменных используйте pooled URL для runtime; прямой URL допустим для отдельного запуска миграций.
6. Deploy / Redeploy. Build-команда `python -m scripts.migrate` применяет Alembic upgrade head. Без настроенного Postgres production-сборка останавливается; SQLite в production не подставлять. На первом импорте сборка может остановиться до подключения Storage — после подключения выполните Redeploy.
7. После получения фактического HTTPS-домена задайте PUBLIC_BASE_URL этим origin и Redeploy. Существующий проект «Складно» не менять.

Официальные инструкции: [FastAPI](https://vercel.com/docs/frameworks/backend/fastapi), [лимиты функций](https://vercel.com/docs/functions/limitations), [Neon Marketplace](https://neon.com/docs/guides/vercel-managed-integration). На Hobby с Fluid Compute максимум функции — 300 секунд; здесь установлен меньший предел 120 секунд. Это не гарантия наличия ресурсов аккаунта.

## Миграции и перенос

Миграция 0001 создаёт схему, не удаляет пользовательские данные при upgrade. Не запускайте downgrade в production. При переносе на Ubuntu используйте тот же DATABASE_URL и `python -m scripts.migrate`; Vercel API не требуется.

Внешний разовый запуск миграций на Windows:

```powershell
# DATABASE_URL должен быть задан безопасно в окружении или локальном .env, не в командной строке.
.\.venv\Scripts\python.exe -m scripts.migrate
```

На Vercel не требуется диск для рабочих данных, логов или фонового сброса: SQLStorage использует Postgres, демо-каталог салона обновляется лениво при обращении в новые сутки. Локальные сырые API-журналы не входят в git/деплой, production-журналирование сырых ответов выключено.

## Проверки после deploy

- `/` и статические assets: HTTP 200, светлая тема, ссылки работают.
- `/mail`: одна живая отправка синтетического письма, не сохранённый пример.
- `/niche`: открыть страницу и кнопку «Пример»; не отправлять платный анализ.
- `/salon`: страница и расписание, 3 мастера и ближайшие дни. Без Agent ID живой звонок недоступен.
- Лимиты: проверить отклонение без секрета salon tool (401/403) и сохранённый пример на превышение demo cap. Для проверки лимитов не создавать дополнительные платные анализы: использовать исчерпанный лимит либо отдельный тестовый backend с моками.
- Страницы и ошибки не должны содержать API-ключи, DATABASE_URL, tool secret или stack trace.

Точные семь путей инструментов и заголовки: [salon-tool-urls.md](salon-tool-urls.md). Основной секретный заголовок — X-Agent-Secret; значение ELEVENLABS_TOOL_SECRET находится только в локальном `.env.production.local` и переменной Production Vercel после импорта. Дополнительно обязательны X-Demo-Capability и X-Conversation-Id.
