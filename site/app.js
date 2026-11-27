import { $, reduceMotion, setupTheme } from "./shared.js";

let data = null;
const waitingCount = (q) => q.waiting_count ?? q.waiting.length;
const finalCount = (q) => q.final_checks_count ?? q.final_checks.length;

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

function renderPipeline() {
  if (!data) return;
  const sw = waitingCount(data.queues.software);
  const hw = waitingCount(data.queues.hardware);
  const fin = finalCount(data.queues.software) + finalCount(data.queues.hardware);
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
  const r = data.reviewed_24h;
  countTo($("recent"), r.approved + r.needs_changes);
  $("recent-breakdown").textContent = `(${r.approved} approved · ${r.needs_changes} needs changes)`;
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
    } else {
      const when = mins < 1 ? "just now" : `${mins} min ago`;
      $("updated").textContent = `Updated ${when}. The queue is re-checked about every 10 minutes and this page reloads the data every 2.`;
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
