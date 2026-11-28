// Router, navigation rail and the Ctrl+K palette. Each page module exports render(main, params).
import { get, post, esc, icon, closeDrawer, toast, scope, setScope, newPage, sortableTables, META, ACCOUNTS } from "./ui.js";

const PAGES = [
  { path: "", label: "Overview", icon: "overview", mod: "overview" },
  { path: "plan", label: "Plan", icon: "flag", mod: "plan" },   // the sell-off plan for the margin account
  { path: "holdings", label: "Holdings", icon: "holdings", mod: "holdings" },
  { path: "reviews", label: "Reviews", icon: "reviews", mod: "reviews", count: "reviews" },
  { path: "journal", label: "Journal", icon: "journal", mod: "journal" },
  { path: "watchlist", label: "Watchlist", icon: "watch", mod: "watchlist", hidden: true },   // kept for later; #/watchlist still opens it
  { path: "stress", label: "Stress test", icon: "stress", mod: "stress" },
  { path: "performance", label: "Performance", icon: "trend", mod: "performance" },
  { path: "costs", label: "Costs", icon: "costs", mod: "costs" },
  { sep: true },
  { path: "accounts", label: "Accounts & sync", icon: "accounts", mod: "accounts" },
  { path: "activity", label: "Activity", icon: "activity", mod: "activity" },
];

const main = document.getElementById("main");
sortableTables(main);
let navCounts = {};

function parse() {
  const h = location.hash.replace(/^#\/?/, "");
  const [path, ...rest] = h.split("/");
  if (path === "t" && rest[0]) return { mod: "ticker", nav: "holdings", params: { symbol: decodeURIComponent(rest[0]).toUpperCase() } };
  const page = PAGES.find((p) => !p.sep && p.path === path) || PAGES[0];
  return { mod: page.mod, nav: page.path, params: {} };
}

function drawNav(active) {
  document.getElementById("nav").innerHTML = PAGES.filter((p) => !p.hidden).map((p) => p.sep ? '<div class="nav-sep"></div>' :
    `<a href="#/${p.path}" class="${p.path === active ? "on" : ""}">${icon(p.icon)}<span>${p.label}</span>
      ${p.count && navCounts[p.count] ? `<span class="count ${navCounts.hot ? "hot" : ""}">${navCounts[p.count]}</span>` : ""}</a>`).join("");
}

export async function refreshCounts() {
  try {
    const items = await get(`/api/health?scope=${scope()}`);
    navCounts = { reviews: items.length, hot: items.some((i) => i.severity === "high") };
  } catch { navCounts = {}; }
  drawNav(parse().nav);
}

let seq = 0;
async function route() {
  closeDrawer();
  newPage();
  const r = parse();
  const mine = ++seq;
  drawNav(r.nav);
  main.innerHTML = '<div class="loading">Loading…</div>';
  try {
    const mod = await import(`./pages/${r.mod}.js`);
    if (mine !== seq) return;
    await mod.render(main, r.params);
    if (mine === seq) window.scrollTo(0, 0);
  } catch (err) {
    console.error(err);
    if (mine === seq) main.innerHTML = `<div class="page"><div class="banner">${icon("alert")}<span>This page failed to load: ${esc(err.message)}</span></div></div>`;
  }
}

// Ctrl+K palette -------------------------------------------------------------------------------------
let paletteData = null;
async function openPalette() {
  if (document.querySelector(".palette")) return;
  const scrim = document.createElement("div");
  scrim.className = "scrim";
  scrim.innerHTML = `<div class="palette" role="dialog" aria-label="Jump to">
    <input placeholder="Ticker, company or page…" autocomplete="off" spellcheck="false">
    <div class="list"></div></div>`;
  document.body.append(scrim);
  const input = scrim.querySelector("input"), list = scrim.querySelector(".list");
  const close = () => scrim.remove();
  scrim.addEventListener("click", (e) => { if (e.target === scrim) close(); });
  if (!paletteData) paletteData = await get("/api/search").catch(() => []);
  const pages = PAGES.filter((p) => !p.sep && !p.hidden).map((p) => ({ kind: "page", label: p.label, href: `#/${p.path}`, k: "Page" }));
  let opts = [], sel = 0;
  const draw = () => {
    const q = input.value.trim().toLowerCase();
    const syms = paletteData.map((s) => ({ kind: "sym", label: `<b class="sym">${esc(s.symbol)}</b> <span class="muted">${esc(s.name || "")}</span>`,
      href: `#/t/${encodeURIComponent(s.symbol)}`, k: s.held ? "Held" : s.type || "", text: `${s.symbol} ${s.name || ""}`.toLowerCase(), held: s.held }));
    const all = [...pages.map((p) => ({ ...p, text: p.label.toLowerCase() })), ...syms];
    opts = (q ? all.filter((o) => o.text.includes(q)).sort((a, b) =>
      (b.text.startsWith(q) - a.text.startsWith(q)) || (b.held ? 1 : 0) - (a.held ? 1 : 0)) : [...pages, ...syms.filter((s) => s.held)]).slice(0, 40);
    sel = Math.min(sel, Math.max(0, opts.length - 1));
    list.innerHTML = opts.length ? opts.map((o, i) => `<div class="opt ${i === sel ? "sel" : ""}" data-i="${i}">
      ${o.kind === "page" ? esc(o.label) : o.label}<span class="k">${esc(o.k)}</span></div>`).join("")
      : '<div class="empty">No match. Agents add new names with <kbd>invest watch add</kbd>.</div>';
    list.querySelector(".sel")?.scrollIntoView({ block: "nearest" });
  };
  const go = (i) => { const o = opts[i]; if (o) { close(); location.hash = o.href; } };
  input.addEventListener("input", () => { sel = 0; draw(); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { sel = Math.min(sel + 1, opts.length - 1); draw(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { sel = Math.max(sel - 1, 0); draw(); e.preventDefault(); }
    else if (e.key === "Enter") go(sel);
    else if (e.key === "Escape") close();
  });
  list.addEventListener("click", (e) => { const o = e.target.closest(".opt"); if (o) go(+o.dataset.i); });
  draw();
  input.focus();
}

document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openPalette(); }
  else if (e.key === "Escape") closeDrawer();
  else if (e.key === "/" && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName)) { e.preventDefault(); openPalette(); }
});
window.addEventListener("hashchange", route);
window.invest = { openPalette, refreshCounts, reload: route };

