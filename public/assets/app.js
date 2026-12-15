export const $ = (id) => document.getElementById(id);
export function el(tag, text, cls) {
  const n = document.createElement(tag);
  if (text != null) n.textContent = text;
  if (cls) n.className = cls;
  return n;
}
export async function api(url, data) {
  const res = await fetch(
    url,
    data === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(data),
        },
  );
  const body = await res.json();
  if (!res.ok && !body.is_example)
    throw new Error(
      body.message || body.detail?.[0]?.msg || "Запрос не выполнен",
    );
  return body;
}
export function exampleNotice(target, body) {
  if (body.is_example) {
    const n = el("div", "ПРИМЕР · " + body.message, "example-note");
    if (body.example_input)
      n.append(el("p", "Пример входа: " + body.example_input));
    target.append(n);
  }
}
const labels = {
  interested: "Есть интерес",
  question: "Вопрос",
  not_now: "Не сейчас",
  rejection: "Отказ",
  auto_reply: "Автоответ",
  unsubscribe: "Отписка",
};
export function renderMail(body) {
  const target = $("mail-result");
  target.replaceChildren();
  exampleNotice(target, body);
  const r = body.result;
  for (const text of [
    labels[r.category],
    r.language.toUpperCase(),
    {
      low: "Низкая срочность",
      normal: "Обычная срочность",
      high: "Высокая срочность",
    }[r.urgency],
  ])
    target.append(el("span", text, "badge"));
  target.append(el("h2", "Краткая суть"), el("p", r.summary));
  if (r.reply_draft) {
    target.append(el("h3", "Черновик ответа"));
    const draft = el("textarea", null, "draft");
    draft.value = r.reply_draft;
    draft.setAttribute("aria-label", "Черновик ответа");
    const copy = el("button", "Копировать", "secondary");
    copy.type = "button";
    copy.onclick = async () => {
      try {
        await navigator.clipboard.writeText(draft.value);
        copy.textContent = "Скопировано";
      } catch {
        $("global-status").textContent =
          "Выделите и скопируйте черновик вручную.";
      }
    };
    target.append(draft, copy);
  } else
    target.append(el("p", "Для этой категории черновик не нужен.", "muted"));
}
let mailIndex = 0;
if ($("mail-example"))
  $("mail-example").onclick = async () => {
    try {
      const data = await api("/api/mail/examples");
      const row = data.examples[mailIndex++ % data.examples.length];
      $("mail-text").value = row.text;
      renderMail({
        is_example: true,
        message: "Сохранённый разбор выбранного письма.",
        example_input: row.text,
        result: row.result,
      });
    } catch (e) {
      $("global-status").textContent = e.message;
    }
  };
if ($("mail-form"))
  $("mail-form").onsubmit = async (e) => {
    e.preventDefault();
    const button = e.submitter;
    button.disabled = true;
    $("global-status").textContent = "Разбираю письмо…";
    try {
      const body = await api("/api/mail/analyze", { text: $("mail-text").value });
      renderMail(body);
      $("global-status").textContent = body.is_example ? "Показан сохранённый пример" : "Готово";
    } catch (err) {
      $("global-status").textContent = err.message;
    } finally {
      button.disabled = false;
    }
  };
for (const a of document.querySelectorAll("nav a"))
  if (a.pathname === location.pathname) a.classList.add("active");
if (document.body.dataset.page === "/niche")
  import("./niche.js").catch(
    () => ($("global-status").textContent = "Не удалось загрузить раздел. Обновите страницу."),
  );
if (document.body.dataset.page === "/salon")
  import("./salon.js").catch(
    () => ($("global-status").textContent = "Не удалось загрузить раздел. Обновите страницу."),
  );
