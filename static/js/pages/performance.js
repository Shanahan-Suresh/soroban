// The IBKR account's own history, one question per tab: how it grew, how far it fell, which stocks and
// groups won or lost, and a forecast that replays the past. QQQ and SPY sit beside the account throughout.
import { get, esc, money, compact, pct, day, signed, onResize, tabs, how, noFlex } from "../ui.js";
import { lineChart, seriesColor } from "../charts.js";

const plMoney = (v) => `<b class="${v < 0 ? "down" : "up"}">${v < 0 ? "−" : "+"}${money(Math.abs(v))}</b>`;

export async function render(main) {
  const d = await get("/api/performance");
  if (d.no_flex) { main.innerHTML = noFlex("Performance"); return; }
  if (!d.rows.length) { main.innerHTML = '<div class="page"><div class="empty">No account history stored.</div></div>'; return; }
  main.innerHTML = `<div class="page">
    <div class="page-head"><div><h1>Performance</h1>
      <div class="sub">The IBKR account since ${day(d.stats.from)}. Money you put in never counts as a gain.</div></div></div>
    <div id="perf-tabs"></div></div>`;
  let redraw = () => {};
  tabs(main.querySelector("#perf-tabs"), "performance", [
    { id: "growth", label: "Growth" }, { id: "falls", label: "Falls" },
    { id: "results", label: "Wins and losses" }, { id: "forecast", label: "Forecast" },
  ], (id, el) => { redraw = ({ growth, falls, results, forecast })[id](el, d) || (() => {}); });
  onResize(() => redraw());
}

// ---- Growth ----
function growth(el, d) {
  const s = d.stats, last = d.rows[d.rows.length - 1];
  el.innerHTML = `<p class="lede">You put in <b>${money(last.put_in)}</b>. The account is worth <b>${money(last.nav)}</b>,
      ${plMoney(last.nav - last.put_in)} on what you put in. That is ${pct(s.cagr, 1, true)} a year, with big swings.
      <span id="bench-line">${benchLine(d)}</span></p>
    ${benchToggle()}
    <div class="grid g2" style="margin-bottom:16px">
      <section class="card"><h2>Worth against money put in</h2><div id="ch-nav"></div></section>
      <section class="card"><h2>Return since ${day(s.from)}</h2><div id="ch-twr"></div>
        ${how(`<p>Time-weighted: each day's change with deposits taken out, chained together. This is IBKR's own figure from PortfolioAnalyst, extended with Flex statements for later days.</p>
          <p>QQQ and SPY lines use their closing prices, so their dividends (under 1.5% a year) are left out. "Same deposits" puts each of your deposits into the fund on its day, with no loan.</p>`)}</section>
    </div>
    <div class="grid g-main">
      <section class="card"><h2>Each year</h2>${yearTable(d.years)}</section>
      <section class="card"><h2>Risk figures</h2>${riskTable(s)}</section>
    </div>`;
  const draw = () => {
    const pts = (k, f = (v) => v) => d.rows.map((r) => ({ x: r.day, y: f(r[k]) }));
    const bpts = (sym, k) => d.rows.map((r, i) => ({ x: r.day, y: d.bench[sym][k][i] })).filter((q) => q.y != null);
    const benches = shownBench(d.bench);
    el.querySelector("#bench-line").innerHTML = benchLine(d);
    lineChart(el.querySelector("#ch-nav"), [{ name: "Worth", color: seriesColor(0), points: pts("nav") },
      ...benches.map((sym) => ({ name: `Same deposits in ${sym}`, color: BENCH_COLOR[sym], points: bpts(sym, "value") })),
      { name: "Money put in", color: seriesColor(2), points: pts("put_in"), dash: true }], { zeroBased: true, yFormat: compact });
    lineChart(el.querySelector("#ch-twr"), [{ name: "Your account", color: seriesColor(0), points: pts("index", (v) => v - 1) },
      ...benches.map((sym) => ({ name: sym, color: BENCH_COLOR[sym], points: bpts(sym, "ret") }))],
      { yFormat: (v) => pct(v, 0, true) });
  };
  wireBench(el, () => draw());
  draw();
  return draw;
}

const BENCH_COLOR = { QQQ: seriesColor(4), SPY: seriesColor(3) };   // clear of the red call line

