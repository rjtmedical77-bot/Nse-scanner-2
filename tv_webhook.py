import os
import time
import threading
import hashlib
from datetime import datetime, timezone, timedelta
from flask import Flask, request, jsonify
import requests

app = Flask(__name__)

# ==============================================================================
# 1. CONFIGURATION (Syncs with auto_alert.py & DHAVAL SETUP Topics)
# ==============================================================================
TG_TOKEN = (os.getenv("TG_TOKEN") or os.getenv("TELEGRAM_TOKEN") or "").strip()
PERSONAL_CHAT_ID = (os.getenv("TG_CHAT_ID") or os.getenv("TELEGRAM_CHAT_ID") or "").strip()
GROUP_CHAT_ID = os.getenv("GROUP_CHAT_ID", "-1005626177574").strip()
TV_WEBHOOK_SECRET = os.getenv("TV_WEBHOOK_SECRET", "").strip()
ENFORCE_TV_IPS = os.getenv("ENFORCE_TV_IPS", "false").strip().lower() == "true"
MIN_TV_RVOL = float(os.getenv("MIN_TV_RVOL", "0.0"))  # Set 1.2+ in Render env to block weak TV alerts

TOPICS = {
    "MCX": 2,       # MCX INDIA
    "NSE": 4,       # NSE BSE
    "BSE": 4,       # NSE BSE
    "INDEX": 4,     # NSE BSE
    "GLOBAL": 6,    # GLOBAL AND CRYPTO
    "CRYPTO": 6,    # GLOBAL AND CRYPTO
    "LONGTERM": 8,  # LONG TERM PENNY
}

# TradingView official webhook sender IPs (Dec 2026)
TV_ALLOWED_IPS = {
    "52.89.214.238",
    "34.212.75.30",
    "54.218.53.128",
    "52.32.178.7",
}

IST = timezone(timedelta(hours=5, minutes=30))
HTTP = requests.Session()

# In-memory deduplication & Base Call reply-chain tracker
SEEN_ALERTS = {}       # hash -> timestamp
BASE_MSG_IDS = {}      # ticker -> {"personal": id, "group": id, "entry_time": str}
LOCK = threading.Lock()
DEDUP_TTL_SEC = 300    # 5 min duplicate block


