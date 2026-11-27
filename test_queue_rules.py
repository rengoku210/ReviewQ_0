import json
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone

import crawler
import export
import snapshot
from queue_rules import queue_of, reviews_per_day, sort_longest_wait, wait_start

NOW = datetime(2026, 11, 4, 12, tzinfo=timezone.utc)


def verdict(v, at):
    return {"verdict": v, "created_at": at}


class WaitStartTest(unittest.TestCase):
    def test_first_ship_is_exact(self):
        self.assertEqual(wait_start("2026-10-20T00:00:00Z", []), ("2026-10-20T00:00:00+00:00", True))

    def test_reship_counts_from_first_needs_changes(self):
        reviews = [verdict("needs_changes", "2026-10-14T00:00:00Z"), verdict("needs_changes", "2026-09-18T00:00:00Z")]
        self.assertEqual(wait_start("2026-11-02T19:21:00Z", reviews), ("2026-09-18T00:00:00+00:00", False))

    def test_reship_counts_from_last_journal_before_first_verdict(self):
        # codeMate #1247: journaled Oct 17, first verdict Oct 25, the dash said 19 days on Nov 5.
        reviews = [verdict("needs_changes", "2026-10-25T14:19:00Z")]
        journals = ["2026-10-16T10:00:00Z", "2026-10-17T09:00:00Z", "2026-10-31T07:00:00Z"]
        self.assertEqual(
            wait_start("2026-10-31T07:57:00Z", reviews, journal_times=journals, created_at="2026-09-30T13:35:00Z"),
            ("2026-10-17T09:00:00+00:00", False),
        )

    def test_automatic_send_back_is_the_ship_time(self):
        # Sent back seconds after shipping, so older journals don't move the start.
        reviews = [{**verdict("needs_changes", "2026-10-21T06:00:00Z"), "auto": True}]
        self.assertEqual(
            wait_start("2026-11-05T05:00:00Z", reviews, journal_times=["2026-10-18T00:00:00Z"]),
            ("2026-10-21T06:00:00+00:00", False),
        )

    def test_unship_and_reship_keeps_the_first_ship_seen(self):
        # Shipped Oct 26, unshipped to a draft, shipped again Oct 30: no verdict in between.
        self.assertEqual(
            wait_start("2026-10-30T01:08:00.000Z", [], first_seen_ship="2026-10-26T09:00:00+00:00"),
            ("2026-10-26T09:00:00+00:00", False),
        )

    def test_first_seen_equal_to_shipped_at_is_exact(self):
        self.assertEqual(
            wait_start("2026-10-30T01:08:00.000Z", [], first_seen_ship="2026-10-30T01:08:00+00:00"),
            ("2026-10-30T01:08:00+00:00", True),
        )

    def test_update_of_approved_project_counts_from_this_ship(self):
        reviews = [verdict("approved", "2026-09-01T00:00:00Z"), verdict("needs_changes", "2026-10-10T00:00:00Z")]
        self.assertEqual(
            wait_start("2026-10-20T00:00:00Z", reviews, first_seen_ship="2026-08-01T00:00:00+00:00"),
            ("2026-10-20T00:00:00+00:00", True),
        )

    def test_never_shipped(self):
        self.assertEqual(wait_start(None, []), (None, False))


class OrderTest(unittest.TestCase):
    def test_longest_wait_first_and_unknown_last(self):
        rows = [
            {"id": 3, "wait_start": "2026-10-20T00:00:00Z"},
            {"id": 1, "wait_start": None},
            {"id": 2, "wait_start": "2026-09-18T00:00:00Z"},
        ]
        self.assertEqual([r["id"] for r in sort_longest_wait(rows)], [2, 3, 1])

    def test_queue_of(self):
        self.assertEqual(queue_of("cad"), "hardware")
        self.assertEqual(queue_of("hardware"), "hardware")
        self.assertEqual(queue_of("web"), "software")
        self.assertEqual(queue_of(None), "software")

    def test_reviews_per_day_counts_last_week_only(self):
        times = ["2026-11-03T00:00:00Z"] * 14 + ["2026-10-01T00:00:00.000Z"]
        self.assertEqual(reviews_per_day(times, NOW), 2.0)