// Which funds show beside the account, on Growth and Forecast alike; kept per viewer.
const benchOn = (() => { try { return JSON.parse(localStorage.getItem("bench-on")) || { QQQ: true, SPY: true }; } catch { return { QQQ: true, SPY: true }; } })();
const shownBench = (all) => Object.keys(all || {}).filter((s) => benchOn[s] !== false);
const benchToggle = () => `<div class="compare-row"><span class="muted small">Compare with</span>${["QQQ", "SPY"].map((s) =>
  `<button class="chip ${benchOn[s] !== false ? "on" : ""}" data-bench="${s}" aria-pressed="${benchOn[s] !== false}">${s}</button>`).join("")}</div>`;
function wireBench(el, redraw) {
  el.querySelectorAll("[data-bench]").forEach((b) => (b.onclick = () => {
    benchOn[b.dataset.bench] = benchOn[b.dataset.bench] === false;
    try { localStorage.setItem("bench-on", JSON.stringify(benchOn)); } catch { /* private window: the choice lasts this visit */ }
    el.querySelectorAll("[data-bench]").forEach((x) => { const on = benchOn[x.dataset.bench] !== false; x.classList.toggle("on", on); x.setAttribute("aria-pressed", on); });
    redraw();
  }));
}

function benchLine(d) {
  const b = shownBench(d.bench).map((sym) => [sym, d.bench[sym].value[d.bench[sym].value.length - 1]]).filter(([, v]) => v != null);
  if (!b.length) return "";
  return `The same deposits in ${b.map(([sym, v]) => `${sym} would be worth <b>${money(v)}</b>`).join(", and in ")}, with no loan.`;
}

function yearTable(years) {
  const top = Math.max(...years.map((y) => Math.abs(y.return)), 0.01);
  return `<table class="t"><thead><tr><th>Year</th><th class="r">Return</th><th style="width:40%"></th><th class="r">Worth at the end</th></tr></thead><tbody>
    ${years.map((y) => `<tr><td>${y.year}${y.partial ? ' <span class="muted">part</span>' : ""}</td><td class="r num">${pct(y.return, 1, true)}</td>
      <td><div class="ybar"><span style="${y.return < 0 ? "right:50%;background:var(--down)" : "left:50%;background:var(--up)"};width:${(Math.abs(y.return) / top) * 50}%"></span></div></td>
      <td class="r num">${money(y.nav_end)}</td></tr>`).join("")}</tbody></table>`;
}

function riskTable(s) {
  const n = (v) => (v == null ? "–" : v.toFixed(2));
  const rows = [
    ["Swing in a typical year", pct(s.volatility, 0), "A broad stock fund: 15–20%"],
    ["Sharpe ratio", n(s.sharpe), "Good: above 1"],
    ["Sortino ratio", n(s.sortino), "Good: above 1.5"],
    ["Calmar ratio", n(s.calmar), "Good: above 0.5"],
    ["Days that ended up", pct(s.up_days, 0), ""],
  ];
  return `<table class="t"><tbody>${rows.map(([k, v, ref]) => `<tr><td>${k}</td><td class="r num">${v}</td><td class="muted small">${ref}</td></tr>`).join("")}</tbody></table>
    ${how(`<p><b>Sharpe:</b> the yearly return above ${pct(s.risk_free, 0)} cash, divided by the yearly swing. It says how well the swings were paid.</p>
      <p><b>Sortino:</b> the same, but only falls count as swing.</p><p><b>Calmar:</b> the yearly return divided by the worst fall.</p>`, "What these mean")}`;
}

