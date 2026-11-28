// Small SVG/HTML charts following the dataviz rules: one axis, thin marks, recessive grid,
// legend for 2+ series, crosshair tooltip on lines, per-bar tooltips.
import { esc, money, pct, day } from "./ui.js";

const SERIES = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)", "var(--series-5)",
  "var(--series-6)", "var(--series-7)", "var(--series-8)"];
export const seriesColor = (i) => SERIES[i % SERIES.length];

export function niceTicks(min, max, count = 4) {
  const span = max - min || Math.abs(max) || 1;
  const step0 = span / count;
  const mag = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= step0) || step0;
  const lo = Math.floor(min / step) * step, hi = Math.ceil(max / step) * step;
  const out = [];
  for (let v = lo; v <= hi + step / 2; v += step) out.push(+v.toFixed(6));
  return out;
}

// series: [{name, color, points: [{x: 'YYYY-MM-DD', y}]}]
// area: fill the first series down (or up) to zero, for an underwater chart.
// bands: [{name, color, opacity, points: [{x, lo, hi}]}], drawn under the lines, same x as the series.
// A series with dash: true draws dashed.
export function lineChart(el, series, { height = 240, yFormat = (v) => money(v), zeroBased = false, area = false, bands = [] } = {}) {
  if (!el?.isConnected) return;
  const W = el.clientWidth || 800, H = height, m = { l: 58, r: 14, t: 10, b: 26 };
  const xs = series[0]?.points.map((p) => p.x) || [];
  if (xs.length < 2) { el.innerHTML = '<div class="empty">Not enough history yet.</div>'; return; }
  const all = [...series.flatMap((s) => s.points.map((p) => p.y)),
    ...bands.flatMap((b) => b.points.flatMap((p) => [p.lo, p.hi]))].filter((v) => v != null);
  let lo = Math.min(...all), hi = Math.max(...all);
  if (zeroBased) lo = Math.min(0, lo);
  const pad = (hi - lo) * 0.08 || 1;
  const ticks = niceTicks(zeroBased ? lo : lo - pad, area && hi <= 0 ? 0 : hi + pad);
  lo = ticks[0]; hi = ticks[ticks.length - 1];
  const t0 = Date.parse(xs[0]), t1 = Date.parse(xs[xs.length - 1]);
  const X = (x) => m.l + ((Date.parse(x) - t0) / (t1 - t0 || 1)) * (W - m.l - m.r);
  const Y = (y) => m.t + (1 - (y - lo) / (hi - lo || 1)) * (H - m.t - m.b);
  const months = [];
  let last = "";
  for (const x of xs) { const k = x.slice(0, 7); if (k !== last) { months.push(x); last = k; } }
  const step = Math.ceil(months.length / 7);
  const xLabels = [];
  months.filter((_, i) => i % step === 0).forEach((x) => {
    if (!xLabels.length || X(x) - X(xLabels[xLabels.length - 1]) >= 64) xLabels.push(x);
    else if (xLabels.length === 1) xLabels[0] = x;  // a part month at the left edge gives way to the next
  });
  const paths = series.map((s) => {
    let d = "", pen = false;
    for (const p of s.points) {
      if (p.y == null) { pen = false; continue; }
      d += `${pen ? "L" : "M"}${X(p.x).toFixed(1)},${Y(p.y).toFixed(1)}`; pen = true;
    }
    return `<path d="${d}" fill="none" stroke="${s.color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"${s.dash ? ' stroke-dasharray="5 4"' : ""}/>`;
  }).join("");
  const fill = area && series[0] ? (() => {
    const pts = series[0].points.filter((p) => p.y != null);
    if (pts.length < 2) return "";
    const z = Y(Math.min(Math.max(0, lo), hi));
    return `<path d="M${X(pts[0].x).toFixed(1)},${z}${pts.map((p) => `L${X(p.x).toFixed(1)},${Y(p.y).toFixed(1)}`).join("")}L${X(pts[pts.length - 1].x).toFixed(1)},${z}Z" fill="${series[0].color}" opacity=".16"/>`;
  })() : "";
  const bandSvg = bands.map((b) => {
    const top = b.points.map((p, i) => `${i ? "L" : "M"}${X(p.x).toFixed(1)},${Y(p.hi).toFixed(1)}`).join("");
    const bot = [...b.points].reverse().map((p) => `L${X(p.x).toFixed(1)},${Y(p.lo).toFixed(1)}`).join("");
    return `<path d="${top}${bot}Z" fill="${b.color}" opacity="${b.opacity ?? 0.18}"/>`;
  }).join("");
  const legend = series.length + bands.length > 1
    ? `<div class="legend">${bands.map((b) => `<span><i class="band" style="background:${b.color};opacity:${(b.opacity ?? 0.18) * 2.5}"></i>${esc(b.name)}</span>`).join("")}${series.map((s) => `<span><i style="background:${s.color}"></i>${esc(s.name)}</span>`).join("")}</div>` : "";
  el.innerHTML = `${legend}<div class="chart"><svg viewBox="0 0 ${W} ${H}" height="${H}" role="img">
    <g class="grid">${ticks.map((t) => `<line x1="${m.l}" x2="${W - m.r}" y1="${Y(t)}" y2="${Y(t)}"/>`).join("")}</g>
    <g class="axis">${ticks.map((t) => `<text x="${m.l - 8}" y="${Y(t) + 4}" text-anchor="end">${yFormat(t)}</text>`).join("")}
    ${xLabels.map((x) => `<text x="${X(x)}" y="${H - 6}" text-anchor="middle">${day(x).split(" ").slice(1).join(" ")}</text>`).join("")}</g>
    ${bandSvg}${fill}${paths}
    <line class="xh" y1="${m.t}" y2="${H - m.b}" stroke="var(--text-muted)" stroke-width="1" stroke-dasharray="3 3" visibility="hidden"/>
    ${series.map((s, i) => `<circle class="hp" data-i="${i}" r="4.5" fill="${s.color}" stroke="var(--surface-1)" stroke-width="2" visibility="hidden"/>`).join("")}
    <rect x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${H - m.t - m.b}" fill="transparent" class="hit"/>
  </svg><div class="tip"></div></div>`;
  const svg = el.querySelector("svg"), tip = el.querySelector(".tip"), xh = svg.querySelector(".xh");
  const dots = [...svg.querySelectorAll(".hp")];
  svg.querySelector(".hit").addEventListener("mousemove", (ev) => {
    const r = svg.getBoundingClientRect();
    const px = ((ev.clientX - r.left) / r.width) * W;
    let best = 0, bd = Infinity;
    xs.forEach((x, i) => { const d = Math.abs(X(x) - px); if (d < bd) { bd = d; best = i; } });
    const x = xs[best];
    xh.setAttribute("x1", X(x)); xh.setAttribute("x2", X(x)); xh.setAttribute("visibility", "visible");
    dots.forEach((dt, i) => {
      const p = series[i].points[best];
      if (p?.y == null) { dt.setAttribute("visibility", "hidden"); return; }
      dt.setAttribute("cx", X(x)); dt.setAttribute("cy", Y(p.y)); dt.setAttribute("visibility", "visible");
    });
    tip.innerHTML = `<div class="h">${day(x)}</div>` + series.map((s) => {
      const p = s.points[best];
      return `<div class="r"><span><i style="background:${s.color}"></i>${esc(s.name)}</span><b class="num">${p?.y == null ? "–" : yFormat(p.y)}</b></div>`;
    }).join("") + bands.map((b) => {
      const p = b.points[best];
      return p ? `<div class="r"><span><i style="background:${b.color}"></i>${esc(b.name)}</span><b class="num">${yFormat(p.lo)} to ${yFormat(p.hi)}</b></div>` : "";
    }).join("");
    tip.style.display = "block";
    const left = (X(x) / W) * r.width;
    tip.style.left = Math.min(left + 14, r.width - 190) + "px";
    tip.style.top = "8px";
  });
  svg.querySelector(".hit").addEventListener("mouseleave", () => {
    tip.style.display = "none"; xh.setAttribute("visibility", "hidden");
    dots.forEach((d) => d.setAttribute("visibility", "hidden"));
  });
}