def detect_segment_and_topic(ticker: str):
    t = (ticker or "").upper()
    if any(k in t for k in ("BTC", "ETH", "BNB", "SOL", "USDT", "XRP", "DOGE")):
        return "CRYPTO", TOPICS["CRYPTO"], "$"
    if any(k in t for k in ("XAU", "XAG", "WTI", "BRENT", "NGAS", "USOIL")):
        return "GLOBAL", TOPICS["GLOBAL"], "$"
    if any(k in t for k in ("CRUDEOIL", "NATURALGAS", "GOLD", "SILVER", "COPPER", "ZINC", "ALUMINIUM")):
        return "MCX", TOPICS["MCX"], "₹"
    if any(k in t for k in ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX", "MIDCPNIFTY")):
        return "INDEX", TOPICS["INDEX"], "₹"
    if "BSE" in t or t.endswith(".BO"):
        return "BSE", TOPICS["BSE"], "₹"
    return "NSE", TOPICS["NSE"], "₹"


def _send_tg(chat_id, text, reply_id=None, topic_id=None):
    if not TG_TOKEN or not chat_id:
        return None
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if topic_id is not None:
        payload["message_thread_id"] = int(topic_id)
    if reply_id:
        payload["reply_parameters"] = {
            "message_id": int(reply_id),
            "allow_sending_without_reply": True,
        }
    for _ in range(3):
        try:
            r = HTTP.post(url, json=payload, timeout=12)
            if r.status_code == 200:
                return r.json().get("result", {}).get("message_id")
            elif r.status_code == 429:
                wait = r.json().get("parameters", {}).get("retry_after", 3)
                time.sleep(wait + 1)
            else:
                print(f"[TG ERROR {r.status_code}] {r.text[:140]}", flush=True)
                return None
        except Exception as e:
            print(f"[TG EXC] {e}", flush=True)
            time.sleep(1.0)
    return None


def _dispatch_background(data: dict, raw_text: str):
    now_ist = datetime.now(IST)
    t_str = now_ist.strftime("%d %b • %I:%M %p IST")

    if data:
        ticker = str(data.get("ticker", "UNKNOWN")).upper()
        tf = str(data.get("tf", "15"))
        event = str(data.get("event", "SIGNAL"))
        side = str(data.get("side", "")).upper()
        price = data.get("price", "-")
        sl = data.get("sl", "-")
        t1 = data.get("t1", "-")
        qty = data.get("qty", "-")
        rvol = data.get("rvol", "-")
        bar_time = str(data.get("bar_time", ""))

        is_entry = (
            any(k in event.upper() for k in ("BUY", "SELL"))
            and "HIT" not in event.upper()
            and "PROFIT_BOOK" not in event.upper()
        )

        # Optional RVOL gate for fresh TradingView entries
        if is_entry and MIN_TV_RVOL > 0:
            try:
                if float(rvol) < MIN_TV_RVOL:
                    print(f"[TV RVOL BLOCK] {ticker}: RVOL {rvol} < {MIN_TV_RVOL}", flush=True)
                    return
            except Exception:
                pass

        # Anti-duplicate check
        sig_key = f"{ticker}|{event}|{side}|{price}|{bar_time}"
        sig_hash = hashlib.md5(sig_key.encode()).hexdigest()
        now_ts = time.time()
        with LOCK:
            expired = [k for k, v in SEEN_ALERTS.items() if now_ts - v > DEDUP_TTL_SEC]
            for k in expired:
                SEEN_ALERTS.pop(k, None)
            if sig_hash in SEEN_ALERTS:
                print(f"[DEDUP] Ignored duplicate: {sig_key}", flush=True)
                return
            SEEN_ALERTS[sig_hash] = now_ts

        seg, topic_id, curr = detect_segment_and_topic(ticker)
        side_icon = "🟢📈" if side == "BUY" else ("🔴📉" if side == "SELL" else "⚡")

        msg = (
            f"<blockquote>"
            f"⚡ <b>[TV LIVE • {seg}] {side_icon} {event}</b>\n"
            f"📌 <b>{ticker}</b> ({tf}m) | 🕒 {t_str}\n"
            f"📍 Price: <b>{curr}{price}</b> | 🛡️ SL: <b>{curr}{sl}</b>\n"
            f"🎯 Next TP: <b>{curr}{t1}</b> | Qty: <b>{qty}</b> | RVOL: <b>{rvol}x</b>"
            f"</blockquote>"
        )

        with LOCK:
            prev_base = BASE_MSG_IDS.get(ticker, {}) if not is_entry else {}

        p_mid = _send_tg(PERSONAL_CHAT_ID, msg, reply_id=prev_base.get("personal"), topic_id=None)
        g_mid = (
            _send_tg(GROUP_CHAT_ID, msg, reply_id=prev_base.get("group"), topic_id=topic_id)
            if GROUP_CHAT_ID and GROUP_CHAT_ID != PERSONAL_CHAT_ID
            else None
        )

        if is_entry:
            with LOCK:
                BASE_MSG_IDS[ticker] = {"personal": p_mid, "group": g_mid, "entry_time": t_str}
    else:
        seg, topic_id, _ = detect_segment_and_topic(raw_text)
        msg = f"<blockquote>⚡ <b>[TV LIVE • {seg}]</b>\n{raw_text}\n🕒 {t_str}</blockquote>"
        _send_tg(PERSONAL_CHAT_ID, msg, topic_id=None)
        if GROUP_CHAT_ID and GROUP_CHAT_ID != PERSONAL_CHAT_ID:
            _send_tg(GROUP_CHAT_ID, msg, topic_id=topic_id)


@app.route("/health", methods=["GET"])
def health():
    return jsonify({
        "status": "ok",
        "service": "MASTER_V22_TV_WEBHOOK",
        "ts": datetime.now(IST).isoformat(),
    }), 200


@app.route("/tv-webhook", methods=["POST"])
def tv_webhook():
    if ENFORCE_TV_IPS:
        client_ip = (request.headers.get("X-Forwarded-For", request.remote_addr or "")).split(",")[0].strip()
        if client_ip not in TV_ALLOWED_IPS:
            return jsonify({"status": "forbidden_ip"}), 403

    raw_text = request.get_data(as_text=True).strip()
    data = request.get_json(silent=True)

    if TV_WEBHOOK_SECRET:
        provided = (data.get("secret") if isinstance(data, dict) else request.args.get("secret", "")) or ""
        if provided != TV_WEBHOOK_SECRET:
            return jsonify({"status": "unauthorized"}), 401

    t = threading.Thread(
        target=_dispatch_background,
        args=(data if isinstance(data, dict) else None, raw_text),
        daemon=True,
    )
    t.start()
    return jsonify({"status": "accepted"}), 200


if __name__ == "__main__":
    port = int(os.getenv("PORT", "10000"))
    app.run(host="0.0.0.0", port=port)
