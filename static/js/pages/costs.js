// What trading has cost the IBKR account and why, one question per tab: where the money went, options,
// margin interest, and stock order size and pricing plan.
import { get, esc, money, dollars, pct, day, signed, onResize, tabs, how, noFlex } from "../ui.js";
import { stackedBars, seriesColor } from "../charts.js";

const plMoney = (v) => `<b class="${v < 0 ? "down" : "up"}">${v < 0 ? "−" : "+"}${money(Math.abs(v))}</b>`;

export async function render(main) {
  const d = await get("/api/costs");
  if (d.no_flex) { main.innerHTML = noFlex("Costs"); return; }
  main.innerHTML = `<div class="page">
    <div class="page-head"><div><h1>Costs</h1>
      <div class="sub">What the IBKR account paid IBKR since its first trade on ${day(d.totals.from)}.</div></div></div>
    <div id="cost-tabs"></div></div>`;
  let redraw = () => {};
  tabs(main.querySelector("#cost-tabs"), "costs", [
    { id: "summary", label: "Where it went" }, { id: "options", label: "Options" },
    { id: "interest", label: "Margin interest" }, { id: "orders", label: "Stock orders" },
  ], (id, el) => { redraw = ({ summary, options, interest, orders })[id](el, d) || (() => {}); });
  onResize(() => redraw());
}

// ---- Where it went ----
function summary(el, d) {
  const t = d.totals, i = d.interest;
  el.innerHTML = `<p class="lede">You paid <b>${money(t.commission + i.total)}</b> in all: <b>${money(t.commission)}</b> of commission
      and <b>${money(i.total)}</b> of margin interest. Options took <b>${money(t.options)}</b> of the commission. Stocks took only <b>${money(t.stocks)}</b>.</p>
    <div class="fact-grid" style="margin-bottom:16px">${d.findings.map((f) =>
      `<div class="fact"><div class="fig">${esc(f.fig)}</div><div class="lab">${esc(f.lab)}</div><div class="more">${esc(f.more)}</div></div>`).join("")}</div>
    <section class="card"><h2>Each month</h2><div id="ch-month"></div>
      ${how(`<p>This month's interest (${money(i.accrued_this_month)} so far) is added up daily. IBKR charges it early next month.</p>
        <p>Facts come from the account's own trades. They are not advice on what to buy or sell.</p>`)}</section>`;
  const draw = () => stackedBars(el.querySelector("#ch-month"), d.months.map((m) => ({ x: m.month, ...m })), [
    { key: "options", name: "Option commission", color: seriesColor(0) },
    { key: "stocks", name: "Stock commission", color: seriesColor(1) },
    { key: "interest", name: "Margin interest", color: seriesColor(2) },
  ]);
  draw();
  return draw;
}

// ---- Options ----
function options(el, d) {
  const o = d.options;
  if (!o.trades) { el.innerHTML = '<div class="empty">No option trades.</div>'; return; }
  el.innerHTML = `<p class="lede">Options lost ${plMoney(o.result_before)} before commission and ${plMoney(o.result_after)} after it.
      Commission on ${o.trades} option trades came to <b>${money(o.cost)}</b>, about <b>${money(o.cost / o.trades, { cents: true })}</b> a trade.</p>
    <section class="card"><h2>Options by stock <span class="hint">the ten with the most commission</span></h2>
      <table class="t"><thead><tr><th>Stock</th><th class="r">Trades</th><th class="r">Commission</th><th class="r">Before commission</th><th class="r">After commission</th></tr></thead><tbody>
      ${o.by_underlying.map((u) => `<tr><td><a href="#/t/${encodeURIComponent(u.underlying)}">${esc(u.underlying)}</a></td><td class="r num">${u.trades}</td><td class="r num">${money(u.cost)}</td>
        <td class="r num">${signed(u.before)}</td><td class="r num"><b>${signed(u.after)}</b></td></tr>`).join("")}
      <tr class="total"><td>All ${o.contracts_listed} contracts</td><td class="r num">${o.trades}</td><td class="r num">${money(o.cost)}</td>
        <td class="r num">${signed(o.result_before)}</td><td class="r num">${signed(o.result_after)}</td></tr></tbody></table>
      ${how(`<p>IBKR charges ${dollars(d.pricing.option_tiered.per_contract, { cents: true })} a contract, ${dollars(d.pricing.option_tiered.min, { cents: true })} at least per order, plus exchange and clearing fees.
        You paid ${money(o.cost_per_contract, { cents: true })} a contract on average.</p>
        <p>One contract covers 100 shares, but you pay only the premium. So commission is a bigger share of the money: ${pct(o.cost_pct_of_premium, 2)} of the premium you traded,
        against ${pct(d.totals.stock_cost_pct, 2)} on stocks.</p>
        <p>The gap between the buy and sell price is a further cost on options. The statements do not record it.</p>`, "Why options cost more")}</section>`;
}

