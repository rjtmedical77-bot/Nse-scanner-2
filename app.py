import os
import re
import time
import threading
import requests
import yfinance as yf
from flask import Flask, request, jsonify

from scanner_engine import analyze_stock
from ai_brain import ask_ai_research

try:
    from angel_data import has_angel_creds, find_contract, get_candles, get_ltp
except Exception:
    has_angel_creds = lambda: False
    find_contract = lambda q: None
    get_candles = lambda *a, **k: None
    get_ltp = lambda *a, **k: None

app = Flask(__name__)

TELEGRAM_TOKEN = (os.environ.get("TELEGRAM_TOKEN") or os.environ.get("TG_TOKEN") or "").strip()
TELEGRAM_CHAT_ID = (os.environ.get("TELEGRAM_CHAT_ID") or os.environ.get("TG_CHAT_ID") or "").strip()
TV_WEBHOOK_SECRET = os.environ.get("TV_WEBHOOK_SECRET", "master_v20_secret").strip()

SHORT_MAP = {
    "btc": "BTC-USD", "bitcoin": "BTC-USD",
    "eth": "ETH-USD", "bnb": "BNB-USD", "sol": "SOL-USD",
    "copr": "HG=F", "copper": "HG=F",
    "crde": "CL=F", "crude": "CL=F", "crudeoil": "CL=F",
    "gold": "GC=F", "gld": "GC=F", "silver": "SI=F",
    "natgas": "NG=F", "ng": "NG=F",
    "nifty": "^NSEI", "banknifty": "^NSEBANK", "bnf": "^NSEBANK", "sensex": "^BSESN",
    "sbi": "SBIN.NS", "sbin": "SBIN.NS", "rel": "RELIANCE.NS", "reliance": "RELIANCE.NS",
    "hdfc": "HDFCBANK.NS", "hdfcbank": "HDFCBANK.NS", "icici": "ICICIBANK.NS",
    "axis": "AXISBANK.NS", "axisbank": "AXISBANK.NS",
    "ltf": "LTF.NS", "infy": "INFY.NS", "tcs": "TCS.NS",
    "hal": "HAL.NS", "bel": "BEL.NS", "sail": "SAIL.NS",
    "eternal": "ETERNAL.NS", "zomato": "ETERNAL.NS",
}

SKIP_WORDS = {
    "fut", "future", "futures", "jan", "feb", "mar", "apr", "may", "jun",
    "jul", "aug", "sep", "oct", "nov", "dec", "hold", "kru", "karu",
    "close", "exit", "ke", "buy", "sell", "ok", "ce", "pe", "price", "target",
}


def send_chat_action(chat_id: str, action: str = "typing"):
    if not TELEGRAM_TOKEN or not chat_id:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendChatAction",
            json={"chat_id": chat_id, "action": action},
            timeout=5,
        )
    except Exception:
        pass


def send_telegram_reply(chat_id: str, text: str, reply_to_msg_id=None, parse_mode: str | None = None):
    if not TELEGRAM_TOKEN or not chat_id:
        print(f"[TG SKIP] Missing token or chat_id={chat_id}", flush=True)
        return False
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text[:3900],
        "disable_web_page_preview": True,
    }
    if parse_mode:
        payload["parse_mode"] = parse_mode
    if reply_to_msg_id:
        payload["reply_to_message_id"] = reply_to_msg_id
    try:
        r = requests.post(url, json=payload, timeout=15)
        print(f"[TG SEND] status={r.status_code}", flush=True)
        return r.status_code == 200
    except Exception as e:
        print(f"[TG ERROR] {e}", flush=True)
        return False


def _fetch_yf_with_retry(ticker: str, retries: int = 3, delay: float = 1.5):
    """Cloud IP rate-limit (YFRateLimitError) bachava mate exponential backoff retry."""
    for attempt in range(retries):
        try:
            df = yf.Ticker(ticker).history(period="1y", interval="1d", auto_adjust=True)
            if df is not None and not df.empty:
                return df
        except Exception as e:
            print(f"[YF RETRY {attempt + 1}] {ticker}: {e}", flush=True)
        time.sleep(delay * (2 ** attempt))
    return None


