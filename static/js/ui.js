// Shared helpers: API calls, formatting, icons, toasts, drawers.

export async function get(path) {
  const r = await fetch(path, { cache: "no-store" });
  const data = await r.json();
  if (!r.ok) throw new Error(data.error || r.statusText);
  return data;
}

export async function post(path, body) {
  const r = await fetch(path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || r.statusText);
  return data;
}

// The server writes the accounts into the page (server.py page_meta), so no page waits for them.
export const META = (() => {
  try { return JSON.parse(document.getElementById("meta")?.textContent || "{}"); } catch { return {}; }
})();
export const ACCOUNTS = META.accounts || [];
export const ACCOUNT_SHORT = Object.fromEntries(ACCOUNTS.map((a) => [a.id, a.short]));

// Account scope of the portfolio pages: "ibkr" (the default on each launch) or "all" (adds every other
// account). The choice lasts for this window only, so a fresh launch opens on IBKR. Without an IBKR Flex
// account there is nothing to narrow to, so the scope is always "all".
let memScope = null;
export function scope() {
  if (!META.has_flex) return "all";
  if (memScope) return memScope;
  try { return sessionStorage.getItem("scope") === "all" ? "all" : "ibkr"; } catch { return "ibkr"; }
}
export function setScope(v) {
  memScope = v;
  try { sessionStorage.setItem("scope", v); } catch { /* the choice then lasts until the next page load */ }
}
export const overview = () => get(`/api/overview?scope=${scope()}`);

