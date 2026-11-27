"""The queue as the page shows it, built from the crawler's database."""

import json
import statistics
from datetime import datetime, timedelta, timezone

import crawler
from queue_rules import FINAL_CHECKS, PACE_DAYS, WAITING, normalize, reviews_per_day, sort_longest_wait

ROW_COLUMNS = (
    "id, name, owner_name, project_type, queue, level, status, image_url, "
    "shipped_at, wait_start, wait_exact, is_peak"
)
ACTIVITY_DAYS = 14
TURNAROUND_WINDOW_DAYS = 14


def _turnaround_stats(conn, now: datetime) -> dict | None:
    rows = conn.execute(
        """select f.shipped_at as first_ship, min(r.created_at) as first_verdict,
                  max(case when r.verdict = 'approved' then r.created_at end) as approved_at
           from projects p
           join reviews r on r.project_id = p.id
           join first_ships f on f.id = p.id
           where p.status = 'approved'
           group by p.id"""
    ).fetchall()
    cutoff = (now - timedelta(days=TURNAROUND_WINDOW_DAYS)).isoformat()
    recent_deltas = []
    all_approved = []
    for r in rows:
        if not (r["first_ship"] and r["first_verdict"] and r["approved_at"]):
            continue
        first_ship = normalize(r["first_ship"])
        first_verdict = normalize(r["first_verdict"])
        approved_at = normalize(r["approved_at"])
        days = (datetime.fromisoformat(first_verdict) - datetime.fromisoformat(first_ship)).total_seconds() / 86400
        if days < 0:
            continue
        all_approved.append((approved_at, days))
        if approved_at >= cutoff:
            recent_deltas.append(days)

    window_days = TURNAROUND_WINDOW_DAYS
    if len(recent_deltas) < 5 and all_approved:
        all_approved.sort(key=lambda item: item[0], reverse=True)
        recent_deltas = [d for _, d in all_approved[:20]]
        window_days = None
    if not recent_deltas:
        return None
    return {
        "median_days": round(statistics.median(recent_deltas), 1),
        "sample_size": len(recent_deltas),
        "window_days": window_days,
    }


def build(live_api: bool = False) -> dict:
    now = datetime.now(timezone.utc)
    statuses = (WAITING, *FINAL_CHECKS)
    marks = ",".join("?" * len(statuses))
    with crawler.connect() as conn:
        rows = [dict(r) for r in conn.execute(f"select {ROW_COLUMNS} from projects where status in ({marks})", statuses)]
        verdicts = conn.execute(
            """select p.queue, r.verdict, r.created_at from reviews r join projects p on p.id = r.project_id
               where r.verdict in ('approved', 'needs_changes')"""
        ).fetchall()
        probed, top = conn.execute("select count(*), max(id) from probes").fetchone()
        meta = dict(conn.execute("select key, value from meta").fetchall())
        turnaround = _turnaround_stats(conn, now)
        history_rows = conn.execute(
            "select ts, waiting_sw, waiting_hw, final_sw, final_hw from queue_history order by ts desc limit 168"
        ).fetchall()

    for r in rows:
        r["wait_exact"] = bool(r["wait_exact"])
        r["is_peak"] = bool(r["is_peak"])

    queue_counts = None
    if meta.get("queue_counts"):
        try:
            queue_counts = json.loads(meta["queue_counts"])
        except ValueError:
            queue_counts = None

    norm_verdicts = [(q, v, normalize(t)) for q, v, t in verdicts]

    queues = {}
    for q in ("software", "hardware"):
        mine = [r for r in rows if r["queue"] == q]
        waiting = sort_longest_wait([r for r in mine if r["status"] == WAITING])
        final_checks = sort_longest_wait([r for r in mine if r["status"] in FINAL_CHECKS])
        waiting_count = len(waiting)
        final_checks_count = len(final_checks)
        if not rows and queue_counts:
            waiting_count = int((queue_counts.get("waiting") or {}).get(q) or 0)
            final_checks_count = int((queue_counts.get("final_checks") or {}).get(q) or 0)
        pace = reviews_per_day([t for queue, _, t in norm_verdicts if queue == q], now)
        eta_days = 0.0 if waiting_count == 0 else (round(waiting_count / pace, 1) if pace > 0 else None)
        queues[q] = {
            "waiting": waiting,
            "final_checks": final_checks,
            "waiting_count": waiting_count,
            "final_checks_count": final_checks_count,
            "reviews_per_day": round(pace, 1),
            "eta_days": eta_days,
        }

    day_ago = (now - timedelta(days=1)).isoformat()
    week_ago = (now - timedelta(days=PACE_DAYS)).isoformat()
    last_day = [v for _, v, t in norm_verdicts if t >= day_ago]
    last_week = [v for _, v, t in norm_verdicts if t >= week_ago]

    approved_7d = last_week.count("approved")
    needs_changes_7d = last_week.count("needs_changes")
    total_7d = approved_7d + needs_changes_7d
    pace_7d_exact = total_7d / PACE_DAYS
    total_24h = len(last_day)
    if pace_7d_exact == 0:
        momentum_state = "moving_fast" if total_24h > 0 else "stalled"
    else:
        ratio = total_24h / pace_7d_exact
        momentum_state = "moving_fast" if ratio >= 1.25 else "steady" if ratio >= 0.5 else "stalled"

    start_day = (now - timedelta(days=ACTIVITY_DAYS - 1)).date()
    daily = {
        (start_day + timedelta(days=i)).isoformat(): {"approved": 0, "needs_changes": 0}
        for i in range(ACTIVITY_DAYS)
    }
    for _, verdict, ts in norm_verdicts:
        day = ts[:10]
        if day in daily:
            daily[day][verdict] += 1

    api_total = int(queue_counts.get("total") or 0) if queue_counts else 0
    return {
        "generated_at": now.isoformat(),
        "live_api": live_api,
        "reviewed_24h": {
            "approved": last_day.count("approved"),
            "needs_changes": last_day.count("needs_changes"),
        },
        "reviewed_7d": {
            "approved": approved_7d,
            "needs_changes": needs_changes_7d,
            "total": total_7d,
            "approval_rate": round(approved_7d / total_7d * 100) if total_7d > 0 else None,
        },
        "momentum": {
            "state": momentum_state,
            "verdicts_24h": total_24h,
            "avg_per_day_7d": round(pace_7d_exact, 1),
        },
        "turnaround": turnaround,
        "daily_verdicts": [{"date": d, **c} for d, c in daily.items()],
        "queue_history": [dict(r) for r in reversed(history_rows)],
        # The first full crawl hasn't finished until a sweep has been recorded.
        "crawling": "last_sweep" not in meta,
        # Set while Pixl hides unshipped projects; the queue is then frozen.
        "api_locked_since": meta.get("api_locked_since"),
        "queue_hidden": not rows and api_total > 0 and "api_locked_since" not in meta,
        "probed": probed,
        "top_id": top,
        "queues": queues,
    }
