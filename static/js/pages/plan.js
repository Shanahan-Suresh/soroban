// The sell-off plan for the margin account: what to sell, in what order, and at which price of the core
// holding, so that a repeat of its worst day never brings a margin call. Worked out by invest/plan.py.
import { get, post, esc, money, pct, day, how, icon, drawer, closeDrawer, toast } from "../ui.js";

const P = (v) => (v == null ? "–" : "$" + v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));

export async function render(main) {
  const d = await get("/api/plan");
  const edit = () => editPlan(d, () => render(main));
  if (d.unset) {
    main.innerHTML = `<div class="page">
      <div class="page-head"><div><h1>Plan</h1>
        <div class="sub">A sell-off order for the margin account, so one core holding can always repeat its worst day without a margin call.</div></div></div>
      <section class="card"><h2>No plan saved</h2>
        <p>Pick the holding you want to keep longest, then list the others in the order you would sell them, weakest first.
          The page then shows the price of the core holding at which each sale is due.</p>
        ${d.holdings.length ? `<p><button class="btn primary" data-edit>${icon("plus")} Make a plan</button></p>`
          : `<p class="muted">The plan needs holdings in an IBKR account synced through Flex. Set one up on the Accounts page.</p>`}
      </section></div>`;
    main.querySelector("[data-edit]")?.addEventListener("click", edit);
    return;
  }
  if (d.error) {
    main.innerHTML = `<div class="page"><div class="empty">${esc(d.error)}</div>
      <p><button class="btn" data-edit>${icon("edit")} Edit plan</button></p></div>`;
    main.querySelector("[data-edit]").addEventListener("click", edit);
    return;
  }
  const sym = d.symbol, w = d.worst, nxt = d.steps.find((s) => s.held);
  const nextWhat = nxt ? nxt.label : `${sym} shares`;
  const nextFall = d.next_price ? 1 - d.next_price / d.price : null;
  const lede = d.sell_now
    ? `<b>Sell ${esc(nextWhat)} now.</b> ${esc(sym)} can fall only <b>${pct(d.room)}</b> before a margin call. That is less than its worst day, ${pct(w.fall)} on ${day(w.day)}.`
    : `No sale needed today. ${esc(sym)} can fall <b>${pct(d.room)}</b> before a margin call, more than its worst day (${pct(w.fall)} on ${day(w.day)}).
       The first sale, <b>${esc(nextWhat)}</b>, comes if ${esc(sym)} closes at or below <b>${P(d.next_price)}</b>.`;

  const status = (s) => {
    if (!s.held) return `<span class="st good">${icon("checkCircle")}Sold</span>`;
    if (s === nxt) return `<span class="st ${d.sell_now ? "high" : "medium"}">${icon("flag")}${d.sell_now ? "Sell now" : "Next"}</span>`;
    return `<span class="st muted">${icon("circle")}Later</span>`;
  };
  const steps = d.steps.map((s, i) => `<tr>
      <td>${status(s)}</td><td><b>${i + 1}. ${esc(s.label)}</b><div class="muted small">${esc(s.why)}</div></td>
      <td class="r num">${s.held ? `<b>${P(s.price)}</b><div class="muted small">${pct(-s.fall, 1, true)}</div>` : "–"}</td>
      <td class="r num">${s.held ? money(s.excess_before) : "–"}</td>
      <td class="r num">${s.held ? money(s.sold) : "–"}</td>
      <td class="r num">${s.held ? pct(s.room_after) : "–"}</td></tr>`).join("");
  const trims = d.trims.map((t) => `<tr><td class="r num"><b>${P(t.price)}</b> <span class="muted small">${pct(-t.fall, 1, true)}</span></td>
      <td class="r num">${t.sell ? `${t.sell} share${t.sell === 1 ? "" : "s"}` : "–"}</td><td class="r num">${t.hold}</td><td class="r num">${money(t.loan_after)}</td></tr>`).join("");

  main.innerHTML = `<div class="page">
    <div class="page-head"><div><h1>Plan</h1>
      <div class="sub">The sell-off plan for the margin account: sell the weakest holdings first, so ${esc(sym)} can always repeat its worst day without a margin call.</div></div>
      <div class="actions"><button class="btn" data-edit>${icon("edit")} Edit plan</button></div></div>
    <p class="lede">${lede}</p>
    <div class="grid g4" style="margin-bottom:16px">
      <div class="tile"><div class="label">Room before a call</div><div class="value">${pct(d.room)}</div>
        <div class="foot">The call comes at ${esc(sym)} ${P(d.call_price)}. It is ${P(d.price)} now.</div></div>
      <div class="tile"><div class="label">Worst day since ${new Date(w.since).getFullYear()}</div><div class="value">${pct(-w.fall, 1, true)}</div>
        <div class="foot">${day(w.day)}. The plan keeps at least this much room.</div></div>
      <div class="tile"><div class="label">Next sale</div><div class="value">${P(d.next_price)}</div>
        <div class="foot">${esc(nextWhat)}, when ${esc(sym)} closes at or below this${nextFall != null && nextFall > 0 ? ` (${pct(-nextFall, 1, true)})` : ""}.</div></div>
      <div class="tile"><div class="label">Excess liquidity</div><div class="value">${money(d.excess)}</div>
        <div class="foot">${d.excess_at_next != null ? `About ${money(d.excess_at_next)} at the next sale. ` : ""}IBKR's own figure may differ a little.</div></div>
    </div>
    <section class="card" style="margin-bottom:16px"><h2>Sale order</h2>
      <div class="table-wrap"><table class="t nosort"><thead><tr><th>Status</th><th>Sell</th><th class="r">When ${esc(sym)} closes at or below</th>
        <th class="r">Excess then</th><th class="r">Brings in</th><th class="r">Room after</th></tr></thead><tbody>${steps}</tbody></table></div>
      <p class="muted small" style="margin-top:10px">Weakest first. If one sale leaves too little room, the next one goes at the same price.</p>
    </section>
    ${trims ? `<section class="card" style="margin-bottom:16px"><h2>Then trim ${esc(sym)}</h2>
      <p class="muted small">Once only ${esc(sym)} is left, sell these shares when it closes at or below each price. Each row follows the one above it.</p>
      <div class="table-wrap"><table class="t nosort"><thead><tr><th class="r">${esc(sym)} at or below</th><th class="r">Sell</th><th class="r">Shares left</th><th class="r">Loan after</th></tr></thead>
        <tbody>${trims}</tbody></table></div></section>` : ""}
    <section class="card"><h2>Money put in</h2>
      <p>Each ${money(d.what_if_deposit)} put in moves the first sale from <b>${P(d.next_price)}</b> to <b>${P(d.next_price_with_deposit)}</b>.
        Sync IBKR after each deposit, so the plan sees the smaller loan.</p>
      ${how(`<p><b>The rule.</b> ${esc(sym)}'s worst one-day fall since ${day(w.since)} was ${pct(w.fall, 2)} on ${day(w.day)}.
        The plan keeps the room before a call at least that big. When ${esc(sym)} closes low enough to shrink the room under it, the next holdings in the order are sold.
        A worse day in the future raises the bar, and every price on this page moves with it.</p>
        <p><b>Room before a call</b> is how far ${esc(sym)} can fall from its last close before IBKR's maintenance meets the account's worth.
        The other holdings move by their two-year weekly beta to ${esc(sym)}. The maintenance rates match the figure IBKR's Balances page showed, when one is saved.</p>
        <p><b>Data.</b> The loan is ${money(d.loan)} from the IBKR statement of ${day(d.as_of)}. Prices are the latest closes.
        Each sale is priced where the holding would be on that day, and pays the loan down by its full value. Commission is left out.</p>
        <p><b>Excess liquidity</b> here is the tracker's estimate: worth minus IBKR's maintenance. Check IBKR's own figure before a sale.</p>
        <p>The order and the reasons are yours: <b>Edit plan</b> changes them.</p>`)}
    </section></div>`;
  main.querySelector("[data-edit]").addEventListener("click", edit);
}

