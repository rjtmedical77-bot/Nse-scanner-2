import os
import re
import threading
import xml.etree.ElementTree as ET
from urllib.parse import quote
from datetime import datetime, timezone, timedelta
import requests
import pandas as pd
import numpy as np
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

USER_CONTEXT = {}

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

NOISE_WORDS = {
    "fut", "future", "futures", "eq", "nse", "bse", "indian", "mcx",
    "buy", "sell", "kru", "karu", "krvu", "karvu", "lidhu", "lidha",
    "hold", "ke", "na", "ha", "su", "shu", "hu", "me", "ma", "ne",
    "aaje", "have", "entry", "lo", "levay", "ave", "che", "chhe",
    "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"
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


# ---------------------------------------------------------
# 1. LIVE WEB RESEARCH (Google News RSS - No API Key Needed)
# ---------------------------------------------------------
def fetch_web_news_sentiment(query, is_india=True, max_items=3):
    hl, gl, ceid = ("en-IN", "IN", "IN:en") if is_india else ("en-US", "US", "US:en")
    q_enc = quote(f"{query} market price news when:2d", safe="")
    url = f"https://news.google.com/rss/search?q={q_enc}&hl={hl}&gl={gl}&ceid={ceid}"

    headlines = []
    bull_kw = ("rally", "surge", "gain", "rise", "up", "bull", "buy", "breakout", "jump", "high", "strong", "profit", "beat", "cut", "deal")
    bear_kw = ("fall", "drop", "slump", "crash", "bear", "sell", "down", "low", "weak", "loss", "miss", "tariff", "war", "fear", "ban", "downgrade")
    score = 0

    try:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=6)
        if r.status_code == 200:
            root = ET.fromstring(r.content)
            for item in root.findall(".//item")[:max_items]:
                title = (item.findtext("title") or "").strip()
                if not title:
                    continue
                short_t = title.rsplit(" - ", 1)[0].strip()
                headlines.append(short_t)
                tl = short_t.lower()
                if any(k in tl for k in bull_kw):
                    score += 1
                if any(k in tl for k in bear_kw):
                    score -= 1
    except Exception as e:
        print(f"Web news fetch error: {e}")

    if score > 0:
        sent = "BULLISH"
    elif score < 0:
        sent = "BEARISH"
    else:
        sent = "NEUTRAL"
    return sent, headlines


