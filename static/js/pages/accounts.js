import { get, post, esc, money, BASE, BASE_NAME, pct, day, ago, icon, sev, toast, drawer, closeDrawer, formData, num, price, actorTag, today } from "../ui.js";

let poll;

// How each kind of account is set up: the add form offers these three.
const TYPES = {
  flex: { kind: "tradeable", label: "Interactive Brokers, synced by Flex statement" },
  manual: { kind: "tradeable", label: "Another broker: you type in the holdings" },
  balance: { kind: "locked", label: "A locked balance, such as a pension" },
};

export async function render(main) {
  clearInterval(poll);
  const d = await get("/api/accounts");
  const rules = Object.fromEntries(d.rules.map((r) => [r.key, r]));
  const perUsd = Object.fromEntries(d.fx.map((r) => [r.currency, r.per_usd]));
  const usdPer = (ccy) => (ccy === "USD" ? 1 : perUsd[ccy] ? 1 / perUsd[ccy] : null);
  const reload = () => render(main);

  main.innerHTML = `<div class="page">
    <div class="page-head"><div><h1>Accounts &amp; sync</h1>
      <div class="sub">An IBKR account syncs from Flex statements. Another broker's account keeps the share counts you type in and takes fresh prices. A locked account is a balance you enter.</div></div>
      <div class="actions"><button class="btn" id="add">${icon("plus")} Add account</button>
        <button class="btn" id="prices">${icon("trend")} Refresh prices and FX</button></div></div>
    ${d.sync.error ? `<div class="banner">${icon("alert")}<span>Last sync failed: ${esc(d.sync.error)}</span></div>` : ""}
    ${d.accounts.length ? `<div class="grid g2" style="margin-bottom:16px">${d.accounts.map((a) => accountCard(a, d, rules)).join("")}</div>`
      : `<section class="card" style="margin-bottom:16px"><h2>No accounts yet</h2>
          <p class="muted">Add each place you hold investments. Start with "Add account" above.</p></section>`}
    <div class="grid g2">
      <section class="card"><h2>Rules <span class="hint">the open-items list checks these</span></h2>
        <table class="t"><tbody>${d.rules.map((r) => `<tr><td>${esc(r.label)}</td>
          <td class="r num" style="white-space:nowrap"><b>${fmtRule(r)}</b></td><td class="r" style="width:70px"><button class="btn ghost sm" data-rule="${esc(r.key)}">${icon("edit")}</button></td></tr>`).join("")}</tbody></table></section>
      <section class="card"><h2>Exchange rates <span class="hint">ECB reference rates</span></h2>
        <div class="row" style="justify-content:space-between;align-items:center;margin-bottom:12px">
          <span>Figures are shown in <b>${esc(BASE_NAME)}</b> (${esc(BASE)})</span>
          <button class="btn ghost sm" id="base">${icon("edit")} Change</button></div>
        ${d.fx.length ? `<table class="t"><tbody>${d.fx.map((r) => `<tr><td>1 US dollar in ${esc(r.currency)}</td>
          <td class="r num"><b>${r.per_usd.toFixed(4)}</b></td><td class="muted small">${day(r.day)}</td></tr>`).join("")}</tbody></table>`
          : '<div class="empty">Every account and holding is in US dollars, so no rates are needed.</div>'}
        <div class="small muted" style="margin-top:12px">Holdings and balances in another currency convert at these rates.</div></section>
    </div>
  </div>`;

  main.querySelector("#add").onclick = () => addAccount(d);
  main.querySelector("#base").onclick = () => pickBase();
  main.querySelector("#prices").onclick = async (e) => {
    e.target.disabled = true;
    try { const r = await post("/api/prices"); toast(`Updated ${r.prices?.updated ?? 0} prices and FX`); reload(); }
    catch (err) { toast(err.message, true); e.target.disabled = false; }
  };
  main.querySelectorAll("[data-sync]").forEach((b) => (b.onclick = async () => {
    const force = b.dataset.sync === "force";
    try {
      await post("/api/sync", { force });
      toast("IBKR sync started");
      b.disabled = true;
      poll = setInterval(async () => {
        const s = (await get("/api/accounts")).sync;
        if (!s.running) { clearInterval(poll); toast(s.error ? "Sync failed: " + s.error : "IBKR sync finished", !!s.error); reload(); window.invest.refreshCounts(); }
      }, 2500);
    } catch (err) { toast(err.message, true); }
  }));
  main.querySelectorAll("[data-setup]").forEach((b) => (b.onclick = () => ibkrSetup(d.ibkr, reload)));
  main.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => editAccount(d.accounts.find((x) => x.id === b.dataset.edit))));
  main.querySelectorAll("[data-holdings]").forEach((b) => (b.onclick = () => editHoldings(d.accounts.find((x) => x.id === b.dataset.holdings), usdPer, reload)));
  main.querySelectorAll("[data-balance]").forEach((b) => (b.onclick = () => {
    const a = d.accounts.find((x) => x.id === b.dataset.balance);
    const rate = usdPer(a.currency);
    drawer(`Balance for ${a.name}`, `<form class="form">
      <label class="f">Balance in ${esc(a.currency)}<input class="in" name="balance" type="number" step="any" required value="${a.latest_value?.balance_native ?? ""}"></label>
      <div class="row"><label class="f">US dollars per ${esc(a.currency)}<input class="in" name="usd_per_unit" type="number" step="any" required value="${rate ? rate.toFixed(6) : ""}"></label>
        <label class="f">As of<input class="in" name="as_of" type="date" value="${today()}"></label></div>
      <label class="f">Note (optional)<input class="in" name="note" placeholder="From the annual statement"></label>
      <div class="acts"><button type="button" class="btn ghost" data-x>Cancel</button><button class="btn primary">Save</button></div></form>`, (el) => {
      el.querySelector("[data-x]").onclick = closeDrawer;
      el.querySelector("form").onsubmit = async (e) => {
        e.preventDefault();
        try { await post("/api/balance", { account_id: a.id, ...formData(e.target) }); closeDrawer(); toast("Balance saved"); reload(); }
        catch (err) { toast(err.message, true); }
      };
    });
  }));
  main.querySelectorAll("[data-rule]").forEach((b) => (b.onclick = () => {
    const r = rules[b.dataset.rule];
    const shown = r.unit === "fraction" ? +(r.value * 100).toFixed(2) : r.value;
    drawer("Change rule", `<form class="form"><div>${esc(r.label)}</div>
      <label class="f">Value${r.unit === "fraction" ? " (%)" : r.unit === "ratio" ? " (×)" : ` (${esc(r.unit)})`}<input class="in" name="value" type="number" step="any" required value="${shown}"></label>
      <div class="acts"><button type="button" class="btn ghost" data-x>Cancel</button><button class="btn primary">Save</button></div></form>`, (el) => {
      el.querySelector("[data-x]").onclick = closeDrawer;
      el.querySelector("form").onsubmit = async (e) => {
        e.preventDefault();
        const v = +formData(e.target).value;
        try { await post("/api/rule", { key: r.key, value: r.unit === "fraction" ? v / 100 : v }); closeDrawer(); toast("Rule saved"); reload(); window.invest.refreshCounts(); }
        catch (err) { toast(err.message, true); }
      };
    });
  }));
}