// ---- Falls ----
function falls(el, d) {
  const s = d.stats, last = d.rows[d.rows.length - 1], worst = d.episodes[0];
  const now = last.underwater;
  el.innerHTML = `<p class="lede">The worst fall was <b>${pct(-s.max_drawdown, 0)}</b>${worst ? `, from ${day(worst.peak_day)} to ${day(worst.trough_day)}` : ""}.
      ${now < -0.005 ? `Today the account is <b>${pct(-now, 0)}</b> below its best point. It needs <b>${pct(1 / (1 + now) - 1, 0, true)}</b> to get back.` : "Today it is at its best point."}</p>
    <section class="card" style="margin-bottom:16px"><h2>How far below its best point</h2><div id="ch-under"></div></section>
    <section class="card" style="margin-bottom:16px"><h2>Every fall of 10% or more <span class="hint">click a row to see what you traded</span></h2>${episodeTable(d.episodes)}</section>
    <section class="card"><h2>The worst single days</h2>${dayTable(d.worst_days)}</section>`;
  const draw = () => lineChart(el.querySelector("#ch-under"), [{ name: "Below the best point", color: seriesColor(0),
    points: d.rows.map((r) => ({ x: r.day, y: r.underwater })) }], { yFormat: (v) => pct(v, 0), area: true, height: 200 });
  draw();
  el.querySelectorAll("tr.click[data-ep]").forEach((tr) => {
    tr.onclick = () => el.querySelector(`tr.detail[data-ep="${tr.dataset.ep}"]`).toggleAttribute("hidden");
  });
  return draw;
}

const months = (days) => (days >= 365 ? (days / 365).toFixed(1) + " years" : Math.max(1, Math.round(days / 30.4)) + (days < 46 ? " month" : " months"));
const daysBetween = (a, b) => (Date.parse(b) - Date.parse(a)) / 864e5;

function episodeTable(eps) {
  if (!eps.length) return '<div class="empty">No fall of 10% or more.</div>';
  return `<table class="t"><thead><tr><th>Fall</th><th>From the high</th><th>To the low</th><th class="r">Money lost</th><th>Back to the high</th></tr></thead><tbody>
    ${eps.map((e, i) => `<tr class="click" data-ep="${i}"><td class="num"><b>${pct(e.depth, 0)}</b></td><td>${day(e.peak_day)}</td><td>${day(e.trough_day)}</td>
      <td class="r num">${money(e.money_lost)}</td>
      <td data-v="${e.recovered_day ? e.days_to_recover : 1e9}">${e.recovered_day ? `${months(e.days_to_recover)} after the low` : '<span class="muted">Not yet</span>'}</td></tr>
      <tr class="detail" data-ep="${i}" hidden><td colspan="5">${activityPair(e)}</td></tr>`).join("")}</tbody></table>`;
}

function activity(a) {
  const rows = [["Stock trades", a.stock_trades], ["Stock bought", money(a.stock_bought)], ["Stock sold", money(a.stock_sold)],
    ["Profit taken on stock", signed(a.stock_realized)], ["Option trades", a.option_trades],
    ["Option profit or loss", signed(a.option_realized)], ["Commission", money(a.commission)], ["Money put in", money(a.put_in)]];
  return `<table class="t mini"><tbody>${rows.map(([k, v]) => `<tr><td>${k}</td><td class="r num">${v}</td></tr>`).join("")}</tbody></table>`;
}

function activityPair(e) {
  return `<div class="grid g2"><div><h3 class="sub-h">On the way down (${months(daysBetween(e.peak_day, e.trough_day))})</h3>${activity(e.falling)}</div>
    <div><h3 class="sub-h">${e.recovered_day ? `On the way back up (by ${day(e.recovered_day)})` : "Since the low"}</h3>${activity(e.recovering)}</div></div>`;
}

function dayTable(days) {
  return `<table class="t"><thead><tr><th>Day</th><th class="r">Change</th><th class="r">Worth after</th><th class="r">Option trades that day</th><th class="r">Option result that day</th></tr></thead><tbody>
    ${days.map((x) => `<tr><td>${day(x.day)}</td><td class="r num"><b>${pct(x.return, 1)}</b></td><td class="r num">${money(x.nav)}</td>
      <td class="r num">${x.activity.option_trades || "–"}</td><td class="r num">${x.activity.option_trades ? signed(x.activity.option_realized) : "–"}</td></tr>`).join("")}</tbody></table>`;
}

// ---- Wins and losses ----
let official = false, asPct = false, filter = "", showAll = false, resultsCache = null;

function results(el) {
  el.innerHTML = '<div class="empty">Loading…</div>';
  (resultsCache ? Promise.resolve(resultsCache) : get("/api/results")).then((r) => {
    resultsCache = r;
    if (el.isConnected) drawResults(el, r);
  }).catch((err) => { if (el.isConnected) el.innerHTML = `<div class="empty">${esc(err.message)}</div>`; });
}

