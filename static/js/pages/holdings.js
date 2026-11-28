import { overview, esc, money, pct, signed, day, ago, icon, conviction, th, sortRows, ACCOUNT_SHORT, REVIEW_LABEL, num, price } from "../ui.js";

const FILTERS = [["all", "All"], ["stock", "Stocks"], ["etf", "ETFs"], ["review", "Review owed"], ["nothesis", "No thesis"], ["loss", "In loss"]];
let state = { view: "merged", filter: "all", q: "", sort: { key: "weight", dir: -1 } };

const thesisAge = (h) => h.thesis ? (Date.now() - Date.parse(h.thesis.written_at)) / (30.44 * 864e5) : null;

export async function render(main) {
  const d = await overview();
  if (d.scope !== "all") state.view = "merged";  // one account: the by-account view adds nothing
  const maxAge = d.rules.thesis_max_age_months;

  const draw = () => {
    const q = state.q.toLowerCase();
    let rows = d.holdings.filter((h) => !q || h.symbol.toLowerCase().includes(q) || (h.name || "").toLowerCase().includes(q)
      || (h.sector || "").toLowerCase().includes(q));
    rows = rows.filter((h) => ({
      all: true, stock: h.type === "stock", etf: h.type === "etf", review: h.review && !h.review.done,
      nothesis: !h.thesis, loss: (h.unrealized_usd || 0) < 0,
    })[state.filter]);
    const totals = rows.reduce((s, h) => ({ v: s.v + h.value_usd, p: s.p + (h.unrealized_usd || 0), w: s.w + h.weight }), { v: 0, p: 0, w: 0 });
    const body = state.view === "merged" ? mergedRows(sortRows(rows, state.sort, GETTERS), maxAge) : accountRows(rows, d.accounts);
    main.querySelector("#tbl").innerHTML = `<table class="t">
      <thead><tr>
        ${th("Holding", "symbol", state.sort)}${th("Weight", "weight", state.sort)}${th("Value", "value_usd", state.sort, "r")}
        ${th("Unrealised", "unrealized_pct", state.sort, "r")}${th("Where", null, state.sort)}${th("Conviction", "conviction", state.sort)}${th("P/E", "pe", state.sort, "r")}${th("FCF yield", "fcf_yield", state.sort, "r")}
        ${th("Margin of safety", "mos", state.sort, "r")}
        ${th("Thesis", "thesis_age", state.sort)}${th("This year's review", "review", state.sort)}${th("Earnings", "next_earnings", state.sort)}
      </tr></thead><tbody>${body}</tbody>
      <tfoot><tr><td class="muted small">${rows.length} of ${d.holdings.length} holdings</td><td class="num">${pct(totals.w)}</td>
        <td class="r num"><b>${money(totals.v)}</b></td><td class="r">${signed(totals.p)}</td><td colspan="8"></td></tr></tfoot></table>`;
    main.querySelectorAll("tr[data-sym]").forEach((tr) => (tr.onclick = () => (location.hash = `#/t/${encodeURIComponent(tr.dataset.sym)}`)));
    main.querySelectorAll("th[data-sort]").forEach((el) => (el.onclick = () => {
      const k = el.dataset.sort;
      state.sort = { key: k, dir: state.sort.key === k ? -state.sort.dir : (k === "symbol" ? 1 : -1) };
      draw();
    }));
  };

  main.innerHTML = `<div class="page">
    <div class="page-head"><div><h1>Holdings</h1>
      <div class="sub">${d.holdings.length} names ${d.scope === "all" ? "across all accounts" : "at Interactive Brokers"}, options folded into their stock. Weight is the share of ${d.scope === "all" ? "all" : "IBKR"} positions.</div></div></div>
    <div class="toolbar">
      <div class="search">${icon("search")}<input class="in" id="q" placeholder="Filter by ticker, name or sector" value="${esc(state.q)}"></div>
      <div class="chips" id="filters">${FILTERS.map(([k, l]) => `<button class="chip ${k === state.filter ? "on" : ""}" data-f="${k}">${l}</button>`).join("")}</div>
      <span style="margin-left:auto${d.scope === "all" ? "" : ";display:none"}" class="seg" id="view"><button data-v="merged" class="${state.view === "merged" ? "on" : ""}">Merged</button><button data-v="account" class="${state.view === "account" ? "on" : ""}">By account</button></span>
    </div>
    <section class="card" style="padding:6px 8px"><div class="table-wrap" id="tbl"></div></section>
  </div>`;
  main.querySelector("#q").oninput = (e) => { state.q = e.target.value; draw(); };
  main.querySelector("#filters").onclick = (e) => { const b = e.target.closest("button"); if (!b) return; state.filter = b.dataset.f;
    main.querySelectorAll("#filters .chip").forEach((x) => x.classList.toggle("on", x === b)); draw(); };
  main.querySelector("#view").onclick = (e) => { const b = e.target.closest("button"); if (!b) return; state.view = b.dataset.v;
    main.querySelectorAll("#view button").forEach((x) => x.classList.toggle("on", x === b)); draw(); };
  draw();
}

const GETTERS = {
  conviction: (h) => h.thesis?.conviction,
  thesis_age: (h) => (h.thesis ? -thesisAge(h) : null),
  review: (h) => (h.review ? (h.review.done ? 2 : h.review.overdue ? 0 : 1) : null),
  next_earnings: (h) => h.next_earnings,
  pe: (h) => h.value?.pe,
  fcf_yield: (h) => h.value?.fcf_yield,
  mos: (h) => h.value?.margin_of_safety,
};