// Theme switch: Washi (light) and Banknote (dark). The server saves the choice and writes it into the page.
const THEME_NAMES = { washi: ["Washi", "sun"], banknote: ["Banknote", "moon"] };
function drawThemeSwitch() {
  const now = document.documentElement.dataset.theme || "washi";
  const next = now === "washi" ? "banknote" : "washi";
  const btn = document.getElementById("theme-switch");
  btn.innerHTML = `${icon(THEME_NAMES[next][1])}<span>${THEME_NAMES[next][0]} theme</span>`;
  btn.onclick = async () => {
    document.documentElement.dataset.theme = next;
    drawThemeSwitch();
    route();
    try { await post("/api/theme", { theme: next }); } catch (err) { toast(`The theme did not save: ${err.message}`, true); }
  };
}
drawThemeSwitch();

// Account scope: IBKR alone by default, or every account. Hidden when there is no IBKR Flex account.
function drawScopeSwitch() {
  const btn = document.getElementById("scope-switch");
  btn.hidden = !META.has_flex || ACCOUNTS.length < 2;
  const all = scope() === "all";
  btn.innerHTML = all ? `${icon("accounts")}<span>Show IBKR only</span>` : `${icon("layers")}<span>Show all accounts</span>`;
  btn.title = all ? "Showing every account. Click to show Interactive Brokers alone."
    : "Showing Interactive Brokers alone. Click to add the other accounts.";
  btn.onclick = () => { setScope(all ? "ibkr" : "all"); drawScopeSwitch(); route(); refreshCounts(); };
}
drawScopeSwitch();
route();
refreshCounts();
