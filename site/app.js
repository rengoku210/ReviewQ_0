import { $, reduceMotion, setupTheme } from "./shared.js";

let data = null;
const waitingCount = (q) => q.waiting_count ?? q.waiting.length;
const finalCount = (q) => q.final_checks_count ?? q.final_checks.length;

const MOMENTUM_LABELS = {
  moving_fast: { text: "Moving fast", cls: "fast" },
  steady: { text: "Steady", cls: "steady" },
  stalled: { text: "Stalled", cls: "stalled" },
};

function fmtEta(days, waiting) {
  if (waiting === 0) return "Clear";
  if (days === null || days === undefined) return "No recent pace";
  if (days < 1) return `~${Math.max(1, Math.round(days * 24))}h`;
  return `~${days.toFixed(1)}d`;
}

function fmtShortDay(isoDate) {
  const [y, m, d] = isoDate.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

// Numbers tick from their last value to the new one.
function countTo(node, value) {
  const from = Number(node.dataset.value);
  node.dataset.value = value;
  cancelAnimationFrame(node._raf);
  if (reduceMotion || from === value) {
    node.textContent = value;
    return;
  }
  const start = Number.isFinite(from) ? from : 0;
  const began = performance.now();
  const step = (now) => {
    const t = Math.min(1, (now - began) / 800);
    const eased = 1 - Math.pow(1 - t, 3);
    node.textContent = Math.round(start + (value - start) * eased);
    if (t < 1) node._raf = requestAnimationFrame(step);
  };
  node._raf = requestAnimationFrame(step);
}

function renderChart(days) {
  const svg = $("verdict-chart");
  const detail = $("chart-detail");
  const ns = "http://www.w3.org/2000/svg";
  svg.replaceChildren();
  if (!days?.length) {
    detail.textContent = "No recent verdicts";
    return;
  }

  const maxTotal = Math.max(1, ...days.map((d) => d.approved + d.needs_changes));
  const w = 420;
  const h = 88;
  const padY = 6;
  const plotH = h - padY * 2;
  const colW = w / days.length;
  const barW = Math.min(18, colW - 8);

  for (const frac of [0, 0.5, 1]) {
    const y = padY + plotH * (1 - frac);
    const line = document.createElementNS(ns, "line");
    line.setAttribute("x1", "0");
    line.setAttribute("x2", String(w));
    line.setAttribute("y1", y.toFixed(1));
    line.setAttribute("y2", y.toFixed(1));
    line.setAttribute("class", frac === 0 ? "chart-base" : "chart-grid");
    svg.appendChild(line);
  }

  const defaultSummary = `${days.reduce((s, d) => s + d.approved + d.needs_changes, 0)} verdicts over 14d (peak ${maxTotal}/day)`;
  detail.textContent = defaultSummary;

  days.forEach((d, i) => {
    const total = d.approved + d.needs_changes;
    const x = i * colW + (colW - barW) / 2;
    const g = document.createElementNS(ns, "g");
    g.setAttribute("class", "chart-col");

    const hit = document.createElementNS(ns, "rect");
    hit.setAttribute("x", String(i * colW));
    hit.setAttribute("y", "0");
    hit.setAttribute("width", String(colW));
    hit.setAttribute("height", String(h));
    hit.setAttribute("fill", "transparent");
    g.appendChild(hit);

    const appH = (d.approved / maxTotal) * plotH;
    const ncH = (d.needs_changes / maxTotal) * plotH;
    if (d.approved > 0) {
      const r = document.createElementNS(ns, "rect");
      r.setAttribute("x", x.toFixed(1));
      r.setAttribute("y", (padY + plotH - appH).toFixed(1));
      r.setAttribute("width", String(barW));
      r.setAttribute("height", Math.max(2, appH).toFixed(1));
      r.setAttribute("rx", d.needs_changes === 0 ? "3" : "0");
      r.setAttribute("class", "bar-app");
      g.appendChild(r);
    }
    if (d.needs_changes > 0) {
      const r = document.createElementNS(ns, "rect");
      r.setAttribute("x", x.toFixed(1));
      r.setAttribute("y", (padY + plotH - appH - ncH).toFixed(1));
      r.setAttribute("width", String(barW));
      r.setAttribute("height", Math.max(2, ncH).toFixed(1));
      r.setAttribute("rx", "3");
      r.setAttribute("class", "bar-nc");
      g.appendChild(r);
    }
    if (total === 0) {
      const r = document.createElementNS(ns, "rect");
      r.setAttribute("x", x.toFixed(1));
      r.setAttribute("y", String(padY + plotH - 2));
      r.setAttribute("width", String(barW));
      r.setAttribute("height", "2");
      r.setAttribute("rx", "1");
      r.setAttribute("class", "bar-zero");
      g.appendChild(r);
    }

    const label = `${fmtShortDay(d.date)}: ${d.approved} approved, ${d.needs_changes} needs changes`;
    const title = document.createElementNS(ns, "title");
    title.textContent = label;
    g.appendChild(title);

    g.addEventListener("mouseenter", () => (detail.textContent = label));
    g.addEventListener("pointerdown", () => (detail.textContent = label));
    svg.appendChild(g);
  });

  svg.onmouseleave = () => (detail.textContent = defaultSummary);
  $("chart-start").textContent = fmtShortDay(days[0].date);
  $("chart-mid").textContent = fmtShortDay(days[Math.floor(days.length / 2)].date);
  $("chart-end").textContent = "Today";
}

function renderPipeline() {
  if (!data) return;
  const swQ = data.queues.software;
  const hwQ = data.queues.hardware;
  const sw = waitingCount(swQ);
  const hw = waitingCount(hwQ);
  const fin = finalCount(swQ) + finalCount(hwQ);
  const all = sw + hw + fin || 1;
  $("bar").classList.remove("loading");
  countTo($("total"), sw + hw);
  for (const [id, legId, n] of [
    ["seg-software", "leg-software", sw],
    ["seg-hardware", "leg-hardware", hw],
    ["seg-final", "leg-final", fin],
  ]) {
    const seg = $(id);
    seg.style.width = `${(n / all) * 100}%`;
    seg.firstElementChild.textContent = n / all >= 0.04 ? n : "";
    $(legId).textContent = `(${n})`;
  }

  const m = data.momentum || { state: "stalled", verdicts_24h: 0, avg_per_day_7d: 0 };
  const badgeCfg = MOMENTUM_LABELS[m.state] || MOMENTUM_LABELS.steady;
  const badge = $("momentum-badge");
  badge.textContent = badgeCfg.text;
  badge.className = `momentum-badge ${badgeCfg.cls}`;
  $("momentum-sub").textContent = `${m.verdicts_24h} in 24h vs ${m.avg_per_day_7d}/day 7d avg`;

  $("eta-software").textContent = fmtEta(swQ.eta_days, sw);
  $("pace-software").textContent = `${sw} waiting · ${swQ.reviews_per_day}/day pace`;
  $("eta-hardware").textContent = fmtEta(hwQ.eta_days, hw);
  $("pace-hardware").textContent = `${hw} waiting · ${hwQ.reviews_per_day}/day pace`;

  const r7 = data.reviewed_7d || {};
  $("approval-rate").textContent = r7.approval_rate === null || r7.approval_rate === undefined ? "-" : `${r7.approval_rate}%`;
  $("approval-sub").textContent = r7.total ? `${r7.approved} approved · ${r7.needs_changes} needs changes` : "No verdicts in 7d";

  const t = data.turnaround;
  $("turnaround-val").textContent = t ? `~${t.median_days}d` : "-";
  $("turnaround-sub").textContent = t
    ? `1st ship to 1st verdict · n=${t.sample_size}${t.window_days ? ` (${t.window_days}d)` : ""}`
    : "Not enough completed ships yet";

  const r = data.reviewed_24h;
  countTo($("recent"), r.approved + r.needs_changes);
  $("recent-breakdown").textContent = `(${r.approved} approved · ${r.needs_changes} needs changes)`;

  renderChart(data.daily_verdicts);
}

// Snapshots older than this mean the updater has stopped running.
const STALE_MINUTES = 45;

function minutesAgo(iso) {
  return Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 60000));
}