function fmtRule(r) {
  return r.unit === "fraction" ? pct(r.value, 0) : r.unit === "ratio" ? r.value + "×" : `${r.value} ${r.unit}`;
}

function staleness(a, rules) {
  if (!a.as_of) return sev("medium", "No reading yet");
  const days = (Date.now() - Date.parse(a.as_of)) / 864e5;
  if (a.sync_mode === "flex") return days > 4 ? sev("medium", `Statement is ${Math.round(days)} days old`) : `<span class="st good">${icon("checkCircle")}Current</span>`;
  const limit = (a.kind === "locked" ? rules.locked_stale_months : rules.manual_stale_months)?.value || 12;
  return days / 30.44 > limit ? sev("low", `Older than ${limit} months`) : `<span class="st good">${icon("checkCircle")}Within ${limit} months</span>`;
}

const TOKEN_WORD = { env: "from the IBKR_FLEX_TOKEN variable", command: "from the token command" };

function accountCard(a, d, rules) {
  const head = `<h2>${a.kind === "locked" ? icon("lock", 'style="width:16px;height:16px;color:var(--text-muted)"') : ""}${esc(a.name)}
    <span class="hint">${esc(a.role || a.broker || "")}</span>
    <button class="btn ghost sm" data-edit="${esc(a.id)}" title="Rename or remove" style="margin-left:auto">${icon("edit")}</button></h2>`;
  const facts = `<div class="kv" style="margin-bottom:14px">
    <div><span>${a.kind === "locked" ? "Balance" : "Equity"}</span><b>${money(a.equity_usd)}</b>
      ${a.latest_value?.balance_native != null && a.currency !== "USD" ? `<span class="small">${esc(a.currency)} ${num(a.latest_value.balance_native, 2)}</span>` : ""}</div>
    ${a.positions_usd ? `<div><span>Positions</span><b>${money(a.positions_usd)}</b><span class="small">${a.positions.length} lines</span></div>` : ""}
    ${a.loan_usd ? `<div><span>Margin loan</span><b>${money(a.loan_usd)}</b><span class="small">${a.leverage.toFixed(2)}× leverage</span></div>` : ""}
    <div><span>Last reading</span><b>${day(a.as_of)}</b><span class="small">${ago(a.as_of)}</span></div></div>
    <div style="margin-bottom:12px">${staleness(a, rules)}</div>`;
  if (a.sync_mode === "flex") {
    const minH = rules.ibkr_min_hours?.value || 6;
    const ready = d.ibkr.query_id && d.ibkr.token;
    const setup = `<div class="small" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:14px">
        ${ready ? `<span class="muted">Flex query ${esc(d.ibkr.query_id)}, token ${TOKEN_WORD[d.ibkr.token]}.</span>`
          : `<span class="st medium">${icon("alert")}IBKR is not set up yet: it needs a Flex query ID and a token.</span>`}
        <button class="btn ghost sm" data-setup>${icon("edit")} IBKR setup</button></div>`;
    return `<section class="card">${head}${facts}${setup}
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:14px">
        <button class="btn primary" data-sync="normal" ${d.sync.running || !ready ? "disabled" : ""}>${icon("sync")} ${d.sync.running ? "Syncing…" : "Sync IBKR now"}</button>
        <button class="btn ghost sm" data-sync="force" ${ready ? "" : "disabled"} title="Skips the ${minH}-hour guard. IBKR locks the token out after too many requests.">Force</button>
        <span class="small muted">One Flex request per sync, at most once every ${minH} hours. IBKR syncs only when you press this button.</span></div>
      <div class="label-sm">Recent syncs</div>
      <table class="t"><tbody>${a.syncs.map((s) => `<tr><td class="num small">${day(s.started_at)} ${s.started_at.slice(11, 16)}</td>
        <td class="small">${s.source === "file" ? "Saved statement" : s.source === "flex" ? "Flex request" : esc(s.source)}</td>
        <td class="small">${s.statement_date ? "statement " + day(s.statement_date, false) : ""}</td>
        <td>${s.status === "ok" ? `<span class="st good small">${icon("check")}OK</span>` : `<span class="st high small" title="${esc(s.error || "")}">${icon("alert")}${esc(s.status)}</span>`}</td>
        <td class="small">${actorTag(s.actor)}</td></tr>`).join("") || '<tr><td class="empty">No syncs yet.</td></tr>'}</tbody></table></section>`;
  }
  if (a.sync_mode === "manual") {
    const byCcy = {};
    a.positions.forEach((p) => (byCcy[p.currency] ||= []).push(p));
    const ccys = Object.keys(byCcy).sort((x, y) => (x === "USD" ? -1 : y === "USD" ? 1 : x.localeCompare(y)));
    const lines = (ps) => ps.map((p) => `<tr><td><a href="#/t/${encodeURIComponent(p.symbol)}" class="sym">${esc(p.symbol)}</a></td>
      <td class="r num">${num(p.quantity, 4)}</td><td class="r num">${price(p.mark, p.currency)}</td><td class="r num">${money(p.value_usd)}</td>
      <td class="small muted">${p.priced_from === "sync" ? "typed " + day(p.as_of, false) : "market " + day(p.as_of, false)}</td></tr>`).join("");
    return `<section class="card">${head}${facts}
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:10px">
        <button class="btn" data-holdings="${esc(a.id)}">${icon("edit")} ${a.positions.length ? "Update holdings" : "Enter holdings"}</button>
        <span class="small muted">Share counts are what you typed in last. "Refresh prices" updates the prices.</span></div>
      ${a.positions.length ? `<div class="table-wrap"><table class="t"><thead><tr><th>Line</th><th class="r">Qty</th><th class="r">Price</th><th class="r">Value</th><th></th></tr></thead>
      <tbody>${ccys.map((c) => (ccys.length > 1 ? `<tr class="group"><td colspan="5">Priced in ${esc(c)}</td></tr>` : "") + lines(byCcy[c])).join("")}</tbody></table></div>` : ""}</section>`;
  }
  return `<section class="card">${head}${facts}
    <button class="btn" data-balance="${esc(a.id)}">${icon("edit")} Enter a new balance</button>
    ${a.latest_value?.note ? `<div class="small muted" style="margin-top:10px">${esc(a.latest_value.note)}</div>` : ""}</section>`;
}