# ---------------------------------------------------------
# 2. TRADINGVIEW MASTER CONFLUENCE (EMA/MACD/VWAP/CPR/ATR/SQZ)
# ---------------------------------------------------------
def tv_confluence_check(df):
    if df is None or len(df) < 55:
        return None

    h = df["High"].astype(float)
    l = df["Low"].astype(float)
    c = df["Close"].astype(float)
    v = df["Volume"].astype(float) if "Volume" in df.columns else pd.Series(np.zeros(len(df)), index=df.index)
    last_c = c.iloc[-1]

    # EMA Stack & 200EMA Filter
    ema9 = c.ewm(span=9, adjust=False).mean().iloc[-1]
    ema21 = c.ewm(span=21, adjust=False).mean().iloc[-1]
    ema50 = c.ewm(span=50, adjust=False).mean().iloc[-1]
    ema200 = c.ewm(span=200, adjust=False).mean().iloc[-1] if len(c) >= 200 else ema50

    # MACD (12, 26, 9)
    macd_line = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    signal_line = macd_line.ewm(span=9, adjust=False).mean()
    macd_bull = macd_line.iloc[-1] > signal_line.iloc[-1]

    # ATR (14)
    prev_c = c.shift(1)
    tr = pd.concat([(h - l), (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1)
    atr14 = tr.rolling(14).mean().iloc[-1]

    # VWAP (cumulative on recent window if volume exists)
    tp = (h + l + c) / 3.0
    vol_sum = v.tail(40).sum()
    vwap = (tp.tail(40) * v.tail(40)).sum() / vol_sum if vol_sum > 0 else tp.tail(20).mean()
    above_vwap = last_c >= vwap

    # CPR (Central Pivot Range from previous candle/session)
    ph, pl, pc = h.iloc[-2], l.iloc[-2], c.iloc[-2]
    pp = (ph + pl + pc) / 3.0
    bc = (ph + pl) / 2.0
    tc = (pp - bc) + pp
    cpr_top, cpr_bot = max(tc, bc), min(tc, bc)
    cpr_tag = ">TC" if last_c > cpr_top else ("<BC" if last_c < cpr_bot else "IN-CPR")

    # Volume Surge & Bollinger Squeeze
    vol_avg = v.rolling(20).mean().iloc[-1]
    vol_surge = (vol_avg > 0 and v.iloc[-1] > vol_avg * 1.25)

    bb_mid = c.rolling(20).mean()
    bb_std = c.rolling(20).std()
    bb_width = ((bb_std * 4) / bb_mid).iloc[-1]
    bb_sqz = bb_width < 0.04

    tags = []
    if ema9 > ema21 > ema50:
        tags.append("EMA-BULL")
    elif ema9 < ema21 < ema50:
        tags.append("EMA-BEAR")

    tags.append("MACD+" if macd_bull else "MACD-")
    tags.append(">VWAP" if above_vwap else "<VWAP")
    tags.append(cpr_tag)
    if vol_surge:
        tags.append("VOL-SURGE")
    if bb_sqz:
        tags.append("SQZ")
    tags.append(">200EMA" if last_c >= ema200 else "<200EMA")

    return {
        "ema_bull": ema9 > ema21 > ema50,
        "ema_bear": ema9 < ema21 < ema50,
        "macd_bull": macd_bull,
        "above_vwap": above_vwap,
        "above_200": last_c >= ema200,
        "vwap": vwap,
        "atr14": atr14,
        "cpr_tag": cpr_tag,
        "vol_surge": vol_surge,
        "bb_sqz": bb_sqz,
        "tags": " • ".join(tags),
    }


def _extract_symbol_and_intent(text):
    q = text.lower().strip()
    intent = None
    if any(w in q for w in ("buy", "levay", "kharid")):
        intent = "BUY"
    elif any(w in q for w in ("sell", "vech", "short")):
        intent = "SELL"
    clean = re.sub(r"[^a-zA-Z0-9\s]", " ", q)
    words = [w for w in clean.split() if w and w not in NOISE_WORDS and not w.isdigit()]
    return " ".join(words).strip(), intent


def _resolve_symbol(text):
    q = text.lower().strip()
    if q in ALIASES:
        return ALIASES[q]
    for k, v in ALIASES.items():
        if k in q:
            return v
    words = [w for w in re.split(r"[\s\-_]+", q) if w and w not in NOISE_WORDS]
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


def _is_position_question(text):
    q = text.lower()
    has_num = bool(re.search(r"\b\d+(\.\d+)?\b", q))
    has_pos_kw = any(k in q for k in ("lidhu", "lidha", "bought", "sold", "average", "avg", "loss", "profit", "exit", "niklu"))
    return has_pos_kw and has_num


def _handle_position_advice(chat_id, text):
    ctx = USER_CONTEXT.get(chat_id)
    if not ctx:
        _send_reply(chat_id, "❓ Pehla naam moklo (jem ke: <b>LTF</b>, <b>CRUDE</b>, ke <b>BTC</b>), pachhi pucho: <b>Me 281 ma lidhu su kru?</b>")
        return

    name, live, cur = ctx["name"], ctx["live"], ctx["cur"]
    s15, s1d = ctx["s15"], ctx["s1d"]
    rsi1d, adx1d, sl1d = ctx["rsi1d"], ctx["adx1d"], ctx["sl1d"]
    news_sent = ctx.get("news_sent", "NEUTRAL")

    is_short = any(w in text.lower() for w in ("sell", "sold", "short", "vech", "vechyu"))
    entry = float(re.findall(r"\b\d+(?:\.\d+)?\b", text)[0])

    pnl_pct = ((entry - live) / entry) * 100 if is_short else ((live - entry) / entry) * 100
    pnl_icon = "🟢 PROFIT" if pnl_pct >= 0 else "🔴 LOSS"
    side_txt = "SELL" if is_short else "BUY"

    lines = [
        f"🤖 <b>{name} — REALISTIC ADVICE</b>",
        f"📍 {side_txt} Entry: <b>{cur}{entry:,.2f}</b> → Live: <b>{cur}{live:,.2f}</b>",
        f"📊 Status: <b>{pnl_icon} ({pnl_pct:+.2f}%)</b>",
        f"📈 15m: <b>{s15}</b> | 1D: <b>{s1d}</b> | RSI: {rsi1d:.1f} | ADX: {adx1d:.1f}",
        f"🌐 Web News Sentiment: <b>{news_sent}</b>\n"
    ]

    if not is_short:
        if live < entry:
            if s1d == "SELL" and s15 == "SELL":
                lines.append(f"🚨 <b>SALAH:</b> Trend <b>SELL</b> che. Average bilkul na karo. SL <b>{cur}{sl1d:,.2f}</b> rakho.")
            elif s1d == "BUY":
                lines.append("🟡 <b>SALAH:</b> Daily trend <b>BUY</b> che — pullback che, support par <b>HOLD</b> kari sako.")
            else:
                lines.append("⏸️ <b>SALAH:</b> Market sideways che. Nava paisa add na karo; bounce par exit mate ready raho.")
        else:
            if s1d == "BUY":
                lines.append(f"🟢 <b>SALAH:</b> Profit ma cho + Daily <b>BUY</b> — <b>HOLD</b> rakho! SL <b>{cur}{entry:,.2f}</b> par shift karo.")
            else:
                lines.append("🟡 <b>SALAH:</b> Trend weak che — <b>50% profit book</b> kari baki SL entry par rakho.")
    else:
        if live > entry:
            lines.append(f"🚨 <b>SALAH:</b> Short loss ma che. Risk control mate SL <b>{cur}{sl1d:,.2f}</b> rakho.")
        else:
            lines.append("🟢 <b>SALAH:</b> Short profit ma che — <b>HOLD</b> rakho ane SL entry par rakho.")

    _send_reply(chat_id, "\n".join(lines))


def _handle_top_scan(chat_id, mode="intraday"):
    _send_reply(chat_id, f"⏳ <b>{'TOP INTRADAY' if mode == 'intraday' else 'LONG-TERM BEST'}</b> scan chalu che...")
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
        _send_reply(chat_id, "⏸️ Hal koi clear breakout nathi — wait karo.")
        return

    lines = [f"🏆 <b>{'TOP INTRADAY' if mode == 'intraday' else 'LONG-TERM BEST'}</b> ({now_ist_str()})\n"]
    for r in results[:6]:
        icon = "🟢 BUY" if r["side"] == "BUY" else "🔴 SELL"
        lines.append(f"• <b>{r['name']}</b> → {icon} ({r['score']}/100) | RSI: {r['rsi']:.1f} | ADX: {r['adx']:.1f}")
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

        if _is_position_question(text):
            _handle_position_advice(chat_id, text)
            return

        sym_query, user_intent = _extract_symbol_and_intent(text)
        lookup_text = sym_query if sym_query else text

        df_15m = df_1d = None
        source = "yfinance"
        display_name = lookup_text.upper().strip()
        ticker = ""
        cur = "₹"
        is_india = True
        ffn = lambda v: f"₹{v:,.2f}"

        if angel_data.has_angel_creds():
            contract = angel_data.find_contract(lookup_text)
            if contract:
                df_15m = angel_data.get_candles(contract["exch_seg"], contract["token"], "FIFTEEN_MINUTE", days=20)
                df_1d = angel_data.get_candles(contract["exch_seg"], contract["token"], "ONE_DAY", days=220)
                if df_15m is not None or df_1d is not None:
                    display_name = contract["name"]
                    ticker = contract["symbol"]
                    source = f"Angel One ({contract['exch_seg']})"
                    cur = "₹"
                    is_india = True
                    ffn = lambda v: f"₹{v:,.2f}"

        if df_15m is None and df_1d is None:
            display_name, ticker, is_mcx = _resolve_symbol(lookup_text)
            _, _, usdinr_rate, _ = auto_alert.get_macro_data()
            df_15m = _fetch_single_df(ticker, period="10d", interval="15m")
            df_1d = _fetch_single_df(ticker, period="1y", interval="1d")
            if is_mcx:
                base = display_name.replace("MCX ", "")
                cur = "₹"
                is_india = True
                ffn = lambda v: auto_alert.fmt_inr_only(base, v, usdinr_rate)
            elif ticker.endswith(".NS") or ticker in ("^NSEI", "^NSEBANK", "^BSESN"):
                cur = "₹"
                is_india = True
                ffn = lambda v: f"₹{v:,.2f}"
            else:
                cur = "$"
                is_india = False
                ffn = lambda v: auto_alert.fmt_global(display_name.split("-")[0], v)

        # 1) LIVE WEB NEWS CHECK FIRST
        news_sent, headlines = fetch_web_news_sentiment(lookup_text, is_india=is_india, max_items=3)

        # 2) TRADINGVIEW MASTER CONFLUENCE + CORE ANALYSIS
        r_15m = auto_alert.analyze_df(display_name, ticker, df_15m, min_score=65, atr_mult=2.0)
        r_1d = auto_alert.analyze_df(display_name, ticker, df_1d, min_score=60, atr_mult=2.5)
        tv_15 = tv_confluence_check(df_15m)
        tv_1d = tv_confluence_check(df_1d)

        if not r_15m and not r_1d:
            _send_reply(chat_id, f"❌ <b>{display_name}</b> no live data na malyo. Naam check kari fari moklo.")
            return

        ref = r_15m if r_15m else r_1d
        s15 = r_15m["side"] if r_15m else "NEUTRAL"
        s1d = r_1d["side"] if r_1d else "NEUTRAL"

        USER_CONTEXT[chat_id] = {
            "name": display_name,
            "live": (r_1d["price"] if r_1d else ref["price"]),
            "cur": cur,
            "s15": s15,
            "s1d": s1d,
            "rsi1d": (r_1d["rsi"] if r_1d else ref["rsi"]),
            "adx1d": (r_1d["adx"] if r_1d else ref["adx"]),
            "sl1d": (r_1d["sl"] if r_1d else ref["sl"]),
            "news_sent": news_sent,
        }

        if user_intent == "BUY":
            if s15 == "BUY" and s1d == "BUY" and news_sent != "BEARISH":
                direct_ans = "✅ <b>HA, BUY KARI SAKO</b> (Chart + Web News bullish aligned)"
            elif s1d == "BUY":
                direct_ans = "🟡 <b>WAIT / DIP PAR BUY</b> (Daily BUY che, pan intraday confirm nathi)"
            elif s15 == "SELL" or s1d == "SELL":
                direct_ans = "❌ <b>NA, ATYARE BUY NA KARO</b> (Trend SELL che — risk vadhu)"
            else:
                direct_ans = "⏸️ <b>WAIT / AVOID</b> (Sideways market — breakout ni rah juo)"
        elif user_intent == "SELL":
            if s15 == "SELL" and s1d == "SELL" and news_sent != "BULLISH":
                direct_ans = "✅ <b>HA, SELL KARI SAKO</b> (Chart + Web News bearish aligned)"
            elif s1d == "SELL":
                direct_ans = "🟡 <b>BOUNCE PAR SELL</b> (Daily SELL che, intraday confirm nathi)"
            elif s15 == "BUY" or s1d == "BUY":
                direct_ans = "❌ <b>NA, ATYARE SELL NA KARO</b> (Trend BUY che)"
            else:
                direct_ans = "⏸️ <b>WAIT / AVOID</b> (Sideways market)"
        else:
            if s15 == "BUY" and s1d == "BUY":
                direct_ans = "🟢🚀 <b>STRONG BUY</b>"
            elif s15 == "SELL" and s1d == "SELL":
                direct_ans = "🔴📉 <b>STRONG SELL</b>"
            else:
                direct_ans = "⚪⏸️ <b>SIDEWAYS — WAIT / AVOID</b>"

        lines = [
            f"🔍 <b>{display_name}</b> ({source})",
            f"🌐 Web News: <b>{news_sent}</b> | 💡 <b>JAWAB:</b> {direct_ans}"
        ]

        if r_15m:
            block = [
                "<blockquote>",
                f"⚡ <b>INTRADAY (15m)</b> → <b>{r_15m['side']}</b> ({r_15m['score']}/100)",
                f"📍 Live: <b>{ffn(r_15m['price'])}</b> | RSI: {r_15m['rsi']:.1f} | ADX: {r_15m['adx']:.1f}",
            ]
            if tv_15:
                block.append(f"📐 TV: <code>{tv_15['tags']}</code> | ATR: {ffn(tv_15['atr14'])}")
            if r_15m["side"] in ("BUY", "SELL"):
                block.append(f"🛡️ SL: <b>{ffn(r_15m['sl'])}</b> | 🎯 T1: {ffn(r_15m['t1'])} | T2: {ffn(r_15m['t2'])} | T3: {ffn(r_15m['t3'])}")
            block.append("</blockquote>")
            lines.append("\n".join(block))

        if r_1d:
            block = [
                "<blockquote>",
                f"👑 <b>SWING / 1D</b> → <b>{r_1d['side']}</b> ({r_1d['score']}/100)",
                f"📍 Price: <b>{ffn(r_1d['price'])}</b> | SL: <b>{ffn(r_1d['sl'])}</b> | T1: {ffn(r_1d['t1'])}",
            ]
            if tv_1d:
                block.append(f"📐 TV: <code>{tv_1d['tags']}</code> | ATR: {ffn(tv_1d['atr14'])}")
            block.append("</blockquote>")
            lines.append("\n".join(block))

        if headlines:
            lines.append(f"📰 <i>{headlines[0]}</i>")

        _send_reply(chat_id, "\n".join(lines))
    except Exception as e:
        print(f"Query error: {e}")


@app.route("/")
def home():
    return jsonify({
        "service": "Nse-scanner-2 (V55 MASTER PRO: Web + TV EMA/MACD/VWAP/CPR/ATR/SQZ)",
        "angel_ready": angel_data.has_angel_creds(),
        "status": "live",
        "examples": ["crude buy kru?", "gold sell kru?", "top", "longterm", "Me 281 ma lidhu su kru?"],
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
