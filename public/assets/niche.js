import { $, el, api, exampleNotice } from "./app.js";
export function render(body) {
  const target = $("niche-result");
  target.replaceChildren();
  exampleNotice(target, body);
  const r = body.result;
  const intro = el("div", null, "card");
  intro.append(
    el("span", r.country, "badge"),
    el("h2", r.conclusion),
    el("p", "Проверено: " + r.checked_at, "muted"),
    el("p", r.limitations, "muted"),
  );
  target.append(intro);
  if (body.usage) {
    intro.append(el("p", `Завершённых поисковых вызовов: ${body.usage.search_calls}. Завершённых вызовов инструмента: ${body.usage.tool_calls}. Попыток: ${body.usage.tool_attempts ?? body.usage.tool_calls}.`, "muted"));
    if (body.usage.unconfirmed_tool_calls) intro.append(el("p", `Без подтверждённого завершения: ${body.usage.unconfirmed_tool_calls}. Стоимость этих попыток неизвестна.`, "muted"));
    if (body.usage.tool_limit_exceeded) intro.append(el("p", "Провайдер сообщил больше завершённых вызовов, чем запрошено. Дополнительный поиск приложением не выполнялся.", "notice"));
  }
  if (body.diagnostics) {
    const d = body.diagnostics;
    const details = el("details");
    details.append(el("summary", `Проверка результата: получено ${d.candidate_count}, показано ${d.kept_count}, без ссылки ${d.dropped_count}`));
    for (const row of d.barriers) {
      details.append(el("p", `${row.title}: ${row.kept ? "показан" : "отброшен"}. ${row.reason}${row.page_reason ? ": " + row.page_reason : ""}`, "muted"));
    }
    intro.append(details);
  }
  for (const b of r.barriers) {
    const card = el("article", null, "card");
    card.append(
      el("span", "Сложность " + b.difficulty + " / 5", "badge"),
      el("h2", b.title),
      el("p", "Кто требует: " + b.required_by),
      el("p", b.action),
      el("p", "Применимость: " + b.applicability),
      el(b.evidence_verified === false ? "p" : "blockquote", b.evidence_excerpt, "copy"),
    );
    if (b.source_warning) card.append(el("p", b.source_warning, "notice"));
    if (b.evidence_verified === false) card.append(el("p", "Фрагмент из поискового ответа; сверка с первоисточником не подтверждена.", "muted"));
    const a = el("a", b.source_title, "source");
    try {
      const u = new URL(b.source_url);
      if (u.protocol === "https:") {
        a.href = u.href;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
      }
    } catch {}
    card.append(a, el("h3", "Идея услуги"), el("p", b.service_idea));
    target.append(card);
  }
  if (body.search_attribution_html) {
    const frame = el("iframe");
    frame.title = "Google Search attribution";
    frame.setAttribute(
      "sandbox",
      "allow-popups allow-popups-to-escape-sandbox",
    );
    frame.referrerPolicy = "no-referrer";
    frame.style.width = "100%";
    frame.srcdoc = body.search_attribution_html;
    target.append(frame);
  }
}
$("niche-example").onclick = async () => {
  try {
    render(await api("/api/niche/example"));
    $("niche-stage").textContent = "Сохранённый пример · кафе в Англии";
  } catch (e) {
    $("global-status").textContent = e.message;
  }
};
$("niche-form").onsubmit = async (e) => {
  e.preventDefault();
  const button = e.submitter;
  button.disabled = true;
  $("niche-stage").textContent = "Отправляю запрос…";
  try {
    const response = await fetch("/api/niche/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        idea: $("idea").value,
        country: $("country").value,
      }),
    });
    if (!response.headers.get("content-type")?.includes("ndjson")) {
      const b = await response.json();
      if (b.result) {
        render(b);
        $("niche-stage").textContent = "Показан пример";
      } else
        throw new Error(
          b.detail?.[0]?.msg || b.message || "Запрос не выполнен",
        );
      return;
    }
    const reader = response.body.getReader(),
      decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      const lines = buffer.split("\n");
      buffer = lines.pop();
      for (const line of lines) {
        if (!line.trim()) continue;
        const item = JSON.parse(line);
        if (item.type === "stage") $("niche-stage").textContent = item.data;
        else if (item.type === "result") render(item.data);
      }
      if (done) break;
    }
  } catch (err) {
    $("niche-stage").textContent = err.message;
  } finally {
    button.disabled = false;
  }
};