const groupsOf = (r) => (official ? r.sectors : r.groups);
const groupOf = (n) => (official ? n.sector : n.group);

function drawResults(el, r) {
  const P = (v) => (v == null ? "–" : pct(v, 0, true));
  const byPct = (a, b) => (b.stock_pct ?? -Infinity) - (a.stock_pct ?? -Infinity);
  const secs = asPct ? [...groupsOf(r)].sort(byPct) : groupsOf(r);
  const best = r.names[0], worst = r.names[r.names.length - 1], topSec = secs[0];
  const sharesRanked = r.names.filter((n) => n.bought >= MIN_BOUGHT && n.stock_pct != null).sort(byPct);
  const top = sharesRanked[0];
  const lede = asPct
    ? `On shares alone, <b>${esc(top.symbol)}</b> did best: ${pctMoney(top.stock_pct)} on the ${money(top.bought)} you paid.
       The best group on shares is <b>${esc(topSec.sector)}</b> (${pctMoney(topSec.stock_pct)}). Options are counted apart, because round trips repeat the premium.`
    : `Your stocks and options made ${plMoney(r.total)} in all: ${plMoney(r.taken)} taken, ${plMoney(r.open)} still open.
       The best group is <b>${esc(topSec.sector)}</b> (${plMoney(topSec.total)}). The best stock is <b>${esc(best.symbol)}</b> (${plMoney(best.total)})
       and the worst is <b>${esc(worst.symbol)}</b> (${plMoney(worst.total)}).`;
  const wins = asPct ? sharesRanked.filter((n) => n.stock_pct > 0).slice(0, 8) : r.names.filter((n) => n.total > 0).slice(0, 8);
  const losses = asPct ? sharesRanked.filter((n) => n.stock_pct < 0).reverse().slice(0, 8) : r.names.filter((n) => n.total < 0).reverse().slice(0, 8);
  el.innerHTML = `<p class="lede">${lede}</p>
    <section class="card" style="margin-bottom:16px"><h2>By group
        <span class="right" style="display:flex;gap:8px"><span class="seg" id="r-unit"><button data-v="0">Dollars</button><button data-v="1">Percent on shares</button></span>
        <span class="seg" id="r-group"><button data-v="0">What they do</button><button data-v="1">Official sectors</button></span></span></h2>
      ${divBars(secs.map((s) => ({ label: `${esc(s.sector)} <span class="muted">${s.names}</span>`, value: asPct ? s.stock_pct ?? 0 : s.total,
        text: asPct ? P(s.stock_pct) : signed(s.total),
        title: `In all ${signed(s.total)}. Shares ${P(s.stock_pct)} on ${money(s.bought || 0)} bought. Best ${s.best.symbol}, worst ${s.worst.symbol}` })))}
      ${how(`<p>"What they do" groups each stock by its business, from <kbd>invest groups set SYM "Group"</kbd>. A stock with no group falls back to its sector.
        A new stock not on it goes to the group nearest its official sector.</p>
        <p>"Official sectors" follow the GICS list, which puts Alphabet and AST SpaceMobile both under Communication Services.</p>
        <p>"Percent on shares" is the result on shares (sales, dividends and what is still open) over all the money spent buying shares.
        A stock bought, sold and bought again counts each purchase. Options are left out of it: buying and selling the same contracts many times
        makes the premium spent far larger than the money at risk.</p>
        <p>The grey number is how many stocks you traded in that group.</p>`)}</section>
    <div class="grid g2" style="margin-bottom:16px">
      <section class="card"><h2>Biggest wins${asPct ? ` <span class="hint">on shares, at least ${money(MIN_BOUGHT)} bought</span>` : ""}</h2>${nameTable(wins)}</section>
      <section class="card"><h2>Biggest losses${asPct ? ` <span class="hint">on shares, at least ${money(MIN_BOUGHT)} bought</span>` : ""}</h2>${nameTable(losses)}</section>
    </div>
    <section class="card"><h2>Every stock you traded <span class="right"><input class="in search" id="r-find" placeholder="Find a stock" value="${esc(filter)}"></span></h2>
      <div id="r-all" class="table-wrap"></div>
      ${how(`<p><b>Taken</b> is profit or loss already locked in: shares sold, options closed or expired, and dividends after tax. IBKR's figures already take commission off.</p>
        <p><b>Still open</b> is the gain or loss on what you hold now, at the last IBKR statement.</p>
        <p><b>On shares</b> is the shares' result over the money spent buying them. <b>On options</b> is the options' result over the premium paid to buy them.</p>
        <p>Margin interest is not split by stock: see the Costs page. IBKR only: a manual account has no trade history in the tracker.</p>`)}</section>`;
  const seg = (id, on, set) => {
    el.querySelectorAll(`#${id} button`).forEach((b) => b.classList.toggle("on", (b.dataset.v === "1") === on));
    el.querySelector("#" + id).onclick = (e) => { const b = e.target.closest("button"); if (b) { set(b.dataset.v === "1"); drawResults(el, r); } };
  };
  seg("r-group", official, (v) => { official = v; });
  seg("r-unit", asPct, (v) => { asPct = v; });
  const all = () => {
    const q = filter.trim().toUpperCase();
    const rows = r.names.filter((n) => !q || n.symbol.includes(q) || (n.name || "").toUpperCase().includes(q));
    const limit = q || showAll ? 0 : 15;
    el.querySelector("#r-all").innerHTML = (rows.length ? fullTable(rows, limit) : '<div class="empty">No stock matches.</div>') +
      (limit && rows.length > limit ? `<button class="btn" id="r-more" style="margin-top:10px">Show all ${rows.length}</button>` : "");
    const more = el.querySelector("#r-more");
    if (more) more.onclick = () => { showAll = true; all(); };
  };
  el.querySelector("#r-find").oninput = (e) => { filter = e.target.value; all(); };
  all();
}

