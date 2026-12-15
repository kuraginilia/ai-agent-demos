import { $, el, api } from "./app.js";
import { voiceSessionOptions } from "./voice-connection.js";
let transcriptsAvailable = false;
let initialStatus = true;
export async function refresh() {
  try {
    const data = await api("/api/salon/snapshot"),
      schedule = $("salon-schedule");
    transcriptsAvailable = data.transcripts_available === true;
    if (initialStatus) {
      $("call-status").textContent = data.voice_available
        ? "Демо, звонок до 2 минут."
        : "Голосовая интеграция выключена до настройки агента.";
      initialStatus = false;
    }
    schedule.replaceChildren();
    for (const master of data.masters) {
      const card = el("section", null, "card");
      card.append(el("span", "ДЕМО-ДАННЫЕ", "badge"), el("h3", master.name));
      for (const day of data.schedule.filter(
        (s) => s.master_id === master.id,
      )) {
        card.append(
          el(
            "p",
            new Date(day.date + "T12:00:00").toLocaleDateString("ru-RU", {
              weekday: "short",
              day: "numeric",
              month: "short",
            }),
            "muted",
          ),
          el(
            "span",
            "10:00–18:00 · занято " + day.occupied_minutes + " мин",
            "slot",
          ),
        );
      }
      schedule.append(card);
    }
    const journal = $("salon-bookings");
    journal.replaceChildren();
    if (!data.bookings.length)
      journal.append(el("p", "В вашей демо-сессии пока нет записей.", "muted"));
    for (const b of data.bookings) {
      const service = data.services.find((s) => s.id === b.service),
        master = data.masters.find((m) => m.id === b.master);
      journal.append(
        el(
          "p",
          `${b.date} ${b.time} · ${service?.title || b.service} · ${master?.name || b.master} · ${b.client_name} · ${b.phone} · ${b.status}`,
        ),
      );
    }
    const calls = $("salon-calls");
    calls.replaceChildren();
    if (!transcriptsAvailable)
      calls.append(el("p", "Расшифровки недоступны.", "muted"));
    else if (!data.calls.length)
      calls.append(
        el(
          "p",
          "В вашей сессии ещё нет завершённых звонков. Сохранённый сценарий доступен по кнопке «Пример разговора».",
          "muted",
        ),
      );
    for (const call of transcriptsAvailable ? data.calls : []) {
      const d = el("details");
      d.append(
        el(
          "summary",
          `${call.created_at} · ${call.duration_s} с · личная расшифровка`,
        ),
        el("p", call.privacy_notice, "muted"),
      );
      for (const turn of call.transcript || [])
        d.append(el("p", `${turn.role}: ${turn.message}`, "copy"));
      calls.append(d);
    }
  } catch (e) {
    $("global-status").textContent = e.message;
  }
}
$("salon-refresh").onclick = refresh;
$("salon-example").onclick = async () => {
  try {
    const data = await api("/api/salon/example");
    const box = $("salon-calls");
    box.replaceChildren(el("div", "ПРИМЕР · " + data.message, "example-note"));
    for (const turn of data.transcript) box.append(el("p", turn, "copy"));
  } catch (e) {
    $("global-status").textContent = e.message;
  }
};
let conversation = null,
  timer = null,
  muted = false;
function disconnected() {
  clearInterval(timer);
  timer = null;
  conversation = null;
  $("call-start").disabled = false;
  $("call-end").disabled = true;
  $("call-mute").disabled = true;
  $("call-status").textContent =
    transcriptsAvailable
      ? "Звонок завершён. Расшифровка появится после webhook; нажмите «Обновить»."
      : "Звонок завершён. Расшифровки недоступны.";
  refresh();
}
$("call-start").onclick = async () => {
  $("call-start").disabled = true;
  try {
    $("call-status").textContent = "Проверяю доступность звонка…";
    const body = await api("/api/salon/call", {});
    if (body.is_example) {
      $("call-status").textContent = body.message;
      const box = $("salon-calls");
      box.replaceChildren(
        el("div", "ПРИМЕР · " + body.message, "example-note"),
      );
      for (const t of body.transcript) box.append(el("p", t, "copy"));
      $("call-start").disabled = false;
      return;
    }
    transcriptsAvailable = body.transcripts_available === true;
    $("call-status").textContent =
      "Разрешите микрофон для звонка. Если подключение не удастся, резерв минут сохранится.";
    const { Conversation } = await import(
      "https://esm.sh/@elevenlabs/client@1.42.1?bundle"
    );
    conversation = await Conversation.startSession({
      ...voiceSessionOptions(body),
      onDisconnect: disconnected,
      onError: () => {
        $("call-status").textContent = "Ошибка голосового соединения";
      },
    });
    $("call-end").disabled = false;
    $("call-mute").disabled = false;
    muted = false;
    const started = Date.now();
    timer = setInterval(async () => {
      const seconds = Math.floor((Date.now() - started) / 1000);
      $("call-status").textContent =
        `Разговор · ${seconds} / ${body.max_seconds} с`;
      if (seconds >= body.max_seconds) {
        clearInterval(timer);
        await conversation?.endSession();
      }
    }, 1000);
  } catch (e) {
    $("call-status").textContent = e.message || "Не удалось начать звонок";
    $("call-start").disabled = false;
  }
};
$("call-end").onclick = async () => {
  if (conversation) await conversation.endSession();
};
$("call-mute").onclick = () => {
  if (conversation) {
    muted = !muted;
    conversation.setMicMuted(muted);
    $("call-mute").textContent = muted
      ? "Включить микрофон"
      : "Выключить микрофон";
  }
};
window.addEventListener("pagehide", () => {
  clearInterval(timer);
  conversation?.endSession();
});
refresh();
