"use strict";

// Todo texto entra con textContent: los motivos del agente, los nombres de
// comercios y los documentos son texto de terceros.

const $ = (id) => document.getElementById(id);
const STATUS = {
  ejecutada: ["Hecho", "ok", "check"],
  rechazada: ["Rechazado", "neutral", "cross"],
  bloqueada: ["Bloqueado", "deny", "lock"],
  vencida: ["Vencido", "neutral", "clock"],
  fallida: ["Sin confirmar", "ask", "clock"],
};
const LEVEL = { ALLOW: ["ok", "Cumple"], ASK: ["ask", "Revisa"], DENY: ["deny", "Bloquea"] };
const CURRENCY_NAMES = { PERt: "Soles · PERt", USDT: "Dólar digital · USDT" };
const SERIES = ["s1", "s2", "s3", "s4"];
const SLIDERS = {
  automatico_hasta: "money", limite_automatico_24h: "money", presupuesto_30_dias: "money",
  maximo_por_operacion: "money", reserva_usdt: "usdt", ahorro_pct_ingreso: "pct",
};
const SWITCHES = ["ahorro_automatico", "congelar_tarjeta_automatico"];
const CHOICES = ["destinatario_nuevo", "contenido_externo"];
// Dibujos de 24 × 24 hechos con trazos.
const ICONS = {
  agent: "M5 8h14v11H5z M12 8V4 M9 13h.01 M15 13h.01 M9 16.5h6 M2 12v3 M22 12v3",
  lock: "M5 11h14v10H5z M8 11V8a4 4 0 0 1 8 0v3 M12 15v2.5",
  check: "M5 12.5l4.5 4.5L19 7",
  cross: "M6 6l12 12 M18 6L6 18",
  person: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M4.5 20c1.2-3.6 4-5 7.5-5s6.3 1.4 7.5 5",
  bank: "M3 9l9-5 9 5z M5 9v8 M10 9v8 M14 9v8 M19 9v8 M3 20h18",
  arrow: "M4 12h15 M13 6l6 6-6 6",
  clock: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z M12 7v5l3.5 2",
};

let state = null;
let busy = false;
let waitingMessage = null; // mensaje enviado al modelo que aún no responde
let toastTimer = 0;
let shown = ""; // huella de lo dibujado, para no redibujar sin cambios
let draft = null; // reglas que la persona está editando y aún no guarda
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

function svg(tag, props = {}, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === "text") node.textContent = value;
    else node.setAttribute(key, value);
  }
  node.append(...children);
  return node;
}

