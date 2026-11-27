"""Local dev server and Vercel entrypoint."""

import os
import threading
import time
from pathlib import Path

from flask import Flask, jsonify

import crawler
from snapshot import build

SITE_DIR = Path(__file__).resolve().parent / "site"
IS_VERCEL = bool(os.environ.get("VERCEL"))

app = Flask(__name__, static_folder=str(SITE_DIR), static_url_path="")

_cache: dict = {"at": 0.0, "body": None}
_cache_lock = threading.Lock()
CACHE_SECONDS = 30


@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.get("/queue.json")
def queue():
    with _cache_lock:
        if _cache["body"] is None or time.time() - _cache["at"] > CACHE_SECONDS:
            if IS_VERCEL:
                crawler.sync_state_db()
                crawler.init_db()
                crawler.refresh_queue_counts()
                body = build(live_api=True)
                body["crawling"] = False
                _cache["body"] = body
            else:
                if os.environ.get("PIXL_WAIT_NO_CRAWL") != "1":
                    crawler.refresh_queue_counts()
                _cache["body"] = build(live_api=True)
            _cache["at"] = time.time()
        return jsonify(_cache["body"])


if not IS_VERCEL:
    crawler.init_db()
    # One crawler per machine: run a single process (no reloader, one gunicorn
    # worker), or set PIXL_WAIT_NO_CRAWL=1 to serve the database as it is.
    if os.environ.get("PIXL_WAIT_NO_CRAWL") != "1":
        crawler.refresh_queue_counts()
        crawler.start_background(lambda msg: app.logger.warning(msg))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
