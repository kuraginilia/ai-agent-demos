"""Generate/import files locally. This module NEVER calls ElevenLabs or publishes an agent."""

import argparse
import json
from dotenv import dotenv_values
from app.config import ROOT
from app.salon import TOOL_MODELS

DESCRIPTIONS = {
    "get_services": "Получить актуальный каталог, цены в копейках, длительности, мастеров, дату и timezone салона.",
    "get_free_slots": "Получить до трёх свободных окон для услуги и даты; master необязателен. Не придумывай окна.",
    "book": "Создать запись только после подтверждения имени, телефона и всех деталей клиентом.",
    "find_booking": "Найти запись по телефону только в текущей браузерной демо-сессии.",
    "reschedule": "Перенести собственную запись после проверки новых окон и явного подтверждения.",
    "cancel": "Отменить собственную запись после явного подтверждения.",
    "request_callback": "Создать демонстрационную заявку на обратный звонок при вопросе вне компетенции.",
}
FIELDS = {
    "service": "ID услуги из get_services",
    "master": "ID мастера из get_services; если не указан, не передавай поле",
    "date": "Абсолютная дата YYYY-MM-DD по Europe/Moscow, из семидневного горизонта",
    "time": "Время HH:MM, кратное 15 минутам, только из get_free_slots",
    "client_name": "Подтверждённое вымышленное имя клиента, до 80 символов",
    "phone": "Подтверждённый вымышленный телефон с кодом страны, от 7 до 15 цифр",
    "booking_id": "ID собственной записи из find_booking",
    "confirmed": "true только после явного согласия клиента на это действие",
    "request_id": "Уникальный ID подтверждённого намерения: латиница, цифры, дефис, подчёркивание. Повтор того же действия использует тот же ID.",
    "reason": "Причина заявки, от 3 до 500 символов",
}


def tool_configs():
    result = {}
    for name, model in TOOL_MODELS.items():
        schema = model.model_json_schema()
        properties = {}
        for field, prop in schema.get("properties", {}).items():
            kind = prop.get("type") or next(
                (p["type"] for p in prop.get("anyOf", []) if p.get("type") != "null"), "string"
            )
            properties[field] = {"type": kind, "description": FIELDS[field]}
        result[name] = {
            "tool_config": {
                "type": "webhook",
                "name": name,
                "description": DESCRIPTIONS[name],
                "response_timeout_secs": 15,
                "execution_mode": "immediate",
                "tool_error_handling_mode": "passthrough",
                "api_schema": {
                    "url": "{{PUBLIC_BASE_URL}}/api/salon/tools/" + name,
                    "method": "POST",
                    "content_type": "application/json",
                    "request_headers": {
                        "X-Agent-Secret": {"secret_id": "{{ELEVENLABS_TOOL_SECRET_ID}}"},
                        "X-Demo-Capability": {"variable_name": "secret__demo_capability"},
                        "X-Conversation-Id": {"variable_name": "system__conversation_id"},
                    },
                    "request_body_schema": {
                        "type": "object",
                        "properties": properties,
                        "required": schema.get("required", []),
                    },
                },
            }
        }
    return result


def agent_template():
    agent = json.loads((ROOT / "agent_configs/salon.json").read_text(encoding="utf-8"))
    agent["conversation_config"]["agent"]["prompt"]["prompt"] = (
        ROOT / "agent_configs/salon-prompt.md"
    ).read_text(encoding="utf-8")
    return agent


def render(values):
    required = ["PUBLIC_BASE_URL", "ELEVENLABS_VOICE_ID", "ELEVENLABS_TOOL_SECRET_ID"]
    if any(not values.get(k) for k in required):
        raise ValueError("Укажите PUBLIC_BASE_URL, ELEVENLABS_VOICE_ID, ELEVENLABS_TOOL_SECRET_ID в .env")
    from urllib.parse import urlsplit

    if urlsplit(values["PUBLIC_BASE_URL"]).scheme != "https":
        raise ValueError("ElevenLabs webhooks требуют публичный HTTPS URL")
    values = {
        **values,
        "PUBLIC_BASE_URL": values["PUBLIC_BASE_URL"].rstrip("/"),
        "PUBLIC_HOSTNAME": urlsplit(values["PUBLIC_BASE_URL"]).netloc,
    }

    def replace(obj):
        if isinstance(obj, dict):
            return {k: replace(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [replace(v) for v in obj]
        if isinstance(obj, str):
            for key in [*required, "PUBLIC_HOSTNAME"]:
                obj = obj.replace("{{" + key + "}}", values[key])
        return obj

    agent = replace(agent_template())
    agent["platform_settings"]["auth"]["enable_auth"] = bool(values.get("ELEVENLABS_API_KEY"))
    prompt = agent["conversation_config"]["agent"]["prompt"]
    prompt["llm"] = values.get("ELEVENLABS_LLM") or "gpt-5-nano"
    prompt["tool_ids"] = [
        v.strip() for v in (values.get("ELEVENLABS_TOOL_IDS") or "").split(",") if v.strip()
    ]
    return agent, replace(tool_configs())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--templates", action="store_true", help="Write portable tool templates without .env or network"
    )
    args = parser.parse_args()
    if args.templates:
        target = ROOT / "agent_configs/tools"
        target.mkdir(parents=True, exist_ok=True)
        for name, config in tool_configs().items():
            (target / f"{name}.json").write_text(
                json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
    else:
        agent, tools = render(dict(dotenv_values(ROOT / ".env")))
        target = ROOT / "work/agent-import"
        target.mkdir(parents=True, exist_ok=True)
        (target / "agent.json").write_text(
            json.dumps(agent, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        for name, config in tools.items():
            (target / f"{name}.json").write_text(
                json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
    print(f"Файлы подготовлены: {target}. Сетевых запросов и публикации не было.")


if __name__ == "__main__":
    main()
