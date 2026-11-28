// "Crash in one stock" on the Stress page: the stock's own worst falls, where IBKR calls the loan,
// and what it takes to survive a fall a little worse than its worst. Numbers come from /api/risk.
import { get, esc, money, compact, pct, sev, day, how, NO_FLEX_TEXT } from "../ui.js";
import { niceTicks } from "../charts.js";

let cs = { symbol: null, fall: null, start: "ath", buffer: 0 };
let seq = 0;

export async function mountCrash(el) {
  el.innerHTML = `<p class="lede" id="c-lede">Loading…</p><section class="card" style="margin-bottom:16px">
    <div class="crash-controls">
      <label class="field"><span>Stock</span><select class="in" id="c-sym"></select></label>
      <div class="field"><span>Fall measured from</span><div class="seg" id="c-start">
        <button data-v="ath">Its all-time high</button><button data-v="today">Today's price</button></div></div>
      <div class="slider with-btn"><span>Fall</span><input type="range" min="10" max="95" step="1" id="c-fall"><output id="o-c-fall"></output>
        <button class="chip" id="c-reset" title="Its worst fall since listing plus 5 points">Worst + 5</button></div>
      <div class="slider"><span>Safety margin</span><input type="range" min="0" max="20" step="1" id="c-buf"><output id="o-c-buf"></output></div>
    </div>
    <div id="c-body"><div class="empty">Loading…</div></div>
  </section>`;
  const $ = (id) => el.querySelector("#" + id);
  let timer;
  const load = () => { clearTimeout(timer); timer = setTimeout(() => fetchDraw(el), 120); };
  $("c-sym").onchange = (e) => { cs = { ...cs, symbol: e.target.value, fall: null }; load(); };
  $("c-start").onclick = (e) => {
    const b = e.target.closest("button"); if (!b) return;
    cs = { ...cs, start: b.dataset.v }; load();
  };
  $("c-fall").oninput = (e) => { cs.fall = +e.target.value / 100; $("o-c-fall").textContent = "−" + e.target.value + "%"; load(); };
  $("c-buf").oninput = (e) => { cs.buffer = +e.target.value / 100; $("o-c-buf").textContent = e.target.value + " pts"; load(); };
  $("c-reset").onclick = () => { cs.fall = null; load(); };
  await fetchDraw(el);
}

async function fetchDraw(el) {
  const my = ++seq;
  const q = new URLSearchParams({ start: cs.start, buffer: cs.buffer });
  if (cs.symbol) q.set("symbol", cs.symbol);
  if (cs.fall != null) q.set("fall", cs.fall);
  let r;
  try { r = await get("/api/risk?" + q); } catch (err) {
    el.querySelector("#c-body").innerHTML = `<div class="empty">${esc(err.message)}</div>`; return;
  }
  if (my !== seq || !el.isConnected) return;
  if (r.no_flex) { el.innerHTML = `<section class="card"><div class="empty">${NO_FLEX_TEXT}</div></section>`; return; }
  draw(el, r);
}

