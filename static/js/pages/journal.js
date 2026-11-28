import { get, post, esc, pct, day, icon, toast, drawer, closeDrawer, formData, num, price, signed, actorTag, ACCOUNT_SHORT, realReason } from "../ui.js";

const FILTERS = [["all", "All"], ["buy", "Buys and adds"], ["sell", "Sells and trims"], ["pass", "Passes"]];
const WORD = { buy: "Buy", add: "Add", trim: "Trim", sell: "Sell", pass: "Pass", watch: "Watch" };
let filter = "all", q = "";

export async function render(main) {
  const rows = await get("/api/journal");
  const reload = () => render(main);
  const group = (a) => (a === "buy" || a === "add" ? "buy" : a === "sell" || a === "trim" ? "sell" : a);
  const avg = (g) => {
    const xs = rows.filter((r) => group(r.action) === g && r.move_since != null).map((r) => r.move_since);
    return xs.length ? { n: xs.length, avg: xs.reduce((s, x) => s + x, 0) / xs.length } : null;
  };
  const stats = { buy: avg("buy"), sell: avg("sell"), pass: avg("pass") };

  const draw = () => {
    const ql = q.toLowerCase();
    const list = rows.filter((r) => (filter === "all" || group(r.action) === filter)
      && (!ql || r.symbol.toLowerCase().includes(ql) || (r.reason || "").toLowerCase().includes(ql)));
    main.querySelector("#rows").innerHTML = list.length ? list.map((r) => `<tr>
      <td class="num small" style="white-space:nowrap">${r.decided_on ? day(r.decided_on) : '<span class="muted">unknown</span>'}</td>
      <td><a class="sym" href="#/t/${encodeURIComponent(r.symbol)}">${esc(r.symbol)}</a></td>
      <td><span class="${group(r.action) === "buy" ? "up" : group(r.action) === "sell" ? "down" : "muted"}">${WORD[r.action] || r.action}</span>
        ${r.account_id ? `<span class="sym-name">${ACCOUNT_SHORT[r.account_id] || r.account_id}</span>` : ""}</td>
      <td class="r num small">${r.quantity ? num(r.quantity, 4) + " × " : ""}${r.price ? price(r.price, r.currency) : '<span class="muted">–</span>'}</td>
      <td class="wrap small">${realReason(r.reason) ? esc(r.reason) : ""}
        ${r.outcome ? `<div class="muted">Outcome: ${esc(r.outcome)}</div>` : ""}</td>
      <td class="r num small">${r.price_now ? price(r.price_now, r.currency) : '<span class="muted">–</span>'}</td>
      <td class="r small" title="${r.move_since == null ? "Needs the decision price and a current price" : ""}">${r.move_since == null ? '<span class="muted">–</span>' : signed(r.move_since, (v) => pct(v, 1, true))}</td>
      <td class="small muted">${r.source === "import" ? "old list" : actorTag(r.author)}</td>
      <td><button class="btn ghost sm" data-edit="${r.id}" title="Edit the reason or outcome">${icon("edit")}</button></td></tr>`).join("")
      : '<tr><td colspan="9" class="empty">No decisions match.</td></tr>';
    main.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => edit(rows.find((r) => r.id === +b.dataset.edit), reload)));
  };

  const statTile = (label, s, hint) => `<div class="tile"><div class="label">${label}</div>
    <div class="value">${s ? signed(s.avg, (v) => pct(v, 1, true)) : '<span class="muted">–</span>'}</div>
    <div class="foot">${s ? `Average move since, over ${s.n} with a price` : "No decisions with a price yet"}. ${hint}</div></div>`;

  main.innerHTML = `<div class="page">
    <div class="page-head"><div><h1>Journal</h1>
      <div class="sub">Every buy, sell and pass with your reason, and how the price moved since. It shows which calls held up.</div></div></div>
    <section class="hero" style="grid-template-columns:repeat(4,minmax(0,1fr))">
      <div class="tile"><div class="label">Decisions logged</div><div class="value">${rows.length}</div>
        <div class="foot">${rows.filter((r) => r.source === "import").length} from the old list</div></div>
      ${statTile("After buys", stats.buy, "Up is good.")}
      ${statTile("After sells", stats.sell, "Up means you sold early.")}
      ${statTile("After passes", stats.pass, "Up means a missed gain.")}
    </section>
    <div class="toolbar">
      <div class="search">${icon("search")}<input class="in" id="q" placeholder="Ticker or words in the reason" value="${esc(q)}"></div>
      <div class="chips" id="f">${FILTERS.map(([k, l]) => `<button class="chip ${k === filter ? "on" : ""}" data-f="${k}">${l}</button>`).join("")}</div>
    </div>
    <section class="card" style="padding:6px 8px"><div class="table-wrap"><table class="t">
      <thead><tr><th>Date</th><th>Name</th><th>Action</th><th class="r">At</th><th>Reason</th><th class="r">Now</th><th class="r">Since</th><th>By</th><th></th></tr></thead>
      <tbody id="rows"></tbody></table></div></section>
  </div>`;
  main.querySelector("#q").oninput = (e) => { q = e.target.value; draw(); };
  main.querySelector("#f").onclick = (e) => { const b = e.target.closest("button"); if (!b) return; filter = b.dataset.f;
    main.querySelectorAll("#f .chip").forEach((x) => x.classList.toggle("on", x === b)); draw(); };
  draw();
}

function edit(r, reload) {
  drawer(`${WORD[r.action] || r.action} ${r.symbol}, ${r.decided_on ? day(r.decided_on) : "date unknown"}`, `<form class="form">
    <div class="row"><label class="f">Date<input class="in" type="date" name="decided_on" value="${esc(r.decided_on || "")}"></label>
      <label class="f">Quantity<input class="in" type="number" step="any" name="quantity" value="${r.quantity ?? ""}"></label>
      <label class="f">Price<input class="in" type="number" step="any" name="price" value="${r.price ?? ""}"></label></div>
    <label class="f">Reason<textarea class="in" name="reason" rows="5">${esc(r.reason || "")}</textarea></label>
    <label class="f">Outcome, looking back<textarea class="in" name="outcome" rows="3" placeholder="Was the reason right?">${esc(r.outcome || "")}</textarea></label>
    <label class="f">Look again on<input class="in" type="date" name="review_after" value="${esc(r.review_after || "")}"></label>
    <div class="acts"><button type="button" class="btn ghost" data-x>Cancel</button><button class="btn primary">Save</button></div></form>`, (el) => {
    el.querySelector("[data-x]").onclick = closeDrawer;
    el.querySelector("form").onsubmit = async (e) => {
      e.preventDefault();
      const f = formData(e.target);
      for (const k of ["quantity", "price"]) f[k] = f[k] === "" ? null : +f[k];
      for (const k of ["decided_on", "review_after", "outcome"]) if (f[k] === "") f[k] = null;
      try { await post("/api/decision/update", { id: r.id, ...f }); closeDrawer(); toast("Saved"); reload(); }
      catch (err) { toast(err.message, true); }
    };
  });
}