function weightCell(h) {
  const w = h.exposure_weight ?? h.weight, target = h.thesis?.target_weight, max = h.thesis?.max_weight;
  const scale = Math.max(0.6, w, max || 0);
  return `<td><span class="num">${pct(w)}</span>${h.indirect_usd ? `<span class="muted small"> incl. ETFs</span>` : ""}
    <div class="wbar" title="${target ? `Target ${pct(target)}` : "No target weight set"}${max ? `, max ${pct(max)}` : ""}">
      <i style="width:${(Math.min(w, scale) / scale) * 100}%;${max && w > max ? "background:var(--critical)" : ""}"></i>
      ${target ? `<b style="left:${(target / scale) * 100}%"></b>` : ""}</div></td>`;
}

function reviewCell(h) {
  const r = h.review;
  if (!r) return '<td class="muted">–</td>';
  const what = `FY${r.fiscal_year} ${REVIEW_LABEL[r.item].toLowerCase()}`;
  if (r.done) return `<td><span class="st good">${icon("checkCircle")}${esc(what)}</span></td>`;
  if (r.overdue) return `<td><span class="st quiet medium">${icon("clock")}${esc(what)}</span><span class="sym-name">due ${day(r.due)}</span></td>`;
  return `<td><span class="st muted">${icon("circle")}${esc(what)}</span><span class="sym-name">due ${day(r.due)}</span></td>`;
}

function thesisCell(h, maxAge) {
  if (!h.thesis) return `<td><span class="st quiet low">${icon("edit")}None yet</span></td>`;
  const age = thesisAge(h);
  const label = age < 1 ? "this month" : age < 24 ? `${Math.round(age)} mo old` : `${(age / 12).toFixed(1)} yr old`;
  return `<td><span class="${age > maxAge ? "st quiet low" : "muted"}">${age > maxAge ? icon("clock") : ""}v${h.thesis.version} · ${label}</span></td>`;
}

function valueCells(h) {
  const v = h.value || {}, dash = '<span class="muted">–</span>';
  const mos = v.margin_of_safety;
  return `<td class="r num">${v.pe == null ? dash : v.pe.toFixed(1)}</td><td class="r num">${v.fcf_yield == null ? dash : pct(v.fcf_yield)}</td>
    <td class="r">${mos == null ? (v.intrinsic == null ? `<span class="muted" title="No saved value. Save one on the ticker page.">–</span>` : dash)
      : `<span class="${mos >= 0 ? "up" : "down"} num">${pct(mos)}</span>`}</td>`;
}

function mergedRows(rows, maxAge) {
  if (!rows.length) return '<tr><td colspan="12" class="empty">No holdings match.</td></tr>';
  return rows.map((h) => `<tr class="click" data-sym="${esc(h.symbol)}">
    <td><span class="sym">${esc(h.symbol)}</span>${h.options_usd ? ` <span class="muted small" title="Includes options">+ opt</span>` : ""}
      <span class="sym-name">${esc(h.name || "")}</span></td>
    ${weightCell(h)}
    <td class="r num">${money(h.value_usd)}</td>
    <td class="r">${h.has_cost ? `${signed(h.unrealized_usd)}<div class="small">${signed(h.unrealized_pct, (v) => pct(v, 1, true))}</div>` : '<span class="muted">–</span>'}</td>
    <td class="small">${Object.keys(h.accounts).map((a) => ACCOUNT_SHORT[a] || a).join(", ")}</td>
    <td>${conviction(h.thesis?.conviction)}</td>
    ${valueCells(h)}
    ${thesisCell(h, maxAge)}
    ${reviewCell(h)}
    <td class="small">${h.next_earnings ? `${day(h.next_earnings, false)}<span class="sym-name">${ago(h.next_earnings)}</span>` : '<span class="muted">–</span>'}</td>
  </tr>`).join("");
}

function accountRows(rows, accounts) {
  const out = [];
  for (const a of accounts) {
    const lines = rows.flatMap((h) => h.lines.filter((l) => l.account_id === a.id).map((l) => ({ ...l, h })));
    if (!lines.length) continue;
    lines.sort((x, y) => y.value_usd - x.value_usd);
    out.push(`<tr class="group"><td colspan="12">${esc(a.name)} · ${money(lines.reduce((s, l) => s + l.value_usd, 0))} in ${lines.length} lines</td></tr>`);
    for (const l of lines) {
      const opt = l.asset_class === "OPT";
      out.push(`<tr class="click" data-sym="${esc(l.h.symbol)}">
        <td><span class="sym">${esc(l.h.symbol)}</span>${opt ? ` <span class="small">${esc(l.put_call === "C" ? "call" : "put")} ${num(l.strike)} · ${day(l.expiry)}</span>` : ""}
          <span class="sym-name">${num(l.quantity, 4)} × ${price(l.mark, l.currency)}${l.avg_cost ? ` · cost ${price(l.avg_cost, l.currency)}` : ""}</span></td>
        <td class="num">${pct(l.value_usd / rows.reduce((s, h) => s + h.value_usd, 0) * (rows.reduce((s, h) => s + h.weight, 0)))}</td>
        <td class="r num">${money(l.value_usd)}</td>
        <td class="r">${l.cost_usd ? signed(l.unrealized_usd) : '<span class="muted">–</span>'}</td>
        <td class="small">${l.priced_from === "sync" ? "Statement price" : "Market price " + day(l.as_of, false)}</td>
        <td>${conviction(l.h.thesis?.conviction)}</td><td colspan="6"></td></tr>`);
    }
  }
  return out.join("") || '<tr><td colspan="12" class="empty">No holdings match.</td></tr>';
}
