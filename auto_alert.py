import os
import json
import time
import warnings
import xml.etree.ElementTree as ET
from urllib.parse import quote
from datetime import datetime, timezone, timedelta

import requests
import numpy as np
import pandas as pd
import yfinance as yf

warnings.filterwarnings("ignore")

# ==============================================================================
# 1. CONFIGURATION & TELEGRAM
# ==============================================================================
TG_TOKEN = os.getenv("TG_TOKEN", "").strip()
TG_CHAT_ID = os.getenv("TG_CHAT_ID", "").strip()
POSITIONS_FILE = "positions.json"
MSG_LOG_FILE = "message_log.json"
IST = timezone(timedelta(hours=5, minutes=30))

# Auto-delete short-term messages after 46 hours (Telegram API limit ~48h)
AUTO_DELETE_HOURS = 46

# Cooldown after initial SL hit (seconds) to avoid whipsaw re-entries
SL_COOLDOWN_SEC = 1800  # 30 minutes

# HTTP Session ONLY for Telegram, Google News RSS & Fear/Greed API (DO NOT pass to yfinance!)
WEB_HTTP = requests.Session()
WEB_HTTP.headers.update({"User-Agent": "Mozilla/5.0"})

NEWS_CACHE = {}

# ==============================================================================
# 2. UNIVERSAL WATCHLISTS (INDIAN ₹ vs GLOBAL $, NO DUPLICATES)
# ==============================================================================
NSE_STOCKS = [
    "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS", "INFY.NS",
    "SBIN.NS", "BHARTIARTL.NS", "ITC.NS", "LT.NS", "KOTAKBANK.NS",
    "AXISBANK.NS", "TATAMOTORS.NS", "TATASTEEL.NS", "SUNPHARMA.NS",
    "DRREDDY.NS", "TITAN.NS", "TRENT.NS", "ZOMATO.NS", "BEL.NS",
    "HAL.NS", "DATAPATTNS.NS", "ADANIENT.NS", "ADANIPORTS.NS"
]

INDIAN_INDICES = {
    "NIFTY": "^NSEI",
    "BANKNIFTY": "^NSEBANK",
    "SENSEX": "^BSESN"
}

MCX_COMMODITIES = {
    "GOLD": "GC=F",
    "SILVER": "SI=F",
    "CRUDEOIL": "CL=F",
    "NATGAS": "NG=F",
    "COPPER": "HG=F"
}

INTL_MARKETS = {
    "EURUSD": "EURUSD=X",
    "GBPUSD": "GBPUSD=X",
    "USDJPY": "USDJPY=X",
    "DXY": "DX-Y.NYB",
    "SP500": "^GSPC",
    "NASDAQ": "^IXIC",
    "DOW30": "^DJI"
}

CRYPTO_MARKETS = {
    "BTC-USDT": "BTC-USD",
    "ETH-USDT": "ETH-USD",
    "BNB-USDT": "BNB-USD",
    "SOL-USDT": "SOL-USD"
}

LONG_TERM_GOLD = ["BHARTIARTL.NS", "SBIN.NS", "TITAN.NS", "TCS.NS", "TRENT.NS"]

# High-impact news keywords for market-moving badge
IMPACT_WORDS = (
    "fed", "rbi", "rate", "cut", "hike", "inflation", "cpi", "gdp", "war",
    "crash", "surge", "rally", "ban", "sec", "etf", "earnings", "profit",
    "loss", "tariff", "opec", "sanction", "hack", "record", "billion", "trillion"
)

# ==============================================================================
# 3. SMART IST MARKET HOURS FILTER
# ==============================================================================
def get_ist_now():
    return datetime.now(IST)

def get_open_categories(now_ist=None):
    if now_ist is None:
        now_ist = get_ist_now()
    weekday = now_ist.weekday()  # 0=Mon, 6=Sun
    hhmm = now_ist.hour * 100 + now_ist.minute

    open_cats = []
    if weekday < 5 and 900 <= hhmm <= 1545:
        open_cats.extend(["NSE", "INDIAN_INDICES"])
    if weekday < 5 and 900 <= hhmm <= 2335:
        open_cats.append("MCX")
    if weekday < 5:
        open_cats.append("INTL")
    open_cats.append("CRYPTO")
    return open_cats