// ---- Margin interest ----
function interest(el, d) {
  const i = d.interest;
  const puts = [[1000, money(1000)], [5000, money(5000)]];
  if (i.deposit_to_cap > 0) puts.push([i.deposit_to_cap, `${money(i.deposit_to_cap)} (to your ${i.leverage_cap.toFixed(1)}x cap)`]);
  puts.push([i.loan, `${money(i.loan)} (the whole loan)`]);
  el.innerHTML = `<p class="lede">You borrow <b>${money(i.loan)}</b> at <b>${pct(i.rate, 2)}</b>. That costs about <b>${money(i.per_year_now)}</b> a year.
      Each ${money(1000)} you put in cuts it by about <b>${money(i.per_1000)}</b>.</p>
    <div class="grid g2">
      <section class="card"><h2>Interest saved a year if you put in</h2>
        <table class="t"><tbody>${puts.map(([amt, label]) => `<tr><td>${label}</td><td class="r num"><b>${money(Math.min(amt, i.loan) * i.rate)}</b></td></tr>`).join("")}</tbody></table>
        ${how("<p>At today's rate. IBKR's rate moves with the US benchmark rate.</p>")}</section>
      <section class="card"><h2>So far</h2>
        <table class="t"><tbody>
          <tr><td>Since the first trade</td><td class="r num">${money(i.total)}</td></tr>
          <tr><td>Last 12 months</td><td class="r num">${money(i.last_12m)}</td></tr>
          <tr><td>Leverage now</td><td class="r num">${i.leverage.toFixed(2)}x <span class="muted">(cap ${i.leverage_cap.toFixed(1)}x)</span></td></tr></tbody></table></section>
    </div>`;
}

// ---- Stock orders ----
function orders(el, d) {
  const rp = d.repricing, j = d.joinable, bands = d.size_bands;
  const small = bands[0];
  el.innerHTML = `<p class="lede">Stock commission is small: <b>${money(d.totals.stocks)}</b> on all stock trades.
      Joining same-week orders would have saved only <b>${money(j.saved, { cents: true })}</b>. ${rp.tiered <= rp.fixed ? "Your Tiered plan is the cheaper one." : "The Fixed plan would be cheaper."}</p>
    <div class="grid g2">
      <section class="card"><h2>Cost by order size</h2>${sizeTable(bands)}
        ${how(`<p>IBKR's Tiered minimum is ${dollars(d.pricing.stock_tiered.min, { cents: true })} an order. A small order pays more for each dollar:
          ${small.orders} orders under ${money(small.to)} paid ${pct(small.cost_pct, 2)} of their value.</p>`)}</section>
      <section class="card"><h2>Tiered or Fixed</h2>${planTable(rp, d.pricing)}
        <h3 class="sub-h">Same stock, same side, same week</h3>${joinTable(j)}
        ${how(`<p>An order is every fill of one stock and side on one day. Rates: ${esc(d.pricing.source)}.</p>`)}</section>
    </div>`;
}

function sizeTable(bands) {
  const top = Math.max(...bands.map((b) => b.cost_pct || 0), 1e-6);
  const name = (b) => (b.to == null ? `${money(b.from)} and up` : b.from === 0 ? `Under ${money(b.to)}` : `${money(b.from)} to ${money(b.to)}`);
  return `<table class="t nosort"><thead><tr><th>Order size</th><th class="r">Orders</th><th class="r">Cost</th><th style="width:30%"></th></tr></thead><tbody>
    ${bands.filter((b) => b.orders).map((b) => `<tr><td>${name(b)}</td><td class="r num">${b.orders}</td>
      <td class="r num">${pct(b.cost_pct, 2)}</td><td><div class="ybar plain"><span style="left:0;width:${(b.cost_pct / top) * 100}%"></span></div></td></tr>`).join("")}</tbody></table>`;
}

function planTable(rp, pricing) {
  const s = pricing.stock_tiered, f = pricing.stock_fixed;
  const row = (name, rate, cost) => `<tr><td>${name}${rp.plan_now === name ? ' <span class="muted">(yours)</span>' : ""}</td><td class="muted small">${rate}</td><td class="r num">${money(cost, { cents: true })}</td></tr>`;
  return `<table class="t nosort"><thead><tr><th>Plan</th><th>Rate</th><th class="r">${rp.orders} US orders</th></tr></thead><tbody>
    ${row("Tiered", `${dollars(s.per_share, { cents: true, digits: 4 })} a share, ${dollars(s.min, { cents: true })} minimum, plus fees`, rp.tiered)}
    ${row("Fixed", `${dollars(f.per_share, { cents: true, digits: 3 })} a share, ${dollars(f.min, { cents: true })} minimum, fees in`, rp.fixed)}</tbody></table>`;
}

function joinTable(j) {
  if (!j.groups) return '<p class="muted">No two orders of one stock and side fell in the same week.</p>';
  return `<table class="t"><thead><tr><th>Stock</th><th>Week of</th><th class="r">Orders</th><th class="r">Paid</th><th class="r">As one</th></tr></thead><tbody>
    ${j.top.slice(0, 5).map((g) => `<tr><td>${esc(g.symbol)} <span class="muted">${g.side === "BUY" ? "buys" : "sells"}</span></td><td>${day(g.week_of)}</td>
      <td class="r num">${g.orders}</td><td class="r num">${money(g.paid, { cents: true })}</td><td class="r num">${money(g.as_one, { cents: true })}</td></tr>`).join("")}</tbody></table>`;
}
