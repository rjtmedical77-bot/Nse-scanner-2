import os
import threading
from datetime import datetime, timezone, timedelta
from flask import Flask, jsonify
import auto_alert

app = Flask(__name__)
IST = timezone(timedelta(hours=5, minutes=30))

scan_lock = threading.Lock()
state = {
    "running": False,
    "last_started": None,
    "last_finished": None,
    "last_status": "idle",
    "last_error": None,
}


def now_ist_str():
    return datetime.now(IST).strftime("%Y-%m-%d %I:%M:%S %p IST")


def _run_scan_worker():
    try:
        auto_alert.main()
        state["last_status"] = "ok"
        state["last_error"] = None
    except Exception as e:
        state["last_status"] = "error"
        state["last_error"] = str(e)
    finally:
        state["last_finished"] = now_ist_str()
        state["running"] = False
        scan_lock.release()


@app.route("/")
def home():
    return jsonify({
        "service": "Nse-scanner-2 (V38)",
        "status": "live",
        "endpoints": ["/scan", "/status"],
        "time": now_ist_str()
    }), 200


@app.route("/status")
def status():
    return jsonify(state), 200


@app.route("/scan")
def run_scan():
    if not scan_lock.acquire(blocking=False):
        return jsonify({
            "status": "busy",
            "msg": "Scan already running",
            "last_started": state["last_started"]
        }), 200

    state["running"] = True
    state["last_started"] = now_ist_str()
    state["last_status"] = "running"
    state["last_error"] = None

    # Background thread: cron-job.org gets instant 200 OK (no timeout)
    t = threading.Thread(target=_run_scan_worker, daemon=True)
    t.start()

    return jsonify({
        "status": "started",
        "msg": "Scan started in background",
        "started_at": state["last_started"]
    }), 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