// rows: [{key, label(html), value, weight, title}]; cap: optional fraction drawn as a dashed line.
export function hbars(rows, { cap = null, max = null, valueFmt = (r) => pct(r.weight), color = "var(--series-1)" } = {}) {
  if (!rows.length) return '<div class="empty">Nothing to show.</div>';
  const top = max ?? Math.max(...rows.map((r) => r.weight), cap || 0) * 1.05;
  return `<div class="hbars">${rows.map((r) => {
    const over = cap != null && r.weight > cap;
    return `<div class="hbar" title="${esc(r.title || "")}">
      <div class="k">${r.label ?? esc(r.key)}</div>
      <div class="track"><div class="fill" style="width:${Math.max(0.5, (r.weight / top) * 100)}%;background:${color}"></div>
        ${cap != null ? `<div class="cap" style="left:${(cap / top) * 100}%"></div>` : ""}</div>
      <div class="v ${over ? "over" : ""}">${valueFmt(r)}</div></div>`;
  }).join("")}</div>`;
}

// parts: [{label, value, color}] -> a thin proportional bar with 2px gaps
export function splitBar(parts) {
  const total = parts.reduce((s, p) => s + Math.max(0, p.value), 0) || 1;
  return `<div class="split-bar">${parts.map((p) =>
    `<span style="flex:${Math.max(0, p.value) / total};background:${p.color}" title="${esc(p.label)}: ${money(p.value)}"></span>`).join("")}</div>`;
}

