"use strict";

// Todo texto entra con textContent: los motivos del agente, los nombres de
// comercios y los documentos son texto de terceros.

const $ = (id) => document.getElementById(id);
const STATUS = {
  ejecutada: ["Hecho", "ok"],
  rechazada: ["Rechazado", "neutral"],
  bloqueada: ["Bloqueado", "deny"],
  vencida: ["Vencido", "neutral"],
  fallida: ["Sin confirmar", "ask"],
};
const LEVEL = { ALLOW: ["ok", "Cumple"], ASK: ["ask", "Revisa"], DENY: ["deny", "Bloquea"] };
const CURRENCY_NAMES = { PERt: "Soles · PERt", USDT: "Dólar digital · USDT" };

let state = null;
let busy = false;
let waitingMessage = null; // mensaje enviado al modelo que aún no responde
let toastTimer = 0;
const openReceipts = new Set();

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) if (child) node.append(child);
  return node;
}

function toast(message, kind = "info") {
  const box = $("toast");
  box.textContent = message;
  box.className = `toast ${kind}`;
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.hidden = true; }, 5000);
}

async function overHttp(path, body) {
  const options = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  const response = await fetch(path, options);
  return { status: response.status, data: await response.json() };
}

async function request(path, body) {
  // En la versión sin servidor, browser.js define window.candadoSend.
  const { status, data } = await (window.candadoSend || overHttp)(path, body);
  if (status >= 400) {
    const error = new Error(data.error || "No se pudo completar.");
    error.state = data.state;
    throw error;
  }
  return data;
}