// A new account changes the account list written into the page, so the page reloads after it.
function addAccount(d) {
  const hasFlex = d.accounts.some((a) => a.sync_mode === "flex");
  const opts = Object.entries(TYPES).filter(([m]) => m !== "flex" || !hasFlex)
    .map(([m, t]) => `<option value="${m}">${esc(t.label)}</option>`).join("");
  drawer("Add account", `<form class="form">
    <label class="f">Name<input class="in" name="name" required placeholder="My broker"></label>
    <label class="f">Type<select class="in" name="sync_mode">${opts}</select></label>
    <div class="row"><label class="f">Currency<input class="in" name="currency" required maxlength="3" value="USD" style="text-transform:uppercase"></label>
      <label class="f">Broker (optional)<input class="in" name="broker"></label></div>
    <label class="f">Role (optional)<input class="in" name="role" placeholder="Long-term, backup, retirement"></label>
    <p class="small muted" style="margin:0">The currency is the one the account reports in. Holdings can be in any currency.</p>
    <div class="acts"><button type="button" class="btn ghost" data-x>Cancel</button><button class="btn primary">Add account</button></div></form>`, (el) => {
    el.querySelector("[data-x]").onclick = closeDrawer;
    el.querySelector("form").onsubmit = async (e) => {
      e.preventDefault();
      const f = formData(e.target);
      try {
        await post("/api/account", { action: "add", ...f, kind: TYPES[f.sync_mode].kind, currency: f.currency.toUpperCase() });
        location.reload();
      } catch (err) { toast(err.message, true); }
    };
  });
}

