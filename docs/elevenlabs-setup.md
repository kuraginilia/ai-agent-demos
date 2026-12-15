# ElevenLabs: кабинет и первый звонок

Публичная документация/OpenAPI проверена 15.12.2026. В вашем аккаунте агент не создавался. Названия вкладок могут незначительно отличаться.

Основной сценарий теперь **публичный агент без авторизации**: для браузерного звонка достаточно `ELEVENLABS_AGENT_ID`, а `ELEVENLABS_API_KEY` оставьте пустым. Серверные инструменты всё равно требуют отдельный секрет заголовка. Приватный режим выбирается автоматически, если заполнен API key. Post-call журнал необязателен: без HMAC-секрета его приём отключён, на странице написано «Расшифровки недоступны».

## Аккаунт, голос, LLM

1. Войдите в **Agents Platform / ElevenAgents**. В **Subscription / Billing** убедитесь, что выбран **Free**, без карты/usage-based billing. Тариф — [15 минут](https://elevenlabs.io/pricing/agents). Не выбирайте платную подписку ради демо.
2. Для публичного режима **не создавайте API key**: оставьте `ELEVENLABS_API_KEY` пустым. Для приватного режима по желанию: **Developers → API Keys → Create API Key**, минимальные права на signed conversation URL; ключ — только `.env` → `ELEVENLABS_API_KEY`.
3. Посмотрите credits/minutes и дату следующего обновления квоты. В `.env` → `ELEVENLABS_BUDGET_PERIOD` запишите идентификатор текущего подтверждённого периода, например дату начала `YYYY-MM-DD`. Менять его только после реального обновления квоты, не для обхода лимита. `SALON_MONTHLY_SECONDS_CAP` — максимум 600 с учётом уже потраченных минут.
4. **Agents → Create agent → Blank agent**. Название: «Луна — портфельный AI-администратор».
5. **Agent / System prompt**: вставьте `agent_configs/salon-prompt.md`. **First message** возьмите из `agent_configs/salon.json`: AI, вымышленный салон, контакты и две минуты.
6. **Language → Russian / ru**. В редакторе prompt выберите **Timezone → Europe/Moscow**.
7. **Voice**: выберите доступный на Free женский голос с хорошим русским, прослушайте. Voice ID → `.env` → `ELEVENLABS_VOICE_ID`. В файле placeholder, выдуманного ID нет. TTS-кандидат — `eleven_flash_v2_5`; подтвердите доступность/качество в кабинете.
8. **LLM**: кандидат `GPT-5 Nano` (`gpt-5-nano`). Откройте **Detailed costs**, сравните с GPT-4.1 Nano и Gemini 3.1 Flash Lite. Выберите минимальную доступную ставку, если модель проходит RU/tool calling. ID → `ELEVENLABS_LLM`, обновите агент. Абсолютно самый дешёвый LLM нельзя честно выбрать без ставок вашего аккаунта.
9. Temperature **0.1**, max tokens **500**, **parallel tool calls выключить**, **backup LLM / cascading отключить** — без перехода на дорогую модель.
10. **Advanced → Call limits / Max conversation duration → 120 seconds**. Предупреждение за 15 секунд, если доступно. **Concurrency → 1**, **Daily limit → 2**, **Bursting выключить**.
11. **Security / Authentication**: для публичного режима **Enable authentication выключить** (`enable_auth=false`), для приватного — включить. В allowlist добавьте фактический hostname, например `example.com` или `localhost:8017`, без схемы и пути; **Require origin header** включите. Client overrides для duration/prompt/LLM/voice/tools оставьте выключенными. Публичный Agent ID позволяет звонить в обход сайта, поэтому лимиты 120 секунд/concurrency/daily limit должны быть настроены и в ElevenLabs.
12. **Privacy**: запись аудио выключить, retention 1 день, delete transcript/PII и delete audio включить, если доступны на Free. Если интерфейс просит апгрейд, не оплачивайте — отметьте ограничение для проверки. Agent ID → `ELEVENLABS_AGENT_ID`.

## Наш API и семь инструментов

ElevenLabs не видит ваш `localhost`. Для живой локальной проверки нужен временный публичный HTTPS-туннель к порту 8017 либо будущий deployment. Сейчас ничего не публиковалось. Если используете туннель, открывайте `/salon` через его HTTPS-адрес, чтобы cookie/origin/allowlist совпадали. Для примеров туннель не нужен.

1. Запишите HTTPS-origin без завершающего слеша в `PUBLIC_BASE_URL`; в allowlist — его hostname без схемы и пути. После смены туннеля обновлять все URLs. Полный список семи URL: [salon-tool-urls.md](salon-tool-urls.md).
2. Сгенерируйте секрет локально: `.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"`. Не присылайте его в чат. Значение → `.env` → `ELEVENLABS_TOOL_SECRET`.
3. **Settings / Secrets → Add secret**: сохраните это же значение, например под названием `salon-tool-secret`. **Secret ID**, а не секрет → `ELEVENLABS_TOOL_SECRET_ID`.
4. Через **Tools → Add tool → Server / Webhook** создайте `get_services`, `get_free_slots`, `book`, `find_booking`, `reschedule`, `cancel`, `request_callback`.
5. Для каждого: **POST**, content type **application/json**, URL `PUBLIC_BASE_URL/api/salon/tools/ИМЯ`, timeout **15 seconds**. Description и параметры — из `agent_configs/tools/ИМЯ.json`.
6. В Headers настройте:

| Header | Источник |
| --- | --- |
| `X-Agent-Secret` | Secret reference на `salon-tool-secret` |
| `X-Demo-Capability` | Dynamic variable `secret__demo_capability` |
| `X-Conversation-Id` | System dynamic variable `system__conversation_id` |

Используйте типы **Secret / Dynamic variable**, а не literal-строки. В API JSON: `{"secret_id":"…"}` и `{"variable_name":"…"}`. `secret__` не отправляется LLM; браузер передаёт выпущенный нашим сервером capability при начале разговора. Не заменяйте его user_id или телефоном.

7. **Body parameters**: перенесите properties и required из `api_schema.request_body_schema` файла инструмента. Date — YYYY-MM-DD, time — HH:MM. `confirmed` — boolean; `request_id` — служебный ID намерения, его создаёт агент, пользователь не вводит. В book master обязателен, в get_free_slots — нет.
8. Сохраните tools. **Agent → Tools → Add existing tool**: прикрепите все семь. Tool IDs через запятую → `ELEVENLABS_TOOL_IDS`.
9. Dashboard Preview без capability будет отклонён сервером — ожидаемо. Полный безопасный тест — с нашей страницы `/salon`.

## Воспроизведение из файлов

`agent_configs/salon.json` — публичный шаблон create-agent payload; `@file:salon-prompt.md` и `{{…}}` заполняются локально, это не синтаксис прямого API-импорта. `PUBLIC_HOSTNAME` генератор вычисляет из `PUBLIC_BASE_URL`; вручную подставьте туда hostname домена. После заполнения URL, VOICE_ID, TOOL_SECRET_ID:

```powershell
.\.venv\Scripts\python.exe -m scripts.agent_config
```

Команда только создаёт `work/agent-import/agent.json` и семь tool JSON. **HTTP-запросов и публикации нет**. Без API key в `.env` создаётся public payload; при наличии key — private payload с `enable_auth=true`. Ключ в файлы не копируется. В tool-файлах ссылки на secret ID, а не API-ключ/сам секрет. Если TOOL_IDS ещё нет, сначала создать tools, заполнить ID и повторить генерацию.

Если кабинет предлагает JSON editor/import, вставьте payload; для tools — содержимое `tool_config`. Иначе выставьте поля вручную. Для дальнейшей автоматизации официальные endpoints: `POST /v1/convai/tools` и `POST /v1/convai/agents/create`, либо PATCH существующих объектов. Не делайте повторный create поверх существующего агента: сначала получите/сохраните ID. Генератор намеренно не содержит apply.

Экспортируйте настроенного агента/tools через API/CLI, сверяйте prompt, voice_id, LLM, IDs, auth, duration, headers и privacy. Payloads проверены по публичной OpenAPI; доступность настроек в вашем Free-аккаунте ещё не проверена.

## Webhook завершения

Этот раздел необязателен. Если журнал расшифровок не нужен, оставьте `ELEVENLABS_POST_CALL_SECRET` пустым и не создавайте post-call webhook. Звонки и server tools работают без него; endpoint отвечает 503 и ничего не сохраняет. Если секрет задан — подпись обязательна в обоих режимах, unsigned webhook не принимается.

1. **Agents Platform → Settings → Webhooks / Post-call webhooks → Add webhook**.
2. URL: `PUBLIC_BASE_URL/api/salon/post-call`.
3. **Authentication → HMAC**. Показанный signing secret → `.env` → `ELEVENLABS_POST_CALL_SECRET`. Это отдельный секрет, не tool secret и не API key.
4. Events: **Transcription / post_call_transcription**. **Send audio data выключить**.
5. **Agent → Settings → Post-call webhooks**: выбрать этот webhook, если workspace default не применяется.
6. Сервер проверяет подпись `ElevenLabs-Signature`, timestamp с допуском 5 минут, agent_id, capability, conversation_id и повторы. Нужен `conversation_initiation_client_data.dynamic_variables.secret__demo_capability`; документация подтверждает исходные secret variables в post-call webhook.
7. Сохраните настройки, перезапустите FastAPI, проверьте `/health` по HTTPS URL.

## Включение и первый звонок

Сохраните Agent ID в `ELEVENLABS_AGENT_ID`; для публичного звонка этого достаточно, `ELEVENLABS_API_KEY` оставьте пустым. Пустой `LIVE_VOICE_ENABLED` — автоматический режим, явное `false` выключает звонки. `VOICE_SAFETY_VERIFIED` больше не блокирует соединение. По желанию укажите период квоты и бюджет до 600 секунд; без периода используется фиксированный `demo`. Перезапустите сервер. Для приватного режима дополнительно задайте key и включите authentication у агента.

Короткий звонок: каталог → свободное окно завтра → запись с вымышленными контактами. Проверьте запись и маску телефона. Перенос/отмену — в том же браузере. Попытки ограничены 1/IP/час и глобальным временем жизни URL; не ослабляйте публичные лимиты ради многократных тестов. Серверные сценарии можно повторять моками.

Один отдельный звонок для проверки 120 секунд, заранее учтя его в квоте. При настроенном post-call webhook сервер учтёт превышение 120 и заморозит новые звонки; без webhook он не получает фактическую длительность, поэтому платформенный предел обязателен. При наличии webhook расшифровка появится в собственной сессии — нажмите «Обновить». Без секрета — «Расшифровки недоступны». Фиктивной расшифровки вместо живой не создаётся.

Backend не может сам сделать сторонний signed URL одноразовым; до подтверждения поведения токенов живой режим только под вашим контролем. Из кабинета можно потратить минуты в обход нашего бюджета — учитывайте вручную. Перед публичным портфолио проверьте условия Free/коммерческой лицензии; оплату автоматически не подключать.

## Телефон позже

Twilio: купить/подключить номер, **Phone Numbers → Import from Twilio**, SID/Auth Token в secret storage, назначить агента. SIP: trunk у оператора → **Phone Numbers → SIP trunking**, маршрут/авторизация, назначить агента. Номер и оператор не входят в бесплатный браузерный сценарий.

Официальные инструкции: [webhook tools](https://elevenlabs.io/docs/eleven-agents/customization/tools/webhook-tools), [dynamic variables](https://elevenlabs.io/docs/eleven-agents/customization/personalization/dynamic-variables), [post-call](https://elevenlabs.io/docs/eleven-agents/workflows/post-call-webhooks), [JS SDK](https://elevenlabs.io/docs/eleven-agents/libraries/java-script).