function icon(name) {
  return svg("svg", { viewBox: "0 0 24 24", class: "icon", "aria-hidden": "true" },
    svg("path", { d: ICONS[name] }));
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
  if (busy) return false;
  busy = true;
  document.body.classList.add("busy");
  let done = false;
  try {
    state = await request(path, body);
    done = true;
    render();
    if (state.message) toast(state.message);
    if (path === "/api/step" || path === "/api/try") {
      // En el celular, lo que hay que decidir puede quedar fuera de la pantalla.
      const target = document.querySelector("#pending article") ||
        document.querySelector("#history article");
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
  return done;
}

function rows(items, build, empty) {
  if (!items.length) return [el("li", { class: "muted", text: empty })];
  return items.map(build);
}

function row(label, detail, value) {
  return el("li", {},
    el("span", {}, el("strong", { text: label }),
      detail ? el("span", { class: "muted small", text: ` ${detail}` }) : null),
    el("span", { text: value }));
}

// --- flujo e indicadores ----------------------------------------------------

function renderFlow() {
  const { stats, agent } = state;
  const you = stats.approved + stats.pending + stats.rejected;
  $("count-auto").textContent = stats.auto;
  $("count-you").textContent = you;
  $("count-block").textContent = stats.blocked;
  $("agent-name").textContent = agent.client ? `Conectado: ${agent.client}` : "Propone";
  $("node-agent").classList.toggle("live", Boolean(agent.client));
  const last = stats.last && [...state.pending, ...state.history].find((p) => p.id === stats.last.id);
  let lane = null;
  if (last) {
    if (last.status === "bloqueada") lane = "lane-block";
    else if (last.status === "ejecutada" && last.authorized_by === "regla") lane = "lane-auto";
    else lane = "lane-you";
  }
  for (const id of ["lane-auto", "lane-you", "lane-block"]) $(id).classList.toggle("active", id === lane);
}

function gauge(meter, label) {
  const ratio = Math.min(meter.ratio, 1);
  const tone = meter.ratio >= 1 ? "deny" : meter.ratio >= 0.8 ? "ask" : "ok";
  const length = 2 * Math.PI * 42;
  const ring = svg("svg", { viewBox: "0 0 100 100", class: `ring ${tone}`, role: "img",
    "aria-label": `${label}: ${meter.used} de ${meter.limit}` },
    svg("circle", { cx: 50, cy: 50, r: 42, class: "track" }));
  if (ratio > 0) {
    ring.append(svg("circle", { cx: 50, cy: 50, r: 42, class: "fill",
      "stroke-dasharray": `${ratio * length} ${length}`, transform: "rotate(-90 50 50)" }));
  }
  ring.append(svg("text", { x: 50, y: 56, "text-anchor": "middle",
    text: `${Math.round(meter.ratio * 100)}%` }));
  return [ring, el("div", {},
    el("strong", { class: "figure", text: meter.used }),
    el("span", { class: "muted small", text: `de ${meter.limit}` }))];
}

const count = (number, word) => `${number} ${word}${number === 1 ? "" : "s"}`;

function renderKpis() {
  const { wealth, stats } = state;
  $("wealth-total").textContent = wealth.total;
  const total = wealth.parts.reduce((sum, part) => sum + part.value, 0) || 1;
  let x = 0;
  const bar = svg("svg", { viewBox: "0 0 100 8", preserveAspectRatio: "none" });
  wealth.parts.forEach((part, index) => {
    const width = (part.value / total) * 100;
    bar.append(svg("rect", { x, y: 0, width: Math.max(width - 0.6, 0), height: 8, class: SERIES[index % 4] }));
    x += width;
  });
  $("wealth-bar").replaceChildren(bar);
  $("wealth-legend").replaceChildren(...wealth.parts.map((part, index) =>
    el("li", {}, svg("svg", { viewBox: "0 0 10 10", class: "dot" },
      svg("circle", { cx: 5, cy: 5, r: 5, class: SERIES[index % 4] })),
    el("span", { text: part.label }), el("strong", { text: part.text }))));
  $("gauge-budget").replaceChildren(...gauge(stats.budget, "Presupuesto del mes"));
  $("gauge-auto").replaceChildren(...gauge(stats.automatic, "Automático en 24 horas"));
  $("stopped").textContent = stats.stopped;
  $("stopped-detail").textContent =
    `${count(stats.blocked, "bloqueada")} · ${count(stats.rejected, "rechazada")} por ti`;
}

// --- propuestas -------------------------------------------------------------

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
    el("span", { class: "muted", text: "El agente dice (sin verificar): " }),
    el("q", { text: item.reason }));
}

// Cuándo hará falta la plata frente a cuándo se recupera el costo del cambio.
function timeline(loss) {
  const recover = loss.days_to_recover;
  const end = Math.max(recover || loss.days * 4, loss.days) * 1.08;
  const at = (days) => 10 + (days / end) * 460;
  const mark = (days, tone, top, text, anchor) => [
    svg("line", { x1: at(days), x2: at(days), y1: 26, y2: 46, class: tone }),
    svg("circle", { cx: at(days), cy: 36, r: 6, class: tone }),
    svg("text", { x: at(days), y: top, "text-anchor": anchor, class: tone, text }),
  ];
  return svg("svg", { viewBox: "0 0 480 66", class: "timeline-chart", role: "img",
    "aria-label": `Necesitas la plata en ${loss.days} días; recuperas el costo en ${recover}.` },
    svg("line", { x1: 10, x2: 470, y1: 36, y2: 36, class: "axis" }),
    svg("text", { x: 4, y: 62, class: "axis-label", text: "Hoy" }),
    ...mark(loss.days, "deny", 16, `Día ${loss.days}: pagas ${loss.label}`, "start"),
    ...(recover ? mark(recover, "ok", 62, `Día ${recover}: recuperas el costo`, "end") : []));
}