function editAccount(a) {
  drawer(`Edit ${a.name}`, `<form class="form">
    <label class="f">Name<input class="in" name="name" required value="${esc(a.name)}"></label>
    <div class="row"><label class="f">Broker<input class="in" name="broker" value="${esc(a.broker || "")}"></label>
      <label class="f">Role<input class="in" name="role" value="${esc(a.role || "")}"></label></div>
    <p class="small muted" style="margin:0">Type and currency stay: every stored figure of this account was read with them.
      An account can be removed only while it holds no history.</p>
    <div class="acts"><button type="button" class="btn ghost" data-rm>Remove account</button><button class="btn primary">Save</button></div></form>`, (el) => {
    el.querySelector("[data-rm]").onclick = async () => {
      try { await post("/api/account", { action: "remove", id: a.id }); location.reload(); }
      catch (err) { toast(err.message, true); }
    };
    el.querySelector("form").onsubmit = async (e) => {
      e.preventDefault();
      try { await post("/api/account", { action: "edit", id: a.id, ...formData(e.target) }); location.reload(); }
      catch (err) { toast(err.message, true); }
    };
  });
}

// Every line the account holds now: a save replaces the whole list.
function editHoldings(a, usdPer, done) {
  const row = (p = {}) => `<div class="hold-row" style="display:grid;grid-template-columns:1.3fr 1fr 1fr .7fr 1fr auto;gap:6px;margin-bottom:6px">
      <input class="in" name="symbol" placeholder="Symbol" value="${esc(p.symbol || "")}">
      <input class="in" name="quantity" type="number" step="any" placeholder="Shares" value="${p.quantity ?? ""}">
      <input class="in" name="price" type="number" step="any" placeholder="Price" value="${p.mark ?? ""}">
      <input class="in" name="currency" maxlength="3" placeholder="USD" value="${esc(p.currency || "USD")}" style="text-transform:uppercase">
      <input class="in" name="avg_cost" type="number" step="any" placeholder="Avg cost" value="${p.avg_cost ?? ""}">
      <button type="button" class="btn ghost sm" data-del title="Remove">${icon("x")}</button></div>`;
  const per = usdPer(a.currency), cash = a.latest_value?.cash_usd && per ? +(a.latest_value.cash_usd / per).toFixed(2) : "";
  drawer(`Holdings in ${a.name}`, `<form class="form">
    <p class="small muted" style="margin:0">One row per holding: Yahoo Finance symbol (VOD.L, 7203.T), shares, today's price and its currency.
      Average cost is optional. Saving replaces every line. A spreadsheet works too: <kbd>invest snapshot ${esc(a.id)} --file holdings.csv</kbd>.</p>
    <div data-rows>${(a.positions.length ? a.positions : [{}]).map(row).join("")}</div>
    <div><button type="button" class="btn sm" data-add>${icon("plus")} Add a line</button></div>
    <div class="row"><label class="f">Cash in ${esc(a.currency)}<input class="in" name="cash" type="number" step="any" value="${cash}" placeholder="0"></label>
      <label class="f">As of<input class="in" name="as_of" type="date" value="${today()}"></label></div>
    <div class="acts"><button type="button" class="btn ghost" data-x>Cancel</button><button class="btn primary">Save holdings</button></div></form>`, (el) => {
    const rows = el.querySelector("[data-rows]");
    el.querySelector("[data-x]").onclick = closeDrawer;
    el.querySelector("[data-add]").onclick = () => rows.insertAdjacentHTML("beforeend", row());
    rows.onclick = (e) => { if (e.target.closest("[data-del]")) e.target.closest(".hold-row").remove(); };
    el.querySelector("form").onsubmit = async (e) => {
      e.preventDefault();
      const lines = [...rows.querySelectorAll(".hold-row")].map((r) => Object.fromEntries(
        [...r.querySelectorAll("input")].map((i) => [i.name, i.value.trim()]))).filter((l) => l.symbol);
      lines.forEach((l) => { l.symbol = l.symbol.toUpperCase(); l.currency = (l.currency || "USD").toUpperCase(); });
      const f = formData(e.target);
      try {
        await post("/api/holdings", { account_id: a.id, lines, cash: f.cash, as_of: f.as_of });
        closeDrawer(); toast(`Saved ${lines.length} lines`); done(); window.invest.refreshCounts();
      } catch (err) { toast(err.message, true); }
    };
  });
}

