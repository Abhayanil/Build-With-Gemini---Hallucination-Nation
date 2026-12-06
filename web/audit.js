// Plan audit trail: a read-only timeline of one plan.
//
// Reads GET /api/plans/{id} and GET /api/audit?plan_id= and draws what they return.
// Nothing in this file sends a write, and it adds no control that could run a plan:
// a plan runs only through the voice session's confirmation gate.
//
// Every value from the server is written with textContent (through `el`). Event names,
// step names and statuses this page has no words for are shown as the server sent them,
// so a new workflow or status still reads sensibly.

const PLAN_ID = /^PLN-?(\d{1,9})$/;

/** "pln-1 " as "PLN-0001", the form the server stores; "" for anything that is not a plan id. */
export function planId(text) {
  const match = PLAN_ID.exec(String(text ?? "").trim().toUpperCase());
  return match ? `PLN-${match[1].padStart(4, "0")}` : "";
}

async function getJson(url) {
  const response = await fetch(url, { headers: { Accept: "application/json" } });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

/**
 * Fetch one plan and its audit events.
 * @returns {Promise<{plan: object|null, audit: {intact: boolean, events: object[]}|null}>}
 */
export async function fetchAudit(id) {
  const [plan, audit] = await Promise.all([
    getJson(`/api/plans/${encodeURIComponent(id)}`),
    getJson(`/api/audit?plan_id=${encodeURIComponent(id)}`),
  ]);
  return { plan, audit };
}

const str = (v) => (typeof v === "string" ? v : v === undefined || v === null ? "" : String(v));

/** A name the page has no words for, made readable: "pending_approval" as "pending approval". */
export function plainName(name) {
  return str(name).replace(/_/g, " ");
}

/**
 * Draw the timeline into `box`.
 * @param {HTMLElement} box
 * @param {string} id
 * @param {{plan: object|null, audit: object|null}} data
 * @param {{el: Function, t: Function, label: (prefix: string, name: string) => string,
 *   formatTime: (value: string) => string}} ui
 */
export function drawAudit(box, id, { plan, audit }, ui) {
  const { el, t, label, formatTime } = ui;
  box.replaceChildren();
  const events = audit && Array.isArray(audit.events) ? audit.events.filter((e) => e && typeof e === "object") : [];
  if (!plan && !events.length) {
    box.append(el("p", "empty", t("auditNone", { id })));
    return;
  }

  const head = el("div", "audit-head");
  head.append(el("span", "action-id", id));
  if (plan && plan.workflow) head.append(el("span", "badge badge--kind", plainName(plan.workflow)));
  if (plan && plan.status) head.append(el("span", "badge", label("status", str(plan.status))));
  // Only an explicit true from the server counts as intact.
  const intact = audit ? audit.intact === true : null;
  const chain = el(
    "span",
    `badge audit-chain audit-chain--${intact === null ? "unknown" : intact ? "ok" : "broken"}`,
    t(intact === null ? "auditUnknown" : intact ? "auditIntact" : "auditBroken"),
  );
  head.append(chain);
  box.append(head);
  if (plan && plan.readback) box.append(el("p", "action-meta", str(plan.readback)));
  box.append(el("p", "action-meta", events.length ? t("auditEvents", { n: events.length }) : t("auditNoEvents")));

  const list = el("ol", "audit-list");
  for (const event of events) {
    const name = str(event.event);
    const item = el("li", `audit-event audit-event--${name.replace(/[^a-z_]/gi, "")}`);
    const line = el("div", "audit-line");
    line.append(el("span", "audit-what", label("audit", name)));
    if (event.step) line.append(el("span", "audit-step", label("step", str(event.step))));
    if (event.outcome_ref) line.append(el("span", "action-id", str(event.outcome_ref)));
    item.append(line);
    if (event.detail) item.append(el("p", "audit-detail", str(event.detail)));
    if (event.confirm_utterance) {
      item.append(el("p", "audit-detail", t("auditSaid", { text: str(event.confirm_utterance) })));
    }
    const sources = Array.isArray(event.kb_sources) ? event.kb_sources.map(str).filter(Boolean) : [];
    if (sources.length) item.append(el("p", "audit-detail", t("auditSources", { list: sources.join(" · ") })));
    const meta = el("p", "audit-meta");
    const when = formatTime(event.ts);
    if (when) meta.append(el("time", "", when));
    if (event.hash) meta.append(el("code", "", t("auditHash", { hash: str(event.hash).slice(0, 10) })));
    if (meta.childNodes.length) item.append(meta);
    list.append(item);
  }
  box.append(list);
}
