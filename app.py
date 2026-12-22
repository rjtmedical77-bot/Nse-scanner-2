import os
import re
import threading
import requests
import yfinance as yf
from flask import Flask, request, jsonify

from scanner_engine import analyze_stock
from ai_brain import ask_ai_research

app = Flask(__name__)

TELEGRAM_TOKEN = (os.environ.get("TELEGRAM_TOKEN") or os.environ.get("TG_TOKEN") or "").strip()
TELEGRAM_CHAT_ID = (os.environ.get("TELEGRAM_CHAT_ID") or os.environ.get("TG_CHAT_ID") or "").strip()

SHORT_MAP = {
    "btc": "BTC-USD", "bitcoin": "BTC-USD",
    "eth": "ETH-USD", "bnb": "BNB-USD", "sol": "SOL-USD",
    "copr": "HG=F", "copper": "HG=F",
    "crde": "CL=F", "crude": "CL=F", "crudeoil": "CL=F",
    "gold": "GC=F", "gld": "GC=F", "silver": "SI=F",
    "natgas": "NG=F", "ng": "NG=F",
    "nifty": "^NSEI", "banknifty": "^NSEBANK", "bnf": "^NSEBANK", "sensex": "^BSESN",
    "sbi": "SBIN.NS", "sbin": "SBIN.NS", "rel": "RELIANCE.NS", "hdfc": "HDFCBANK.NS",
    "ltf": "LTF.NS", "infy": "INFY.NS", "hal": "HAL.NS", "bel": "BEL.NS",
}


def send_telegram_reply(chat_id: str, text: str, reply_to_msg_id=None):
    if not TELEGRAM_TOKEN or not chat_id:
        print(f"[TG SKIP] Missing token or chat_id={chat_id}", flush=True)
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {"chat_id": chat_id, "text": text[:3900], "disable_web_page_preview": True}
    if reply_to_msg_id:
        payload["reply_to_message_id"] = reply_to_msg_id
    try:
        r = requests.post(url, json=payload, timeout=15)
        print(f"[TG SEND] status={r.status_code}", flush=True)
    except Exception as e:
        print(f"[TG ERROR] {e}", flush=True)


def get_quick_tech_summary(query: str) -> str:
    clean_words = re.findall(r"[a-zA-Z]+", query.lower())
    ticker = None
    for w in clean_words:
        if w in SHORT_MAP:
            ticker = SHORT_MAP[w]
            break
    if not ticker:
        skip = {"fut", "dec", "jan", "feb", "hold", "kru", "close", "ke", "buy", "sell", "ok"}
        words = [w.upper() for w in clean_words if len(w) >= 2 and w not in skip]
        if words:
            ticker = f"{words[0]}.NS"

    if not ticker:
        return "No symbol detected."

    try:
        df = yf.Ticker(ticker).history(period="1y", interval="1d", auto_adjust=True)
        res = analyze_stock(ticker, df)
        if not res:
            return f"Insufficient daily data for {ticker}."
        warn = " | ⚠️ CIRCUIT/HIGH-MOVE WARNING" if res["circuit_warning"] else ""
        return (
            f"Symbol: {res['symbol']} | Signal: {res['signal']} | Price: {res['price']} ({res['day_chg_pct']:+}%){warn}\n"
            f"EMA21: {res['ema21']} | EMA50: {res['ema50']} | EMA200: {res['ema200']}\n"
            f"RSI: {res['rsi']} | Supertrend: {res['supertrend']} | Vol Spike: {res['vol_spike']}\n"
            f"52W High: {res['high_52w']} | 52W Low: {res['low_52w']}\n"
            f"SL: {res['sl']} | T1: {res['t1']} | T2: {res['t2']} | T3: {res['t3']} | T4: {res['t4']} | T5: {res['t5']}"
        )
    except Exception as e:
        return f"Fetch error for {ticker}: {e}"


def process_message(chat_id: str, text: str, msg_id=None):
    try:
        print(f"[AI START] chat_id={chat_id} text={text!r}", flush=True)
        tech_data = get_quick_tech_summary(text)
        print(f"[TECH DONE] {tech_data[:120]}", flush=True)
        reply = ask_ai_research(text, tech_data, chat_id=chat_id)
        print(f"[AI DONE] len={len(str(reply))}", flush=True)
        send_telegram_reply(chat_id, str(reply), reply_to_msg_id=msg_id)
    except Exception as e:
        print(f"[PROCESS ERROR] {e}", flush=True)
        send_telegram_reply(chat_id, f"Bot error: {e}", reply_to_msg_id=msg_id)


@app.route("/", methods=["GET"])
def home():
    return jsonify({
        "status": "live",
        "service": "Nse-scanner-2 AI Trading Bot",
        "gemini_ready": bool(os.environ.get("GEMINI_API_KEY", "").strip()),
        "telegram_ready": bool(TELEGRAM_TOKEN),
    }), 200


@app.route("/webhook", methods=["POST"])
def webhook():
    update = request.get_json(silent=True) or {}
    msg = update.get("message") or update.get("edited_message") or {}
    chat_id = str(msg.get("chat", {}).get("id", ""))
    text = (msg.get("text") or "").strip()
    msg_id = msg.get("message_id")

    print(f"[WEBHOOK] chat_id={chat_id} expected={TELEGRAM_CHAT_ID} text={text!r}", flush=True)

    if text and chat_id:
        if not TELEGRAM_CHAT_ID or chat_id == TELEGRAM_CHAT_ID:
            threading.Thread(target=process_message, args=(chat_id, text, msg_id), daemon=True).start()
        else:
            print(f"[WEBHOOK IGNORED] mismatch got={chat_id} expected={TELEGRAM_CHAT_ID}", flush=True)

    return jsonify({"ok": True}), 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