function draw(el, r) {
  const $ = (id) => el.querySelector("#" + id);
  cs.symbol = r.symbol;
  $("c-sym").innerHTML = r.choices.map((s) => `<option ${s === r.symbol ? "selected" : ""}>${esc(s)}</option>`).join("");
  el.querySelectorAll("#c-start button").forEach((b) => b.classList.toggle("on", b.dataset.v === r.start));
  const fallPts = Math.round(r.scenario_fall * 100);
  $("c-fall").value = fallPts; $("o-c-fall").textContent = "−" + fallPts + "%";
  $("c-buf").value = Math.round(r.buffer * 100); $("o-c-buf").textContent = Math.round(r.buffer * 100) + " pts";

  const h = r.history, sc = r.scenario, d = sc.defend, sym = esc(r.symbol);
  const startWord = r.start === "ath" ? `its all-time high of ${priceText(r.high)}` : `today's ${priceText(r.price)}`;
  const fallWhy = r.fall_is_default && h.history
    ? `Its worst fall since ${h.first_day.slice(0, 4)} was ${pct(h.worst, 1)}. The test adds ${Math.round(r.extra * 100)} points.`
    : "You set this fall with the slider.";
  const callTile = r.call
    ? `<div class="value">${priceText(r.call.price)}</div>
       <div class="foot">${pct(r.call.fall, 0)} below today. ${pct(-r.call.from_high, 0)} below the all-time high.</div>`
    : `<div class="value">No call</div><div class="foot">Even a fall to zero leaves equity above what IBKR needs.</div>`;
  const outcome = sc.called
    ? sev("high", `IBKR calls the loan. Equity ${money(sc.after.equity)} is under the ${money(sc.after.required)} it needs.`)
    : `<span class="st good">Survives. Equity ${money(sc.after.equity)} stays above the ${money(sc.after.required)} IBKR needs.</span>`;
  const bufWord = r.buffer > 0 ? ` and a further ${Math.round(r.buffer * 100)} points` : "";
  const way = (title, amount, short, saved, how) => `<div class="tile">
      <div class="label">${title}</div>
      <div class="value">${d.needed ? money(amount) : "Nothing"}</div>
      <div class="foot">${!d.needed ? "The account already survives this fall." : short ? "Even all of it is not enough on its own." : `${how} Saves about ${money(saved)} a year in interest at ${r.loan_rate.toFixed(2)}%.`}</div></div>`;

  $("c-lede").innerHTML = !r.call ? `Even if ${sym} falls to zero, IBKR does not call the loan.`
    : `IBKR calls the loan if ${sym} falls <b>${pct(r.call.fall, 0)}</b>, to <b>${priceText(r.call.price)}</b>.
       ${sc.called && d.needed ? `To survive this test (${sym} at ${priceText(sc.target_price)}), you would need <b>${money(d.deposit)}</b> put in, or <b>${money(d.sell_stock)}</b> of ${sym} sold now.`
         : `The account survives this test (${sym} at ${priceText(sc.target_price)}).`}`;
  $("c-body").innerHTML = `
    <div class="grid g3" style="margin:14px 0">
      <div class="tile"><div class="label">${sym} today</div><div class="value">${priceText(r.price)}</div>
        <div class="foot">${h.history ? `${pct(-h.from_high, 0)} below its high of ${priceText(h.high)} on ${day(h.high_day)}.` : "No price history stored."}</div></div>
      <div class="tile"><div class="label">IBKR calls the loan at</div>${callTile}</div>
      <div class="tile"><div class="label">This test: ${sym} at ${priceText(sc.target_price)}</div>
        <div class="value">${pct(sc.fall_from_today, 0)} below today</div>
        <div class="foot">A ${pct(r.scenario_fall, 0)} fall from ${startWord}. ${fallWhy}</div></div>
    </div>
    <div style="margin-bottom:12px">${outcome}</div>
    <div class="grid g-main">
      <div><div id="c-chart"></div>
        ${how(`<p>The dotted line marks the same ${pct(r.scenario_fall, 0)} fall measured from ${r.start === "ath" ? "today's price" : "the all-time high"}: ${priceText(r.other.target_price)}.</p>
          <p>${r.calibration
          ? `IBKR asks ${pct(r.maintenance_effective, 1)} of positions in maintenance (${esc(r.calibration.source)}, ${day(r.calibration.day)}). The test keeps that share as prices fall.`
          : `Maintenance is ${pct(r.maintenance_default, 0)} of each position. IBKR can ask more for one large holding, so the real call can come sooner.`}</p>
          <p>IBKR only. The other holdings fall by how much they moved with ${sym} over the last two years.</p>`)}</div>
      <div><h3 class="sub-h">Its worst falls</h3>${episodes(h)}</div>
    </div>
    <h3 class="sub-h" style="margin-top:18px">To survive this test${bufWord}, do one of these now</h3>
    <div class="grid g3">
      ${way("Deposit cash", d.deposit, false, sc.interest_saved.deposit, "The loan shrinks by the same amount.")}
      ${way(`Sell ${sym}`, d.sell_stock, d.sell_stock_short, sc.interest_saved.sell_stock, `About ${Math.ceil(d.sell_stock / r.price)} shares at today's price.`)}
      ${way("Sell every holding a little", d.sell_all, d.sell_all_short, sc.interest_saved.sell_all, `The same share of each, ${pct(d.sell_all / r.account.positions, 0)} of all positions.`)}
    </div>
    <details style="margin-top:14px"><summary class="small muted">How each holding moves in this test</summary>${betas(r)}</details>`;
  chart($("c-chart"), r);
}

const priceText = (v) => (v == null ? "–" : "$" + (v >= 100 ? v.toFixed(0) : v.toFixed(2)));

function episodes(h) {
  if (!h.history || !h.episodes.length) return '<div class="empty">No price history stored.</div>';
  return `<table class="t"><thead><tr><th>From the high on</th><th class="r">Fall</th><th>Low on</th><th>Back to the high</th></tr></thead><tbody>
    ${h.episodes.map((e) => `<tr><td>${day(e.peak_day)}</td><td class="r num">${pct(e.depth, 1)}</td><td>${day(e.trough_day)}</td>
      <td data-v="${e.recovered_day ? e.days_to_recover : 1e9}">${e.recovered_day ? `${day(e.recovered_day)} <span class="muted">(${years(e.days_to_recover)} after the low)</span>` : '<span class="muted">Not yet</span>'}</td></tr>`).join("")}
    </tbody></table>`;
}

const years = (days) => (days >= 365 ? (days / 365).toFixed(1) + " years" : Math.round(days / 30.4) + " months");

function betas(r) {
  return `<table class="t"><thead><tr><th>Holding</th><th class="r">Value</th><th class="r">Moves per 1% fall</th><th>From</th></tr></thead><tbody>
    ${r.names.map((n) => `<tr><td>${esc(n.symbol)}</td><td class="r num">${money(n.value)}</td><td class="r num">${n.beta.toFixed(2)}%</td>
      <td class="muted">${n.beta_how === "measured" ? `${n.beta_weeks} weeks of prices` : esc(n.beta_how)}</td></tr>`).join("")}</tbody></table>`;
}

// x: the stock's price from today down to a 90% fall; y: IBKR equity and the maintenance IBKR needs.
function chart(el, r) {
  const W = el.clientWidth || 700, H = 260, m = { l: 58, r: 16, t: 14, b: 30 };
  const pts = r.curve;
  const ticks = niceTicks(Math.min(0, ...pts.map((p) => p.equity)), Math.max(...pts.map((p) => Math.max(p.equity, p.required))));
  const lo = ticks[0], hi = ticks[ticks.length - 1];
  const X = (f) => m.l + (f / 0.9) * (W - m.l - m.r), Y = (v) => m.t + (1 - (v - lo) / (hi - lo)) * (H - m.t - m.b);
  const path = (k) => pts.map((p, i) => `${i ? "L" : "M"}${X(p.fall).toFixed(1)},${Y(p[k]).toFixed(1)}`).join("");
  const xt = [0, 0.15, 0.3, 0.45, 0.6, 0.75, 0.9];
  const mark = (f, label, color, dash, row) => f == null || f > 0.9 ? "" : `
    <line x1="${X(f)}" x2="${X(f)}" y1="${m.t}" y2="${H - m.b}" stroke="${color}" stroke-width="1.5" ${dash ? `stroke-dasharray="${dash}"` : ""}/>
    <text x="${X(f) + (X(f) > W - 170 ? -6 : 6)}" y="${m.t + 14 + row * 16}" text-anchor="${X(f) > W - 170 ? "end" : "start"}" fill="var(--text-primary)" font-size="12">${label}</text>`;
  const call = r.call ? r.call.fall : null;
  el.innerHTML = `<div class="legend"><span><i style="background:var(--series-1)"></i>IBKR equity</span><span><i style="background:var(--series-2)"></i>What IBKR needs to keep the loan open</span></div>
    <div class="chart"><svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="IBKR equity against the maintenance margin as ${esc(r.symbol)} falls">
    <g class="grid">${ticks.map((t) => `<line x1="${m.l}" x2="${W - m.r}" y1="${Y(t)}" y2="${Y(t)}"/>`).join("")}</g>
    <g class="axis">${ticks.map((t) => `<text x="${m.l - 8}" y="${Y(t) + 4}" text-anchor="end">${compact(t)}</text>`).join("")}
      ${xt.map((f) => `<text x="${X(f)}" y="${H - 8}" text-anchor="middle">${f ? priceText(r.price * (1 - f)) : "today"}</text>`).join("")}</g>
    ${call != null ? `<rect x="${X(call)}" y="${m.t}" width="${X(0.9) - X(call)}" height="${H - m.t - m.b}" fill="var(--critical)" opacity=".07"/>` : ""}
    <path d="${path("required")}" fill="none" stroke="var(--series-2)" stroke-width="2"/>
    <path d="${path("equity")}" fill="none" stroke="var(--series-1)" stroke-width="2"/>
    ${mark(call, `Call at ${priceText(r.call?.price)}`, "var(--critical)", "4 3", 0)}
    ${mark(r.scenario.fall_from_today, `This test: ${priceText(r.scenario.target_price)}`, "var(--text-primary)", "", 1)}
    ${mark(r.other.fall_from_today, `Other start: ${priceText(r.other.target_price)}`, "var(--text-muted)", "2 3", 2)}
    </svg></div>`;
}