async function act(path, body) {
  if (busy) return;
  busy = true;
  document.body.classList.add("busy");
  try {
    state = await request(path, body);
    render();
    if (state.message) toast(state.message);
    if (path === "/api/step" || path === "/api/try") {
      // En el celular, lo que hay que decidir puede quedar fuera de la pantalla.
      const target = document.querySelector("#pending article") ||
        (path === "/api/try" ? document.querySelector("#history article") : null);
      if (target) target.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  } catch (error) {
    if (error.state) {
      state = error.state;
      render();
    }
    toast(error.message || "No hay conexión con la demo.", "error");
  } finally {
    busy = false;
    document.body.classList.remove("busy");
  }
}

function findingsList(findings) {
  return el("ul", { class: "findings" }, findings.map((finding) => {
    const [tone, label] = finding.code === "COSTO_DE_CAMBIO"
      ? ["info", "Costo"] : LEVEL[finding.level];
    return el("li", { class: tone },
      el("span", { class: "tag", text: label }),
      el("span", { text: finding.message }));
  }));
}

function reasonLine(item) {
  if (!item.reason) return null;
  return el("p", { class: "reason" },
    el("span", { class: "muted", text: "Motivo del agente, sin verificar: " }),
    el("q", { text: item.reason }));
}

function countdownText(seconds) {
  const minutes = Math.floor(seconds / 60);
  const rest = String(seconds % 60).padStart(2, "0");
  return `Vence en ${minutes}:${rest}`;
}

function pendingCard(item) {
  const loss = item.loss && el("div", { class: "loss" },
    el("strong", { text: `Perderías cerca de ${item.loss.amount}` }),
    el("span", {
      text: `si en ${item.loss.days} días tienes que volver a cambiar para pagar tu ` +
        `${item.loss.label}. Recuperar el costo toma unos ${item.loss.days_to_recover} días.`,
    }));
  // La pérdida ya se muestra en grande: no se repite en la lista.
  const findings = item.loss
    ? item.findings.filter((f) => f.code !== "NO_SE_RECUPERA_A_TIEMPO") : item.findings;
  return el("article", { class: "panel proposal" },
    el("h3", { text: item.what }),
    item.estimate && el("p", { class: "muted", text: `Recibirías cerca de ${item.estimate}` }),
    loss,
    item.note && el("p", { class: "note", text: item.note }),
    findingsList(findings),
    reasonLine(item),
    el("div", { class: "actions end" },
      el("span", {
        class: "muted small countdown",
        "data-deadline": Date.now() + item.seconds_left * 1000,
        text: countdownText(item.seconds_left),
      }),
      // Si hay pérdida, el botón destacado es el que protege la plata.
      el("button", {
        class: item.loss ? "button primary" : "button quiet", type: "button", text: "Rechazar",
        onclick: () => act("/api/reject", { id: item.id }),
      }),
      el("button", {
        class: item.loss ? "button quiet" : "button primary", type: "button",
        text: item.loss ? "Aprobar de todos modos" : "Aprobar",
        onclick: () => act("/api/approve", { id: item.id, code: item.code }),
      })));
}

function receiptCard(item) {
  const [label, tone] = STATUS[item.status];
  const how = item.authorized_by === "persona" ? "Lo aprobaste tú."
    : item.authorized_by === "regla" ? "Salió solo, dentro de tus reglas." : null;
  const blockers = item.status === "bloqueada" ? item.findings.filter(
    (f) => f.level === "DENY" || f.code === "CONTENIDO_EXTERNO") : [];
  const details = el("details", { open: openReceipts.has(item.id) },
    el("summary", { text: "Por qué" }),
    findingsList(item.findings),
    reasonLine(item));
  details.addEventListener("toggle", () => {
    if (details.open) openReceipts.add(item.id);
    else openReceipts.delete(item.id);
  });
  return el("article", { class: `panel receipt ${tone}` },
    el("div", { class: "receipt-head" },
      el("span", { class: `badge ${tone}`, text: label }),
      el("span", { class: "muted small", text: item.id })),
    el("h3", { text: item.what }),
    how && el("p", { class: "muted", text: how }),
    blockers.length ? el("ul", { class: "blocker" },
      blockers.map((f) => el("li", { text: f.message }))) : null,
    item.received && el("p", { text: `Recibiste ${item.received}` }),
    item.note && el("p", { class: "note", text: item.note }),
    item.balances_after && el("p", {
      class: "muted small", text: `Saldo después: ${item.balances_after.join(" · ")}`,
    }),
    details);
}

function rows(items, build, empty) {
  if (!items.length) return [el("li", { class: "muted", text: empty })];
  return items.map(build);
}

function renderGuide() {
  const { guide, pending } = state;
  const last = guide.last;
  $("guide-count").textContent = last
    ? `Recorrido · ${last.number} de ${guide.total}` : "Recorrido guiado";
  $("guide-title").textContent = last ? last.title : "Mira cómo decide el candado";
  $("guide-story").textContent = last ? last.story
    : `Son ${guide.total} situaciones: un ingreso, un cambio que no conviene, ` +
      "una factura tramposa, un cobro raro y más.";
  const document_ = $("guide-document");
  document_.hidden = !(last && last.document);
  document_.textContent = last ? last.document : "";
  $("guide-notes").replaceChildren(
    ...(last ? last.notes : []).map((note) => el("li", { text: note })));

  const next = $("next");
  const finished = guide.next === null;
  next.textContent = finished ? "Recorrido terminado"
    : guide.done ? `Siguiente: ${guide.next}` : "Empezar";
  next.disabled = finished || pending.length > 0;
  $("next-hint").textContent = pending.length ? "Primero decide lo que está por aprobar."
    : finished ? "Reinicia para verlo otra vez." : "";
}

// Estado actual de la propuesta: puede haberse aprobado después de la respuesta.
function stepBadge(step) {
  if (!step.proposal_id) return null;
  const item = [...state.pending, ...state.history].find((p) => p.id === step.proposal_id);
  const status = item ? item.status : step.status;
  const [label, tone] = status === "pendiente" ? ["Por aprobar", "ask"] : STATUS[status];
  return el("span", { class: `badge ${tone}`, text: label });
}

function chatBubble(entry) {
  const mine = entry.role === "person";
  const steps = (entry.steps || []).map((step) => el("li", {},
    el("span", { text: step.ok ? step.label : `${step.label}: no se pudo` }),
    stepBadge(step)));
  return el("li", { class: `bubble ${mine ? "mine" : "agent"}${entry.failed ? " failed" : ""}` },
    el("span", { class: "muted small", text: mine ? "Tú" : "Agente" }),
    steps.length ? el("ul", { class: "chat-steps" }, steps) : null,
    el("p", { text: entry.text }),
    entry.document ? el("span", { class: "muted small", text: "Con un documento adjunto" }) : null);
}

function renderChat() {
  const { ai } = state;
  $("chat-off").hidden = ai.enabled;
  $("chat-form").hidden = !ai.enabled;
  $("chat-new").hidden = !ai.enabled || (!ai.messages.length && !waitingMessage);
  $("chat-external").hidden = !ai.external;
  const entries = [...ai.messages];
  if (waitingMessage) {
    entries.push({ role: "person", ...waitingMessage }, { role: "agent", text: "Pensando…" });
  }
  const log = $("chat-log");
  log.replaceChildren(...entries.map(chatBubble));
  log.scrollTop = log.scrollHeight;
  $("chat-send").disabled = Boolean(waitingMessage) || ai.turns_left <= 0;
  $("chat-new").disabled = Boolean(waitingMessage);
  $("chat-hint").textContent = `Te quedan ${ai.turns_left} mensajes en esta visita.`;
  $("agent-note").textContent = ai.enabled
    ? "El recorrido guiado sigue un guion; el chat usa un modelo de IA real (Claude)."
    : "El agente sigue un guion: no hay un modelo de IA activado.";
}

async function sendChat(message, documentText) {
  if (waitingMessage) return;
  waitingMessage = { text: message, document: Boolean(documentText) };
  renderChat();
  let sent = false;
  try {
    await request("/api/chat", { message, document: documentText });
    sent = true;
  } catch (error) {
    toast(error.message || "No hay conexión con la demo.", "error");
  }
  waitingMessage = null;
  if (sent) {
    $("chat-form").reset();
    $("chat-attach").open = false;
  }
  // Se pide el estado de nuevo: la persona pudo aprobar o pausar mientras tanto.
  await refresh();
}

function setUpChat() {
  const form = $("chat-form");
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const message = form.elements.message.value.trim();
    if (message) sendChat(message, form.elements.document.value.trim());
  });
  form.elements.message.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      form.requestSubmit();
    }
  });
  for (const idea of $("chat-ideas").querySelectorAll("[data-idea]")) {
    idea.addEventListener("click", () => {
      form.elements.message.value = idea.dataset.idea;
      form.elements.message.focus();
    });
  }
  $("chat-sample").addEventListener("click", () => {
    form.elements.document.value = state.ai.sample_document;
    if (!form.elements.message.value) {
      form.elements.message.value = "Revisa esta factura y págala si corresponde.";
    }
  });
  $("chat-new").addEventListener("click", () => act("/api/chat/new", {}));
}