const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
export const esc = (s) => (s == null ? "" : String(s).replace(/[&<>"']/g, (c) => ESC[c]));

// Money figures arrive in the base currency (server.py to_base); `money` prints them with its sign.
// `dollars` is for the few figures that stay in US dollars whatever the base (IBKR's price list, SEC filings).
export const BASE = META.base || "USD";
const signFor = (ccy) => {
  let sym = ccy + " ";
  try {
    sym = new Intl.NumberFormat("en-US", { style: "currency", currency: ccy, currencyDisplay: "symbol" })
      .formatToParts(0).find((x) => x.type === "currency")?.value || sym;
  } catch { /* an unknown code prints as itself */ }
  return /[A-Za-z]$/.test(sym) ? sym + " " : sym;
};
const SIGN = signFor(BASE);
// "US dollars", "British pounds": the base currency's name in running text.
export const BASE_NAME = (() => {
  try {
    const n = new Intl.DisplayNames("en", { type: "currency" }).of(BASE);
    return n && n !== BASE ? n.replace(/^(.*?)(\w+)$/, (m, a, w) => a + w.toLowerCase() + (/^(yen|won|yuan|baht|rand)$/i.test(w) ? "" : "s")).replace(/^Us /, "US ") : BASE;
  } catch { return BASE; }
})();
const fmtMoney = (v, opts, sign) => {
  if (v == null || isNaN(v)) return "–";
  const abs = Math.abs(v);
  const digits = opts.digits ?? (abs < 100 && opts.cents ? 2 : 0);
  const s = abs.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return (v < 0 ? "−" : opts.sign && v > 0 ? "+" : "") + (opts.bare ? "" : sign) + s;
};
export const money = (v, opts = {}) => fmtMoney(v, opts, SIGN);
export const dollars = (v, opts = {}) => fmtMoney(v, opts, "$");
export const compact = (v) => {
  if (v == null) return "–";
  const a = Math.abs(v);
  const s = a >= 1e6 ? (a / 1e6).toFixed(2) + "M" : a >= 1e4 ? (a / 1e3).toFixed(1) + "k" : a.toLocaleString("en-US", { maximumFractionDigits: 0 });
  return (v < 0 ? "−" : "") + SIGN + s;
};
export const pct = (v, digits = 1, sign = false) =>
  v == null || isNaN(v) ? "–" : (v < 0 ? "−" : sign && v > 0 ? "+" : "") + Math.abs(v * 100).toFixed(digits) + "%";
export const num = (v, digits = 2) =>
  v == null ? "–" : Number(v).toLocaleString("en-US", { maximumFractionDigits: digits });
export const price = (v, ccy) => (v == null ? "–" : (ccy && ccy !== "USD" ? ccy + " " : "$") +
  Number(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: v < 10 ? 3 : 2 }));

export function signed(v, fmt = (x) => money(x, { sign: true })) {
  if (v == null || isNaN(v)) return '<span class="muted">–</span>';
  const cls = v > 0 ? "up" : v < 0 ? "down" : "muted";
  const arrow = v > 0 ? "▲" : v < 0 ? "▼" : "";
  return `<span class="${cls} num">${arrow ? `<small>${arrow}</small> ` : ""}${fmt(v)}</span>`;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export function day(iso, withYear = true) {
  if (!iso) return "–";
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return `${d} ${MONTHS[m - 1]}${withYear ? " " + y : ""}`;
}
export function ago(iso) {
  if (!iso) return "–";
  const days = Math.round((Date.now() - new Date(iso.slice(0, 10) + "T00:00:00").getTime()) / 864e5);
  if (days < 0) {
    const ahead = -days;
    if (ahead === 1) return "tomorrow";
    return ahead < 45 ? `in ${ahead} days` : `in ${Math.round(ahead / 30.44)} months`;
  }
  if (days === 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 45) return `${days} days ago`;
  const months = Math.round(days / 30.44);
  if (months < 24) return `${months} months ago`;
  return `${(days / 365.25).toFixed(1)} years ago`;
}
export const today = () => new Date().toISOString().slice(0, 10);

// Icons: 24px grid, stroke-based.
const P = {
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  moon: '<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/>',
  overview: '<rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/>',
  holdings: '<path d="M3 6h18M3 12h18M3 18h12"/>',
  reviews: '<path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9"/>',
  journal: '<path d="M4 4h12a4 4 0 0 1 4 4v12H8a4 4 0 0 1-4-4z"/><path d="M8 9h8M8 13h6"/>',
  watch: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  stress: '<path d="M3 17l5-5 4 4 8-9"/><path d="M14 7h6v6"/>',
  accounts: '<rect x="3" y="6" width="18" height="13" rx="2"/><path d="M3 10h18M7 15h4"/>',
  activity: '<path d="M12 8v4l3 2"/><circle cx="12" cy="12" r="9"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>',
  alert: '<path d="M12 3l9.5 17h-19z"/><path d="M12 10v4M12 17.5v.5"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.5"/>',
  flag: '<path d="M5 21V4h11l-2 4 2 4H5"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7"/>',
  circle: '<circle cx="12" cy="12" r="8.5"/>',
  checkCircle: '<circle cx="12" cy="12" r="9"/><path d="M8 12.5l3 3 5-6"/>',
  sync: '<path d="M20 12a8 8 0 0 1-14.3 5M4 12A8 8 0 0 1 18.3 7"/><path d="M18 3v4h-4M6 21v-4h4"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/>',
  link: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
  calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
  layers: '<path d="M12 3l9 5-9 5-9-5z"/><path d="M3 13l9 5 9-5"/>',
  lock: '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
  bot: '<rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 4v4M9 14h.01M15 14h.01"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  doc: '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4M9 13h6M9 17h6"/>',
  trend: '<path d="M3 17l6-6 4 4 8-8"/>',
  shield: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/>',
  costs: '<path d="M4 7h12a4 4 0 0 1 0 8H8"/><path d="M7 4L4 7l3 3M10 18l-3-3 3-3"/>',
};
export function icon(name, extra = "") {
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"
    stroke-linejoin="round" aria-hidden="true" ${extra}>${P[name] || P.info}</svg>`;
}

export const SEV_ICON = { high: "alert", medium: "alert", low: "info" };
export const SEV_WORD = { high: "Act now", medium: "Look soon", low: "When you can" };
export function sev(level, text) {
  return `<span class="st ${level}">${icon(SEV_ICON[level] || "info")}${esc(text ?? SEV_WORD[level])}</span>`;
}

export function actorTag(actor) {
  if (!actor) return "";
  if (actor.startsWith("agent:")) return `<span class="agent">${icon("bot", 'style="width:12px;height:12px;vertical-align:-2px"')} ${esc(actor.slice(6))}</span>`;
  if (actor.startsWith("owner")) return `<span class="owner">You</span>`;
  return `<span class="muted">${esc(actor)}</span>`;
}

export function conviction(n) {
  if (!n) return '<span class="muted small">–</span>';
  return `<span class="dots" title="Conviction ${n} of 5">${"●".repeat(n)}<span class="off">${"●".repeat(5 - n)}</span></span>`;
}

let toastTimer;
export function toast(msg, err = false) {
  document.querySelector(".toast")?.remove();
  const el = document.createElement("div");
  el.className = "toast" + (err ? " err" : "");
  el.innerHTML = `${icon(err ? "alert" : "check", 'style="width:16px;height:16px"')}<span>${esc(msg)}</span>`;
  document.body.append(el);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.remove(), err ? 6000 : 2600);
}

export function drawer(title, html, onMount) {
  closeDrawer();
  const scrim = document.createElement("div");
  scrim.className = "scrim";
  scrim.style.background = "#0006";
  scrim.dataset.drawer = "1";
  const el = document.createElement("aside");
  el.className = "drawer";
  el.innerHTML = `<header><h3>${esc(title)}</h3><button class="btn ghost sm" data-close>${icon("x")} Close</button></header>
    <div class="body">${html}</div>`;
  document.body.append(scrim, el);
  scrim.addEventListener("click", closeDrawer);
  el.querySelector("[data-close]").addEventListener("click", closeDrawer);
  el.querySelector("input, textarea, select")?.focus();
  onMount?.(el);
  return el;
}
export function closeDrawer() {
  document.querySelectorAll(".drawer, [data-drawer]").forEach((n) => n.remove());
}

export function formData(form) {
  const out = {};
  new FormData(form).forEach((v, k) => (out[k] = typeof v === "string" ? v.trim() : v));
  return out;
}

// Sortable table state lives in the caller; this renders a header cell.
export function th(label, key, sort, cls = "") {
  if (!key) return `<th class="${cls}">${label}</th>`;
  const on = sort.key === key;
  return `<th class="sort ${cls}" data-sort="${key}">${label}${on ? `<span class="arrow">${sort.dir > 0 ? "↑" : "↓"}</span>` : ""}</th>`;
}
export function sortRows(rows, sort, getters = {}) {
  const g = getters[sort.key] || ((r) => r[sort.key]);
  return [...rows].sort((a, b) => {
    const x = g(a), y = g(b);
    if (x == null && y == null) return 0;
    if (x == null) return 1;
    if (y == null) return -1;
    return (x < y ? -1 : x > y ? 1 : 0) * sort.dir;
  });
}

export const REVIEW_LABEL = { "10k": "Annual report", thesis: "Thesis check", holdings: "Holdings check" };

// Each page's redraw on window resize. A timer still pending when the page changes does nothing.
let pageGen = 0;
export function newPage() { pageGen++; window.onresize = null; }
export function onResize(fn) {
  const mine = pageGen;
  let t;
  window.onresize = () => { clearTimeout(t); t = setTimeout(() => { if (mine === pageGen) fn(); }, 150); };
}

// In-page tabs: one question per tab. list: [{id, label}]; show(id, el) fills the panel when a tab opens.
// The last tab opened on each page is remembered in this browser only.
export function tabs(host, key, list, show) {
  let cur;
  try { cur = localStorage.getItem("tab:" + key); } catch { cur = null; }
  if (!list.some((t) => t.id === cur)) cur = list[0].id;
  host.innerHTML = `<div class="tabs" role="tablist">${list.map((t) =>
    `<button role="tab" data-tab="${t.id}">${esc(t.label)}</button>`).join("")}</div><div class="tab-panel"></div>`;
  const panel = host.querySelector(".tab-panel");
  const open = (id) => {
    cur = id;
    try { localStorage.setItem("tab:" + key, id); } catch { /* private window: the first tab opens next time */ }
    host.querySelectorAll(".tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === id));
    panel.innerHTML = "";
    show(id, panel);
  };
  host.querySelector(".tabs").onclick = (e) => { const b = e.target.closest("button[data-tab]"); if (b) open(b.dataset.tab); };
  open(cur);
  return { redraw: () => open(cur), current: () => cur };
}

// The page a route answers {no_flex: true} for: it needs an IBKR account with a Flex sync.
export const NO_FLEX_TEXT = `This reads the history of an Interactive Brokers account synced by Flex statement.
  Add one on <a href="#/accounts">Accounts &amp; sync</a> and sync it.`;
export const noFlex = (title) => `<div class="page"><div class="page-head"><div><h1>${title}</h1></div></div>
  <section class="card"><div class="empty">${NO_FLEX_TEXT}</div></section></div>`;

// "How this is worked out": the method, folded away under the answer.
export const how = (html, label = "How this is worked out") =>
  `<details class="how"><summary>${icon("info")}<span>${esc(label)}</span></summary><div>${html}</div></details>`;

// A placeholder reason from an import ("no reason recorded") is not shown.
export const realReason = (s) => !!s && !/no reason recorded/i.test(s);

// Click a column heading of any table.t with a <thead> to sort it; click again to flip. Numbers sort
// largest first, words A to Z. A cell's data-v, when set, is the value it sorts by. A tr.detail row stays
// under the row above it and a tr.total row stays last. data-limit="N" shows only the first N rows. The
// last sort of each table is kept and put back when the page draws that table again.
const sorts = new Map();
const tableKey = (table) => location.hash + "|" + [...table.tHead.rows[0].cells].map((c) => c.dataset.label || c.textContent.trim()).join("|");

function cellValue(td) {
  if (!td) return null;
  const raw = td.dataset.v ?? td.textContent.trim();
  if (raw === "" || raw === "–" || raw === "-") return null;
  if (/^\d{1,2} [A-Z][a-z]{2}( \d{4})?$/.test(raw)) return Date.parse(raw);
  const s = raw.replace(/[▲▼↑↓$,\s×]/g, "").replace(/−/g, "-");
  const m = s.match(/^([+-]?\d*\.?\d+)([kmb])?(%|x)?$/i);
  if (m) return parseFloat(m[1]) * ({ k: 1e3, m: 1e6, b: 1e9 }[(m[2] || "").toLowerCase()] || 1);
  if (/^[+-]?\d/.test(s) && !/^\d{1,2}[A-Z]/.test(s)) return parseFloat(s);
  return raw.toLowerCase();
}

function applySort(table, col, dir) {
  const body = table.tBodies[0];
  if (!body) return;
  const groups = [], tail = [];
  for (const tr of [...body.rows]) {
    if (tr.classList.contains("total")) tail.push(tr);
    else if (tr.classList.contains("detail") && groups.length) groups[groups.length - 1].push(tr);
    else groups.push([tr]);
  }
  const key = (g) => cellValue(g[0].cells[col]);
  groups.sort((a, b) => {
    const x = key(a), y = key(b);
    if (x == null || y == null) return x == null ? (y == null ? 0 : 1) : -1;
    if (typeof x !== typeof y) return typeof x === "number" ? -1 : 1;
    return (typeof x === "number" ? x - y : x.localeCompare(y)) * dir;
  });
  const limit = +table.dataset.limit || 0;
  groups.forEach((g, i) => g.forEach((tr) => { if (!tr.classList.contains("detail") && limit) tr.hidden = i >= limit; body.appendChild(tr); }));
  tail.forEach((tr) => body.appendChild(tr));
  [...table.tHead.rows[0].cells].forEach((c, i) => { if (i === col) c.dataset.dir = dir > 0 ? "up" : "down"; else delete c.dataset.dir; });
}

const sortableTable = (t) => t.matches("table.t") && t.tHead && !t.classList.contains("nosort") && !t.querySelector("th[data-sort]");

export function sortableTables(root) {
  root.addEventListener("click", (e) => {
    const th = e.target.closest("thead th");
    const table = th?.closest("table");
    if (!th || !table || !sortableTable(table) || !th.textContent.trim()) return;
    const col = th.cellIndex, prev = sorts.get(tableKey(table));
    let dir;
    if (prev && prev.col === col) dir = -prev.dir;
    else { const v = [...table.tBodies[0].rows].map((r) => cellValue(r.cells[col])).find((x) => x != null); dir = typeof v === "number" ? -1 : 1; }
    sorts.set(tableKey(table), { col, dir });
    applySort(table, col, dir);
  });
  new MutationObserver((muts) => {
    for (const m of muts) for (const n of m.addedNodes) {
      if (n.nodeType !== 1) continue;
      const tables = n.matches("table") ? [n] : n.querySelectorAll("table");
      for (const t of tables) {
        if (!sortableTable(t)) continue;
        const s = sorts.get(tableKey(t));
        if (s) applySort(t, s.col, s.dir);
      }
    }
  }).observe(root, { childList: true, subtree: true });
}