# ==============================================================================
# 4. BATCH DOWNLOADER & FORMATTERS
# ==============================================================================
def batch_download(tickers, period="10d", interval="15m", retries=2):
    tickers = list(dict.fromkeys(tickers))
    if not tickers:
        return {}
    result = {}
    for _ in range(retries):
        try:
            raw = yf.download(
                tickers=tickers,
                period=period,
                interval=interval,
                group_by="ticker",
                threads=False,
                progress=False
            )
            if raw is None or raw.empty:
                time.sleep(2.0)
                continue
            if len(tickers) == 1:
                df = raw.dropna()
                if not df.empty:
                    result[tickers[0]] = df
            else:
                lvl0 = raw.columns.get_level_values(0)
                for t in tickers:
                    try:
                        if t in lvl0:
                            df = raw[t].dropna()
                            if not df.empty:
                                result[t] = df
                    except Exception:
                        continue
            if result:
                return result
        except Exception:
            time.sleep(2.0)
    return result

def mcx_inr_factor(name, usdinr_rate):
    if name == "GOLD": return (usdinr_rate / 31.1035) * 10.0, 0
    if name == "SILVER": return 32.1507 * usdinr_rate, 0
    if name == "CRUDEOIL": return usdinr_rate, 0
    if name == "NATGAS": return usdinr_rate, 2
    if name == "COPPER": return (usdinr_rate / 0.4535), 2
    return 0.0, 2

def fmt_inr_only(name, usd_val, usdinr_rate):
    fac, dec = mcx_inr_factor(name, usdinr_rate)
    if fac <= 0:
        return f"₹{usd_val:.2f}"
    inr = usd_val * fac
    return f"₹{inr:,.0f}" if dec == 0 else f"₹{inr:,.2f}"

def fmt_global(sym, val):
    if sym in ("EURUSD", "GBPUSD", "USDJPY", "DXY"):
        return f"{val:,.4f}" if sym in ("EURUSD", "GBPUSD") else f"{val:,.2f}"
    return f"${val:,.2f}"

# ==============================================================================
# 5. COLOR-CODED EMOJI TAGS & JSON STORAGE
# ==============================================================================
def get_pro_tag(side, score):
    if side == "BUY":
        return "🟩🚀 <b>SUPER BUY</b>" if score >= 85 else "🟢📈 <b>BUY</b>"
    if side == "SELL":
        return "🟥⚡ <b>SUPER SELL</b>" if score >= 85 else "🔴📉 <b>SELL</b>"
    return "⬜⏸️ <b>AVOID</b>"

def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default
    return default