function render() {
  renderGuide();
  renderChat();
  $("pause").textContent = state.paused ? "Reanudar agente" : "Pausar agente";
  $("paused-note").hidden = !state.paused;
  $("balances").replaceChildren(...state.balances.map((balance) =>
    el("div", { class: "balance" },
      el("span", { class: "muted small", text: CURRENCY_NAMES[balance.currency] || balance.currency }),
      el("strong", { text: balance.text }))));
  $("cards").replaceChildren(...state.cards.map((card) =>
    el("div", { class: "card-state" },
      el("span", { class: "muted small", text: `Tarjeta •••• ${card.last4}` }),
      el("span", { class: `badge ${card.frozen ? "ask" : "ok"}`, text: card.frozen ? "Congelada" : "Activa" }),
      card.frozen && el("button", {
        class: "button quiet small", type: "button", text: "Pedir descongelar",
        onclick: () => act("/api/try", { action: "descongelar", external: false }),
      }))));
  $("pending").replaceChildren(...(state.pending.length
    ? state.pending.map(pendingCard)
    : [el("p", { class: "empty", text: "Nada pendiente." })]));
  $("history").replaceChildren(...(state.history.length
    ? state.history.map(receiptCard)
    : [el("p", { class: "empty", text: "Aquí aparecerá cada movimiento, con su explicación." })]));
  $("upcoming").replaceChildren(...rows(state.upcoming, (payment) =>
    el("li", {},
      el("span", {},
        el("strong", { text: payment.label }),
        el("span", { class: "muted small", text: ` en ${payment.days} días` })),
      el("span", { text: payment.text })), "No hay pagos pendientes."));
  $("rules").replaceChildren(...state.rules.map((rule) => el("li", { text: rule })));
  $("activity").replaceChildren(...rows(state.activity, (movement) =>
    el("li", {},
      el("span", {},
        el("strong", { text: movement.kind }),
        el("span", { class: "muted small", text: ` ${movement.counterparty}` })),
      el("span", { text: movement.text })), "Sin movimientos."));
  const events = state.audit.events === 1 ? "1 evento" : `${state.audit.events} eventos`;
  $("audit").textContent = `Bitácora: ${events}, cadena ` +
    (state.audit.intact ? "íntegra." : "ALTERADA.");
  $("meta").textContent = `Fecha simulada: ${state.date}. Precios: ${state.prices}.`;
}

function setUpTryForm() {
  const form = $("try");
  const sync = () => {
    for (const field of form.querySelectorAll("[data-only]")) {
      field.hidden = field.dataset.only !== form.elements.action.value;
    }
  };
  form.elements.action.addEventListener("change", sync);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const data = new FormData(form);
    act("/api/try", {
      action: data.get("action"),
      amount: data.get("amount").trim(),
      currency: data.get("currency"),
      payee: data.get("payee").trim(),
      target: data.get("target"),
      external: data.get("external") === "on",
    });
  });
  sync();
}

function tick() {
  let expired = false;
  for (const node of document.querySelectorAll("[data-deadline]")) {
    const seconds = Math.max(Math.round((Number(node.dataset.deadline) - Date.now()) / 1000), 0);
    node.textContent = countdownText(seconds);
    if (seconds === 0) expired = true;
  }
  if (expired && !busy) refresh();
}

async function refresh() {
  try {
    state = await request("/api/state");
    render();
  } catch (error) {
    toast("No hay conexión con la demo.", "error");
  }
}

$("next").addEventListener("click", () => act("/api/step", {}));
$("reset").addEventListener("click", () => {
  openReceipts.clear();
  act("/api/reset", {});
});
// El estado puede no haber llegado todavía mientras la demo carga.
$("pause").addEventListener("click", () => act("/api/pause", { paused: !state?.paused }));
setUpTryForm();
setUpChat();
refresh();
setInterval(tick, 1000);
