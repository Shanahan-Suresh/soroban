// What-if: move the market, a sector or one name, and see equity, leverage and the margin-call distance.
// Every number is computed here from the current positions; nothing is saved.
import { overview, esc, money, compact, pct, sev, signed, onResize, tabs, how, noFlex } from "../ui.js";
import { niceTicks } from "../charts.js";
import { mountCrash } from "./crash.js";

// The name presets use the largest holding, which is the one a single fall hurts most.
const presets = (top) => [
  { label: "Market −20%", market: -20, sector: 0, name: 0 },
  { label: "2022-style tech fall", market: -15, sectorKey: "Information Technology", sector: -20, nameKey: top, name: -25 },
  { label: `${top} −30% alone`, market: 0, sector: 0, nameKey: top, name: -30 },
  { label: "Crash −35%", market: -35, sector: 0, name: 0 },
];
let PRESETS = presets("");
let s = { market: 0, sectorKey: "Information Technology", sector: 0, nameKey: null, name: 0, maint: 25 };

export async function render(main) {
  const d = await overview();
  if (!d.accounts.some((a) => a.id === "ibkr")) { main.innerHTML = noFlex("Stress test"); return; }
  const maint = d.maintenance?.rate ?? d.rules.maintenance_margin;
  if (!s.maintSet && maint) s.maint = Math.round(maint * 100);
  const tradeable = d.accounts.filter((a) => a.kind === "tradeable");
  const sectors = d.by_sector.map((x) => x.key);
  const names = d.holdings.map((h) => h.symbol);
  if (!sectors.includes(s.sectorKey)) s.sectorKey = sectors[0];
  if (!names.includes(s.nameKey)) s.nameKey = names[0];
  PRESETS = presets(names[0] || "");

  // One row per account line: value, sector, underlying symbol.
  const lines = d.holdings.flatMap((h) => h.lines
    .map((l) => ({ ...l, sym: h.symbol, sector: h.sector || "Untagged" })));

  const scenario = (st) => {
    const move = (l) => (1 + st.market / 100) * (l.sector === st.sectorKey ? 1 + st.sector / 100 : 1) * (l.sym === st.nameKey ? 1 + st.name / 100 : 1);
    const per = {};
    for (const a of tradeable) {
      const ls = lines.filter((l) => l.account_id === a.id);
      const before = ls.reduce((x, l) => x + l.value_usd, 0);
      const after = ls.reduce((x, l) => x + l.value_usd * move(l), 0);
      const cash = a.equity_usd - (a.positions_usd || 0);   // negative when on margin
      per[a.id] = { before, after, equity: after + cash, loan: a.loan_usd || 0 };
    }
    const byName = d.holdings.map((h) => ({ sym: h.symbol, before: h.value_usd,
      after: h.lines.reduce((x, l) => x + l.value_usd * move({ ...l, sym: h.symbol, sector: h.sector || "Untagged" }), 0) }));
    const pos = Object.values(per).reduce((x, p) => x + p.after, 0);
    const eq = Object.values(per).reduce((x, p) => x + p.equity, 0);
    return { per, byName, pos, eq, lev: eq > 0 ? pos / eq : Infinity };
  };

  // Uniform fall from here at which IBKR equity drops under the maintenance share of positions.
  const marginFall = (st) => {
    const r = scenario(st).per.ibkr;
    if (!r || !r.loan) return null;
    const m = st.maint / 100;
    return Math.max(0, 1 - r.loan / (r.after * (1 - m)));
  };

  main.innerHTML = `<div class="page">
    <div class="page-head"><div><h1>Stress test</h1>
      <div class="sub">What a fall does to the IBKR account, and where IBKR calls the loan. Nothing here is saved.</div></div></div>
    <div id="stress-tabs"></div></div>`;
  const evenHtml = `<p class="lede" id="even-lede"></p>
    <div class="grid g-main" style="margin-bottom:16px">
      <section class="card">
        <h2>Scenario <span class="right chips" id="presets">${PRESETS.map((p, i) => `<button class="chip" data-p="${i}">${p.label}</button>`).join("")}<button class="chip" data-p="reset">Reset</button></span></h2>
        <div class="slider"><span>Whole market</span><input type="range" min="-60" max="30" step="1" id="market"><output id="o-market"></output></div>
        <div class="slider"><select class="in" id="sectorKey">${sectors.map((x) => `<option>${esc(x)}</option>`).join("")}</select>
          <input type="range" min="-60" max="30" step="1" id="sector"><output id="o-sector"></output></div>
        <div class="slider"><select class="in" id="nameKey">${names.map((x) => `<option>${esc(x)}</option>`).join("")}</select>
          <input type="range" min="-70" max="50" step="1" id="name"><output id="o-name"></output></div>
        <div class="slider"><span>Maintenance margin</span><input type="range" min="15" max="50" step="1" id="maint"><output id="o-maint"></output></div>
        ${how(`<p>Moves stack: a stock in the chosen sector takes the market, sector and stock moves together. Options move one for one with their stock, which understates their swing.</p>
          <p>IBKR asks for at least 25% maintenance on most US stocks, and more on concentrated or volatile ones. The slider starts at ${esc(d.maintenance?.source || "the 25% rule")}.</p>`)}
      </section>
      <section class="card"><h2>After the move</h2><div id="out" class="grid g2"></div></section>
    </div>
    <div class="grid g-main">
      <section class="card"><h2>IBKR equity as the market falls <span class="hint">with today's scenario applied first</span></h2><div id="curve"></div></section>
      <section class="card"><h2>Biggest changes</h2><div id="names"></div></section>
    </div>`;

  const $ = (id) => main.querySelector("#" + id);
  const sync = () => {
    for (const k of ["market", "sector", "name", "maint"]) { $(k).value = s[k]; $("o-" + k).textContent = k === "maint" ? s[k] + "%" : (s[k] > 0 ? "+" : "") + s[k] + "%"; }
    $("sectorKey").value = s.sectorKey; $("nameKey").value = s.nameKey;
    draw();
  };
  const draw = () => {
    const base = scenario({ ...s, market: 0, sector: 0, name: 0 }), now = scenario(s);
    const ib = now.per.ibkr, ib0 = base.per.ibkr;
    const fall = marginFall(s);
    const call = ib && ib.equity < ib.after * (s.maint / 100);
    $("out").innerHTML = `
      <div class="tile"><div class="label">Positions</div><div class="value">${money(now.pos)}</div><div class="foot">${signed(now.pos - base.pos)}</div></div>
      <div class="tile"><div class="label">Accessible equity</div><div class="value">${money(now.eq)}</div><div class="foot">${signed(now.eq - base.eq)} · ${pct(now.eq / base.eq - 1, 1, true)}</div></div>
      <div class="tile"><div class="label">IBKR leverage</div><div class="value">${ib && ib.equity > 0 ? (ib.after / ib.equity).toFixed(2) + "×" : "Wiped out"}</div>
        <div class="foot">from ${ib0 ? (ib0.after / ib0.equity).toFixed(2) : "–"}× · cap ${d.rules.leverage_cap}×</div></div>
      <div class="tile"><div class="label">Margin call</div><div class="value" style="font-size:20px">${call ? sev("high", "Called") : fall == null ? "No loan" : `${pct(fall, 0)} further fall`}</div>
        <div class="foot">${call ? `Equity ${money(ib.equity)} is under ${s.maint}% of positions` : fall != null ? "An even fall across IBKR from this point" : ""}</div></div>`;
    const moved = s.market || s.sector || s.name;
    $("even-lede").innerHTML = call ? `With these moves IBKR calls the loan. Equity <b>${money(ib.equity)}</b> is under ${s.maint}% of positions.`
      : fall == null ? "IBKR has no loan, so no fall brings a margin call."
      : `If everything in IBKR falls <b>${pct(fall, 0)}</b> more from ${moved ? "this scenario" : "today"}, IBKR calls the loan.`;
    curve(scenario, s, $("curve"));
    const rows = now.byName.map((r) => ({ ...r, diff: r.after - r.before })).filter((r) => Math.abs(r.diff) > 0.5).sort((a, b) => a.diff - b.diff).slice(0, 10);
    $("names").innerHTML = rows.length ? `<table class="t"><thead><tr><th>Name</th><th class="r">Before</th><th class="r">After</th><th class="r">Change</th></tr></thead><tbody>
      ${rows.map((r) => `<tr><td><a class="sym" href="#/t/${encodeURIComponent(r.sym)}">${esc(r.sym)}</a></td><td class="r num">${money(r.before)}</td><td class="r num">${money(r.after)}</td><td class="r">${signed(r.diff)}</td></tr>`).join("")}</tbody></table>`
      : '<div class="empty">Move a slider to see the effect on each name.</div>';
  };
  const mountEven = (el) => {
  el.innerHTML = evenHtml;
  for (const k of ["market", "sector", "name", "maint"]) $(k).oninput = (e) => { s[k] = +e.target.value; if (k === "maint") s.maintSet = true; sync(); };
  $("sectorKey").onchange = (e) => { s.sectorKey = e.target.value; sync(); };
  $("nameKey").onchange = (e) => { s.nameKey = e.target.value; sync(); };
  $("presets").onclick = (e) => {
    const b = e.target.closest("button"); if (!b) return;
    const p = b.dataset.p === "reset" ? { market: 0, sector: 0, name: 0 } : PRESETS[+b.dataset.p];
    s = { ...s, sector: 0, name: 0, ...p };
    if (p.sectorKey && sectors.includes(p.sectorKey)) s.sectorKey = p.sectorKey;
    if (p.nameKey && names.includes(p.nameKey)) s.nameKey = p.nameKey;
    sync();
  };
  sync();
  };
  let redraw = () => {};
  tabs(main.querySelector("#stress-tabs"), "stress", [
    { id: "crash", label: "Crash in one stock" }, { id: "even", label: "Whole account falls" },
  ], (id, el) => {
    if (id === "crash") { el.innerHTML = '<div id="crash"></div>'; redraw = () => {}; mountCrash(el.firstChild); }
    else { mountEven(el); redraw = draw; }
  });
  onResize(() => redraw());
}