async function refresh() {
  try {
    const res = await fetch("queue.json", { cache: "no-store" });
    data = await res.json();
    const mins = minutesAgo(data.generated_at);
    const stale = mins > STALE_MINUTES;
    if (data.crawling) {
      $("updated").textContent = `Initial scan for 24h verdicts is still running (${data.probed} of ~${data.top_id} checked). Queue counts above are live.`;
    } else if (data.live_api) {
      const when = mins < 1 ? "just now" : `${mins} min ago`;
      $("updated").textContent = `Updated ${when}. Live queue counts update every 30s; this page reloads every 2 min.`;
    } else {
      const when = mins < 1 ? "just now" : `${mins} min ago`;
      $("updated").textContent = `Updated ${when}. Re-checked about every 10 minutes; this page reloads every 2 min.`;
    }
    const locked = data.api_locked_since;
    $("banner").hidden = !locked;
    if (locked) {
      $("banner").textContent = `Pixl stopped showing unreviewed projects publicly on ${new Date(locked).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}. This is the queue as it was then, and it'll update again once they're public.`;
    }
    $("live").classList.toggle("on", !stale && !data.crawling && !locked);
    $("live-text").textContent = locked ? "Paused" : data.crawling ? "Scanning" : stale ? `Updated ${Math.round(mins / 60)}h ago` : "Live";
    renderPipeline();
  } catch {
    $("updated").textContent = "Couldn't load the queue. Try refreshing.";
    $("live").classList.remove("on");
    $("live-text").textContent = "Offline";
  }
}

document.addEventListener("DOMContentLoaded", () => {
  setupTheme();
  refresh();
  setInterval(refresh, 2 * 60 * 1000);
});
