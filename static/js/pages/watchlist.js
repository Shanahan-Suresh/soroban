import { get, post, esc, pct, day, ago, icon, toast, drawer, closeDrawer, formData, price, signed, actorTag } from "../ui.js";

export async function render(main) {
  const rows = await get("/api/watchlist");
  const reload = () => render(main);
  const watching = rows.filter((r) => r.status === "watching"), other = rows.filter((r) => r.status !== "watching");

  const table = (list) => `<table class="t"><thead><tr><th>Name</th><th>Why you watch it</th><th>What would make you buy</th>
    <th class="r">Price</th><th class="r">Target</th><th class="r">To target</th><th class="r">P/E</th><th class="r">Margin of safety</th><th>Added</th><th></th></tr></thead><tbody>
    ${list.map((w) => `<tr>
      <td><a class="sym" href="#/t/${encodeURIComponent(w.symbol)}">${esc(w.symbol)}</a><span class="sym-name">${esc(w.name || w.sector || "")}</span></td>
      <td class="wrap small">${esc(w.reason) || '<span class="muted">–</span>'}</td>
      <td class="wrap small">${esc(w.revisit_if || "") || '<span class="muted">–</span>'}</td>
      <td class="r num">${w.price ? price(w.price) : '<span class="muted">–</span>'}${w.price_day ? `<span class="sym-name">${day(w.price_day, false)}</span>` : ""}</td>
      <td class="r num">${w.target_price ? price(w.target_price) : '<span class="muted">–</span>'}</td>
      <td class="r">${w.to_target == null ? '<span class="muted">–</span>' : w.to_target >= 0
        ? `<span class="st good">${icon("checkCircle")}At or under target</span>` : signed(w.to_target, (v) => pct(v, 1, true))}</td>
      <td class="r num">${w.value?.pe == null ? '<span class="muted">–</span>' : w.value.pe.toFixed(1)}</td>
      <td class="r">${w.value?.margin_of_safety == null ? '<span class="muted">–</span>'
        : `<span class="${w.value.margin_of_safety >= 0 ? "up" : "down"} num">${pct(w.value.margin_of_safety)}</span>`}</td>
      <td class="small">${day(w.added_on)}<span class="sym-name">${actorTag(w.author)}${w.status !== "watching" ? ` · ${esc(w.status)}` : ""}</span></td>
      <td style="white-space:nowrap"><button class="btn ghost sm" data-edit="${esc(w.symbol)}">${icon("edit")}</button>
        <button class="btn ghost sm" data-drop="${esc(w.symbol)}" title="Remove from the watchlist">${icon("x")}</button></td></tr>`).join("")}</tbody></table>`;

  main.innerHTML = `<div class="page">
    <div class="page-head"><div><h1>Watchlist</h1>
      <div class="sub">Names you might buy: why, what would make you act, and how far the price is from your target.</div></div>
      <div class="actions"><button class="btn primary" id="add">${icon("plus")} Watch a name</button></div></div>
    <section class="card" style="padding:6px 8px;margin-bottom:16px"><div class="table-wrap">
      ${watching.length ? table(watching) : `<div class="empty">Nothing on the watchlist. Add a name, or ask an agent to run <kbd>invest watch add</kbd> with a reason.</div>`}</div></section>
    ${other.length ? `<section class="card" style="padding:6px 8px"><h2 style="padding:12px 12px 0">Bought or dropped</h2><div class="table-wrap">${table(other)}</div></section>` : ""}
    <div class="small muted">Prices refresh with "Refresh prices and FX" on the Accounts page. "To target" is the move the price needs to reach your target. "Margin of safety" compares the price with the value you saved on the ticker page.</div>
  </div>`;

  main.querySelector("#add").onclick = () => edit(null, reload);
  main.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => edit(rows.find((r) => r.symbol === b.dataset.edit), reload)));
  main.querySelectorAll("[data-drop]").forEach((b) => (b.onclick = async () => {
    const w = rows.find((r) => r.symbol === b.dataset.drop);
    try { await post("/api/watch", { symbol: w.symbol, reason: w.reason, revisit_if: w.revisit_if, target_price: w.target_price, status: "dropped" });
      toast(`${w.symbol} moved to dropped`); reload(); }
    catch (err) { toast(err.message, true); }
  }));
}

function edit(w, reload) {
  drawer(w ? `Watching ${w.symbol}` : "Watch a name", `<form class="form">
    <label class="f">Ticker<input class="in" name="symbol" required value="${esc(w?.symbol || "")}" ${w ? "readonly" : ""} placeholder="AMZN"></label>
    <label class="f">Why you watch it<textarea class="in" name="reason" rows="4" required>${esc(w?.reason || "")}</textarea></label>
    <label class="f">What would make you buy<textarea class="in" name="revisit_if" rows="3" placeholder="P/E under 25, or AWS growth back over 20%">${esc(w?.revisit_if || "")}</textarea></label>
    <div class="row"><label class="f">Target price, USD<input class="in" type="number" step="any" name="target_price" value="${w?.target_price ?? ""}"></label>
      <label class="f">Status<select class="in" name="status">${["watching", "bought", "dropped"].map((s) => `<option ${w?.status === s ? "selected" : ""}>${s}</option>`).join("")}</select></label></div>
    <div class="acts"><button type="button" class="btn ghost" data-x>Cancel</button><button class="btn primary">Save</button></div></form>`, (el) => {
    el.querySelector("[data-x]").onclick = closeDrawer;
    el.querySelector("form").onsubmit = async (e) => {
      e.preventDefault();
      try { await post("/api/watch", formData(e.target)); closeDrawer(); toast("Saved"); reload(); }
      catch (err) { toast(err.message, true); }
    };
  });
}
