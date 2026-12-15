# URL инструментов салона после деплоя

Production origin: `https://ai-agent-demos-liart.vercel.app`. При переносе замените его на новый публичный HTTPS-origin без завершающего слеша. Метод всех инструментов — **POST**, content type — **application/json**.

```text
https://ai-agent-demos-liart.vercel.app/api/salon/tools/get_services
https://ai-agent-demos-liart.vercel.app/api/salon/tools/get_free_slots
https://ai-agent-demos-liart.vercel.app/api/salon/tools/book
https://ai-agent-demos-liart.vercel.app/api/salon/tools/find_booking
https://ai-agent-demos-liart.vercel.app/api/salon/tools/reschedule
https://ai-agent-demos-liart.vercel.app/api/salon/tools/cancel
https://ai-agent-demos-liart.vercel.app/api/salon/tools/request_callback
```

Каждый tool требует эти заголовки:

| Заголовок | Источник |
| --- | --- |
| `X-Agent-Secret` | Secret reference в ElevenLabs; значение совпадает с `ELEVENLABS_TOOL_SECRET` бэкенда |
| `X-Demo-Capability` | Dynamic variable `secret__demo_capability`, выдаётся нашим `/api/salon/call` |
| `X-Conversation-Id` | System dynamic variable `system__conversation_id` |

JSON-схемы и описания — `agent_configs/tools/*.json`. Они одинаковы для публичного и приватного агента. Секреты не помещать в prompt, JS или репозиторий. Dashboard Preview и прямой публичный звонок без выданного сайтом capability не получают доступ к инструментам.

Необязательный webhook завершения: **POST `https://ai-agent-demos-liart.vercel.app/api/salon/post-call`**, событие `post_call_transcription`. Настраивайте только при наличии `ELEVENLABS_POST_CALL_SECRET`: тогда требуется `ElevenLabs-Signature` (HMAC). Без секрета сервер отклоняет webhook с 503 и журнал показывает «Расшифровки недоступны».

Конфигурация агента: `C:\Users\Ilia\Documents\Codex\ai-agent-demos\agent_configs\salon.json`.
Промпт: `C:\Users\Ilia\Documents\Codex\ai-agent-demos\agent_configs\salon-prompt.md`.
В базовой конфигурации authentication выключена; для приватного режима включите её в кабинете и задайте серверный API key.