// Monthly stacked columns. rows: [{x: 'YYYY-MM', ...values}]; parts: [{key, name, color}].
// A 2px surface gap between segments, the legend above, one tooltip per column.
export function stackedBars(el, rows, parts, { height = 240, yFormat = (v) => money(v) } = {}) {
  if (!el?.isConnected) return;
  if (!rows.length) { el.innerHTML = '<div class="empty">Nothing to show.</div>'; return; }
  const W = el.clientWidth || 800, H = height, m = { l: 58, r: 14, t: 10, b: 26 };
  const tot = (r) => parts.reduce((s, p) => s + Math.max(0, r[p.key] || 0), 0);
  const ticks = niceTicks(0, Math.max(...rows.map(tot), 1));
  const hi = ticks[ticks.length - 1];
  const bw = (W - m.l - m.r) / rows.length, gap = Math.min(6, bw * 0.25);
  const Y = (v) => m.t + (1 - v / hi) * (H - m.t - m.b);
  const label = (x) => new Date(x + "-01T00:00:00").toLocaleDateString("en-GB", { month: "short", year: "2-digit" });
  const every = Math.ceil(rows.length / Math.max(1, Math.floor((W - m.l) / 64)));
  const cols = rows.map((r, i) => {
    let base = 0;
    const x = m.l + i * bw + gap / 2, w = Math.max(1, bw - gap);
    const segs = parts.map((p) => {
      const v = Math.max(0, r[p.key] || 0);
      if (!v) return "";
      const y1 = Y(base + v), y0 = Y(base);
      base += v;
      const h = Math.max(0, y0 - y1 - (base > v ? 2 : 0));
      return `<rect x="${x.toFixed(1)}" y="${y1.toFixed(1)}" width="${w.toFixed(1)}" height="${h.toFixed(1)}" rx="${Math.min(2, w / 3)}" fill="${p.color}"/>`;
    }).join("");
    return `<g class="col" data-i="${i}">${segs}<rect x="${m.l + i * bw}" y="${m.t}" width="${bw}" height="${H - m.t - m.b}" fill="transparent"/></g>`;
  }).join("");
  el.innerHTML = `<div class="legend">${parts.map((p) => `<span><i style="background:${p.color}"></i>${esc(p.name)}</span>`).join("")}</div>
    <div class="chart"><svg viewBox="0 0 ${W} ${H}" height="${H}" role="img">
    <g class="grid">${ticks.map((t) => `<line x1="${m.l}" x2="${W - m.r}" y1="${Y(t)}" y2="${Y(t)}"/>`).join("")}</g>
    <g class="axis">${ticks.map((t) => `<text x="${m.l - 8}" y="${Y(t) + 4}" text-anchor="end">${yFormat(t)}</text>`).join("")}
    ${rows.map((r, i) => (i % every ? "" : `<text x="${m.l + (i + 0.5) * bw}" y="${H - 6}" text-anchor="middle">${label(r.x)}</text>`)).join("")}</g>
    ${cols}</svg><div class="tip"></div></div>`;
  const svg = el.querySelector("svg"), tip = el.querySelector(".tip");
  svg.querySelectorAll(".col").forEach((g) => {
    g.addEventListener("mouseenter", () => {
      const r = rows[+g.dataset.i], box = svg.getBoundingClientRect();
      tip.innerHTML = `<div class="h">${label(r.x)}</div>` + parts.map((p) =>
        `<div class="r"><span><i style="background:${p.color}"></i>${esc(p.name)}</span><b class="num">${yFormat(r[p.key] || 0)}</b></div>`).join("") +
        `<div class="r"><span>Total</span><b class="num">${yFormat(tot(r))}</b></div>`;
      tip.style.display = "block";
      tip.style.left = Math.min(((m.l + (+g.dataset.i + 1) * bw) / W) * box.width + 8, box.width - 190) + "px";
      tip.style.top = "8px";
    });
    g.addEventListener("mouseleave", () => { tip.style.display = "none"; });
  });
}