class LockdownTest(unittest.TestCase):
    """If Pixl hides unshipped projects again, keep the last known queue."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = (crawler.DB_PATH, crawler.get_json)
        crawler.DB_PATH = Path(self.tmp.name) / "pixl.db"
        crawler.init_db()
        with crawler.connect() as conn:
            conn.execute(
                """insert into projects (id, name, queue, status, shipped_at, wait_start, fetched_at)
                   values (618, 'custom proxmox', 'software', 'shipped', '2026-11-02T19:21:00+00:00',
                           '2026-09-18T00:00:00+00:00', '2026-11-04T00:00:00+00:00')"""
            )
            conn.execute("insert into probes (id, status, checked_at) values (618, 'shipped', 0)")
        self.requests = []

    def tearDown(self):
        crawler.DB_PATH, crawler.get_json = self.saved
        self.tmp.cleanup()

    def fake_api(self, listed):
        def get_json(url):
            self.requests.append(url)
            if "shipped=unshipped" in url:
                return {"ok": True, "projects": listed}
            return None  # every single project 404s, like a locked API
        crawler.get_json = get_json

    def test_locked_api_keeps_the_queue_and_flags_it(self):
        self.fake_api([])
        self.assertEqual(crawler.sweep(log=lambda _: None), 0)
        self.assertEqual(len(self.requests), 1)  # only the list check, no probes
        with crawler.connect() as conn:
            self.assertEqual(conn.execute("select status from projects where id = 618").fetchone()[0], "shipped")
            self.assertIsNotNone(conn.execute("select value from meta where key = 'api_locked_since'").fetchone())

    def test_unlocking_clears_the_flag(self):
        self.fake_api([])
        crawler.sweep(log=lambda _: None)
        self.fake_api([{"id": "618", "status": "shipped"}])
        crawler.sweep(log=lambda _: None, budget_seconds=0.4)
        with crawler.connect() as conn:
            self.assertIsNone(conn.execute("select value from meta where key = 'api_locked_since'").fetchone())



def api_project(pid, status, **extra):
    return {
        "ok": True,
        "project": {
            "id": str(pid),
            "name": f"project {pid}",
            "description": "A thing",
            "project_type": "web",
            "level": 2,
            "status": status,
            "repo_url": "https://github.com/a/b",
            "demo_url": "https://a.github.io/b",
            "shipped_at": "2026-11-01T00:00:00.000Z",
            "created_at": "2026-10-01T00:00:00.000Z",
            "hackatime_seconds": 36000,
            "user_id": "secret-ish uuid",
            **extra,
        },
        "owner": {"id": "uuid", "display_name": "Maker", "avatar_url": "https://example.com/a.png"},
        "entries": [{"id": "1", "title": "Day 1", "content": "hi", "hours": 0, "created_at": "2026-10-02T00:00:00Z", "edited_at": None}],
        "reviews": [{"verdict": "needs_changes", "created_at": "2026-10-20T00:00:00Z", "note": "readme pls", "claimed_hours": 9, "approved_hours": None}],
        "upvotes": 3,
        "has_upvoted": False,
    }


class DetailsTest(unittest.TestCase):
    """Queued projects keep their public details for the review page."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = crawler.DB_PATH
        crawler.DB_PATH = Path(self.tmp.name) / "pixl.db"
        crawler.init_db()

    def tearDown(self):
        crawler.DB_PATH = self.saved
        self.tmp.cleanup()

    def details(self, pid):
        with crawler.connect() as conn:
            row = conn.execute("select json from details where id = ?", (pid,)).fetchone()
        return json.loads(row[0]) if row else None

    def test_queued_projects_keep_details(self):
        with crawler.connect() as conn:
            crawler.save_project(conn, api_project(618, "shipped"))
        d = self.details(618)
        self.assertEqual(d["project"]["repo_url"], "https://github.com/a/b")
        self.assertEqual(d["owner"], {"display_name": "Maker", "avatar_url": "https://example.com/a.png"})
        self.assertEqual(d["reviews"][0]["note"], "readme pls")
        self.assertEqual(d["entries"][0]["title"], "Day 1")
        # Only what the page shows, nothing else from the response.
        self.assertNotIn("upvotes", d)
        self.assertNotIn("id", d["owner"])

    def test_details_go_when_a_project_leaves_the_queue(self):
        with crawler.connect() as conn:
            crawler.save_project(conn, api_project(618, "shipped"))
            crawler.save_project(conn, api_project(618, "approved"))
        self.assertIsNone(self.details(618))

    def test_pages_carry_the_makers_public_profile(self):
        uid = "81d07271-3bc1-47cd-81b6-0c0c746f6872"
        with crawler.connect() as conn:
            crawler.save_project(conn, api_project(618, "shipped", user_id=uid))
            conn.execute(
                "insert into players (id, json, fetched_at) values (?, ?, 0)",
                (uid, json.dumps(crawler.public_player({"player": {"level": 7, "re": 120, "xp_hours": 9.5, "skin": "x"}, "projects": [{"id": "5", "name": "Old", "level": 1}]}))),
            )
            page = json.loads(crawler.page_details(conn, 618))
        self.assertEqual(page["maker"]["level"], 7)
        self.assertEqual(page["maker"]["re"], 120)
        self.assertEqual(page["maker"]["approved"][0]["name"], "Old")
        self.assertNotIn("skin", page["maker"])

    def test_export_writes_only_the_queue(self):
        with crawler.connect() as conn:
            crawler.save_project(conn, api_project(618, "shipped"))
        out = Path(self.tmp.name) / "site"
        export.main(out)
        self.assertTrue((out / "queue.json").exists())
        self.assertFalse((out / "p").exists())
        self.assertNotIn("review.js", (out / "review.html").read_text())


class QueueCountsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = (crawler.DB_PATH, crawler.get_json)
        crawler.DB_PATH = Path(self.tmp.name) / "pixl.db"
        crawler.init_db()

    def tearDown(self):
        crawler.DB_PATH, crawler.get_json = self.saved
        self.tmp.cleanup()

    def test_snapshot_uses_aggregate_counts_when_queue_is_hidden(self):
        counts = {
            "total": 10,
            "waiting": {"total": 4, "software": 3, "hardware": 1},
            "final_checks": {"total": 6, "software": 5, "hardware": 1},
        }
        crawler.get_json = lambda url: {"ok": True, "queue": counts} if url == crawler.QUEUE_API else None
        crawler.refresh_queue_counts()
        snap = snapshot.build()
        self.assertTrue(snap["queue_hidden"])
        self.assertEqual(snap["queues"]["software"]["waiting_count"], 3)
        self.assertEqual(snap["queues"]["software"]["final_checks_count"], 5)
        self.assertEqual(snap["queues"]["hardware"]["waiting_count"], 1)
        self.assertEqual(snap["queues"]["hardware"]["final_checks_count"], 1)

    def test_snapshot_prefers_project_rows_when_present(self):
        with crawler.connect() as conn:
            crawler.save_project(conn, api_project(618, "shipped"))
        snap = snapshot.build()
        self.assertFalse(snap["queue_hidden"])
        self.assertEqual(snap["queues"]["software"]["waiting_count"], 1)

    def test_vercel_mode_serves_static_and_queue_from_temp_db(self):
        import os
        import subprocess
        import sys

        code = (
            "import tempfile, crawler, app\n"
            "assert app.IS_VERCEL\n"
            "assert str(crawler.DB_PATH).startswith(tempfile.gettempdir())\n"
            "crawler.sync_state_db = lambda *a, **kw: False\n"
            "crawler.get_json = lambda url: {'ok': True, 'queue': {'total': 5, 'waiting': {'total': 2, 'software': 1, 'hardware': 1}, 'final_checks': {'total': 3, 'software': 2, 'hardware': 1}}}\n"
            "c = app.app.test_client()\n"
            "assert c.get('/').status_code == 200\n"
            "assert c.get('/style.css').status_code == 200\n"
            "r = c.get('/queue.json')\n"
            "assert r.status_code == 200\n"
            "d = r.get_json()\n"
            "assert d['crawling'] is False\n"
            "assert d['queues']['software']['waiting_count'] == 1\n"
            "assert d['queues']['hardware']['final_checks_count'] == 1\n"
        )
        with tempfile.TemporaryDirectory() as td:
            env = {**os.environ, "VERCEL": "1", "TEMP": td, "TMP": td}
            res = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main()