const MIN_BOUGHT = 100;   // percent rankings skip a stock with less than this spent on its shares
const pctMoney = (v) => `<b class="${v < 0 ? "down" : "up"}">${pct(v, 0, true)}</b>`;
const pcell = (v) => (v == null ? '<span class="muted">–</span>' : signed(v, (x) => pct(x, 0, true)));

function divBars(rows) {
  const top = Math.max(...rows.map((x) => Math.abs(x.value)), 1e-9);
  return `<div class="bars-dv">${rows.map((x) => {
    const w = (Math.abs(x.value) / top) * 50;
    return `<div class="bar-dv" title="${esc(x.title || "")}"><div>${x.label}</div>
      <div class="track"><span style="${x.value < 0 ? "right:50%;background:var(--down)" : "left:50%;background:var(--up)"};width:${Math.max(0.4, w)}%"></span></div>
      <div class="v">${x.text ?? signed(x.value)}</div></div>`;
  }).join("")}</div>`;
}

const tick = (n) => `<a href="#/t/${encodeURIComponent(n.symbol)}">${esc(n.symbol)}</a>`;

function nameTable(rows) {
  if (!rows.length) return '<div class="empty">None.</div>';
  return `<table class="t"><thead><tr><th>Stock</th><th>Group</th>${asPct ? '<th class="r">On shares</th><th class="r">Shares bought</th>' : ""}<th class="r">In all</th>${asPct ? "" : '<th class="r">Still open</th>'}</tr></thead><tbody>
    ${rows.map((n) => `<tr><td data-v="${esc(n.symbol)}">${tick(n)}${n.held ? "" : ' <span class="muted small">sold</span>'}</td><td class="muted">${esc(groupOf(n))}</td>
      ${asPct ? `<td class="r num" data-v="${n.stock_pct}"><b>${pcell(n.stock_pct)}</b></td><td class="r num">${money(n.bought)}</td><td class="r num">${signed(n.total)}</td>`
        : `<td class="r num"><b>${signed(n.total)}</b></td><td class="r num">${n.held ? signed(n.open) : "–"}</td>`}</tr>`).join("")}</tbody></table>`;
}

