import { overview, esc, money, BASE_NAME, compact, pct, signed, day, ago, icon, sev, ACCOUNT_SHORT, onResize } from "../ui.js";
import { lineChart, hbars, splitBar } from "../charts.js";

const RANGES = [["1M", 31], ["3M", 92], ["6M", 183], ["1Y", 366]];
const GROUPS = [["by_sector", "Sector"], ["by_theme", "Theme"], ["by_country", "Country"], ["by_currency", "Currency"], ["by_account", "Account"]];
let range = "6M", group = "by_sector";

export async function render(main) {
  const d = await overview();
  if (!d.accounts.length) { main.innerHTML = welcome(); return; }
  const all = d.scope === "all";
  const groups = all ? GROUPS : GROUPS.filter(([k]) => k !== "by_account");
  if (!groups.some(([k]) => k === group)) group = "by_sector";
  const r = d.rules;
  const ibkr = d.accounts.find((a) => a.id === "ibkr");
  const hist = d.history.filter((h) => h.ibkr_usd != null);
  const lastTwo = hist.slice(-2);
  const dayMove = lastTwo.length === 2 ? lastTwo[1].ibkr_usd - lastTwo[0].ibkr_usd : null;
  const yearStart = hist.find((h) => h.day >= `${new Date().getFullYear()}-01-01`);
  const ytd = yearStart ? hist[hist.length - 1].ibkr_usd - yearStart.ibkr_usd : null;
  const levOver = d.leverage > r.leverage_cap;
  const income = (d.income.dividends_usd || 0) + (d.income.interest_usd || 0);
  const top = d.holdings.slice(0, 10);
  const counts = { high: 0, medium: 0, low: 0 };
  d.health.forEach((h) => counts[h.severity]++);

  main.innerHTML = `<div class="page">
    <div class="page-head">
      <div><h1>Overview</h1><div class="sub">${all ? `All ${d.accounts.length} accounts in ${BASE_NAME}. ${ibkr ? `IBKR statement of ${day(ibkr.as_of)}; other accounts` : "Each account"} at their last reading.`
        : `Interactive Brokers alone, in ${BASE_NAME}, statement of ${day(ibkr?.as_of)}. The other accounts are hidden: <b>Show all accounts</b> in the sidebar adds them.`}</div></div>
      <div class="actions"><button class="btn" id="palette">${icon("search")} Find a ticker <kbd>Ctrl K</kbd></button></div>
    </div>

    <section class="hero">
      ${all ? `<div class="tile main">
        <div class="label">Net worth</div>
        <div class="value">${money(d.net_worth_usd)}</div>
        ${splitBar([{ label: "Accessible equity", value: d.accessible_equity_usd, color: "var(--series-1)" },
                    { label: "Locked until retirement", value: d.locked_usd, color: "var(--series-7)" }])}
        <div class="foot" style="display:flex;gap:14px;margin-top:8px">
          <span><i style="display:inline-block;width:8px;height:8px;border-radius:2px;background:var(--series-1);margin-right:5px"></i>Accessible ${compact(d.accessible_equity_usd)}</span>
          <span><i style="display:inline-block;width:8px;height:8px;border-radius:2px;background:var(--series-7);margin-right:5px"></i>Locked ${compact(d.locked_usd)}</span>
        </div>
      </div>` : `<div class="tile main">
        <div class="label">IBKR positions</div>
        <div class="value">${money(d.positions_usd)}</div>
        ${splitBar([{ label: "Equity", value: d.accessible_equity_usd, color: "var(--series-1)" },
                    { label: "Margin loan", value: d.loan_usd, color: "var(--series-2)" }])}
        <div class="foot" style="display:flex;gap:14px;margin-top:8px">
          <span><i style="display:inline-block;width:8px;height:8px;border-radius:2px;background:var(--series-1);margin-right:5px"></i>Equity ${compact(d.accessible_equity_usd)}</span>
          <span><i style="display:inline-block;width:8px;height:8px;border-radius:2px;background:var(--series-2);margin-right:5px"></i>Margin loan ${compact(d.loan_usd)}</span>
        </div>
      </div>`}
      ${ibkr ? `<div class="tile">
        <div class="label">IBKR equity</div>
        <div class="value">${money(ibkr?.equity_usd)}</div>
        <div class="foot">${signed(dayMove)} last day · ${signed(ytd)} this year</div>
        ${d.money_in ? `<div class="foot" title="Equity minus the ${money(d.money_in.net_deposits_usd)} put in since ${day(d.money_in.first_deposit)}">${signed(d.money_in.gain_usd)} on ${compact(d.money_in.net_deposits_usd)} put in${d.money_in.gain_pct != null ? ` (${pct(d.money_in.gain_pct, 0)})` : ""}</div>` : ""}
      </div>` : ""}
      <div class="tile">
        <div class="label">Leverage ${icon("info", 'style="width:13px;height:13px" title="Positions divided by equity${all ? ", accessible accounts" : ", IBKR"}"')}</div>
        <div class="value">${d.leverage.toFixed(2)}×</div>
        <div class="foot">${levOver ? sev("high", `Over the ${r.leverage_cap}× cap`) : sev("good", `Under the ${r.leverage_cap}× cap`)}
          ${all && ibkr ? `<span class="muted"> · IBKR alone ${ibkr.leverage.toFixed(2)}×</span>` : ""}</div>
      </div>
      <div class="tile">
        <div class="label">Margin loan</div>
        <div class="value">${money(d.loan_usd)}</div>
        <div class="foot">${d.positions_usd ? `${pct(d.loan_usd / d.positions_usd, 0)} of positions${ibkr ? ", all at IBKR" : ""}` : "No positions yet"}</div>
      </div>
      <div class="tile">
        <div class="label">Unrealised P/L</div>
        <div class="value">${signed(d.unrealized_usd)}</div>
        <div class="foot">Income, 12 months: ${signed(income)} <span class="muted">(dividends ${compact(d.income.dividends_usd)}, interest ${compact(d.income.interest_usd)})</span></div>
      </div>
    </section>

    <div class="grid g-main" style="margin-bottom:16px">
      <section class="card">
        <h2>Needs attention <span class="hint">${counts.high} act now · ${counts.medium} look soon · ${counts.low} when you can</span>
          <a class="right" href="#/reviews">All ${d.health.length} in Reviews →</a></h2>
        <div class="items">${d.health.slice(0, 8).map(item).join("") || '<div class="empty">' + sev("good", "Nothing needs you right now.") + "</div>"}</div>
      </section>
      <section class="card">
        <h2>Concentration <span class="hint">share of positions, dashed line is the ${pct(r.single_name_cap, 0)} cap</span></h2>
        ${hbars(top.map((h) => ({ key: h.symbol, weight: h.exposure_weight,
          label: `<a href="#/t/${encodeURIComponent(h.symbol)}">${esc(h.symbol)}</a>`,
          title: `${h.symbol}: ${money(h.exposure_usd)}${h.indirect_usd ? ` (incl. ${money(h.indirect_usd)} through ETFs)` : ""}` })),
          { cap: r.single_name_cap })}
        <div class="small muted" style="margin-top:12px">${d.holdings.length > top.length ? `Top ${top.length} of ${d.holdings.length} names. They hold ${pct(top.reduce((s, h) => s + h.weight, 0), 0)} of positions.` : `All ${d.holdings.length} names are shown.`}</div>
      </section>
    </div>

    <div class="grid g-main" style="margin-bottom:16px">
      ${ibkr ? `<section class="card">
        <h2>IBKR over time <span class="hint">daily, from Flex statements</span>
          <span class="right"><span class="seg" id="ranges">${RANGES.map(([k]) => `<button data-r="${k}" class="${k === range ? "on" : ""}">${k}</button>`).join("")}</span></span></h2>
        <div id="hist"></div>
      </section>` : ""}
      <section class="card">
        <h2>Allocation <span class="right"><span class="seg" id="groups">${groups.map(([k, l]) => `<button data-g="${k}" class="${k === group ? "on" : ""}">${l}</button>`).join("")}</span></span></h2>
        <div id="alloc"></div>
      </section>
    </div>

    <section class="card">
      <h2>Accounts <a class="right" href="#/accounts">Manage →</a></h2>
      <div class="table-wrap"><table class="t">
        <thead><tr><th>Account</th><th>Kind</th><th class="r">Positions</th><th class="r">Equity</th><th class="r">Loan</th><th class="r">Leverage</th><th>Last reading</th></tr></thead>
        <tbody>${d.accounts.map((a) => `<tr class="click" data-href="#/accounts">
          <td><b>${esc(a.name)}</b><span class="sym-name">${esc(a.role || "")}</span></td>
          <td>${a.kind === "locked" ? `<span class="st muted">${icon("lock")}Locked</span>` : "Tradeable"}</td>
          <td class="r num">${a.positions_usd ? money(a.positions_usd) : "–"}</td>
          <td class="r num">${money(a.equity_usd)}</td>
          <td class="r num">${a.loan_usd ? money(a.loan_usd) : "–"}</td>
          <td class="r num">${a.leverage ? a.leverage.toFixed(2) + "×" : "–"}</td>
          <td>${day(a.as_of)} <span class="muted small">${ago(a.as_of)}</span></td></tr>`).join("")}</tbody>
      </table></div>
    </section>
  </div>`;

  main.querySelector("#palette").onclick = () => window.invest.openPalette();
  main.querySelectorAll("tr[data-href]").forEach((tr) => (tr.onclick = () => (location.hash = tr.dataset.href)));

  const drawHist = () => {
    if (!ibkr) return;
    const days = RANGES.find(([k]) => k === range)[1];
    const cut = new Date(Date.now() - days * 864e5).toISOString().slice(0, 10);
    const pts = hist.filter((h) => h.day >= cut);
    lineChart(main.querySelector("#hist"), [
      { name: "Positions (gross)", color: "var(--series-1)", points: pts.map((h) => ({ x: h.day, y: h.ibkr_usd + (h.loan_usd || 0) })) },
      { name: "Equity", color: "var(--series-3)", points: pts.map((h) => ({ x: h.day, y: h.ibkr_usd })) },
      { name: "Margin loan", color: "var(--series-2)", points: pts.map((h) => ({ x: h.day, y: h.loan_usd })) },
    ], { height: 250, yFormat: compact, zeroBased: true });
  };
  const drawAlloc = () => {
    const rows = d[group].slice(0, 9);
    const rest = d[group].slice(9);
    if (rest.length) rows.push({ key: `Other (${rest.length})`, weight: rest.reduce((s, x) => s + x.weight, 0), value_usd: rest.reduce((s, x) => s + x.value_usd, 0) });
    const cap = group === "by_sector" ? r.sector_cap : null;
    main.querySelector("#alloc").innerHTML = hbars(rows.map((x) => ({ key: x.key, weight: x.weight,
      label: esc(group === "by_account" ? x.key.replace("Interactive Brokers", "IBKR") : x.key), title: `${x.key}: ${money(x.value_usd)}` })),
      { cap, max: 1, color: "var(--series-1)" }) +
      `<div class="small muted" style="margin-top:12px">${group === "by_theme" ? "A name can carry several themes, so themes add up past 100%." :
        cap ? `Dashed line is the ${pct(cap, 0)} sector cap.` : all ? "Share of positions across all accounts." : "Share of IBKR positions."}</div>`;
  };
  drawHist(); drawAlloc();
  if (ibkr) main.querySelector("#ranges").onclick = (e) => { const b = e.target.closest("button"); if (!b) return; range = b.dataset.r;
    main.querySelectorAll("#ranges button").forEach((x) => x.classList.toggle("on", x === b)); drawHist(); };
  main.querySelector("#groups").onclick = (e) => { const b = e.target.closest("button"); if (!b) return; group = b.dataset.g;
    main.querySelectorAll("#groups button").forEach((x) => x.classList.toggle("on", x === b)); drawAlloc(); };
  onResize(drawHist);
}

