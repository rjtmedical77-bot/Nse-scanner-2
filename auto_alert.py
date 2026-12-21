import os
import re
import threading
import difflib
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
    "copper": ("COPPER", "HG=F", True), "copr": ("COPPER", "HG=F", True), "coper": ("COPPER", "HG=F", True), "cu": ("COPPER", "HG=F", True),
    "mcx copper": ("MCX COPPER", "HG=F", True),
    "gold": ("GOLD", "GC=F", True), "gld": ("GOLD", "GC=F", True), "sonu": ("GOLD", "GC=F", True), "mcx gold": ("MCX GOLD", "GC=F", True),
    "silver": ("SILVER", "SI=F", True), "slvr": ("SILVER", "SI=F", True), "chandi": ("SILVER", "SI=F", True), "mcx silver": ("MCX SILVER", "SI=F", True),
    "crude": ("CRUDEOIL", "CL=F", True), "crud": ("CRUDEOIL", "CL=F", True), "crde": ("CRUDEOIL", "CL=F", True), "oil": ("CRUDEOIL", "CL=F", True),
    "crudeoil": ("CRUDEOIL", "CL=F", True),
    "natgas": ("NATGAS", "NG=F", True), "natgs": ("NATGAS", "NG=F", True), "natural gas": ("NATGAS", "NG=F", True), "ng": ("NATGAS", "NG=F", True), "gas": ("NATGAS", "NG=F", True),
    "nifty": ("NIFTY 50", "^NSEI", False), "nfty": ("NIFTY 50", "^NSEI", False), "nf": ("NIFTY 50", "^NSEI", False),
    "banknifty": ("BANKNIFTY", "^NSEBANK", False), "bank nifty": ("BANKNIFTY", "^NSEBANK", False), "bnf": ("BANKNIFTY", "^NSEBANK", False), "bnknifty": ("BANKNIFTY", "^NSEBANK", False),
    "sensex": ("SENSEX", "^BSESN", False), "snsx": ("SENSEX", "^BSESN", False),
    "rel": ("RELIANCE", "RELIANCE.NS", False), "reli": ("RELIANCE", "RELIANCE.NS", False), "reliance": ("RELIANCE", "RELIANCE.NS", False),
    "sbi": ("SBIN", "SBIN.NS", False), "sbin": ("SBIN", "SBIN.NS", False), "hdfc": ("HDFCBANK", "HDFCBANK.NS", False),
    "icici": ("ICICIBANK", "ICICIBANK.NS", False), "axis": ("AXISBANK", "AXISBANK.NS", False), "kotak": ("KOTAKBANK", "KOTAKBANK.NS", False),
    "infy": ("INFY", "INFY.NS", False), "tcs": ("TCS", "TCS.NS", False), "tata": ("TATAMOTORS", "TATAMOTORS.NS", False),
    "lt": ("LT", "LT.NS", False), "ltf": ("LTF", "LTF.NS", False),
    "btc": ("BTC-USDT", "BTC-USD", False), "bitcoin": ("BTC-USDT", "BTC-USD", False), "btcn": ("BTC-USDT", "BTC-USD", False),
    "eth": ("ETH-USDT", "ETH-USD", False), "ethereum": ("ETH-USDT", "ETH-USD", False),
    "bnb": ("BNB-USDT", "BNB-USD", False), "sol": ("SOL-USDT", "SOL-USD", False), "solana": ("SOL-USDT", "SOL-USD", False),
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
# 1. LIVE WEB RESEARCH (Google News RSS)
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

    sent = "BULLISH" if score > 0 else ("BEARISH" if score < 0 else "NEUTRAL")
    return sent, headlines