function fullTable(rows, limit) {
  return `<table class="t"${limit ? ` data-limit="${limit}"` : ""}><thead><tr><th>Stock</th><th>Group</th><th class="r">Shares sold</th><th class="r">Options</th><th class="r">Dividends</th>
    <th class="r">Still open</th><th class="r">In all</th><th class="r">On shares</th><th class="r">On options</th></tr></thead><tbody>
    ${rows.map((n, i) => `<tr${limit && i >= limit ? " hidden" : ""}><td data-v="${esc(n.symbol)}">${tick(n)} <span class="muted small">${esc(n.name || "")}</span></td><td class="muted small">${esc(groupOf(n))}</td>
      <td class="r num">${n.stock_taken ? signed(n.stock_taken) : "–"}</td><td class="r num">${n.options ? signed(n.options) : "–"}</td>
      <td class="r num">${n.dividends ? signed(n.dividends) : "–"}</td><td class="r num">${n.held ? signed(n.open) : "–"}</td>
      <td class="r num"><b>${signed(n.total)}</b></td>
      <td class="r num" data-v="${n.stock_pct ?? ""}" title="${n.bought ? `${money(n.bought)} spent on shares` : ""}">${pcell(n.stock_pct)}</td>
      <td class="r num" data-v="${n.options_pct ?? ""}" title="${n.opt_bought ? `${money(n.opt_bought)} of premium paid` : ""}">${pcell(n.options_pct)}</td></tr>`).join("")}</tbody></table>`;
}

// ---- Forecast ----
// The server replays 10 years once per basis and monthly amount. The years slider only cuts that run
// shorter, so dragging it never asks the server for anything.
const ps = { basis: "inception", years: 3, monthly: 0 };
const pcache = new Map();
let pseq = 0, plast = null;

function forecast(el) {
  el.innerHTML = `<p class="lede" id="p-lede">Loading…</p>
    <section class="card">
      <div class="crash-controls">
        <div class="field"><span>Replay days from</span><div class="seg" id="p-basis">
          <button data-v="inception" title="The account's own days since it opened">Since it opened</button><button data-v="12m" title="The account's own days in the last 12 months">Last 12 months</button>
          <button data-v="holdings" title="Today's holdings over 20 years, at today's leverage">Holdings, 20 years</button></div></div>
        <div class="slider"><span>Years ahead</span><input type="range" min="1" max="10" step="1" id="p-years"><output id="o-p-years"></output></div>
        <div class="slider"><span>Put in each month</span><input type="range" min="0" max="3000" step="100" id="p-monthly"><output id="o-p-monthly"></output></div>
      </div>
      ${benchToggle()}
      <div id="p-body"></div></section>`;
  const $ = (id) => el.querySelector("#" + id);
  const sync = () => {
    el.querySelectorAll("#p-basis button").forEach((b) => b.classList.toggle("on", b.dataset.v === ps.basis));
    $("p-years").value = ps.years; $("o-p-years").textContent = ps.years + (ps.years === 1 ? " year" : " years");
    $("p-monthly").value = ps.monthly; $("o-p-monthly").textContent = money(ps.monthly);
  };
  let timer;
  const load = () => { sync(); clearTimeout(timer); timer = setTimeout(() => fetchProjection(el), 250); };
  $("p-basis").onclick = (e) => { const b = e.target.closest("button"); if (b) { ps.basis = b.dataset.v; load(); } };
  $("p-years").oninput = (e) => { ps.years = +e.target.value; sync(); drawProjection(el); };
  $("p-monthly").oninput = (e) => { ps.monthly = +e.target.value; load(); };
  wireBench(el, () => drawProjection(el));
  sync();
  fetchProjection(el);
  return () => drawProjection(el);
}

async function fetchProjection(el) {
  const my = ++pseq, key = `${ps.basis}|${ps.monthly}`;
  let r = pcache.get(key);
  for (let attempt = 0; !r && attempt < 2; attempt++) {
    try { r = await get("/api/projection?" + new URLSearchParams({ basis: ps.basis, monthly: ps.monthly, years: 10 })); }
    catch (err) {
      if (attempt === 0 && err instanceof TypeError) { await new Promise((ok) => setTimeout(ok, 600)); continue; }
      if (my === pseq && el.isConnected) el.querySelector("#p-body").innerHTML = `<div class="empty">${err instanceof TypeError
        ? "The tracker's server did not answer. Close this window and open Soroban again." : esc(err.message)}</div>`;
      return;
    }
  }
  pcache.set(key, r);
  if (my !== pseq || !el.isConnected) return;
  plast = r;
  drawProjection(el);
}

