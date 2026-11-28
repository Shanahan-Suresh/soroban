import { get, post, esc, money, dollars, pct, signed, day, ago, icon, conviction, toast, drawer, closeDrawer, formData,
  actorTag, num, price, ACCOUNT_SHORT, ACCOUNTS, REVIEW_LABEL, today, realReason } from "../ui.js";

const ACTIONS = ["buy", "add", "trim", "sell", "pass", "watch"];
const ACTION_WORD = { buy: "Bought", add: "Added", trim: "Trimmed", sell: "Sold", pass: "Passed", watch: "Started watching" };
let showHistory = false, fyOffset = 0;

export async function render(main, { symbol }) {
  const d = await get(`/api/ticker?symbol=${encodeURIComponent(symbol)}`);
  const ins = d.instrument || {}, h = d.holding, th = d.thesis;
  const isEtf = ins.type === "etf";
  const reload = () => render(main, { symbol });

  const tags = [ins.sector, ins.type === "etf" ? "ETF" : ins.type, ins.exchange, ins.country,
    ...(ins.themes ? ins.themes.split(",") : [])].filter(Boolean);
  const fy = (d.review?.fiscal_year || new Date().getFullYear() - 1) + fyOffset;
  const items = isEtf ? ["holdings", "thesis"] : ["10k", "thesis"];
  const doneMap = Object.fromEntries(d.reviews.filter((r) => r.fiscal_year === fy).map((r) => [r.item, r]));
  const filing = d.filings.find((f) => f.fiscal_year === fy && /10-K|20-F|40-F/.test(f.form));
  const openProps = d.notes.filter((n) => n.state === "open" && (n.kind === "proposal" || n.kind === "alert"));
  const feed = d.notes.filter((n) => !openProps.includes(n));
  const trigOpen = d.triggers.filter((t) => t.state !== "retired");
  const fills = d.trades.filter((t) => t.asset_class === "STK" || t.symbol === symbol);

  main.innerHTML = `<div class="page">
    <div style="margin-bottom:10px"><a href="#/holdings" class="small">← Holdings</a></div>
    <div class="tk-head">
      <div><h1>${esc(symbol)}</h1><div class="name">${esc(ins.name || "Not in the instrument list yet")}</div>
        <div class="tags">${tags.map(esc).join(" · ")}</div></div>
      <div class="kv">
        <div><span>Last price</span><b>${d.price ? price(d.price.price, d.price.currency) : "–"}</b>
          <span class="small">${d.price ? `${d.price.source === "sync" ? "IBKR statement" : "market"}, ${day(d.price.day, false)}` : ""}</span></div>
        ${h ? `<div><span>Value</span><b>${money(h.value_usd)}</b><span class="small">${Object.entries(h.accounts).map(([a, v]) => `${ACCOUNT_SHORT[a] || a} ${money(v)}`).join(" · ")}</span></div>
        <div><span>Weight</span><b>${pct(h.exposure_weight)}</b><span class="small">${h.indirect_usd ? `${money(h.indirect_usd)} through ETFs` : "of all positions"}</span></div>
        <div><span>Unrealised</span><b>${h.has_cost ? signed(h.unrealized_usd) : "–"}</b><span class="small">${h.has_cost ? signed(h.unrealized_pct, (v) => pct(v, 1, true)) : ""}</span></div>`
        : `<div><span>Position</span><b class="muted">Not held</b><span class="small">${d.watch ? "On the watchlist" : ""}</span></div>`}
        <div><span>Dividends, 12 months</span><b>${d.dividends_usd ? money(d.dividends_usd) : "–"}</b></div>
      </div>
      <div style="margin-left:auto;display:flex;gap:8px">
        <button class="btn" data-act="note">${icon("plus")} Note</button>
        <button class="btn" data-act="decision">${icon("journal")} Log a decision</button>
      </div>
    </div>

    ${openProps.length ? openProps.map((n) => proposalCard(n, th)).join("") : ""}

    <div class="grid g-ticker">
      <div class="stack">
        <section class="card">
          <h2>Why you own it ${th ? `<span class="hint">v${th.version} · written ${day(th.written_at)} (${ago(th.written_at)}) by ${actorTag(th.author)}</span>` : ""}
            <span class="right"><button class="btn sm" data-act="thesis">${icon("edit")} ${th ? "New version" : "Write thesis"}</button></span></h2>
          ${th ? `<div class="thesis-text">${esc(th.why_own) || '<span class="muted">No reason written.</span>'}</div>
            ${th.risks ? `<div class="label-sm">Risks</div><div class="thesis-text">${esc(th.risks)}</div>` : ""}
            <div class="thesis-meta"><span>Conviction ${conviction(th.conviction)}</span>
              <span>Target ${th.target_weight ? pct(th.target_weight) : "–"}</span><span>Max ${th.max_weight ? pct(th.max_weight) : "–"}</span>
              <span>Horizon ${esc(th.horizon || "–")}</span></div>`
          : `<div class="empty">${h ? `You hold ${pct(h.weight)} of positions here with no written reason.` : "No thesis."}<br>Write one so you and the agents can test it against each year's results.</div>`}
          ${d.thesis_history.length > 1 ? `<div style="margin-top:12px"><button class="btn ghost sm" data-act="history">${showHistory ? "Hide" : "Show"} ${d.thesis_history.length - 1} earlier version${d.thesis_history.length > 2 ? "s" : ""}</button>
            ${showHistory ? d.thesis_history.filter((x) => x.id !== th?.id).map((x) => `<div class="note"><div class="who">v${x.version} · ${day(x.written_at)} · ${actorTag(x.author)}</div>
              <div class="body muted">${esc(x.why_own)}${x.risks ? "\n\nRisks: " + esc(x.risks) : ""}</div></div>`).join("") : ""}</div>` : ""}
        </section>

        ${isEtf ? "" : valueCard(d)}

        <section class="card">
          <h2>Sell triggers <span class="hint">what would make you sell</span>
            <span class="right"><button class="btn sm" data-act="trigger">${icon("plus")} Add</button></span></h2>
          ${trigOpen.length ? trigOpen.map(triggerRow).join("") : '<div class="empty">None written. A trigger is a test, for example "Cloud growth under 15% for two quarters". Agents flag a trigger when they see it hit.</div>'}
        </section>

        <section class="card">
          <h2>Decisions <span class="hint">your reasons, newest first</span></h2>
          ${d.decisions.length ? `<div class="timeline">${d.decisions.map(decisionRow).join("")}</div>` : '<div class="empty">No decisions logged.</div>'}
        </section>

        ${fills.length ? `<section class="card"><h2>IBKR fills <span class="hint">${fills.length} in the last year</span></h2>
          <div class="table-wrap" style="max-height:340px;overflow:auto"><table class="t"><thead><tr><th>Date</th><th>Side</th><th>What</th><th class="r">Qty</th><th class="r">Price</th><th class="r">Realised</th></tr></thead>
          <tbody>${fills.map((t) => `<tr><td class="num">${day(t.trade_date)}</td><td class="${t.side === "BUY" ? "up" : "down"}">${t.side === "BUY" ? "Buy" : "Sell"}</td>
            <td class="small">${t.asset_class === "OPT" ? esc(t.symbol) : "Shares"}</td><td class="r num">${num(Math.abs(t.quantity), 4)}</td>
            <td class="r num">${price(t.price, t.currency)}</td><td class="r">${t.realized_usd ? signed(t.realized_usd) : '<span class="muted">–</span>'}</td></tr>`).join("")}</tbody></table></div></section>` : ""}
      </div>

      <div class="stack">
        ${d.result ? resultCard(symbol, d.result) : ""}
        <section class="card">
          <h2>Review for FY${fy} <span class="hint">${fyOffset === 0 && d.review ? (d.review.done ? "done" : d.review.overdue ? `owed since ${day(d.review.due)}` : `due ${day(d.review.due)}`) : ""}</span>
            <span class="right"><span class="seg" id="fy"><button data-o="-1" class="${fyOffset === -1 ? "on" : ""}">FY${fy - fyOffset - 1}</button><button data-o="0" class="${fyOffset === 0 ? "on" : ""}">FY${fy - fyOffset}</button><button data-o="1" class="${fyOffset === 1 ? "on" : ""}">FY${fy - fyOffset + 1}</button></span></span></h2>
          <div class="checks">${items.map((it) => {
            const r = doneMap[it];
            return `<button class="check ${r ? "done" : ""}" data-review="${it}" title="${r ? "Click to unmark" : "Click to mark as read"}">${icon(r ? "checkCircle" : "circle")}
              <span><b>${REVIEW_LABEL[it]}</b><small>${r ? `${day(r.done_on)} · ${r.author.startsWith("agent:") ? "agent" : "you"}` : "Not yet"}</small></span></button>`;
          }).join("")}</div>
          <div class="small" style="margin-top:12px">${filing ? `<a href="${esc(filing.url)}" target="_blank" rel="noopener">${icon("doc", 'style="width:13px;height:13px;vertical-align:-2px"')} ${esc(filing.form)} for FY${fy}, filed ${day(filing.filed_on)}</a>`
            : `<span class="muted">No filing link for FY${fy} yet.${ins.country === "US" || !ins.country ? " The EDGAR fetch adds it." : ""}</span>`}</div>
          ${Object.values(doneMap).filter((r) => r.notes).map((r) => `<div class="note"><div class="who">${REVIEW_LABEL[r.item]} notes</div><div class="body">${esc(r.notes)}</div></div>`).join("")}
        </section>

        <section class="card">
          <h2>Notes <span class="hint">yours and the agents'</span><span class="right"><button class="btn sm" data-act="note">${icon("plus")} Add</button></span></h2>
          ${feed.length ? feed.map(noteRow).join("") : '<div class="empty">No notes yet.</div>'}
        </section>

        <section class="card">
          <h2>Other figures <span class="hint">recorded by you or an agent, each with its source</span></h2>
          ${metricsTable(d.metrics.filter((m) => m.source !== "SEC EDGAR"))}
        </section>

        ${h ? `<section class="card"><h2>Positions</h2><table class="t"><thead><tr><th>Account</th><th>Line</th><th class="r">Qty</th><th class="r">Avg cost</th><th class="r">Value</th></tr></thead>
          <tbody>${h.lines.map((l) => `<tr><td>${ACCOUNT_SHORT[l.account_id] || l.account_id}</td>
            <td class="small">${l.asset_class === "OPT" ? `${l.put_call === "C" ? "Call" : "Put"} ${num(l.strike)} · ${day(l.expiry)}` : l.symbol !== symbol ? esc(l.symbol) + " (through ETF)" : "Shares"}</td>
            <td class="r num">${num(l.quantity, 4)}</td><td class="r num">${l.avg_cost ? price(l.avg_cost, l.currency) : "–"}</td><td class="r num">${money(l.value_usd)}</td></tr>`).join("")}</tbody></table>
          ${d.in_etfs.length ? `<div class="small muted" style="margin-top:10px">Also inside ${d.in_etfs.map((e) => `${esc(e.etf)} (${pct(e.weight)})`).join(", ")}.</div>` : ""}</section>` : ""}

        ${d.events.length ? `<section class="card"><h2>Coming up</h2>${d.events.map((e) => `<div class="trig"><span class="ico">${icon("calendar")}</span>
          <span>${e.kind === "earnings" ? "Earnings" : "Ex-dividend"} ${esc(e.detail || "")}</span><span class="muted small">${day(e.day)}</span></div>`).join("")}</section>` : ""}
      </div>
    </div>
  </div>`;

  // Wiring ---------------------------------------------------------------------------------------------
  main.querySelectorAll("[data-act]").forEach((b) => (b.onclick = () => ({
    thesis: () => thesisDrawer(symbol, th, reload),
    trigger: () => simpleDrawer("Add a sell trigger", `<label class="f">When this is true, you sell or trim
      <textarea class="in" name="text" required placeholder="Search share falls below 85% for two quarters"></textarea></label>`,
      (f) => post("/api/trigger/add", { symbol, text: f.text }), reload),
    note: () => simpleDrawer(`Note on ${symbol}`, `<label class="f">Note<textarea class="in" name="body" required rows="6"></textarea></label>
      <label class="f">Source link (optional)<input class="in" name="source_url" placeholder="https://"></label>`,
      (f) => post("/api/note", { symbol, ...f }), reload),
    decision: () => decisionDrawer(symbol, reload),
    history: () => { showHistory = !showHistory; reload(); },
  })[b.dataset.act]?.()));
  wireValueTool(main, d, symbol, reload);
  main.querySelector("#fy").onclick =(e) => { const b = e.target.closest("button"); if (!b) return; fyOffset += +b.dataset.o; reload(); };
  main.querySelectorAll("[data-review]").forEach((b) => (b.onclick = async () => {
    const it = b.dataset.review, done = !!doneMap[it];
    try {
      await post(done ? "/api/review/undo" : "/api/review", { symbol, fiscal_year: fy, item: it });
      toast(done ? `${REVIEW_LABEL[it]} FY${fy} unmarked` : `${REVIEW_LABEL[it]} FY${fy} marked as read`);
      window.invest.refreshCounts(); reload();
    } catch (err) { toast(err.message, true); }
  }));
  main.querySelectorAll("[data-trig]").forEach((b) => (b.onclick = async () => {
    try { await post("/api/trigger/state", { id: +b.dataset.trig, state: b.dataset.state, note: "" }); reload(); window.invest.refreshCounts(); }
    catch (err) { toast(err.message, true); }
  }));
  main.querySelectorAll("[data-resolve]").forEach((b) => (b.onclick = async () => {
    try { await post("/api/note/resolve", { id: +b.dataset.resolve, accept: b.dataset.accept === "1" });
      toast(b.dataset.accept === "1" ? "Accepted" : "Dismissed"); reload(); window.invest.refreshCounts(); }
    catch (err) { toast(err.message, true); }
  }));
}

function proposalCard(n, th) {
  const p = (n.payload && typeof n.payload === "object") ? n.payload : {};
  const diff = n.kind === "proposal" ? [["why_own", "Why own"], ["risks", "Risks"], ["conviction", "Conviction"], ["target_weight", "Target"], ["max_weight", "Max"]]
    .filter(([k]) => p[k] != null && p[k] !== th?.[k]).map(([k, l]) => `<div class="label-sm">${l}</div><div class="thesis-text">${esc(String(p[k]))}</div>`).join("") : "";
  return `<div class="note proposal" style="margin-bottom:16px">
    <div class="who">${icon(n.kind === "alert" ? "alert" : "bot", 'style="width:14px;height:14px"')}
      <b>${n.kind === "alert" ? "Alert" : "Proposed thesis change"}</b> from ${actorTag(n.author)} · ${ago(n.created_at)}
      <span style="margin-left:auto;display:flex;gap:6px"><button class="btn sm primary" data-resolve="${n.id}" data-accept="1">${icon("check")} ${n.kind === "alert" ? "Done" : "Accept"}</button>
      <button class="btn sm" data-resolve="${n.id}" data-accept="0">Dismiss</button></span></div>
    <div class="body">${esc(n.body)}</div>${diff}
    ${p.sell_triggers?.length ? `<div class="label-sm">Adds sell triggers</div><ul class="small">${p.sell_triggers.map((t) => `<li>${esc(t)}</li>`).join("")}</ul>` : ""}
    ${n.source_url ? `<div class="small"><a href="${esc(n.source_url)}" target="_blank" rel="noopener">Source</a></div>` : ""}</div>`;
}

function triggerRow(t) {
  const st = { watching: ["circle", "muted", "Watching"], flagged: ["flag", "medium", "Flagged"], hit: ["alert", "high", "Hit"] }[t.state];
  const acts = t.state === "watching"
    ? `<button class="btn ghost sm" data-trig="${t.id}" data-state="hit">Mark hit</button><button class="btn ghost sm" data-trig="${t.id}" data-state="retired">Retire</button>`
    : `<button class="btn ghost sm" data-trig="${t.id}" data-state="watching">Back to watching</button><button class="btn ghost sm" data-trig="${t.id}" data-state="retired">Retire</button>`;
  return `<div class="trig"><span class="ico st ${st[1]}">${icon(st[0])}</span>
    <span><div>${esc(t.text)}</div><div class="small muted"><span class="st ${st[1]}" style="font-size:12px">${st[2]}</span>
      ${t.state !== "watching" && t.flagged_at ? ` ${day(t.flagged_at)} by ${actorTag(t.flagged_by)}${t.flag_note ? `: ${esc(t.flag_note)}` : ""}` : ` · added ${day(t.created_at)}`}</div></span>
    <span style="display:flex;gap:2px">${acts}</span></div>`;
}

function decisionRow(x) {
  const qty = x.quantity ? ` ${num(x.quantity, 4)}` : "";
  const at = x.price ? ` at ${price(x.price, x.currency)}` : "";
  return `<div class="tl"><div class="when">${x.decided_on ? day(x.decided_on) : "date unknown"}</div><div class="dot"><i class="${x.action}"></i></div>
    <div class="what"><b>${ACTION_WORD[x.action] || x.action}${qty}${at}</b>${x.account_id ? ` <span class="muted small">${ACCOUNT_SHORT[x.account_id] || x.account_id}</span>` : ""}
      ${x.source === "import" ? '<span class="muted small"> · from the old list</span>' : ""}
      ${realReason(x.reason) ? `<div class="why">${esc(x.reason)}</div>` : ""}${x.outcome ? `<div class="out">Outcome: ${esc(x.outcome)}</div>` : ""}
      ${x.review_after ? `<div class="out">${icon("clock", 'style="width:12px;height:12px;vertical-align:-2px"')} Look again ${day(x.review_after)}</div>` : ""}</div></div>`;
}

function noteRow(n) {
  return `<div class="note"><div class="who">${actorTag(n.author)} · ${n.kind !== "note" ? esc(n.kind) + " · " : ""}${day(n.created_at)}
    ${n.state !== "open" ? ` · ${esc(n.state)}` : ""}</div><div class="body">${esc(n.body)}</div>
    ${n.source_url ? `<div class="small"><a href="${esc(n.source_url)}" target="_blank" rel="noopener">Source</a></div>` : ""}</div>`;
}

const METRIC_LABEL = { revenue: "Revenue", net_income: "Net income", eps_diluted: "EPS, diluted", pe: "P/E", fcf: "Free cash flow",
  gross_margin: "Gross margin", operating_income: "Operating income" };
function metricsTable(ms) {
  if (!ms.length) return '<div class="empty">None. The SEC figures are in the Value card; agents add others here with <kbd>invest metric set</kbd> and a source.</div>';
  const periods = [...new Set(ms.map((m) => m.period))].sort().reverse().slice(0, 4);
  const keys = [...new Set(ms.map((m) => m.key))];
  const fmt = (m) => !m ? "–" : m.unit === "USD" ? (Math.abs(m.value) >= 1e9 ? "$" + (m.value / 1e9).toFixed(1) + "B" : dollars(m.value)) :
    m.unit === "fraction" ? pct(m.value) : num(m.value);
  return `<table class="t nosort"><thead><tr><th></th>${periods.map((p) => `<th class="r">${esc(p)}</th>`).join("")}</tr></thead><tbody>
    ${keys.map((k) => `<tr><td>${esc(METRIC_LABEL[k] || k)}</td>${periods.map((p) => {
      const m = ms.find((x) => x.key === k && x.period === p);
      return `<td class="r num" title="${m ? esc(m.source) : ""}">${fmt(m)}</td>`; }).join("")}</tr>`).join("")}</tbody></table>
    <div class="small muted" style="margin-top:8px">Hover a figure to see its source.</div>`;
}

// Value ----------------------------------------------------------------------------------------------
const big = (v, ccy) => v == null ? "–" : (v < 0 ? "−" : "") + (ccy && ccy !== "USD" ? ccy + " " : "$") +
  (Math.abs(v) >= 1e9 ? (Math.abs(v) / 1e9).toFixed(1) + "B" : Math.abs(v) >= 1e6 ? (Math.abs(v) / 1e6).toFixed(0) + "M" : num(Math.abs(v)));
const ratio = (v) => (v == null ? "–" : v.toFixed(1) + "×");
const INPUTS = [["fcf_per_share", "FCF per share", 1], ["growth1", "Growth, years 1–5", 100], ["growth2", "Growth, years 6–10", 100],
  ["discount", "Discount rate", 100], ["terminal_multiple", "Exit multiple", 1]];

function valueCard(d) {
  const v = d.value, ccy = v.currency;
  if (!v.years || !v.years.length) {
    return `<section class="card"><h2>Value</h2><div class="empty">No SEC figures for this name. EDGAR covers US filers and some foreign ones; for the rest, agents add figures with a source.</div></section>`;
  }
  const yrs = v.years.slice(-5);
  const row = (label, f, cagr) => `<tr><td>${label}</td>${yrs.map((y) => `<td class="r num">${f(y)}</td>`).join("")}
    <td class="r num">${cagr === undefined ? "" : pct(cagr)}</td></tr>`;
  const sv = d.valuation, inp = sv ? { ...sv } : d.valuation_inputs;
  const kv = (label, val, foot = "") => `<div><span>${label}</span><b>${val}</b>${foot ? `<span class="small">${foot}</span>` : ""}</div>`;
  return `<section class="card" id="value">
    <h2>Value <span class="hint">FY${v.fy} from SEC EDGAR${v.price_comparable ? `, against ${price(v.price.price)}` : ""}</span></h2>
    ${v.price_comparable ? `<div class="kv" style="margin-bottom:14px">
      ${kv("P/E", ratio(v.pe), `earnings yield ${pct(v.earnings_yield)}`)}
      ${kv("P/FCF", ratio(v.p_fcf), `FCF yield ${pct(v.fcf_yield)}`)}
      ${kv("P/B", ratio(v.pb))}
      ${kv("ROE", pct(v.avg_roe), `average of ${v.years.filter((y) => y.roe != null).length} years`)}
      ${kv("Net cash", big(v.net_cash, ccy), v.net_cash_per_share != null ? `${price(v.net_cash_per_share)} a share` : "")}
      ${kv("Share count", pct(v.share_change, 1, true), v.share_change < 0 ? "a year: buybacks" : "a year")}</div>`
    : `<div class="small muted" style="margin-bottom:12px">The statements are in ${esc(ccy)} and the price is not, so price ratios and the margin of safety are left out.</div>`}
    <div class="table-wrap"><table class="t nosort"><thead><tr><th></th>${yrs.map((y) => `<th class="r">FY${y.fy}</th>`).join("")}<th class="r">a year</th></tr></thead><tbody>
      ${row("Revenue", (y) => big(y.revenue, ccy), v.revenue_cagr)}
      ${row("Operating margin", (y) => pct(y.operating_margin))}
      ${row("Net margin", (y) => pct(y.net_margin))}
      ${row("Free cash flow", (y) => big(y.fcf, ccy), v.fcf_cagr)}
      ${row("FCF margin", (y) => pct(y.fcf_margin))}
      ${row("EPS, diluted", (y) => (y.eps_diluted == null ? "–" : num(y.eps_diluted)), v.eps_cagr)}
      ${row("FCF per share", (y) => (y.fcf_per_share == null ? "–" : num(y.fcf_per_share)))}
      ${row("Return on equity", (y) => pct(y.roe))}
    </tbody></table></div>
    <div class="small muted" style="margin-top:6px">Free cash flow is operating cash flow minus capital spending. Per-share years start at the newest annual report, because a split restates them.</div>

    <h3 class="label-sm" style="margin-top:18px">Intrinsic value <span class="muted">· 10 years of owner earnings, then an exit multiple</span></h3>
    <form class="dcf" id="dcf">${INPUTS.map(([k, label, scale]) => `<label class="f">${label}${scale === 100 ? " %" : k === "terminal_multiple" ? " ×" : ""}
      <input class="in" name="${k}" type="number" step="${scale === 100 ? "0.5" : "0.01"}" value="${inp[k] == null ? "" : +(inp[k] * scale).toFixed(2)}"></label>`).join("")}</form>
    <div class="kv" id="dcf-out" style="margin-top:12px"></div>
    <div class="small" style="margin-top:10px;display:flex;gap:8px;align-items:center;flex-wrap:wrap">
      <button class="btn sm primary" id="dcf-save">Save as my value</button>
      <button class="btn sm ghost" id="dcf-reset">Use the suggested inputs</button>
      <span class="muted">${sv ? `Saved ${day(sv.saved_at)}: ${price(sv.intrinsic, sv.currency)} a share${sv.price_at_save ? `, price then ${price(sv.price_at_save)}` : ""}.` : "No saved value yet. Holdings shows the margin of safety once you save one."}</span>
    </div>
    <div class="small muted" style="margin-top:6px">Suggested start: the 3-year average FCF per share, revenue growth capped at 12% then half of it, a 10% discount rate, a 15× exit.</div>
  </section>`;
}

function wireValueTool(main, d, symbol, reload) {
  const form = main.querySelector("#dcf");
  if (!form) return;
  const out = main.querySelector("#dcf-out"), v = d.value;
  const read = () => Object.fromEntries(INPUTS.map(([k, , scale]) => [k, form.elements[k].value === "" ? null : +form.elements[k].value / scale]));
  let timer;
  const run = async () => {
    const x = read();
    if (!(x.fcf_per_share > 0) || [x.growth1, x.growth2, x.discount, x.terminal_multiple].some((n) => n == null)) {
      out.innerHTML = '<div class="muted small">Needs a positive FCF per share and every input.</div>'; return;
    }
    const q = new URLSearchParams({ ...x, ...(v.price_comparable ? { price: v.price.price } : {}) });
    const r = await get(`/api/value/calc?${q}`);
    const mos = r.margin_of_safety;
    out.innerHTML = `<div><span>Value a share</span><b>${price(r.intrinsic, v.currency)}</b></div>
      ${v.price_comparable ? `<div><span>Margin of safety</span><b class="${mos >= 0 ? "up" : "down"}">${pct(mos)}</b><span class="small">${mos >= 0 ? "price below your value" : "price above your value"}</span></div>
      <div><span>The price assumes</span><b>${r.implied_growth == null ? "–" : pct(r.implied_growth)}</b><span class="small">growth a year for 10 years</span></div>` : ""}`;
  };
  form.oninput = () => { clearTimeout(timer); timer = setTimeout(run, 150); };
  main.querySelector("#dcf-reset").onclick = () => {
    INPUTS.forEach(([k, , scale]) => { const val = d.valuation_inputs[k]; form.elements[k].value = val == null ? "" : +(val * scale).toFixed(2); });
    run();
  };
  main.querySelector("#dcf-save").onclick = async () => {
    try {
      await post("/api/valuation", { symbol, ...read(), price: v.price_comparable ? v.price.price : null, currency: v.currency || "USD" });
      toast(`${symbol} value saved`); reload(); window.invest.refreshCounts();
    } catch (err) { toast(err.message, true); }
  };
  run();
}

// Drawers ---------------------------------------------------------------------------------------------
function simpleDrawer(title, fields, submit, reload) {
  drawer(title, `<form class="form">${fields}<div class="acts"><button type="button" class="btn ghost" data-close2>Cancel</button>
    <button class="btn primary">Save</button></div></form>`, (el) => {
    el.querySelector("[data-close2]").onclick = closeDrawer;
    el.querySelector("form").onsubmit = async (e) => {
      e.preventDefault();
      try { await submit(formData(e.target)); closeDrawer(); toast("Saved"); reload(); window.invest.refreshCounts(); }
      catch (err) { toast(err.message, true); }
    };
  });
}

function thesisDrawer(symbol, th, reload) {
  const v = th || {};
  simpleDrawer(th ? `New thesis version for ${symbol}` : `Thesis for ${symbol}`, `
    <div class="small muted">${th ? `Saving keeps v${th.version} in the history.` : ""} Write it so a stranger could check it against next year's 10-K.</div>
    <label class="f">Why you own it<textarea class="in" name="why_own" rows="7" required>${esc(v.why_own || "")}</textarea></label>
    <label class="f">Risks<textarea class="in" name="risks" rows="4">${esc(v.risks || "")}</textarea></label>
    <div class="row">
      <label class="f">Conviction<select class="in" name="conviction"><option value="">–</option>${[1, 2, 3, 4, 5].map((n) => `<option ${v.conviction === n ? "selected" : ""}>${n}</option>`).join("")}</select></label>
      <label class="f">Target weight %<input class="in" name="target_weight" type="number" step="0.5" min="0" max="100" value="${v.target_weight ? +(v.target_weight * 100).toFixed(2) : ""}"></label>
      <label class="f">Max weight %<input class="in" name="max_weight" type="number" step="0.5" min="0" max="100" value="${v.max_weight ? +(v.max_weight * 100).toFixed(2) : ""}"></label>
    </div>
    <label class="f">Horizon<input class="in" name="horizon" placeholder="5+ years" value="${esc(v.horizon || "")}"></label>`,
  (f) => post("/api/thesis", { symbol, ...f,
    target_weight: f.target_weight ? f.target_weight / 100 : "", max_weight: f.max_weight ? f.max_weight / 100 : "" }), reload);
}

function decisionDrawer(symbol, reload) {
  simpleDrawer(`Log a decision on ${symbol}`, `
    <div class="row"><label class="f">Action<select class="in" name="action">${ACTIONS.map((a) => `<option value="${a}">${a[0].toUpperCase() + a.slice(1)}</option>`).join("")}</select></label>
      <label class="f">Date<input class="in" type="date" name="decided_on" value="${today()}"></label></div>
    <div class="row"><label class="f">Quantity<input class="in" name="quantity" type="number" step="any"></label>
      <label class="f">Price<input class="in" name="price" type="number" step="any"></label>
      <label class="f">Account<select class="in" name="account_id"><option value="">–</option>${ACCOUNTS.filter((a) => a.kind === "tradeable").map((a) => `<option value="${esc(a.id)}">${esc(a.short)}</option>`).join("")}</select></label></div>
    <label class="f">Reason<textarea class="in" name="reason" rows="5" required placeholder="What you saw, and what you expect"></textarea></label>
    <label class="f">Look again on (optional)<input class="in" type="date" name="review_after"></label>`,
  (f) => post("/api/decision", { symbol, ...f }), reload);
}

// Everything this stock has made or lost in IBKR: sales, options on it, dividends, and what is still open.
function resultCard(symbol, r) {
  const word = r.total >= 0 ? "made" : "lost";
  const parts = [["Shares sold", r.stock_taken], ["Options on it", r.options], ["Dividends after tax", r.dividends],
    ...(r.held ? [["Still open on what you hold", r.open]] : [])].filter(([, v]) => Math.abs(v) >= 0.5);
  const lede = r.held
    ? `So far ${esc(symbol)} has ${word} <b class="${r.total < 0 ? "down" : "up"}">${money(Math.abs(r.total))}</b> in all: ${signed(r.taken)} taken, ${signed(r.open)} still open.`
    : `You no longer hold ${esc(symbol)}. In all it ${word} <b class="${r.total < 0 ? "down" : "up"}">${money(Math.abs(r.total))}</b>.`;
  return `<section class="card"><h2>Your result <span class="hint">IBKR, since the account opened</span></h2>
    <p class="lede sm">${lede}</p>
    <table class="t"><tbody>${parts.map(([k, v]) => `<tr><td>${k}</td><td class="r num">${signed(v)}</td></tr>`).join("")}
      <tr class="total"><td>In all</td><td class="r num">${signed(r.total)}</td></tr></tbody></table>
    <details class="how"><summary>${icon("info")}<span>How this is worked out</span></summary><div><p>Taken is profit or loss already locked in by ${r.trades} trades, after commission.
      Still open is the gain or loss on what you hold now, at the last IBKR statement. Margin interest is not split by stock.</p></div></details></section>`;
}
