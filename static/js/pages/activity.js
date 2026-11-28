import { get, esc, day, icon, actorTag } from "../ui.js";

const WHO = [["all", "Everyone"], ["owner", "You"], ["agent", "Agents"], ["system", "System"]];
const TABLE = { theses: "Thesis", decisions: "Decision", reviews: "Review", notes: "Note", sell_triggers: "Sell trigger",
  watchlist: "Watchlist", metrics: "Figure", positions: "Positions", account_values: "Account value", trades: "Trades",
  cash_flows: "Cash flows", prices: "Prices", fx_rates: "FX", events: "Calendar", syncs: "Sync", instruments: "Instrument",
  rules: "Rule", etf_holdings: "ETF holdings", accounts: "Account", filings: "Filings" };
let who = "all";

export async function render(main) {
  const rows = await get("/api/activity?limit=400");
  const draw = () => {
    const list = rows.filter((r) => who === "all" || (who === "agent" ? r.actor.startsWith("agent:") : r.actor === who));
    let lastDay = "";
    main.querySelector("#feed").innerHTML = list.map((r) => {
      const d = r.at.slice(0, 10), head = d !== lastDay ? `<tr class="group"><td colspan="5">${day(d)}</td></tr>` : "";
      lastDay = d;
      return `${head}<tr class="click" data-id="${r.id}"><td class="num small muted" style="width:60px">${r.at.slice(11, 16)}</td>
        <td class="small" style="width:120px">${actorTag(r.actor)}</td>
        <td class="small" style="width:120px">${TABLE[r.tbl] || esc(r.tbl)}</td>
        <td>${r.row_key ? `<span class="sym">${esc(r.row_key.replace(/^\{|\}$/g, "").replace(/"/g, ""))}</span> ` : ""}<span class="muted small">${esc(r.action)}</span>
          ${r.summary ? ` · ${esc(r.summary)}` : ""}</td>
        <td class="r small muted">${r.before || r.after ? "details" : ""}</td></tr>
        <tr hidden data-detail="${r.id}"><td></td><td colspan="4"><div class="grid g2">
          <div><div class="label-sm">Before</div><div class="pre">${esc(pretty(r.before)) || "–"}</div></div>
          <div><div class="label-sm">After</div><div class="pre">${esc(pretty(r.after)) || "–"}</div></div></div></td></tr>`;
    }).join("") || '<tr><td class="empty">No changes.</td></tr>';
    main.querySelectorAll("tr[data-id]").forEach((tr) => (tr.onclick = () => {
      const det = main.querySelector(`[data-detail="${tr.dataset.id}"]`);
      det.hidden = !det.hidden;
    }));
  };
  main.innerHTML = `<div class="page">
    <div class="page-head"><div><h1>Activity</h1>
      <div class="sub">Every change to the record: who made it, when, and what it was before. The last ${rows.length} changes.</div></div></div>
    <div class="toolbar"><div class="chips" id="who">${WHO.map(([k, l]) => `<button class="chip ${k === who ? "on" : ""}" data-w="${k}">${l}</button>`).join("")}</div></div>
    <section class="card" style="padding:6px 8px"><table class="t"><tbody id="feed"></tbody></table></section></div>`;
  main.querySelector("#who").onclick = (e) => { const b = e.target.closest("button"); if (!b) return; who = b.dataset.w;
    main.querySelectorAll("#who .chip").forEach((x) => x.classList.toggle("on", x === b)); draw(); };
  draw();
}

function pretty(s) {
  if (!s) return "";
  try { return JSON.stringify(JSON.parse(s), null, 1); } catch { return s; }
}