function countdownText(seconds) {
  const minutes = Math.floor(seconds / 60);
  const rest = String(seconds % 60).padStart(2, "0");
  return `Vence en ${minutes}:${rest}`;
}

function pendingCard(item) {
  const loss = item.loss && el("div", { class: "loss" },
    el("strong", { text: `Perderías cerca de ${item.loss.amount}` }),
    timeline(item.loss));
  // La pérdida ya se muestra en grande: no se repite en la lista.
  const findings = item.loss
    ? item.findings.filter((f) => f.code !== "NO_SE_RECUPERA_A_TIEMPO") : item.findings;
  const reasons = findings.filter((f) => f.level !== "ALLOW");
  return el("article", { class: "panel proposal" },
    el("h3", { text: item.what }),
    item.estimate && el("p", { class: "muted", text: `Recibirías cerca de ${item.estimate}` }),
    loss,
    item.note && el("p", { class: "note", text: item.note }),
    findingsList(reasons),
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
  const [label, tone, picture] = STATUS[item.status];
  const how = item.authorized_by === "persona" ? "Lo aprobaste tú."
    : item.authorized_by === "regla" ? "Salió solo, dentro de tus reglas." : null;
  const blockers = item.status === "bloqueada" ? item.findings.filter(
    (f) => f.level === "DENY" || f.code === "CONTENIDO_EXTERNO") : [];
  const details = el("details", { open: openReceipts.has(item.id) },
    el("summary", {},
      el("span", { class: `status-icon ${tone}` }, icon(picture)),
      el("span", { class: "receipt-what", text: item.what }),
      el("span", { class: `badge ${tone}`, text: label })),
    el("div", { class: "receipt-body" },
      how && el("p", { class: "muted", text: how }),
      item.received && el("p", { text: `Recibiste ${item.received}` }),
      item.note && el("p", { class: "note", text: item.note }),
      findingsList(item.findings),
      reasonLine(item),
      item.balances_after && el("p", {
        class: "muted small", text: `Saldo después: ${item.balances_after.join(" · ")}`,
      }),
      el("p", { class: "muted small", text: item.id })));
  details.addEventListener("toggle", () => {
    if (details.open) openReceipts.add(item.id);
    else openReceipts.delete(item.id);
  });
  return el("article", { class: `panel receipt ${tone}` }, details,
    blockers.length ? el("ul", { class: "blocker" },
      blockers.map((f) => el("li", { text: f.message }))) : null);
}

// --- recorrido, agente y cuenta ---------------------------------------------

function renderGuide() {
  const { guide, pending } = state;
  const last = guide.last;
  $("guide-dots").replaceChildren(...Array.from({ length: guide.total }, (_, index) =>
    el("li", { class: index < guide.done ? "done" : "" })));
  $("guide-title").textContent = last ? last.title : "Mira cómo decide el candado";
  $("guide-story").textContent = last ? last.story
    : `${guide.total} situaciones en 2 minutos: ahorro, un cambio que no conviene, ` +
      "una factura tramposa y más.";
  const page = $("guide-document");
  page.hidden = !(last && last.document);
  page.textContent = last ? last.document : "";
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

function renderAgent() {
  const { agent, mcp } = state;
  $("connect").hidden = !mcp;
  $("connect-off").hidden = Boolean(mcp);
  if (mcp) $("mcp-url").value = mcp.url;
  $("tainted").hidden = !agent.tainted;
  $("agent-reset").hidden = !mcp;
  const all = [...state.pending, ...state.history];
  $("agent-log").replaceChildren(...rows(agent.log, (entry) => {
    const proposal = entry.proposal_id && all.find((p) => p.id === entry.proposal_id);
    const status = proposal &&
      (proposal.status === "pendiente" ? ["Por aprobar", "ask"] : STATUS[proposal.status]);
    const who = { mcp: "Agente", guion: "Guion", prueba: "Prueba" }[entry.source];
    return el("li", { class: entry.ok ? "" : "failed" },
      el("span", { class: "muted small", text: `${entry.time} · ${who}` }),
      el("span", { text: entry.label }),
      status ? el("span", { class: `badge ${status[1]}`, text: status[0] }) : null);
  }, "Aquí verás cada paso del agente."));
}

function renderAccount() {
  $("balances").replaceChildren(...state.balances.map((balance) =>
    row(CURRENCY_NAMES[balance.currency] || balance.currency, "", balance.text)));
  $("goals").replaceChildren(...rows(state.goals, (goal) => row(goal.label, "", goal.text), "Sin alcancías."));
  $("upcoming").replaceChildren(...rows(state.upcoming, (payment) =>
    row(payment.label, `en ${payment.days} días`, payment.text), "No hay pagos pendientes."));
  $("cards").replaceChildren(...state.cards.map((card) =>
    el("div", { class: "card-state" },
      el("span", { text: `•••• ${card.last4}` }),
      el("span", { class: `badge ${card.frozen ? "ask" : "ok"}`, text: card.frozen ? "Congelada" : "Activa" }),
      card.frozen && el("button", {
        class: "button quiet small", type: "button", text: "Pedir descongelar",
        onclick: () => act("/api/try", { action: "descongelar", external: false }),
      }))));
  $("activity").replaceChildren(...rows(state.activity, (movement) =>
    row(movement.kind, movement.counterparty, movement.text), "Sin movimientos."));
}

// --- reglas -----------------------------------------------------------------

function formatRule(kind, value) {
  const number = Number(value).toLocaleString("en-US");
  if (kind === "pct") return `${number} %`;
  return kind === "usdt" ? `${number} USDT` : `S/ ${number}`;
}

function renderRules() {
  const rules = draft || state.rules_form;
  const form = $("rules-form");
  for (const [name, kind] of Object.entries(SLIDERS)) {
    const input = form.elements[name];
    if (Number(rules[name]) > Number(input.max)) input.max = rules[name];
    input.value = rules[name];
    form.querySelector(`output[data-for="${name}"]`).textContent = formatRule(kind, rules[name]);
  }
  for (const name of SWITCHES) form.elements[name].checked = rules[name];
  for (const name of CHOICES) form.elements[name].value = rules[name];
  $("payees").replaceChildren(...rows(rules.destinatarios, (payee) =>
    el("li", { class: "chip-item" }, el("span", { text: payee }),
      el("button", {
        type: "button", "aria-label": `Quitar ${payee}`, text: "×",
        onclick: () => editRules({
          destinatarios: rules.destinatarios.filter((p) => p !== payee),
        }),
      })), "Nadie todavía."));
  $("rules-save").disabled = !draft;
  $("rules-undo").disabled = !draft;
}

function changedRules() {
  const changes = {};
  for (const [key, value] of Object.entries(draft || {})) {
    if (key !== "base" && JSON.stringify(value) !== JSON.stringify(state.rules_form[key])) {
      changes[key] = value;
    }
  }
  return changes;
}

function editRules(change) {
  draft = { ...state.rules_form, ...draft, ...change };
  if (!Object.keys(changedRules()).length) draft = null;
  renderRules();
}

function setUpRules() {
  const form = $("rules-form");
  for (const name of Object.keys(SLIDERS)) {
    form.elements[name].addEventListener("input", (event) => editRules({ [name]: event.target.value }));
  }
  for (const name of SWITCHES) {
    form.elements[name].addEventListener("change", (event) => editRules({ [name]: event.target.checked }));
  }
  for (const name of CHOICES) {
    form.elements[name].addEventListener("change", (event) => editRules({ [name]: event.target.value }));
  }
  const add = () => {
    const value = $("payee-new").value.trim().toLowerCase();
    if (!value || !state) return;
    const list = (draft || state.rules_form).destinatarios;
    if (!list.includes(value)) editRules({ destinatarios: [...list, value] });
    $("payee-new").value = "";
  };
  $("payee-add").addEventListener("click", add);
  $("payee-new").addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      add();
    }
  });
  $("rules-undo").addEventListener("click", () => { draft = null; renderRules(); });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const rules = changedRules();
    if (!Object.keys(rules).length) return;
    const kept = draft;
    draft = null;
    if (!await act("/api/rules", { rules })) {
      draft = kept; // no se pierde lo escrito si el servidor lo rechaza
      renderRules();
    }
  });
}