# ---------------------------------------------------------
# 2. DUAL-AI BRAIN (Gemini Helium -> Gemini 2.5 Lite -> Groq)
# ---------------------------------------------------------
def call_ai_brain(prompt_text):
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    if gemini_key:
        for model in ("gemini-helium", "gemini-2.5-flash-lite"):
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={gemini_key}"
                payload = {"contents": [{"parts": [{"text": prompt_text}]}]}
                r = requests.post(url, json=payload, timeout=10)
                if r.status_code == 200:
                    return r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            except Exception as e:
                print(f"Gemini ({model}) skipped: {e}")

    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    if groq_key:
        try:
            url = "https://api.groq.com/openai/v1/chat/completions"
            headers = {"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"}
            payload = {
                "model": "llama-3.1-8b-instant",
                "messages": [{"role": "user", "content": prompt_text}],
                "max_tokens": 120,
                "temperature": 0.3,
            }
            r = requests.post(url, headers=headers, json=payload, timeout=10)
            if r.status_code == 200:
                return r.json()["choices"][0]["message"]["content"].strip()
        except Exception as e:
            print(f"Groq skipped: {e}")
    return None


# ---------------------------------------------------------
# 3. TRADINGVIEW MASTER CONFLUENCE (EMA/MACD/VWAP/CPR/S1/R1/ATR/SQZ)
# ---------------------------------------------------------
def tv_confluence_check(df):
    if df is None or len(df) < 55:
        return None
    h, l, c = df["High"].astype(float), df["Low"].astype(float), df["Close"].astype(float)
    v = df["Volume"].astype(float) if "Volume" in df.columns else pd.Series(np.zeros(len(df)), index=df.index)
    last_c = c.iloc[-1]

    ema9 = c.ewm(span=9, adjust=False).mean().iloc[-1]
    ema21 = c.ewm(span=21, adjust=False).mean().iloc[-1]
    ema50 = c.ewm(span=50, adjust=False).mean().iloc[-1]
    ema200 = c.ewm(span=200, adjust=False).mean().iloc[-1] if len(c) >= 200 else ema50

    macd_line = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    signal_line = macd_line.ewm(span=9, adjust=False).mean()
    macd_bull = macd_line.iloc[-1] > signal_line.iloc[-1]

    prev_c = c.shift(1)
    tr = pd.concat([(h - l), (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1)
    atr14 = tr.rolling(14).mean().iloc[-1]

    tp = (h + l + c) / 3.0
    vol_sum = v.tail(40).sum()
    vwap = (tp.tail(40) * v.tail(40)).sum() / vol_sum if vol_sum > 0 else tp.tail(20).mean()
    above_vwap = last_c >= vwap

    ph, pl, pc = h.iloc[-2], l.iloc[-2], c.iloc[-2]
    pp = (ph + pl + pc) / 3.0
    bc = (ph + pl) / 2.0
    tc = (pp - bc) + pp
    r1 = (2 * pp) - pl
    s1 = (2 * pp) - ph
    cpr_tag = ">TC" if last_c > max(tc, bc) else ("<BC" if last_c < min(tc, bc) else "IN-CPR")

    vol_avg = v.rolling(20).mean().iloc[-1]
    vol_surge = (vol_avg > 0 and v.iloc[-1] > vol_avg * 1.25)

    bb_mid = c.rolling(20).mean()
    bb_std = c.rolling(20).std()
    bb_sqz = (((bb_std * 4) / bb_mid).iloc[-1]) < 0.04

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

    return {"vwap": vwap, "atr14": atr14, "s1": s1, "r1": r1, "tags": " • ".join(tags)}


def _extract_symbol_and_intent(text):
    q = text.lower().strip()
    has_buy = any(w in q for w in ("buy", "levay", "kharid"))
    has_sell = any(w in q for w in ("sell", "vech", "short"))
    intent = "BOTH" if (has_buy and has_sell) else ("BUY" if has_buy else ("SELL" if has_sell else None))
    clean = re.sub(r"[^a-zA-Z0-9\s]", " ", q)
    words = [w for w in clean.split() if w and w not in NOISE_WORDS and not w.isdigit()]
    return " ".join(words).strip(), intent


def _fuzzy_alias_match(text):
    q = text.lower().strip()
    if q in ALIASES:
        return ALIASES[q]
    for k, v in ALIASES.items():
        if q == k or (len(k) >= 3 and k in q.split()):
            return v
    best = difflib.get_close_matches(q, ALIASES.keys(), n=1, cutoff=0.6)
    return ALIASES[best[0]] if best else None


def _resolve_symbol(text):
    matched = _fuzzy_alias_match(text)
    if matched:
        return matched
    words = [w for w in re.split(r"[\s\-_]+", text.lower()) if w and w not in NOISE_WORDS]
    sym = (words[0] if words else text.replace(" ", "")).upper()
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
        _send_reply(chat_id, "❓ Pehla naam moklo (jem ke: <b>copr</b>, <b>crde</b>, ke <b>btc</b>), pachhi pucho: <b>Me 281 ma lidhu su kru?</b>")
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
        f"🤖 <b>{name} — V58 AI ADVISOR</b>",
        f"📍 {side_txt} Entry: <b>{cur}{entry:,.2f}</b> → Live: <b>{cur}{live:,.2f}</b>",
        f"📊 Status: <b>{pnl_icon} ({pnl_pct:+.2f}%)</b>",
        f"📈 15m: <b>{s15}</b> | 1D: <b>{s1d}</b> | RSI: {rsi1d:.1f} | ADX: {adx1d:.1f}",
        f"🌐 Web News: <b>{news_sent}</b>\n"
    ]

    if not is_short:
        if live < entry:
            if s1d == "SELL" and s15 == "SELL":
                lines.append(f"🚨 <b>SALAH:</b> Trend <b>SELL</b> che. Average na karo. SL <b>{cur}{sl1d:,.2f}</b> rakho.")
            elif s1d == "BUY":
                lines.append("🟡 <b>SALAH:</b> Daily trend <b>BUY</b> che — pullback che, support par <b>HOLD</b> kari sako.")
            else:
                lines.append("⏸️ <b>SALAH:</b> Sideways che. Nava paisa add na karo; bounce par exit mate ready raho.")
        else:
            if s1d == "BUY":
                lines.append(f"🟢 <b>SALAH:</b> Profit ma cho + Daily <b>BUY</b> — <b>HOLD</b> rakho! SL <b>{cur}{entry:,.2f}</b> par shift karo.")
            else:
                lines.append("🟡 <b>SALAH:</b> Trend weak che — <b>50% profit book</b> kari baki SL entry par rakho.")
    else:
        if live > entry:
            lines.append(f"🚨 <b>SALAH:</b> Short loss ma che. SL <b>{cur}{sl1d:,.2f}</b> rakho.")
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
        raw_lookup = sym_query if sym_query else text

        alias_hit = _fuzzy_alias_match(raw_lookup)
        lookup_for_angel = alias_hit[0].replace("MCX ", "").replace("-USDT", "") if alias_hit else raw_lookup

        df_15m = df_1d = None
        source = "yfinance"
        display_name = lookup_for_angel.upper().strip()
        ticker = ""
        cur = "₹"
        is_india = True
        ffn = lambda v: f"₹{v:,.2f}"

        is_crypto_or_global = bool(alias_hit and alias_hit[1].endswith(("-USD", ".NYB", "=X")))

        if angel_data.has_angel_creds() and not is_crypto_or_global:
            contract = angel_data.find_contract(lookup_for_angel)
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
            display_name, ticker, is_mcx = _resolve_symbol(raw_lookup)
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

        news_sent, headlines = fetch_web_news_sentiment(display_name, is_india=is_india, max_items=3)
        dxy_val, _, usdinr_val, _ = auto_alert.get_macro_data()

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
                direct_ans = "✅ <b>HA, BUY KARI SAKO</b> (Chart + Web News bullish)"
            elif s1d == "BUY":
                direct_ans = "🟡 <b>WAIT / DIP PAR BUY</b> (Daily BUY, 15m unconfirmed)"
            elif s15 == "SELL" or s1d == "SELL":
                direct_ans = "❌ <b>NA, ATYARE BUY NA KARO</b> (Trend SELL che)"
            else:
                direct_ans = "⏸️ <b>WAIT / AVOID</b> (Sideways)"
        elif user_intent == "SELL":
            if s15 == "SELL" and s1d == "SELL" and news_sent != "BULLISH":
                direct_ans = "✅ <b>HA, SELL KARI SAKO</b> (Chart + Web News bearish)"
            elif s1d == "SELL":
                direct_ans = "🟡 <b>BOUNCE PAR SELL</b> (Daily SELL, 15m unconfirmed)"
            elif s15 == "BUY" or s1d == "BUY":
                direct_ans = "❌ <b>NA, ATYARE SELL NA KARO</b> (Trend BUY che)"
            else:
                direct_ans = "⏸️ <b>WAIT / AVOID</b> (Sideways)"
        else:
            if s15 == "BUY" and s1d == "BUY":
                direct_ans = "🟢🚀 <b>STRONG BUY</b> (15m + 1D aligned)"
            elif s15 == "SELL" and s1d == "SELL":
                direct_ans = "🔴📉 <b>STRONG SELL</b> (15m + 1D aligned)"
            elif s1d == "BUY":
                direct_ans = "🟡 <b>BIAS: BUY</b> (Dip par juo)"
            elif s1d == "SELL":
                direct_ans = "🟠 <b>BIAS: SELL</b> (Bounce par juo)"
            else:
                direct_ans = "⚪⏸️ <b>SIDEWAYS — WAIT / AVOID</b>"

        macro_str = f"DXY: {dxy_val:.2f} | USD/INR: ₹{usdinr_val:.2f}" if (dxy_val and usdinr_val) else ""
        lines = [
            f"👑 <b>V58 DUAL-AI: {display_name}</b> ({source})",
            f"🌐 News: <b>{news_sent}</b>" + (f" | {macro_str}" if macro_str else ""),
            f"💡 <b>JAWAB:</b> {direct_ans}"
        ]

        if r_15m:
            block = [
                "<blockquote>",
                f"⚡ <b>INTRADAY (15m)</b> → <b>{r_15m['side']}</b> ({r_15m['score']}/100)",
                f"📍 Live: <b>{ffn(r_15m['price'])}</b> | RSI: {r_15m['rsi']:.1f} | ADX: {r_15m['adx']:.1f}",
            ]
            if tv_15:
                block.append(f"📐 TV: <code>{tv_15['tags']}</code>")
                block.append(f"📊 S1: {ffn(tv_15['s1'])} | R1: {ffn(tv_15['r1'])} | ATR: {ffn(tv_15['atr14'])}")
            if r_15m["side"] in ("BUY", "SELL"):
                risk_dist = abs(r_15m["price"] - r_15m["sl"])
                qty_est = int(100 / risk_dist) if risk_dist > 0 else 1
                block.append(f"🛡️ SL: <b>{ffn(r_15m['sl'])}</b> | 🎯 T1: {ffn(r_15m['t1'])} | T2: {ffn(r_15m['t2'])} | T3: {ffn(r_15m['t3'])}")
                block.append(f"⚖️ 1% Risk Qty (₹100 max loss): <b>~{max(1, qty_est)}</b>")
            block.append("</blockquote>")
            lines.append("\n".join(block))

        if r_1d:
            block = [
                "<blockquote>",
                f"💎 <b>SWING / 1D</b> → <b>{r_1d['side']}</b> ({r_1d['score']}/100)",
                f"📍 Price: <b>{ffn(r_1d['price'])}</b> | SL: <b>{ffn(r_1d['sl'])}</b> | T1: {ffn(r_1d['t1'])}",
            ]
            if tv_1d:
                block.append(f"📐 TV: <code>{tv_1d['tags']}</code>")
            block.append("</blockquote>")
            lines.append("\n".join(block))

        if headlines:
            lines.append(f"📰 <i>{headlines[0]}</i>")

        ai_note = call_ai_brain(
            f"Give a 1-line realistic trading verdict in simple Roman Gujarati for: {display_name}, "
            f"user asked '{text}', 15m={s15}, 1D={s1d}, news={news_sent}, live={ref['price']:.2f}."
        )
        if ai_note:
            lines.append(f"🧠 <i>{ai_note}</i>")

        _send_reply(chat_id, "\n".join(lines))
    except Exception as e:
        print(f"Query error: {e}")


@app.route("/")
def home():
    return jsonify({
        "service": "Nse-scanner-2 (V58 DUAL-AI MASTER: Gemini Helium + Groq + TV + Web)",
        "angel_ready": angel_data.has_angel_creds(),
        "gemini_ready": bool(os.getenv("GEMINI_API_KEY", "").strip()),
        "groq_ready": bool(os.getenv("GROQ_API_KEY", "").strip()),
        "status": "live",
        "examples": ["copr", "crde buy?", "bitcoin sell kru ke buy?", "top", "longterm"],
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