function drawProjection(el) {
  const r = plast, body = el?.querySelector("#p-body");
  if (!r || !body || !el.isConnected) return;
  if (r.error) { body.innerHTML = `<div class="empty">${esc(r.error)}</div>`; return; }
  const n = ps.years * 12 + 1, months = r.months.slice(0, n), e = months[months.length - 1];
  const put = r.monthly * ps.years * 12, when = ps.years === 1 ? "a year" : `${ps.years} years`;
  const benches = shownBench(r.bench).map((s) => [s, r.bench[s]]);
  const at = (k) => benches.map(([s, b]) => `${s} ${money(b[k][n - 1])}`).join(", ");
  el.querySelector("#p-lede").innerHTML = `If the past repeats, in ${when} the account is most likely worth about <b>${money(e.p50)}</b>.
    <b>${pct(e.called, 0)}</b> of the replays hit a margin call on the way.${benches.length
      ? ` The same money in a fund with no loan: ${benches.map(([s, b]) => `${s} <b>${money(b.p50[n - 1])}</b>`).join(", ")}.` : ""}`;
  body.innerHTML = `<div class="grid g4" style="margin:6px 0 14px">
      <div class="tile"><div class="label">Middle outcome</div><div class="value">${money(e.p50)}</div>
        <div class="foot">from ${money(r.start_equity)}${put ? ` plus ${money(put)} put in` : ""}${benches.length ? `. ${at("p50")}` : ""}</div></div>
      <div class="tile"><div class="label">Bad case (1 in 10)</div><div class="value">${money(e.p10)}</div><div class="foot">or less${benches.length ? `. ${at("p10")}` : ""}</div></div>
      <div class="tile"><div class="label">Good case (1 in 10)</div><div class="value">${money(e.p90)}</div><div class="foot">or more${benches.length ? `. ${at("p90")}` : ""}</div></div>
      <div class="tile"><div class="label">Hit a margin call</div><div class="value">${pct(e.called, 0)}</div>
        <div class="foot">${r.called_1y != null && ps.years > 1 ? `${pct(r.called_1y, 0)} in the first year. ` : ""}The funds have no loan to call.</div></div>
    </div>
    <div id="ch-proj"></div>
    ${how(`<p>The tracker takes the days from ${esc(r.basis_text)} (${day(r.history_from)} on, ${r.history_days.toLocaleString("en-US")} days, ${pct(r.history_yearly, 1, true)} a year).
      It strings month-long runs of them together at random, 2,000 times, and follows the account's worth each time. This replays the past. It is not a promise.</p>
      <p>The QQQ and SPY lines do the same with each fund's own days over the same stretch${benches.length ? ` (${benches.map(([s, b]) => `${s} ${pct(b.yearly, 1, true)} a year`).join(", ")})` : ""}.
      They start from the same ${money(r.start_equity)} with the same deposits, but with no loan.</p>
      <p>A replay counts as called when the worth drops below ${money(r.call_level_now)}. There, IBKR's maintenance equals the worth, with the loan at today's ${money(r.loan)}${r.monthly ? " less what you put in" : ""}.
      It assumes the loan and the trading stay as they were. A real call would sell holdings. A replay does not.</p>`)}`;
  const pts = (k) => months.map((m) => ({ x: m.day, y: m[k] }));
  const band = (lo, hi) => months.map((m) => ({ x: m.day, lo: m[lo], hi: m[hi] }));
  lineChart(body.querySelector("#ch-proj"), [
    { name: "Your account, middle outcome", color: seriesColor(0), points: pts("p50") },
    ...benches.map(([sym, b]) => ({ name: `${sym}, no loan`, color: BENCH_COLOR[sym], points: months.map((m, i) => ({ x: m.day, y: b.p50[i] })) })),
    { name: "Money in", color: seriesColor(2), points: pts("put_in"), dash: true },
    { name: "Margin call level", color: "var(--critical)", points: pts("call_level"), dash: true },
  ], { zeroBased: true, height: 300, yFormat: (v) => compact(v),
    bands: [{ name: "8 replays in 10", color: seriesColor(0), opacity: 0.12, points: band("p10", "p90") },
      { name: "Half the replays", color: seriesColor(0), opacity: 0.2, points: band("p25", "p75") }] });
}