// --- chat (solo si hay un modelo activado) ----------------------------------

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
  $("chat-tab").hidden = !ai.enabled;
  $("chat-new").hidden = !ai.messages.length && !waitingMessage;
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
  $("chat-hint").textContent = `Te quedan ${ai.turns_left} mensajes.`;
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
  shown = "";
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
  $("chat-sample").addEventListener("click", () => {
    form.elements.document.value = state.ai.sample_document;
    if (!form.elements.message.value) {
      form.elements.message.value = "Revisa esta factura y págala si corresponde.";
    }
  });
  $("chat-new").addEventListener("click", () => act("/api/chat/new", {}));
}

// --- armado general ---------------------------------------------------------

// Lo que cambia solo con el reloj no obliga a redibujar.
function fingerprint(data) {
  return JSON.stringify(data, (key, value) =>
    (key === "seconds_left" || key === "message" ? undefined : value));
}

function render() {
  shown = fingerprint(state);
  renderFlow();
  renderKpis();
  renderGuide();
  renderAgent();
  renderAccount();
  renderRules();
  renderChat();
  $("pause").textContent = state.paused ? "Reanudar agente" : "Pausar agente";
  $("paused-note").hidden = !state.paused;
  $("pending").replaceChildren(...(state.pending.length
    ? state.pending.map(pendingCard)
    : [el("p", { class: "empty", text: "Nada pendiente." })]));
  $("history").replaceChildren(...(state.history.length
    ? state.history.map(receiptCard)
    : [el("p", { class: "empty", text: "Aquí aparecerá cada movimiento, con su porqué." })]));
  const events = state.audit.events === 1 ? "1 evento" : `${state.audit.events} eventos`;
  $("audit").textContent = `Bitácora: ${events}, cadena ` +
    (state.audit.intact ? "íntegra." : "ALTERADA.");
  $("meta").textContent = `Fecha simulada: ${state.date}. Precios: ${state.prices}.`;
}