// x: extra even market fall 0..60%; two USD series on one axis: IBKR equity and the maintenance it needs.
function curve(scenario, s, el) {
  const W = el.clientWidth || 700, H = 240, m = { l: 58, r: 16, t: 12, b: 30 };
  const pts = [];
  for (let f = 0; f <= 60; f += 1) {
    const ib = scenario({ ...s, market: (1 + s.market / 100) * (1 - f / 100) * 100 - 100 }).per.ibkr;
    if (!ib) { el.innerHTML = '<div class="empty">No IBKR positions.</div>'; return; }
    pts.push({ f, eq: ib.equity, need: ib.after * (s.maint / 100) });
  }
  const ticks = niceTicks(Math.min(0, ...pts.map((p) => p.eq)), Math.max(...pts.map((p) => Math.max(p.eq, p.need))));
  const lo = ticks[0], hi = ticks[ticks.length - 1];
  const X = (f) => m.l + (f / 60) * (W - m.l - m.r), Y = (v) => m.t + (1 - (v - lo) / (hi - lo)) * (H - m.t - m.b);
  const path = (k) => pts.map((p, i) => `${i ? "L" : "M"}${X(p.f).toFixed(1)},${Y(p[k]).toFixed(1)}`).join("");
  const cross = pts.find((p) => p.eq < p.need);
  el.innerHTML = `<div class="legend"><span><i style="background:var(--series-1)"></i>IBKR equity</span><span><i style="background:var(--series-2)"></i>Maintenance needed (${s.maint}% of positions)</span></div>
    <div class="chart"><svg viewBox="0 0 ${W} ${H}" height="${H}" role="img" aria-label="Equity against maintenance margin as the market falls">
    <g class="grid">${ticks.map((t) => `<line x1="${m.l}" x2="${W - m.r}" y1="${Y(t)}" y2="${Y(t)}"/>`).join("")}</g>
    <g class="axis">${ticks.map((t) => `<text x="${m.l - 8}" y="${Y(t) + 4}" text-anchor="end">${compact(t)}</text>`).join("")}
      ${[0, 10, 20, 30, 40, 50, 60].map((f) => `<text x="${X(f)}" y="${H - 8}" text-anchor="middle">${f ? "−" + f + "%" : "now"}</text>`).join("")}</g>
    ${cross ? `<rect x="${X(cross.f)}" y="${m.t}" width="${X(60) - X(cross.f)}" height="${H - m.t - m.b}" fill="var(--critical)" opacity=".08"/>
      <line x1="${X(cross.f)}" x2="${X(cross.f)}" y1="${m.t}" y2="${H - m.b}" stroke="var(--critical)" stroke-dasharray="4 3"/>
      <text x="${X(cross.f) + 6}" y="${m.t + 14}" fill="var(--text-primary)" font-size="12">Margin call at a further ${cross.f}% fall</text>` : ""}
    <path d="${path("need")}" fill="none" stroke="var(--series-2)" stroke-width="2"/>
    <path d="${path("eq")}" fill="none" stroke="var(--series-1)" stroke-width="2"/>
    </svg></div>`;
}