export function item(h) {
  const link = h.symbol ? `#/t/${encodeURIComponent(h.symbol)}` : h.kind === "leverage" || h.kind === "sector" || h.kind === "margin" ? "#/stress" :
    h.kind.startsWith("stale") || h.kind === "sync" ? "#/accounts" : "#/reviews";
  return `<a class="item ${h.severity}" href="${link}" style="text-decoration:none;color:inherit">
    <span class="ico">${icon(h.severity === "low" ? "info" : "alert")}</span>
    <span><div class="t">${esc(h.title)}</div>${h.detail ? `<div class="d">${esc(h.detail)}</div>` : ""}</span>
    <span class="go small muted">${h.severity === "high" ? "Act now" : h.severity === "medium" ? "Look soon" : ""}</span></a>`;
}

// First run: no account yet.
function welcome() {
  return `<div class="page"><div class="page-head"><div><h1>Welcome to Soroban</h1>
      <div class="sub">One page for everything you invest in, with the reasons you bought each holding.</div></div></div>
    <section class="card" style="max-width:720px"><h2>Start here</h2>
      <ol class="steps" style="margin:0 0 14px;padding-left:20px;line-height:1.9">
        <li>Add each place you hold investments: an Interactive Brokers account, another broker, a pension.</li>
        <li>Type in the holdings of a broker account, or connect IBKR with a Flex query.</li>
        <li>Write why you own each holding, and what would make you sell it, on its ticker page.</li>
      </ol>
      <a class="btn primary" href="#/accounts">${icon("plus")} Add your first account</a>
      <p class="small muted" style="margin:14px 0 0">To look around first, run <kbd>python -m invest demo</kbd>:
        it opens Soroban on made-up accounts and leaves yours empty.</p></section></div>`;
}