// The plan form: the core holding, then one row per sale step (symbols, a label, the reason), weakest first.
function editPlan(d, done) {
  const cfg = d.plan || { core: "", order: [], trim_rows: 5, trim_step: 0.05, what_if_deposit: 1000 };
  const opts = (sel) => d.holdings.map((s) => `<option${s === sel ? " selected" : ""}>${esc(s)}</option>`).join("");
  const row = (s = { symbols: [], label: "", why: "" }) => `<div class="plan-step" style="display:grid;grid-template-columns:1fr 1fr auto;gap:6px;margin-bottom:8px">
      <input class="in" name="symbols" placeholder="Symbols, comma between" value="${esc(s.symbols.join(", "))}">
      <input class="in" name="label" placeholder="Label (optional)" value="${esc(s.label === s.symbols.join(" and ") ? "" : s.label)}">
      <span><button type="button" class="btn ghost sm" data-up title="Move up">↑</button><button type="button" class="btn ghost sm" data-del title="Remove">${icon("x")}</button></span>
      <textarea class="in" name="why" rows="2" placeholder="Why it goes at this point" style="grid-column:1 / -1">${esc(s.why)}</textarea></div>`;
  drawer("Sell-off plan", `<form class="form">
      <label class="f">Core holding, kept longest<select class="in" name="core">${opts(cfg.core)}</select></label>
      <p class="muted small" style="margin:0">Sale steps, weakest first. Leave out the core holding: it is trimmed last.</p>
      <div data-steps>${cfg.order.map(row).join("")}</div>
      <div><button type="button" class="btn sm" data-add>${icon("plus")} Add a step</button></div>
      <div class="row">
        <label class="f">Trim rows<input class="in" name="trim_rows" type="number" min="1" max="20" value="${cfg.trim_rows}"></label>
        <label class="f">Trim step, %<input class="in" name="trim_step" type="number" step="0.5" min="0.5" value="${(cfg.trim_step * 100).toFixed(1)}"></label>
        <label class="f">Deposit to test<input class="in" name="what_if_deposit" type="number" step="100" min="0" value="${cfg.what_if_deposit}"></label>
      </div>
      <div class="acts">${d.plan ? `<button type="button" class="btn ghost" data-clear>Delete plan</button>` : ""}
        <button class="btn primary">Save plan</button></div></form>`, (el) => {
    const steps = el.querySelector("[data-steps]");
    el.querySelector("[data-add]").onclick = () => steps.insertAdjacentHTML("beforeend", row());
    steps.onclick = (e) => {
      const step = e.target.closest(".plan-step");
      if (e.target.closest("[data-del]")) step.remove();
      else if (e.target.closest("[data-up]") && step.previousElementSibling) steps.insertBefore(step, step.previousElementSibling);
    };
    const save = async (plan) => {
      try { await post("/api/plan", { plan }); closeDrawer(); toast(plan ? "Plan saved" : "Plan deleted"); done(); }
      catch (err) { toast(err.message, true); }
    };
    el.querySelector("[data-clear]")?.addEventListener("click", () => save(null));
    el.querySelector("form").onsubmit = (e) => {
      e.preventDefault();
      const f = e.target;
      const order = [...steps.querySelectorAll(".plan-step")].map((s) => ({
        symbols: s.querySelector("[name=symbols]").value.split(",").map((x) => x.trim()).filter(Boolean),
        label: s.querySelector("[name=label]").value.trim(), why: s.querySelector("[name=why]").value.trim(),
      })).filter((s) => s.symbols.length);
      save({ core: f.core.value, order, trim_rows: +f.trim_rows.value, trim_step: +f.trim_step.value / 100,
             what_if_deposit: +f.what_if_deposit.value });
    };
  });
}