def save_json(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass

def delete_telegram_msg(msg_id):
    if not TG_TOKEN or not TG_CHAT_ID:
        return False
    url = f"https://api.telegram.org/bot{TG_TOKEN}/deleteMessage"
    try:
        r = WEB_HTTP.post(url, json={"chat_id": TG_CHAT_ID, "message_id": msg_id}, timeout=10)
        return r.status_code == 200
    except Exception:
        return False

def cleanup_old_messages(msg_log):
    now_ts = time.time()
    cutoff = AUTO_DELETE_HOURS * 3600
    kept = []
    for item in msg_log:
        if item.get("permanent", False):
            kept.append(item)
            continue
        if (now_ts - item.get("ts", now_ts)) >= cutoff:
            delete_telegram_msg(item["id"])
        else:
            kept.append(item)
    return kept

def send_telegram(text, msg_log=None, permanent=False, reply_to_msg_id=None):
    if not TG_TOKEN or not TG_CHAT_ID:
        print(text)
        return None
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    max_len = 3900
    chunks = [text[i:i + max_len] for i in range(0, len(text), max_len)]
    last_mid = None
    for idx, ch in enumerate(chunks):
        payload = {
            "chat_id": TG_CHAT_ID,
            "text": ch,
            "parse_mode": "HTML",
            "disable_web_page_preview": True
        }
        if idx == 0 and reply_to_msg_id:
            payload["reply_to_message_id"] = reply_to_msg_id
            payload["allow_sending_without_reply"] = True
        for _ in range(3):
            try:
                r = WEB_HTTP.post(url, json=payload, timeout=15)
                if r.status_code == 200:
                    mid = r.json().get("result", {}).get("message_id")
                    if mid:
                        last_mid = mid
                        if msg_log is not None:
                            msg_log.append({"id": mid, "ts": time.time(), "permanent": permanent})
                    break
            except Exception:
                time.sleep(1.5)
    return last_mid

# ==============================================================================
# 6. LIVE MACRO & MARKET-MOVING NEWS ENGINE (yfinance + Google News RSS)
# ==============================================================================
def get_macro_data():
    vix_val, dxy_val, usdinr_rate, fg_txt = "-", "-", 92.36, "-"
    macro_data = batch_download(["^INDIAVIX", "DX-Y.NYB", "INR=X"], period="5d", interval="1d", retries=2)
    if "^INDIAVIX" in macro_data and not macro_data["^INDIAVIX"].empty:
        vix_val = f"{float(macro_data['^INDIAVIX']['Close'].iloc[-1]):.1f}"
    if "DX-Y.NYB" in macro_data and not macro_data["DX-Y.NYB"].empty:
        dxy_val = f"{float(macro_data['DX-Y.NYB']['Close'].iloc[-1]):.2f}"
    if "INR=X" in macro_data and not macro_data["INR=X"].empty:
        usdinr_rate = float(macro_data["INR=X"]["Close"].iloc[-1])

    try:
        fg = WEB_HTTP.get("https://api.alternative.me/fng/?limit=1", timeout=8).json()
        if "data" in fg and len(fg["data"]) > 0:
            fg_txt = f"{fg['data'][0]['value']} ({fg['data'][0]['value_classification']})"
    except Exception:
        pass
    return vix_val, dxy_val, usdinr_rate, fg_txt

def format_news_badge(title):
    if not title:
        return ""
    low = title.lower()
    if any(w in low for w in IMPACT_WORDS):
        return f"\n🗞️🔥 <i>{title}</i>"
    return f"\n📰 <i>{title}</i>"

def get_latest_news_title(ticker, display_name=""):
    if ticker in NEWS_CACHE:
        return NEWS_CACHE[ticker]

    found = ""
    try:
        news = yf.Ticker(ticker).news
        if news and isinstance(news, list):
            item = news[0]
            content = item.get("content") or {}
            title = item.get("title") or content.get("title")
            if title:
                found = title[:95] + ("..." if len(title) > 95 else "")
    except Exception:
        pass

    if not found:
        try:
            q_name = display_name or ticker.replace(".NS", "").replace("=F", "").replace("=X", "")
            query = f"{q_name} when:1d"
            is_indian = ticker.endswith(".NS") or ticker in ("^NSEI", "^NSEBANK", "^BSESN")
            hl, gl, ceid = ("en-IN", "IN", "IN:en") if is_indian else ("en-US", "US", "US:en")
            url = f"https://news.google.com/rss/search?q={quote(query, safe='')}&hl={hl}&gl={gl}&ceid={ceid}"
            r = WEB_HTTP.get(url, timeout=8)
            if r.status_code == 200:
                root = ET.fromstring(r.content)
                item = root.find(".//item")
                if item is not None:
                    title = item.findtext("title", "")
                    if title:
                        title = title.split(" - ")[0].strip()
                        found = title[:95] + ("..." if len(title) > 95 else "")
        except Exception:
            pass

    NEWS_CACHE[ticker] = found
    return found

# ==============================================================================
# 7. TECHNICAL ENGINE (ANTI-STOP-HUNT SL + AUTOMATIC T1–T5 LADDER)
# ==============================================================================
def ema(s, n): return s.ewm(span=n, adjust=False).mean()

def rsi(s, n=14):
    d = s.diff()
    g = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    l = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - (100 / (1 + g / l.replace(0, np.nan)))

def atr(df, n=14):
    h, l, c = df["High"], df["Low"], df["Close"]
    tr = pd.concat([h - l, (h - c.shift(1)).abs(), (l - c.shift(1)).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()

def adx(df, n=14):
    h, l, c = df["High"], df["Low"], df["Close"]
    up, dn = h.diff(), -l.diff()
    pdm = np.where((up > dn) & (up > 0), up, 0.0)
    mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = pd.concat([h - l, (h - c.shift(1)).abs(), (l - c.shift(1)).abs()], axis=1).max(axis=1)
    trs = tr.ewm(alpha=1 / n, adjust=False).mean().replace(0, np.nan)
    pdi = 100 * pd.Series(pdm, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / trs
    mdi = 100 * pd.Series(mdm, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / trs
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=1 / n, adjust=False).mean()

def ttm_squeeze(df, n=20):
    c = df["Close"]
    b, std, ka = c.rolling(n).mean(), c.rolling(n).std(), atr(df, n)
    return bool(((b + 2.0 * std).iloc[-1] < (b + 1.5 * ka).iloc[-1]) and ((b - 2.0 * std).iloc[-1] > (b - 1.5 * ka).iloc[-1]))

def liquidity_sweep(df, lb=15):
    if len(df) < lb + 3: return None
    ph, pl = df["High"].iloc[-(lb + 1):-1].max(), df["Low"].iloc[-(lb + 1):-1].min()
    last = df.iloc[-1]
    if last["Low"] < pl and last["Close"] > pl: return "BULL_SWEEP"
    if last["High"] > ph and last["Close"] < ph: return "BEAR_SWEEP"
    return None

def analyze_df(name, ticker, df, min_score=70, atr_mult=2.0):
    try:
        if df is None or len(df) < 60: return None
        close, vol = df["Close"], df["Volume"]
        e9, e21, e50 = ema(close, 9), ema(close, 21), ema(close, 50)
        e200 = ema(close, 200) if len(df) >= 200 else e50
        r14, a14, adx14 = rsi(close, 14), atr(df, 14), adx(df, 14)

        price = float(close.iloc[-1])
        ce9, ce21, ce50, ce200 = float(e9.iloc[-1]), float(e21.iloc[-1]), float(e50.iloc[-1]), float(e200.iloc[-1])
        cur_rsi = float(r14.iloc[-1]) if not np.isnan(r14.iloc[-1]) else 50.0
        cur_atr = float(a14.iloc[-1]) if not np.isnan(a14.iloc[-1]) else price * 0.01
        cur_adx = float(adx14.iloc[-1]) if not np.isnan(adx14.iloc[-1]) else 15.0

        avg_vol = float(vol.iloc[-21:-1].mean()) if len(vol) > 21 else float(vol.mean())
        vol_ratio = (float(vol.iloc[-1]) / avg_vol) if avg_vol > 0 else 1.0
        sqz, sweep = ttm_squeeze(df), liquidity_sweep(df)
        roc_10 = ((price / float(close.iloc[-11])) - 1) * 100 if len(close) > 11 else 0.0

        bull = (20 if ce9 > ce21 else 0) + (15 if ce21 > ce50 else 0) + (15 if price > ce200 else 0)
        bear = (20 if ce9 <= ce21 else 0) + (15 if ce21 <= ce50 else 0) + (15 if price <= ce200 else 0)
        if 52 <= cur_rsi <= 74: bull += 15
        elif 26 <= cur_rsi <= 48: bear += 15
        if cur_adx >= 20:
            if ce9 > ce21: bull += 10
            else: bear += 10
        if vol_ratio >= 1.25:
            if price >= float(df["Open"].iloc[-1]): bull += 10
            else: bear += 10
        if sweep == "BULL_SWEEP": bull += 15
        elif sweep == "BEAR_SWEEP": bear += 15
        if roc_10 > 1.0: bull += 5
        elif roc_10 < -1.0: bear += 5

        side, score = None, max(bull, bear)
        if bull >= min_score and bull > bear + 12: side, score = "BUY", min(100, bull)
        elif bear >= min_score and bear > bull + 12: side, score = "SELL", min(100, bear)

        tags = []
        if sqz: tags.append("SQZ")
        if sweep: tags.append("SWEEP")
        if abs(roc_10) >= 1.5: tags.append("MOMENTUM")

        swing_low = float(df["Low"].iloc[-8:].min())
        swing_high = float(df["High"].iloc[-8:].max())
        if side == "BUY":
            sl = min(price - atr_mult * cur_atr, swing_low - 0.5 * cur_atr)
            risk = max(price - sl, 0.8 * cur_atr)
            t1, t2, t3, t4, t5 = (
                price + 0.8 * risk, price + 1.4 * risk, price + 2.0 * risk,
                price + 2.8 * risk, price + 3.8 * risk
            )
        elif side == "SELL":
            sl = max(price + atr_mult * cur_atr, swing_high + 0.5 * cur_atr)
            risk = max(sl - price, 0.8 * cur_atr)
            t1, t2, t3, t4, t5 = (
                price - 0.8 * risk, price - 1.4 * risk, price - 2.0 * risk,
                price - 2.8 * risk, price - 3.8 * risk
            )
        else:
            sl = t1 = t2 = t3 = t4 = t5 = 0.0

        return {
            "name": name, "ticker": ticker, "price": price, "side": side,
            "score": score, "tags": tags, "rsi": cur_rsi, "adx": cur_adx,
            "vol_ratio": vol_ratio, "sl": sl,
            "t1": t1, "t2": t2, "t3": t3, "t4": t4, "t5": t5
        }
    except Exception:
        return None

# ==============================================================================
# 8. MULTI-COLOR EMOJI BOX CARDS (HOLD / FRESH / LONG-TERM)
# ==============================================================================
def calc_pnl_pct(side, entry, price):
    if entry <= 0:
        return 0.0
    return ((price - entry) / entry * 100.0) if side == "BUY" else ((entry - price) / entry * 100.0)

def next_target_info(pos, fmt_fn):
    for idx in range(1, 6):
        if not pos.get(f"t{idx}_hit", False):
            tv = pos.get(f"t{idx}")
            if tv:
                return f"T{idx}: {fmt_fn(tv)}"
    return "T5 Done"

def format_board_box(sym, r, ffn, pos=None):
    news_txt = format_news_badge(get_latest_news_title(r["ticker"], sym))

    if pos and pos.get("side") in ("BUY", "SELL"):
        ps = pos["side"]
        entry = pos["entry"]
        pnl = calc_pnl_pct(ps, entry, r["price"])
        hold_badge = "🟦⏳" if ps == "BUY" else "🟪⏳"
        pnl_icon = "💚" if pnl >= 0 else "🧡"
        nxt = next_target_info(pos, ffn)
        done_lvl = 0
        for i in range(1, 6):
            if pos.get(f"t{i}_hit", False):
                done_lvl = i
        lvl_txt = f" | ⭐ T{done_lvl} Done" if done_lvl > 0 else ""
        return (
            f"<blockquote>"
            f"{hold_badge} <b>{sym} — HOLD {ps}</b> ({pnl_icon} {pnl:+.2f}%{lvl_txt})\n"
            f"📍 Entry: {ffn(entry)} → Now: <b>{ffn(r['price'])}</b>\n"
            f"🛡️ SL: {ffn(pos['sl'])} | 🎯 Next {nxt}{news_txt}"
            f"</blockquote>"
        )

    tag = get_pro_tag(r["side"], r["score"])
    if r["side"] in ("BUY", "SELL"):
        return (
            f"<blockquote>"
            f"{tag} • <b>{sym}</b> {ffn(r['price'])} ({r['score']}/100)\n"
            f"🛡️ SL: {ffn(r['sl'])} | 🎯 T1: {ffn(r['t1'])} | 🏆 T5: {ffn(r['t5'])}{news_txt}"
            f"</blockquote>"
        )
    return (
        f"<blockquote>"
        f"{tag} • <b>{sym}</b> {ffn(r['price'])} ({r['score']}/100){news_txt}"
        f"</blockquote>"
    )

def build_signal_card(s, cat_label, fmt_fn):
    tag = get_pro_tag(s["side"], s["score"])
    setup = " • ".join(s["tags"]) if s["tags"] else "TREND"
    news_txt = format_news_badge(get_latest_news_title(s["ticker"], s["name"]))
    return (
        f"<blockquote>"
        f"{tag} — <b>[{cat_label}] {s['name']}</b> ({s['score']}/100 | {setup})\n"
        f"📍 Entry: <b>{fmt_fn(s['price'])}</b> | 🛡️ SL: <b>{fmt_fn(s['sl'])}</b>\n"
        f"🎯 T1: {fmt_fn(s['t1'])} | T2: {fmt_fn(s['t2'])} | T3: {fmt_fn(s['t3'])}\n"
        f"🚀 T4: {fmt_fn(s['t4'])} | 🏆 T5: {fmt_fn(s['t5'])}{news_txt}"
        f"</blockquote>"
    )

# ==============================================================================
# 9. UNIVERSAL POSITION TRACKER (COLOR-CODED T1 → T5 + CLOSE + SL)
# ==============================================================================
def ensure_t1_t5(prev):
    if "t4" in prev and "t5" in prev:
        return prev
    entry = prev["entry"]
    t3 = prev.get("t3", entry)
    step = (t3 - entry) / 3.0 if t3 != entry else 0.0
    if "t4" not in prev:
        prev["t4"] = entry + 4.0 * step
    if "t5" not in prev:
        prev["t5"] = entry + 5.0 * step
    return prev

def check_pos_updates(key, sym, price, fmt_fn, positions, new_side, r):
    updates, is_fresh = [], False
    now_ts = time.time()
    prev = positions.get(key)

    if prev and prev.get("side") in ("BUY", "SELL"):
        prev = ensure_t1_t5(prev)
        ps = prev["side"]
        call_time = prev.get("time", "earlier")
        reply_mid = prev.get("msg_id")
        entry = prev["entry"]
        sl = prev["sl"]
        pnl = calc_pnl_pct(ps, entry, price)

        def make_reply(icon, title, action):
            return {
                "reply_to": reply_mid,
                "text": (
                    f"<blockquote>"
                    f"{icon} <b>{title}: {sym}</b> ({pnl:+.2f}%)\n"
                    f"\"<b>{call_time}</b> no <b>{ps}</b> (Entry: <b>{fmt_fn(entry)}</b>) "
                    f"→ Have <b>{fmt_fn(price)}</b> | {action}\""
                    f"</blockquote>"
                )
            }

        is_buy = (ps == "BUY")
        sl_hit = (price <= sl) if is_buy else (price >= sl)
        t_vals = [prev[f"t{i}"] for i in range(1, 6)]
        t_hits = [prev.get(f"t{i}_hit", False) for i in range(1, 6)]

        def reached(tv):
            return (price >= tv) if is_buy else (price <= tv)

        if sl_hit:
            if any(t_hits[1:]):
                updates.append(make_reply("🛡️💙", "CLOSE (PROFIT LOCK)", "Profit lock sathe FULL CLOSE karo."))
            elif t_hits[0]:
                updates.append(make_reply("💠🔒", "CLOSE (COST-TO-COST)", "No-loss safe FULL CLOSE karo."))
            else:
                updates.append(make_reply("⛔💔", "CLOSE (SL HIT)", "SL hit — Position FULL CLOSE karo."))
            positions[key] = {
                "side": "FLAT",
                "cooldown_until": now_ts + (SL_COOLDOWN_SEC if not t_hits[0] else 0)
            }
        elif not t_hits[4] and reached(t_vals[4]):
            updates.append(make_reply("🏆💚", "CLOSE (T5 FULL PROFIT)", "Baki nu 15% Book kari 100% EXIT karo."))
            positions[key] = {"side": "FLAT"}
        elif not t_hits[3] and reached(t_vals[3]):
            prev["t1_hit"] = prev["t2_hit"] = prev["t3_hit"] = prev["t4_hit"] = True
            prev["sl"] = t_vals[2]
            positions[key] = prev
            updates.append(make_reply("🟧🚀", "T4 HIT (BOOK 15%)", f"15% Book karo | SL Lock at T3 ({fmt_fn(t_vals[2])})"))
        elif not t_hits[2] and reached(t_vals[2]):
            prev["t1_hit"] = prev["t2_hit"] = prev["t3_hit"] = True
            prev["sl"] = t_vals[1]
            positions[key] = prev
            updates.append(make_reply("🟧🔥", "T3 HIT (BOOK 20%)", f"20% Book karo | SL Lock at T2 ({fmt_fn(t_vals[1])})"))
        elif not t_hits[1] and reached(t_vals[1]):
            prev["t1_hit"] = prev["t2_hit"] = True
            prev["sl"] = t_vals[0]
            positions[key] = prev
            updates.append(make_reply("🟨✨", "T2 HIT (BOOK 25%)", f"25% Book karo | SL Lock at T1 ({fmt_fn(t_vals[0])})"))
        elif not t_hits[0] and reached(t_vals[0]):
            prev["t1_hit"] = True
            prev["sl"] = entry
            positions[key] = prev
            updates.append(make_reply("🟨✅", "T1 HIT (BOOK 25%)", f"25% Book karo | SL → Entry ({fmt_fn(entry)})"))

    cur = positions.get(key, {})
    in_cooldown = now_ts < cur.get("cooldown_until", 0)
    prev_side = cur.get("side", "FLAT")
    if not in_cooldown and new_side in ("BUY", "SELL") and prev_side == "FLAT":
        positions[key] = {
            "side": new_side, "entry": price, "sl": r["sl"],
            "t1": r["t1"], "t2": r["t2"], "t3": r["t3"], "t4": r["t4"], "t5": r["t5"],
            "t1_hit": False, "t2_hit": False, "t3_hit": False, "t4_hit": False, "t5_hit": False,
            "time": get_ist_now().strftime("%I:%M %p IST"),
            "msg_id": None
        }
        is_fresh = True
    return updates, is_fresh

def dispatch_reply_updates(updates, msg_log, permanent=False):
    if not updates:
        return
    combined = f"🔔⚡ <b>TRADE UPDATES ({len(updates)})</b>\n" + "\n".join(u["text"] for u in updates)
    reply_id = updates[0].get("reply_to") if len(updates) == 1 else None
    send_telegram(combined, msg_log=msg_log, permanent=permanent, reply_to_msg_id=reply_id)

# ==============================================================================
# 10. MAIN EXECUTION
# ==============================================================================
def main():
    NEWS_CACHE.clear()
    now_ist = get_ist_now()
    open_cats = get_open_categories(now_ist)
    positions = load_json(POSITIONS_FILE, {})
    msg_log = load_json(MSG_LOG_FILE, [])
    if not isinstance(msg_log, list):
        msg_log = []

    msg_log = cleanup_old_messages(msg_log)
    vix_val, dxy_val, usdinr_rate, fg_txt = get_macro_data()
    time_str = now_ist.strftime("%I:%M %p IST")

    all_tickers = list(MCX_COMMODITIES.values()) + list(CRYPTO_MARKETS.values())
    if "NSE" in open_cats: all_tickers += NSE_STOCKS
    if "INDIAN_INDICES" in open_cats: all_tickers += list(INDIAN_INDICES.values())
    if "INTL" in open_cats: all_tickers += list(INTL_MARKETS.values())

    data_map = batch_download(all_tickers, period="10d", interval="15m", retries=2)

    # MESSAGE 1: INDIAN MARKET (ONLY ₹ INR)
    ind_board, ind_updates, ind_cards, ind_fresh_keys = [], [], [], []
    if "NSE" in open_cats:
        for t in NSE_STOCKS:
            sym = t.replace(".NS", "")
            r = analyze_df(sym, t, data_map.get(t), min_score=70, atr_mult=2.0)
            if not r: continue
            ffn = lambda v: f"₹{v:,.2f}"
            key = f"IN_{sym}"
            up, fr = check_pos_updates(key, sym, r["price"], ffn, positions, r["side"], r)
            ind_updates.extend(up)
            if fr:
                ind_cards.append(build_signal_card(r, "NSE", ffn))
                ind_fresh_keys.append(key)

    if "INDIAN_INDICES" in open_cats:
        for sym, t in INDIAN_INDICES.items():
            r = analyze_df(sym, t, data_map.get(t), min_score=70, atr_mult=2.0)
            if not r: continue
            ffn = lambda v: f"₹{v:,.2f}"
            key = f"IN_{sym}"
            up, fr = check_pos_updates(key, sym, r["price"], ffn, positions, r["side"], r)
            ind_updates.extend(up)
            if fr:
                ind_cards.append(build_signal_card(r, "INDEX", ffn))
                ind_fresh_keys.append(key)

    if "MCX" in open_cats:
        for sym, t in MCX_COMMODITIES.items():
            r = analyze_df(sym, t, data_map.get(t), min_score=70, atr_mult=2.2)
            if not r: continue
            ffn = lambda v, nm=sym: fmt_inr_only(nm, v, usdinr_rate)
            key = f"IN_MCX_{sym}"
            up, fr = check_pos_updates(key, f"MCX {sym}", r["price"], ffn, positions, r["side"], r)
            ind_board.append(format_board_box(sym, r, ffn, positions.get(key)))
            ind_updates.extend(up)
            if fr:
                ind_cards.append(build_signal_card(r, "MCX", ffn))
                ind_fresh_keys.append(key)

    ind_msg = [
        f"🇮🇳 <b>INDIAN MARKET (₹)</b> • {time_str}",
        f"📊 VIX: <b>{vix_val}</b> | 💵 USD/INR: <b>₹{usdinr_rate:.2f}</b>"
    ]
    if ind_board:
        ind_msg.append("\n<b>MCX LIVE (₹)</b>\n" + "\n".join(ind_board))
    if ind_cards:
        ind_msg.append("\n<b>✨ FRESH SIGNALS</b>\n" + "\n".join(ind_cards[:6]))
    ind_mid = send_telegram("\n".join(ind_msg), msg_log=msg_log, permanent=False)
    for fk in ind_fresh_keys[:6]:
        if fk in positions:
            positions[fk]["msg_id"] = ind_mid
    dispatch_reply_updates(ind_updates, msg_log, permanent=False)

    time.sleep(1.0)

    # MESSAGE 2: GLOBAL & CRYPTO ($)
    intl_board, intl_updates, intl_cards, intl_fresh_keys = [], [], [], []
    if "MCX" in open_cats:
        for sym, t in MCX_COMMODITIES.items():
            r = analyze_df(sym, t, data_map.get(t), min_score=70, atr_mult=2.2)
            if not r: continue
            ffn = lambda v, s=sym: fmt_global(s, v)
            key = f"GL_COM_{sym}"
            up, fr = check_pos_updates(key, f"COMEX {sym}", r["price"], ffn, positions, r["side"], r)
            intl_board.append(format_board_box(sym, r, ffn, positions.get(key)))
            intl_updates.extend(up)
            if fr:
                intl_cards.append(build_signal_card(r, "GLOBAL", ffn))
                intl_fresh_keys.append(key)

    if "INTL" in open_cats:
        for sym, t in INTL_MARKETS.items():
            r = analyze_df(sym, t, data_map.get(t), min_score=70, atr_mult=2.0)
            if not r: continue
            ffn = lambda v, s=sym: fmt_global(s, v)
            key = f"GL_FX_{sym}"
            up, fr = check_pos_updates(key, sym, r["price"], ffn, positions, r["side"], r)
            intl_updates.extend(up)
            if fr:
                intl_cards.append(build_signal_card(r, "INTL", ffn))
                intl_fresh_keys.append(key)

    if "CRYPTO" in open_cats:
        for sym, t in CRYPTO_MARKETS.items():
            r = analyze_df(sym, t, data_map.get(t), min_score=70, atr_mult=2.5)
            if not r: continue
            ffn = lambda v, s=sym: fmt_global(s, v)
            key = f"GL_CR_{sym}"
            up, fr = check_pos_updates(key, sym, r["price"], ffn, positions, r["side"], r)
            intl_board.append(format_board_box(sym.split("-")[0], r, ffn, positions.get(key)))
            intl_updates.extend(up)
            if fr:
                intl_cards.append(build_signal_card(r, "CRYPTO", ffn))
                intl_fresh_keys.append(key)

    intl_msg = [
        f"🌐 <b>GLOBAL & CRYPTO ($)</b> • {time_str}",
        f"💲 DXY: <b>{dxy_val}</b> | 🧭 Crypto F&G: <b>{fg_txt}</b>"
    ]
    if intl_board:
        intl_msg.append("\n<b>COMMODITIES & CRYPTO</b>\n" + "\n".join(intl_board))
    if intl_cards:
        intl_msg.append("\n<b>✨ FRESH SIGNALS</b>\n" + "\n".join(intl_cards[:6]))
    intl_mid = send_telegram("\n".join(intl_msg), msg_log=msg_log, permanent=False)
    for fk in intl_fresh_keys[:6]:
        if fk in positions:
            positions[fk]["msg_id"] = intl_mid
    dispatch_reply_updates(intl_updates, msg_log, permanent=False)

    # MESSAGE 3: LONG-TERM GOLD LIST (1D • PERMANENT)
    today_key = now_ist.strftime("%Y-%m-%d")
    if "NSE" in open_cats and positions.get("_LT_LAST_DATE") != today_key:
        gold_map = batch_download(LONG_TERM_GOLD, period="6mo", interval="1d", retries=2)
        lt_updates, lt_cards, lt_fresh_keys, lt_board = [], [], [], []
        for gt in LONG_TERM_GOLD:
            sym = gt.replace(".NS", "")
            r = analyze_df(sym, gt, gold_map.get(gt), min_score=65, atr_mult=2.5)
            if not r: continue
            ffn = lambda v: f"₹{v:,.2f}"
            key = f"LT_{sym}"
            up, fr = check_pos_updates(key, f"LT {sym}", r["price"], ffn, positions, r["side"], r)
            lt_board.append(format_board_box(sym, r, ffn, positions.get(key)))
            lt_updates.extend(up)
            if fr:
                lt_cards.append(build_signal_card(r, "LONG-TERM 1D", ffn))
                lt_fresh_keys.append(key)

        if lt_board:
            lt_msg = [
                f"👑💎 <b>LONG-TERM GOLD LIST (1D • ₹)</b> • {now_ist.strftime('%d %b %Y')}",
                "\n".join(lt_board)
            ]
            if lt_cards:
                lt_msg.append("\n<b>💎 FRESH LONG-TERM SIGNALS</b>\n" + "\n".join(lt_cards))
            lt_mid = send_telegram("\n".join(lt_msg), msg_log=msg_log, permanent=True)
            for fk in lt_fresh_keys:
                if fk in positions:
                    positions[fk]["msg_id"] = lt_mid
            dispatch_reply_updates(lt_updates, msg_log, permanent=True)
            positions["_LT_LAST_DATE"] = today_key

    save_json(POSITIONS_FILE, positions)
    save_json(MSG_LOG_FILE, msg_log)

if __name__ == "__main__":
    main()