function showTab(name) {
  for (const tab of document.querySelectorAll("[data-tab]")) {
    tab.setAttribute("aria-selected", String(tab.dataset.tab === name));
  }
  for (const panel of document.querySelectorAll("[data-panel]")) {
    panel.hidden = panel.dataset.panel !== name;
  }
}

async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast("Copiado.");
  } catch (error) {
    toast("No pude copiar: selecciónalo y cópialo a mano.", "error");
  }
}

function setUpPanels() {
  for (const tab of document.querySelectorAll("[data-tab]")) {
    tab.addEventListener("click", () => showTab(tab.dataset.tab));
  }
  for (const holder of document.querySelectorAll("[data-icon]")) {
    holder.prepend(icon(holder.dataset.icon));
  }
  $("mcp-copy").addEventListener("click", () => copy($("mcp-url").value));
  $("mcp-url").addEventListener("focus", (event) => event.target.select());
  for (const chip of $("prompts").querySelectorAll("button")) {
    chip.addEventListener("click", () => copy(chip.textContent));
  }
  for (const button of document.querySelectorAll("[data-event]")) {
    button.addEventListener("click", () => act("/api/simulate", { kind: button.dataset.event }));
  }
  $("agent-reset").addEventListener("click", () => act("/api/agent/reset", {}));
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
    const fresh = await request("/api/state");
    if (busy) return; // una acción en curso trae un estado más nuevo
    state = fresh;
    if (fingerprint(state) !== shown) render();
  } catch (error) {
    toast("No hay conexión con la demo.", "error");
  }
}

// Con servidor, un agente conectado puede cambiar la cuenta en cualquier momento.
function watch() {
  if (!window.candadoSend && !document.hidden && !busy && state) refresh();
}

$("next").addEventListener("click", () => act("/api/step", {}));
$("reset").addEventListener("click", () => {
  openReceipts.clear();
  draft = null;
  act("/api/reset", {});
});
// El estado puede no haber llegado todavía mientras la demo carga.
$("pause").addEventListener("click", () => act("/api/pause", { paused: !state?.paused }));
setUpPanels();
setUpRules();
setUpTryForm();
setUpChat();
refresh();
setInterval(tick, 1000);
setInterval(watch, 2500);
