import os
import re
import threading
from datetime import datetime, timezone, timedelta
from flask import Flask, jsonify, request
import yfinance as yf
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

ALIASES = {
    "copper": ("COPPER", "HG=F", True),
    "copper indian": ("MCX COPPER", "HG=F", True),
    "mcx copper": ("MCX COPPER", "HG=F", True),
    "gold": ("GOLD", "GC=F", True),
    "gold indian": ("MCX GOLD", "GC=F", True),
    "mcx gold": ("MCX GOLD", "GC=F", True),
    "silver": ("SILVER", "SI=F", True),
    "silver indian": ("MCX SILVER", "SI=F", True),
    "mcx silver": ("MCX SILVER", "SI=F", True),
    "crude": ("CRUDEOIL", "CL=F", True),
    "crudeoil": ("CRUDEOIL", "CL=F", True),
    "crude indian": ("MCX CRUDEOIL", "CL=F", True),
    "natgas": ("NATGAS", "NG=F", True),
    "natural gas": ("NATGAS", "NG=F", True),
    "natgas indian": ("MCX NATGAS", "NG=F", True),
    "nifty": ("NIFTY 50", "^NSEI", False),
    "bank nifty": ("BANKNIFTY", "^NSEBANK", False),
    "banknifty": ("BANKNIFTY", "^NSEBANK", False),
    "sensex": ("SENSEX", "^BSESN", False),
    "btc": ("BTC-USDT", "BTC-USD", False),
    "eth": ("ETH-USDT", "ETH-USD", False),
    "bnb": ("BNB-USDT", "BNB-USD", False),
    "sol": ("SOL-USDT", "SOL-USD", False),
    "dxy": ("DXY", "DX-Y.NYB", False),
    "eurusd": ("EURUSD", "EURUSD=X", False),
    "gbpusd": ("GBPUSD", "GBPUSD=X", False),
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


def _parse_option_query(text):
    """Detects queries like 'bank nifty 54000 pe' or 'nifty 25500 ce'."""
    m = re.search(r"(.+?)\s+(\d{3,6})\s+(ce|pe)\b", text.lower().strip())
    if not m:
        return None
    base_raw, strike, opt_type = m.group(1).strip(), m.group(2), m.group(3).upper()
    return base_raw, strike, opt_type


def _resolve_symbol(text):
    q = text.lower().strip()
    if q in ALIASES:
        return ALIASES[q]
    for k, v in ALIASES.items():
        if k in q:
            return v
    sym = q.replace(" ", "").upper()
    return (sym, f"{sym}.NS", False)


def _fetch_single_df(ticker, period="10d", interval="15m"):
    """Always returns flat single-level OHLCV DataFrame for a single ticker."""
    try:
        df = yf.Ticker(ticker).history(period=period, interval=interval, auto_adjust=True)
        if df is not None and not df.empty:
            return df.dropna()
    except Exception as e:
        print(f"Fetch error ({ticker} {interval}): {e}")
    return None


def _send_reply(chat_id, text):
    if auto_alert.TG_TOKEN and chat_id:
        url = f"https://api.telegram.org/bot{auto_alert.TG_TOKEN}/sendMessage"
        auto_alert.WEB_HTTP.post(url, json={
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True
        }, timeout=15)


def _handle_deep_query(chat_id, text):
    try:
        opt_info = _parse_option_query(text)
        base_query = opt_info[0] if opt_info else text

        display_name, ticker, is_mcx = _resolve_symbol(base_query)
        _, _, usdinr_rate, _ = auto_alert.get_macro_data()

        df_15m = _fetch_single_df(ticker, period="10d", interval="15m")
        df_1d = _fetch_single_df(ticker, period="6mo", interval="1d")

        r_15m = auto_alert.analyze_df(display_name, ticker, df_15m, min_score=65, atr_mult=2.2 if is_mcx else 2.0)
        r_1d = auto_alert.analyze_df(display_name, ticker, df_1d, min_score=60, atr_mult=2.5)

        if not r_15m and not r_1d:
            _send_reply(chat_id, f"❌ <b>{display_name}</b> ({ticker}) no live data na malyo. Naam check kari fari moklo.")
            return

        if is_mcx:
            base = display_name.replace("MCX ", "")
            ffn = lambda v: auto_alert.fmt_inr_only(base, v, usdinr_rate)
        elif ticker.endswith(".NS") or ticker in ("^NSEI", "^NSEBANK", "^BSESN"):
            ffn = lambda v: f"₹{v:,.2f}"
        else:
            ffn = lambda v: auto_alert.fmt_global(display_name.split("-")[0], v)

        title = f"{display_name} {opt_info[1]} {opt_info[2]}" if opt_info else display_name
        lines = [f"🔍 <b>DEEP ANALYSIS: {title}</b>", f"🕒 {now_ist_str()}"]

        # Smart CE / PE Option Verdict (Spot-based)
        if opt_info and r_15m:
            _, strike, opt_type = opt_info
            side = r_15m["side"]
            if (opt_type == "CE" and side == "BUY") or (opt_type == "PE" and side == "SELL"):
                verdict = f"🟩✅ <b>{opt_type} FAVORABLE</b> ({display_name} spot {side} trend ma che)"
            elif (opt_type == "CE" and side == "SELL") or (opt_type == "PE" and side == "BUY"):
                verdict = f"⛔❌ <b>{opt_type} AVOID</b> ({display_name} spot opposite {side} trend ma che)"
            else:
                verdict = f"⬜⏸️ <b>{opt_type} WAIT</b> ({display_name} spot sideways / no clear trend)"
            lines.append(
                f"<blockquote>🎯 <b>OPTION VERDICT ({strike} {opt_type})</b>\n"
                f"{verdict}\n"
                f"<i>Note: Aa spot-based signal che (exact option premium nahi).</i></blockquote>"
            )

        # Intraday 15m Block
        if r_15m:
            tag = auto_alert.get_pro_tag(r_15m["side"], r_15m["score"])
            setup = " • ".join(r_15m["tags"]) if r_15m["tags"] else "TREND"
            block = [
                "<blockquote>",
                f"⚡ <b>INTRADAY (15m)</b> → {tag} ({r_15m['score']}/100 | {setup})",
                f"📍 Live: <b>{ffn(r_15m['price'])}</b> | RSI: {r_15m['rsi']:.1f} | ADX: {r_15m['adx']:.1f}",
            ]
            if r_15m["side"] in ("BUY", "SELL"):
                block.append(f"🛡️ SL: <b>{ffn(r_15m['sl'])}</b> | 🎯 T1: {ffn(r_15m['t1'])} | T2: {ffn(r_15m['t2'])}")
                block.append(f"🚀 T3: {ffn(r_15m['t3'])} | T4: {ffn(r_15m['t4'])} | 🏆 T5: {ffn(r_15m['t5'])}")
            else:
                block.append("💡 Sideways / Low edge — Intraday entry AVOID karo.")
            block.append("</blockquote>")
            lines.append("\n".join(block))

        # Long-Term 1D Block
        if r_1d:
            tag = auto_alert.get_pro_tag(r_1d["side"], r_1d["score"])
            setup = " • ".join(r_1d["tags"]) if r_1d["tags"] else "TREND"
            block = [
                "<blockquote>",
                f"👑💎 <b>SWING / LONG-TERM (1D)</b> → {tag} ({r_1d['score']}/100 | {setup})",
                f"📍 Price: <b>{ffn(r_1d['price'])}</b> | RSI: {r_1d['rsi']:.1f} | ADX: {r_1d['adx']:.1f}",
            ]
            if r_1d["side"] in ("BUY", "SELL"):
                block.append(f"🛡️ SL: <b>{ffn(r_1d['sl'])}</b> | 🎯 T1: {ffn(r_1d['t1'])} | 🏆 T5: {ffn(r_1d['t5'])}")
            else:
                block.append("💡 Clear trend nathi — Positional entry mate WAIT karo.")
            block.append("</blockquote>")
            lines.append("\n".join(block))

        news_txt = auto_alert.format_news_badge(auto_alert.get_latest_news_title(ticker, display_name))
        if news_txt:
            lines.append(news_txt.strip())

        _send_reply(chat_id, "\n".join(lines))
    except Exception as e:
        print(f"Query error: {e}")


@app.route("/")
def home():
    return jsonify({
        "service": "Nse-scanner-2 (V40 + Deep Query + Smart CE/PE)",
        "status": "live",
        "endpoints": ["/scan", "/status", "/webhook"],
        "time": now_ist_str()
    }), 200


@app.route("/status")
def status():
    return jsonify(state), 200


@app.route("/scan")
def run_scan():
    if not scan_lock.acquire(blocking=False):
        return jsonify({"status": "busy", "msg": "Scan already running"}), 200
    state["running"] = True
    state["last_started"] = now_ist_str()
    state["last_status"] = "running"
    state["last_error"] = None
    threading.Thread(target=_run_scan_worker, daemon=True).start()
    return jsonify({"status": "started", "started_at": state["last_started"]}), 200


@app.route("/webhook", methods=["POST"])
def telegram_webhook():
    update = request.get_json(silent=True) or {}
    msg = update.get("message") or {}
    chat_id = str(msg.get("chat", {}).get("id", ""))
    text = (msg.get("text") or "").strip()

    if text and chat_id and (not auto_alert.TG_CHAT_ID or chat_id == auto_alert.TG_CHAT_ID):
        threading.Thread(target=_handle_deep_query, args=(chat_id, text), daemon=True).start()

    return jsonify({"ok": True}), 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
