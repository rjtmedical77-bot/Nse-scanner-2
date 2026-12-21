import os
import re
import threading
from datetime import datetime, timezone, timedelta
from flask import Flask, jsonify, request
import yfinance as yf
import auto_alert
import angel_data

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

# Curated liquid universe for instant "top" and "longterm" scans
TOP_UNIVERSE = [
    ("RELIANCE", "RELIANCE.NS"), ("HDFCBANK", "HDFCBANK.NS"), ("ICICIBANK", "ICICIBANK.NS"),
    ("SBIN", "SBIN.NS"), ("INFY", "INFY.NS"), ("TCS", "TCS.NS"), ("LT", "LT.NS"),
    ("AXISBANK", "AXISBANK.NS"), ("KOTAKBANK", "KOTAKBANK.NS"), ("TATAMOTORS", "TATAMOTORS.NS"),
    ("BHARTIARTL", "BHARTIARTL.NS"), ("SUNPHARMA", "SUNPHARMA.NS"), ("BAJFINANCE", "BAJFINANCE.NS"),
    ("MCX COPPER", "HG=F"), ("MCX GOLD", "GC=F"), ("MCX CRUDEOIL", "CL=F"), ("MCX NATGAS", "NG=F")
]

ALIASES = {
    "copper": ("COPPER", "HG=F", True),
    "mcx copper": ("MCX COPPER", "HG=F", True),
    "gold": ("GOLD", "GC=F", True),
    "mcx gold": ("MCX GOLD", "GC=F", True),
    "silver": ("SILVER", "SI=F", True),
    "mcx silver": ("MCX SILVER", "SI=F", True),
    "crude": ("CRUDEOIL", "CL=F", True),
    "crudeoil": ("CRUDEOIL", "CL=F", True),
    "natgas": ("NATGAS", "NG=F", True),
    "natural gas": ("NATGAS", "NG=F", True),
    "nifty": ("NIFTY 50", "^NSEI", False),
    "bank nifty": ("BANKNIFTY", "^NSEBANK", False),
    "banknifty": ("BANKNIFTY", "^NSEBANK", False),
    "sensex": ("SENSEX", "^BSESN", False),
    "btc": ("BTC-USDT", "BTC-USD", False),
    "eth": ("ETH-USDT", "ETH-USD", False),
    "bnb": ("BNB-USDT", "BNB-USD", False),
    "sol": ("SOL-USDT", "SOL-USD", False),
    "dxy": ("DXY", "DX-Y.NYB", False),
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


def _resolve_symbol(text):
    q = text.lower().strip()
    if q in ALIASES:
        return ALIASES[q]
    for k, v in ALIASES.items():
        if k in q:
            return v
    noise = {
        "fut", "future", "futures", "eq", "nse", "bse", "indian", "mcx",
        "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"
    }
    words = [w for w in re.split(r"[\s\-_]+", q) if w and w not in noise]
    sym = (words[0] if words else q.replace(" ", "")).upper()
    return (sym, f"{sym}.NS", False)


def _fetch_single_df(ticker, period="10d", interval="15m"):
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


def _final_verdict(r_15m, r_1d):
    s15 = r_15m["side"] if r_15m else "NEUTRAL"
    s1d = r_1d["side"] if r_1d else "NEUTRAL"
    sc15 = r_15m["score"] if r_15m else 0
    sc1d = r_1d["score"] if r_1d else 0

    if s15 == "BUY" and s1d == "BUY" and sc1d >= 70:
        return "🟢🚀 <b>STRONG BUY & HOLD</b> (Intraday + Daily aligned)"
    if s15 == "SELL" and s1d == "SELL" and sc1d >= 70:
        return "🔴📉 <b>STRONG SELL</b> (Intraday + Daily aligned)"
    if s1d == "BUY" and s15 != "BUY":
        return "🟡 <b>HOLD BUY / WAIT FOR DIP</b> (Long-term bullish, intraday sideways)"
    if s1d == "SELL" and s15 != "SELL":
        return "🟠 <b>HOLD SELL / AVOID BUY</b> (Long-term bearish)"
    return "⚪⏸️ <b>NO CLEAR EDGE — WAIT / AVOID</b>"


def _handle_top_scan(chat_id, mode="intraday"):
    _send_reply(chat_id, f"⏳ <b>{'TOP INTRADAY' if mode == 'intraday' else 'LONG-TERM BEST HOLD'}</b> deep scan chalu che...")
    results = []
    interval = "15m" if mode == "intraday" else "1d"
    period = "10d" if mode == "intraday" else "6mo"
    min_sc = 68 if mode == "intraday" else 65

    for name, ticker in TOP_UNIVERSE:
        df = _fetch_single_df(ticker, period=period, interval=interval)
        r = auto_alert.analyze_df(name, ticker, df, min_score=min_sc, atr_mult=2.0)
        if r and r["side"] in ("BUY", "SELL"):
            results.append(r)

    results.sort(key=lambda x: x["score"], reverse=True)
    if not results:
        _send_reply(chat_id, "⏸️ Hal koi high-probability breakout nathi — sideways market ma capital bachavo.")
        return

    lines = [
        f"🏆 <b>V50 {'TOP TRENDING INTRADAY' if mode == 'intraday' else 'LONG-TERM BEST'}</b>",
        f"🕒 {now_ist_str()}\n"
    ]
    for r in results[:6]:
        icon = "🟢 BUY" if r["side"] == "BUY" else "🔴 SELL"
        lines.append(f"• <b>{r['name']}</b> → {icon} ({r['score']}/100) | RSI: {r['rsi']:.1f} | ADX: {r['adx']:.1f}")
    lines.append("\n💡 <i>Koi pan stock na SL ane T1–T5 mate enu naam moklo (jem ke: RELIANCE).</i>")
    _send_reply(chat_id, "\n".join(lines))


def _handle_deep_query(chat_id, text):
    try:
        q_low = text.lower().strip()
        if q_low in ("top", "intraday", "scan"):
            _handle_top_scan(chat_id, mode="intraday")
            return
        if q_low in ("longterm", "long term", "hold", "best"):
            _handle_top_scan(chat_id, mode="longterm")
            return

        df_15m = df_1d = None
        source = "yfinance"
        display_name = text.upper().strip()
        ticker = ""
        ffn = lambda v: f"₹{v:,.2f}"

        # 1) Try Angel One SmartAPI first (NSE / NFO Futures & Options / MCX Futures & Options)
        if angel_data.has_angel_creds():
            contract = angel_data.find_contract(text)
            if contract:
                df_15m = angel_data.get_candles(contract["exch_seg"], contract["token"], "FIFTEEN_MINUTE", days=15)
                df_1d = angel_data.get_candles(contract["exch_seg"], contract["token"], "ONE_DAY", days=180)
                if df_15m is not None or df_1d is not None:
                    display_name = contract["name"]
                    ticker = contract["symbol"]
                    source = f"Angel One ({contract['exch_seg']})"
                    ffn = lambda v: f"₹{v:,.2f}"

        # 2) Fallback to yfinance (International, Crypto, or unlisted symbols)
        if df_15m is None and df_1d is None:
            display_name, ticker, is_mcx = _resolve_symbol(text)
            _, _, usdinr_rate, _ = auto_alert.get_macro_data()
            df_15m = _fetch_single_df(ticker, period="10d", interval="15m")
            df_1d = _fetch_single_df(ticker, period="6mo", interval="1d")
            if is_mcx:
                base = display_name.replace("MCX ", "")
                ffn = lambda v: auto_alert.fmt_inr_only(base, v, usdinr_rate)
            elif ticker.endswith(".NS") or ticker in ("^NSEI", "^NSEBANK", "^BSESN"):
                ffn = lambda v: f"₹{v:,.2f}"
            else:
                ffn = lambda v: auto_alert.fmt_global(display_name.split("-")[0], v)

        r_15m = auto_alert.analyze_df(display_name, ticker, df_15m, min_score=65, atr_mult=2.0)
        r_1d = auto_alert.analyze_df(display_name, ticker, df_1d, min_score=60, atr_mult=2.5)

        if not r_15m and not r_1d:
            _send_reply(chat_id, f"❌ <b>{display_name}</b> no live data na malyo. Naam check kari fari moklo.")
            return

        verdict = _final_verdict(r_15m, r_1d)
        lines = [
            f"🔍 <b>V50 ULTRA PRO: {display_name}</b>",
            f"📡 {source} | 🕒 {now_ist_str()}",
            f"🎯 <b>VERDICT:</b> {verdict}"
        ]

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
        "service": "Nse-scanner-2 (V50 ULTRA PRO: Angel One + yfinance)",
        "angel_ready": angel_data.has_angel_creds(),
        "status": "live",
        "commands": ["top", "longterm", "copper", "banknifty 54000 pe", "reliance fut", "btc"],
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