// The ECB publishes these; a base outside the list fails with the server's message.
const ECB = ["USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD", "SGD", "HKD", "CNY", "KRW", "INR", "MYR", "THB",
  "IDR", "PHP", "SEK", "NOK", "DKK", "PLN", "CZK", "HUF", "RON", "ISK", "TRY", "BRL", "MXN", "ZAR", "ILS"];

function pickBase() {
  drawer("Base currency", `<form class="form">
    <p class="small muted" style="margin:0">Every page, the brief and the CLI show money in this currency. Each past day
      converts at that day's ECB rate, so returns include the exchange-rate move. Stock prices stay in their own currency.</p>
    <label class="f">Currency<select class="in" name="currency">${ECB.map((c) => `<option${c === BASE ? " selected" : ""}>${c}</option>`).join("")}</select></label>
    <div class="acts"><button type="button" class="btn ghost" data-x>Cancel</button><button class="btn primary">Save</button></div></form>`, (el) => {
    el.querySelector("[data-x]").onclick = closeDrawer;
    el.querySelector("form").onsubmit = async (e) => {
      e.preventDefault();
      const btn = e.target.querySelector(".primary");
      btn.disabled = true; btn.textContent = "Fetching rates…";
      try {
        await post("/api/base_currency", { currency: formData(e.target).currency });
        location.reload();      // the base is written into the page, so every formatter picks it up
      } catch (err) { toast(err.message, true); btn.disabled = false; btn.textContent = "Save"; }
    };
  });
}

function ibkrSetup(ib, done) {
  drawer("IBKR setup", `<form class="form">
    <p class="small muted" style="margin:0">In the IBKR portal, make an Activity Flex query and turn on the Flex Web Service.
      <kbd>docs/ibkr-flex.md</kbd> lists the sections the query needs.</p>
    <label class="f">Flex query ID<input class="in" name="ibkr_query_id" inputmode="numeric" value="${esc(ib.query_id || "")}"></label>
    <label class="f">Token command (optional)<input class="in" name="ibkr_token_command" placeholder="${ib.token === "command" ? "saved: type a new one to replace it" : "a command that prints the token"}"></label>
    <p class="small muted" style="margin:0">The token itself is never saved. Set it in the IBKR_FLEX_TOKEN environment variable,
      or give a command that prints it, for example one that reads your password manager.
      Now: ${ib.token ? TOKEN_WORD[ib.token] : "no token source"}.</p>
    <div class="acts"><button type="button" class="btn ghost" data-x>Cancel</button><button class="btn primary">Save</button></div></form>`, (el) => {
    el.querySelector("[data-x]").onclick = closeDrawer;
    el.querySelector("form").onsubmit = async (e) => {
      e.preventDefault();
      const f = formData(e.target);
      try {
        await post("/api/setting", { key: "ibkr_query_id", value: f.ibkr_query_id.trim() });
        if (f.ibkr_token_command.trim()) await post("/api/setting", { key: "ibkr_token_command", value: f.ibkr_token_command.trim() });
        closeDrawer(); toast("IBKR setup saved"); done();
      } catch (err) { toast(err.message, true); }
    };
  });
}
