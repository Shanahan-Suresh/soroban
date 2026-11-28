import { get, overview, post, esc, pct, day, ago, icon, toast, REVIEW_LABEL } from "../ui.js";
import { item } from "./overview.js";

const KINDS = [["all", "All"], ["review", "Reports"], ["thesis", "Theses"], ["risk", "Risk"], ["agent", "From agents"], ["calendar", "Calendar"]];
const KIND_OF = (k) => /review/.test(k) ? "review" : /thesis/.test(k) ? "thesis" :
  /concentration|sector|leverage|valuation/.test(k) ? "risk" : /proposal|alert|trigger/.test(k) ? "agent" : /earnings|option/.test(k) ? "calendar" : "other";
let kind = "all";

export async function render(main) {
  const [ov, rv] = await Promise.all([overview(), get("/api/reviews")]);
  const reload = () => render(main);
  const done = new Map(rv.reviews.map((r) => [`${r.symbol}|${r.fiscal_year}|${r.item}`, r]));
  const filing = new Map(rv.filings.map((f) => [`${f.symbol}|${f.fiscal_year}`, f]));
  const held = ov.holdings.filter((h) => h.review);
  const mainItem = (h) => (h.type === "etf" ? "holdings" : "10k");
  const readCount = held.filter((h) => done.has(`${h.symbol}|${h.review.fiscal_year}|${mainItem(h)}`)).length;
  const readWeight = held.filter((h) => done.has(`${h.symbol}|${h.review.fiscal_year}|${mainItem(h)}`)).reduce((s, h) => s + h.weight, 0);
  const withThesis = held.filter((h) => h.thesis).length;
  const freshThesis = held.filter((h) => h.thesis && (Date.now() - Date.parse(h.thesis.written_at)) / (30.44 * 864e5) <= ov.rules.thesis_max_age_months).length;
  const windowDays = ov.rules.earnings_window_days;
  const heldSymbols = new Set(ov.holdings.map((h) => h.symbol));
  const soon = rv.events.filter((e) => e.kind === "earnings" && heldSymbols.has(e.symbol));

  const cell = (h, it) => {
    const etf = h.type === "etf";
    if (!etf && it === "holdings") return '<td class="muted" style="text-align:center">·</td>';
    const key = `${h.symbol}|${h.review.fiscal_year}|${it}`, r = done.get(key);
    return `<td style="text-align:center"><button class="btn ghost sm tick ${r ? "on" : ""}" data-key="${esc(key)}"
      title="${r ? `Read ${day(r.done_on)}. Click to unmark.` : `Mark ${REVIEW_LABEL[it].toLowerCase()} as read`}">${icon(r ? "checkCircle" : "circle",
      `style="color:${r ? "var(--good)" : "var(--text-muted)"}"`)}</button></td>`;
  };
  const sorted = [...held].sort((a, b) => b.weight - a.weight);

  main.innerHTML = `<div class="page">
    <div class="page-head"><div><h1>Reviews</h1>
      <div class="sub">Your reading for each holding's latest fiscal year, and everything the Health check wants you to look at.</div></div></div>

    <section class="hero" style="grid-template-columns:repeat(4,minmax(0,1fr))">
      <div class="tile"><div class="label">Latest annual reports read</div><div class="value">${readCount} <span class="muted" style="font-size:16px">of ${held.length}</span></div>
        <div class="foot">Covering ${pct(readWeight, 0)} of positions</div>
        <div class="split-bar"><span style="flex:${readWeight};background:var(--good)"></span><span style="flex:${Math.max(0, 1 - readWeight)};background:var(--surface-3)"></span></div></div>
      <div class="tile"><div class="label">Holdings with a thesis</div><div class="value">${withThesis} <span class="muted" style="font-size:16px">of ${held.length}</span></div>
        <div class="foot">${freshThesis} written in the last ${ov.rules.thesis_max_age_months} months</div></div>
      <div class="tile"><div class="label">Earnings in the next ${windowDays} days</div>
        <div class="value">${soon.filter((e) => (Date.parse(e.day) - Date.now()) / 864e5 <= windowDays).length}</div>
        <div class="foot">${soon[0] ? `Next: ${esc(soon[0].symbol)} on ${day(soon[0].day, false)}` : "No dates known"}</div></div>
      <div class="tile"><div class="label">Open items</div><div class="value">${ov.health.length}</div>
        <div class="foot">${ov.health.filter((h) => h.severity === "high").length} act now · ${ov.health.filter((h) => h.severity === "medium").length} look soon</div></div>
    </section>

    <section class="card" style="margin-bottom:16px">
      <h2>Reading tracker <span class="hint">click a circle to mark it read; each name uses its own latest fiscal year</span></h2>
      <div class="table-wrap"><table class="t">
        <thead><tr><th>Holding</th><th class="r">Weight</th><th>Year</th><th style="text-align:center">Annual report</th>
          <th style="text-align:center">Thesis check</th><th>Filing</th><th>Next earnings</th></tr></thead>
        <tbody>${sorted.map((h) => {
          const f = filing.get(`${h.symbol}|${h.review.fiscal_year}`);
          return `<tr><td><a class="sym" href="#/t/${encodeURIComponent(h.symbol)}">${esc(h.symbol)}</a><span class="sym-name">${esc(h.name || "")}</span></td>
            <td class="r num">${pct(h.weight)}</td>
            <td class="small">FY${h.review.fiscal_year}${!h.review.done && h.review.overdue ? `<span class="sym-name" style="color:var(--serious)">owed since ${day(h.review.due, false)}</span>` : ""}</td>
            ${cell(h, h.type === "etf" ? "holdings" : "10k")}${cell(h, "thesis")}
            <td class="small">${f ? `<a href="${esc(f.url)}" target="_blank" rel="noopener">${esc(f.form)}</a>` : '<span class="muted">–</span>'}</td>
            <td class="small">${h.next_earnings ? `${day(h.next_earnings, false)} <span class="muted">${ago(h.next_earnings)}</span>` : '<span class="muted">–</span>'}</td></tr>`;
        }).join("")}</tbody></table></div>
    </section>

    <section class="card">
      <h2>Everything the Health check flags <span class="right chips" id="kinds">${KINDS.map(([k, l]) => `<button class="chip ${k === kind ? "on" : ""}" data-k="${k}">${l}</button>`).join("")}</span></h2>
      <div class="items" id="items"></div>
    </section>
  </div>`;

  const drawItems = () => {
    const list = ov.health.filter((h) => kind === "all" || KIND_OF(h.kind) === kind);
    main.querySelector("#items").innerHTML = list.map(item).join("") || '<div class="empty">Nothing in this group.</div>';
  };
  drawItems();
  main.querySelector("#kinds").onclick = (e) => { const b = e.target.closest("button"); if (!b) return; kind = b.dataset.k;
    main.querySelectorAll("#kinds .chip").forEach((x) => x.classList.toggle("on", x === b)); drawItems(); };
  main.querySelectorAll("[data-key]").forEach((b) => (b.onclick = async () => {
    const [symbol, fy, it] = b.dataset.key.split("|"), was = done.has(b.dataset.key);
    try {
      await post(was ? "/api/review/undo" : "/api/review", { symbol, fiscal_year: +fy, item: it });
      toast(`${symbol} FY${fy} ${REVIEW_LABEL[it].toLowerCase()} ${was ? "unmarked" : "marked as read"}`);
      window.invest.refreshCounts(); reload();
    } catch (err) { toast(err.message, true); }
  }));
}