def _format_tech_result(res: dict, source: str = "YFinance", live_ltp: float | None = None) -> str:
    warn = " | ⚠️ CIRCUIT/HIGH-MOVE WARNING" if res.get("circuit_warning") else ""
    ltp_str = f" | Live LTP: {live_ltp}" if live_ltp else ""
    score = res.get("score", "N/A")
    setup = res.get("setup_type", "TREND")
    hma = res.get("hma55", res.get("ema50"))
    adx_val = res.get("adx", "N/A")
    rvol_val = res.get("rvol", "N/A")
    return (
        f"Source: {source}{ltp_str}\n"
        f"Symbol: {res['symbol']} | Signal: {res['signal']} ({score}/100 | {setup})\n"
        f"Price: {res['price']} ({res['day_chg_pct']:+}%){warn}\n"
        f"EMA21: {res['ema21']} | EMA50: {res['ema50']} | EMA200: {res['ema200']} | HMA55: {hma}\n"
        f"RSI: {res['rsi']} | ADX: {adx_val} | RVOL: {rvol_val}x | Supertrend: {res['supertrend']} | Vol Spike: {res['vol_spike']}\n"
        f"52W High: {res['high_52w']} | 52W Low: {res['low_52w']}\n"
        f"SL: {res['sl']} | T1: {res['t1']} | T2: {res['t2']} | T3: {res['t3']} | T4: {res['t4']} | T5: {res['t5']}"
    )


def get_quick_tech_summary(query: str) -> str:
    if has_angel_creds():
        try:
            contract = find_contract(query)
            if contract:
                df_angel = get_candles(
                    contract["exch_seg"], contract["token"], interval="ONE_DAY", days=365
                )
                ltp = get_ltp(contract["exch_seg"], contract["symbol"], contract["token"])
                if df_angel is not None and len(df_angel) >= 200:
                    res = analyze_stock(contract["name"], df_angel)
                    if res:
                        return _format_tech_result(res, source="Angel One Live", live_ltp=ltp)
        except Exception as e:
            print(f"[ANGEL TECH FALLBACK] {e}", flush=True)

    clean_words = re.findall(r"[a-zA-Z]+", query.lower())
    ticker = None
    for w in clean_words:
        if w in SHORT_MAP:
            ticker = SHORT_MAP[w]
            break
    if not ticker:
        words = [w.upper() for w in clean_words if len(w) >= 2 and w not in SKIP_WORDS]
        if words:
            ticker = f"{words[0]}.NS"

    if not ticker:
        return "No symbol detected."

    df = _fetch_yf_with_retry(ticker)
    if df is None or df.empty:
        return f"Fetch error or no daily data for {ticker}."

    res = analyze_stock(ticker, df)
    if not res:
        return f"Insufficient daily data for {ticker}."
    return _format_tech_result(res, source="YFinance")


def process_message(chat_id: str, text: str, msg_id=None):
    try:
        print(f"[AI START] chat_id={chat_id} text={text!r}", flush=True)
        send_chat_action(chat_id, "typing")
        tech_data = get_quick_tech_summary(text)
        print(f"[TECH DONE] {tech_data[:120]}", flush=True)
        send_chat_action(chat_id, "typing")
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
        "service": "Nse-scanner-2 AI Trading Bot (Interactions API + Angel One + TV Webhook)",
        "gemini_ready": bool(os.environ.get("GEMINI_API_KEY", "").strip()),
        "telegram_ready": bool(TELEGRAM_TOKEN),
        "angel_ready": bool(has_angel_creds()),
        "tv_webhook_ready": bool(TV_WEBHOOK_SECRET),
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


@app.route("/tv-webhook", methods=["POST"])
def tv_webhook():
    """TradingView MASTER_V20 Alert Webhook (Optional - Paid Plan)."""
    data = request.get_json(silent=True) or {}
    if data.get("secret") != TV_WEBHOOK_SECRET:
        return jsonify({"error": "Unauthorized"}), 403

    symbol = data.get("ticker", "UNKNOWN")
    tf = data.get("timeframe", "15m")
    action = data.get("action", "ALERT")
    price = data.get("price", "")
    sl = data.get("sl", "")
    t1 = data.get("t1", "")
    t2 = data.get("t2", "")
    note = data.get("note", "")

    emoji = "🟢" if "BUY" in action.upper() else "🔴" if "SELL" in action.upper() else "🔔"
    msg = (
        f"<blockquote>{emoji} <b>TRADINGVIEW {action} — {symbol} ({tf})</b>\n"
        f"📍 Price: <b>{price}</b>\n"
    )
    if sl:
        msg += f"🛡️ SL: <b>{sl}</b>\n"
    if t1 or t2:
        msg += f"🎯 T1: {t1} | T2: {t2}\n"
    if note:
        msg += f"📝 <i>{note}</i>"
    msg += "</blockquote>"

    ok = send_telegram_reply(TELEGRAM_CHAT_ID, msg, parse_mode="HTML")
    return jsonify({"status": "sent" if ok else "failed"}), 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
