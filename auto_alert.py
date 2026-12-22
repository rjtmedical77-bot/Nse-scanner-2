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
# 1. CONFIGURATION & TIMING
# ==============================================================================
TG_TOKEN = (os.getenv("TG_TOKEN") or os.getenv("TELEGRAM_TOKEN") or "").strip()
TG_CHAT_ID = (os.getenv("TG_CHAT_ID") or os.getenv("TELEGRAM_CHAT_ID") or "").strip()
POSITIONS_FILE = "positions.json"
MSG_LOG_FILE = "message_log.json"
IST = timezone(timedelta(hours=5, minutes=30))

AUTO_DELETE_HOURS = 46
SL_COOLDOWN_SEC = 1800          # 30 min cooldown after SL / T5 hit
GLOBAL_INTERVAL_SEC = 600       # 10 min normal board gap for GLOBAL & CRYPTO ($)
LOOP_CYCLES = 2                 # Run 2 fast cycles per 5-min GitHub workflow (~2.5 min each)
LOOP_SLEEP_SEC = 150            # 2.5 min gap between Indian/MCX cycles
NSE_BAN_URL = "https://nsearchives.nseindia.com/content/fo/fo_secban.csv"

WEB_HTTP = requests.Session()
WEB_HTTP.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
NEWS_CACHE = {}

# ==============================================================================
# 2. UNIVERSAL WATCHLISTS
# ==============================================================================
NSE_STOCKS = [
    "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS", "INFY.NS",
    "SBIN.NS", "BHARTIARTL.NS", "ITC.NS", "LT.NS", "KOTAKBANK.NS",
    "AXISBANK.NS", "TATAMOTORS.NS", "TATASTEEL.NS", "SUNPHARMA.NS",
    "DRREDDY.NS", "TITAN.NS", "TRENT.NS", "ZOMATO.NS", "BEL.NS",
    "HAL.NS", "DATAPATTNS.NS", "ADANIENT.NS", "ADANIPORTS.NS",
    "LTF.NS", "SAIL.NS",
]

INDIAN_INDICES = {
    "NIFTY": "^NSEI",
    "BANKNIFTY": "^NSEBANK",
    "SENSEX": "^BSESN",
}

COMMODITIES = {
    "GOLD": "GC=F",
    "SILVER": "SI=F",
    "CRUDEOIL": "CL=F",
    "NATGAS": "NG=F",
    "COPPER": "HG=F",
}

CRYPTO_MARKETS = {
    "BTC": "BTC-USD",
    "ETH": "ETH-USD",
    "BNB": "BNB-USD",
    "SOL": "SOL-USD",
}

NEWS_QUERY_MAP = {
    "GOLD": "gold price XAUUSD OR COMEX OR MCX",
    "SILVER": "silver price XAGUSD OR COMEX OR MCX",
    "CRUDEOIL": "crude oil price WTI OR Brent",
    "NATGAS": "natural gas price futures",
    "COPPER": "copper price futures LME OR COMEX",
    "BTC": "bitcoin BTC price crypto",
    "ETH": "ethereum ETH price crypto",
    "BNB": "binance coin BNB crypto",
    "SOL": "solana SOL crypto",
    "DXY": "US dollar index DXY",
}

IMPACT_WORDS = (
    "fed", "rbi", "rate", "cut", "hike", "inflation", "cpi", "gdp", "war",
    "crash", "surge", "rally", "ban", "sec", "etf", "earnings", "profit",
    "loss", "tariff", "opec", "sanction", "hack", "record", "billion", "trillion",
)


# ==============================================================================
# 3. LIVE NSE F&O BAN LIST
# ==============================================================================
def get_nse_fo_ban_set():
    banned = set()
    try:
        r = WEB_HTTP.get(NSE_BAN_URL, timeout=8)
        if r.status_code == 200:
            lines = [ln.strip() for ln in r.text.splitlines() if ln.strip()]
            for ln in lines[1:]:
                parts = ln.split(",")
                if len(parts) >= 2:
                    sym = parts[1].strip().upper()
                    if sym and sym.isalpha():
                        banned.add(sym)
    except Exception as e:
        print(f"[F&O BAN ERROR] {e}", flush=True)
    return banned


# ==============================================================================
# 4. IST MARKET HOURS
# ==============================================================================
def get_ist_now():
    return datetime.now(IST)


def get_open_categories(now_ist=None):
    if now_ist is None:
        now_ist = get_ist_now()
    weekday = now_ist.weekday()
    hhmm = now_ist.hour * 100 + now_ist.minute

    open_cats = []
    if weekday < 5 and 900 <= hhmm <= 1545:
        open_cats.extend(["NSE", "INDIAN_INDICES"])
    if weekday < 5 and 900 <= hhmm <= 2355:
        open_cats.append("MCX")
    if weekday < 5:
        open_cats.append("INTL")
    open_cats.append("CRYPTO")
    return open_cats


# ==============================================================================
# 5. BATCH DOWNLOADER & FORMATTERS
# ==============================================================================
def batch_download(tickers, period="10d", interval="15m", retries=2, chunk_size=15):
    tickers = list(dict.fromkeys(tickers))
    if not tickers:
        return {}
    result = {}

    for i in range(0, len(tickers), chunk_size):
        chunk = tickers[i:i + chunk_size]
        for attempt in range(retries):
            try:
                raw = yf.download(
                    tickers=chunk,
                    period=period,
                    interval=interval,
                    group_by="ticker",
                    threads=False,
                    progress=False,
                    auto_adjust=True,
                )
                if raw is None or raw.empty:
                    time.sleep(1.5 * (attempt + 1))
                    continue

                if len(chunk) == 1:
                    df = raw.dropna()
                    if not df.empty:
                        result[chunk[0]] = df
                else:
                    lvl0 = raw.columns.get_level_values(0)
                    for t in chunk:
                        try:
                            if t in lvl0:
                                df = raw[t].dropna()
                                if not df.empty:
                                    result[t] = df
                        except Exception:
                            continue
                break
            except Exception as e:
                print(f"[YF CHUNK ERROR] {e}", flush=True)
                time.sleep(2.0 * (attempt + 1))
        time.sleep(0.3)
    return result


def fmt_inr(val):
    return f"₹{val:,.2f}"


def fmt_mcx_inr(name, usd_val, usdinr_rate):
    nm = (name or "").upper().strip()
    if nm == "GOLD":
        return f"₹{(usd_val * (usdinr_rate / 31.1035) * 10.0):,.0f}"
    if nm == "SILVER":
        return f"₹{(usd_val * 32.1507 * usdinr_rate):,.0f}"
    if nm == "CRUDEOIL":
        return f"₹{(usd_val * usdinr_rate):,.0f}"
    if nm == "NATGAS":
        return f"₹{(usd_val * usdinr_rate):,.2f}"
    if nm == "COPPER":
        return f"₹{(usd_val * (usdinr_rate / 0.4535)):,.2f}"
    return f"₹{usd_val:,.2f}"


def fmt_global(sym, val):
    if sym in ("EURUSD", "GBPUSD"):
        return f"{val:,.4f}"
    if sym in ("USDJPY", "DXY"):
        return f"{val:,.2f}"
    return f"${val:,.2f}"


# ==============================================================================
# 6. JSON, TELEGRAM & CLEANUP
# ==============================================================================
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
    except Exception as e:
        print(f"[SAVE JSON ERROR] {path}: {e}", flush=True)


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
        print(text, flush=True)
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
            "disable_web_page_preview": True,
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
                time.sleep(1.2)
    return last_mid


# ==============================================================================
# 7. LIVE MACRO & RELEVANT NEWS ENGINE
# ==============================================================================
def get_macro_data():
    vix_val, dxy_val, usdinr_rate, fg_txt = "-", "-", 85.00, "-"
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
    if display_name in NEWS_CACHE:
        return NEWS_CACHE[display_name]
    found = ""
    try:
        q_name = NEWS_QUERY_MAP.get(display_name.upper(), display_name or ticker.replace(".NS", ""))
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
                    found = title[:90] + ("..." if len(title) > 90 else "")
    except Exception:
        pass
    NEWS_CACHE[display_name] = found
    return found


# ==============================================================================
# 8. TECHNICAL ENGINE (ANTI-STOP-HUNT SL + T1–T5 LADDER)
# ==============================================================================
def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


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
    if len(df) < lb + 3:
        return None
    ph, pl = df["High"].iloc[-(lb + 1):-1].max(), df["Low"].iloc[-(lb + 1):-1].min()
    last = df.iloc[-1]
    if last["Low"] < pl and last["Close"] > pl:
        return "BULL_SWEEP"
    if last["High"] > ph and last["Close"] < ph:
        return "BEAR_SWEEP"
    return None


def analyze_df(name, ticker, df, min_score=70, atr_mult=2.0):
    try:
        if df is None or len(df) < 60:
            return None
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
        if 52 <= cur_rsi <= 74:
            bull += 15
        elif 26 <= cur_rsi <= 48:
            bear += 15
        if cur_adx >= 20:
            if ce9 > ce21:
                bull += 10
            else:
                bear += 10
        if vol_ratio >= 1.25:
            if price >= float(df["Open"].iloc[-1]):
                bull += 10
            else:
                bear += 10
        if sweep == "BULL_SWEEP":
            bull += 15
        elif sweep == "BEAR_SWEEP":
            bear += 15
        if roc_10 > 1.0:
            bull += 5
        elif roc_10 < -1.0:
            bear += 5

        side, score = None, max(bull, bear)
        if bull >= min_score and bull > bear + 12:
            side, score = "BUY", min(100, bull)
        elif bear >= min_score and bear > bull + 12:
            side, score = "SELL", min(100, bear)

        tags = []
        if sqz:
            tags.append("SQZ")
        if sweep:
            tags.append("SWEEP")
        if abs(roc_10) >= 1.5:
            tags.append("MOMENTUM")
        if not tags:
            tags.append("TREND")

        swing_low = float(df["Low"].iloc[-8:].min())
        swing_high = float(df["High"].iloc[-8:].max())
        if side == "BUY":
            sl = min(price - atr_mult * cur_atr, swing_low - 0.5 * cur_atr)
            risk = max(price - sl, 0.8 * cur_atr)
            t1, t2, t3, t4, t5 = (
                price + 0.8 * risk, price + 1.4 * risk, price + 2.0 * risk,
                price + 2.8 * risk, price + 3.8 * risk,
            )
        elif side == "SELL":
            sl = max(price + atr_mult * cur_atr, swing_high + 0.5 * cur_atr)
            risk = max(sl - price, 0.8 * cur_atr)
            t1, t2, t3, t4, t5 = (
                price - 0.8 * risk, price - 1.4 * risk, price - 2.0 * risk,
                price - 2.8 * risk, price - 3.8 * risk,
            )
        else:
            sl = t1 = t2 = t3 = t4 = t5 = 0.0

        return {
            "name": name, "ticker": ticker, "price": price, "side": side,
            "score": score, "tags": tags, "rsi": cur_rsi, "adx": cur_adx,
            "sl": sl, "t1": t1, "t2": t2, "t3": t3, "t4": t4, "t5": t5,
        }
    except Exception:
        return None


# ==============================================================================
# 9. CARDS & GROUPED POSITION TRACKER (BOOK 25% -> HALF -> TRAIL -> FULL)
# ==============================================================================
def get_pro_tag(side, score):
    if side == "BUY":
        return "🟩🚀 <b>SUPER BUY</b>" if score >= 85 else "🟢📈 <b>BUY</b>"
    if side == "SELL":
        return "🟥⚡ <b>SUPER SELL</b>" if score >= 85 else "🔴📉 <b>SELL</b>"
    return "⬜⏸️ <b>AVOID</b>"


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


def format_board_box(sym, r, ffn, pos=None, is_banned=False):
    ban_badge = " ⚠️ <b>F&O BAN</b>" if is_banned else ""
    news_txt = format_news_badge(get_latest_news_title(r["ticker"], sym))
    if pos and pos.get("side") in ("BUY", "SELL"):
        ps, entry = pos["side"], pos["entry"]
        pnl = calc_pnl_pct(ps, entry, r["price"])
        hold_badge = "🟦⏳" if ps == "BUY" else "🟪⏳"
        pnl_icon = "💚" if pnl >= 0 else "🧡"
        nxt = next_target_info(pos, ffn)
        done_lvl = max([i for i in range(1, 6) if pos.get(f"t{i}_hit", False)], default=0)
        lvl_txt = f" | ⭐ T{done_lvl} Done" if done_lvl > 0 else ""
        return (
            f"<blockquote>"
            f"{hold_badge} <b>{sym} — HOLD {ps}</b>{ban_badge} ({pnl_icon} {pnl:+.2f}%{lvl_txt})\n"
            f"📍 Entry: {ffn(entry)} → Now: <b>{ffn(r['price'])}</b>\n"
            f"🛡️ SL: {ffn(pos['sl'])} | 🎯 Next {nxt}{news_txt}"
            f"</blockquote>"
        )
    tag = get_pro_tag(r["side"], r["score"])
    return f"<blockquote>{tag} • <b>{sym}</b>{ban_badge} {ffn(r['price'])} ({r['score']}/100){news_txt}</blockquote>"


def build_signal_card(s, cat_label, fmt_fn, is_banned=False):
    tag = get_pro_tag(s["side"], s["score"])
    ban_badge = " | ⚠️ <b>F&O BAN</b>" if is_banned else ""
    setup = " • ".join(s["tags"])
    news_txt = format_news_badge(get_latest_news_title(s["ticker"], s["name"]))
    return (
        f"<blockquote>"
        f"{tag} — <b>[{cat_label}] {s['name']}</b> ({s['score']}/100 | {setup}){ban_badge}\n"
        f"📍 Entry: <b>{fmt_fn(s['price'])}</b> | 🛡️ SL: <b>{fmt_fn(s['sl'])}</b>\n"
        f"🎯 T1: {fmt_fn(s['t1'])} | T2: {fmt_fn(s['t2'])} | T3: {fmt_fn(s['t3'])}\n"
        f"🚀 T4: {fmt_fn(s['t4'])} | 🏆 T5: {fmt_fn(s['t5'])}{news_txt}"
        f"</blockquote>"
    )


def ensure_t1_t5(prev):
    if "t4" in prev and "t5" in prev:
        return prev
    entry = prev["entry"]
    t3 = prev.get("t3", entry)
    step = (t3 - entry) / 3.0 if t3 != entry else 0.0
    prev.setdefault("t4", entry + 4.0 * step)
    prev.setdefault("t5", entry + 5.0 * step)
    return prev


def process_symbol_grouped(key, res, cat_label, fmt_fn, positions, ban_set, time_str, updates_list, fresh_list, is_nse=False):
    now_ts = time.time()
    price = res["price"]
    prev = positions.get(key, {})
    is_banned = is_nse and (res["name"].upper() in ban_set)

    if prev.get("side") in ("BUY", "SELL"):
        prev = ensure_t1_t5(prev)
        side = prev["side"]
        entry = prev["entry"]
        sl = prev["sl"]
        pnl = calc_pnl_pct(side, entry, price)

        sl_hit = (side == "BUY" and price <= sl) or (side == "SELL" and price >= sl)
        if sl_hit:
            updates_list.append(
                f"<blockquote>"
                f"🟥🛑 <b>SL HIT (EXIT {side}): {res['name']} ({pnl:+.2f}%)</b>\n"
                f'"{time_str} no {side} (Entry: {fmt_fn(entry)}) → Have {fmt_fn(price)} | Exit karo | Cooldown: 30 min"'
                f"</blockquote>"
            )
            positions[key] = {"cooldown_until": now_ts + SL_COOLDOWN_SEC}
            return

        for idx in range(1, 6):
            if not prev.get(f"t{idx}_hit", False):
                tv = prev.get(f"t{idx}", 0.0)
                hit = (side == "BUY" and price >= tv) or (side == "SELL" and price <= tv)
                if hit:
                    prev[f"t{idx}_hit"] = True
                    new_sl = entry if idx == 1 else prev.get(f"t{idx - 1}", entry)
                    prev["sl"] = new_sl

                    if idx == 1:
                        book_label = "BOOK 25%"
                    elif idx == 2:
                        book_label = "BOOK HALF (50%)"
                    elif idx < 5:
                        book_label = "TRAIL SL"
                    else:
                        book_label = "BOOK FULL (100%)"

                    updates_list.append(
                        f"<blockquote>"
                        f"🟨✅ <b>T{idx} HIT ({book_label}): {res['name']} ({pnl:+.2f}%)</b>\n"
                        f'"{time_str} no {side} (Entry: {fmt_fn(entry)}) → Have {fmt_fn(price)} | {book_label} | SL → {fmt_fn(new_sl)}"'
                        f"</blockquote>"
                    )
                    if idx == 5:
                        positions[key] = {"cooldown_until": now_ts + SL_COOLDOWN_SEC}
                    else:
                        positions[key] = prev
                    return
        positions[key] = prev
        return

    if prev.get("cooldown_until", 0) > now_ts:
        return

    if res["side"] in ("BUY", "SELL"):
        fresh_list.append(build_signal_card(res, cat_label, fmt_fn, is_banned=is_banned))
        positions[key] = {
            "side": res["side"],
            "entry": price,
            "sl": res["sl"],
            "t1": res["t1"], "t2": res["t2"], "t3": res["t3"], "t4": res["t4"], "t5": res["t5"],
            "ts": now_ts,
        }


# ==============================================================================
# 10. SINGLE SCAN CYCLE
# ==============================================================================
def run_one_cycle(positions, msg_log, ban_set, cycle_num):
    now_ist = get_ist_now()
    time_str = now_ist.strftime("%I:%M %p IST")
    open_cats = get_open_categories(now_ist)
    vix_val, dxy_val, usdinr_rate, fg_txt = get_macro_data()

    print(f"[CYCLE {cycle_num}] {time_str} | Open={open_cats} | Ban={len(ban_set)}", flush=True)

    # 1. INDIAN MARKET (₹) — 09:00 AM to 03:45 PM IST (~2.5 min cadence)
    if "INDIAN_INDICES" in open_cats or "NSE" in open_cats:
        ind_updates, ind_fresh = [], []
        if "INDIAN_INDICES" in open_cats:
            idx_data = batch_download(list(INDIAN_INDICES.values()), period="10d", interval="15m")
            for sym, tk in INDIAN_INDICES.items():
                res = analyze_df(sym, tk, idx_data.get(tk))
                if res:
                    process_symbol_grouped(f"IDX:{sym}", res, "INDEX", fmt_inr, positions, ban_set, time_str, ind_updates, ind_fresh, False)

        if "NSE" in open_cats:
            nse_data = batch_download(NSE_STOCKS, period="10d", interval="15m", chunk_size=12)
            for tk in NSE_STOCKS:
                sym = tk.replace(".NS", "")
                res = analyze_df(sym, tk, nse_data.get(tk))
                if res:
                    process_symbol_grouped(f"NSE:{sym}", res, "NSE STOCKS", fmt_inr, positions, ban_set, time_str, ind_updates, ind_fresh, True)

        ind_hdr = f"🇮🇳 <b>INDIAN MARKET (₹) • {time_str}</b>\n📊 VIX: <b>{vix_val}</b> | 💵 USD/INR: <b>₹{usdinr_rate:.2f}</b>"
        send_telegram(ind_hdr, msg_log=msg_log)
        if ind_updates:
            send_telegram(f"🔔⚡ <b>TRADE UPDATES ({len(ind_updates)})</b>\n" + "\n".join(ind_updates), msg_log=msg_log)
        if ind_fresh:
            send_telegram("✨ <b>FRESH SIGNALS</b>\n" + "\n".join(ind_fresh), msg_log=msg_log)

    # 2. MCX LIVE (₹) BOARD — 09:00 AM to 11:55 PM IST (~2.5 min cadence)
    if "MCX" in open_cats:
        mcx_data = batch_download(list(COMMODITIES.values()), period="10d", interval="15m")
        mcx_lines = [f"<b>📊 MCX LIVE (₹) • {time_str}</b> | VIX: {vix_val} | USD/INR: ₹{usdinr_rate:.2f}"]
        mcx_updates, mcx_fresh = [], []
        for sym, tk in COMMODITIES.items():
            res = analyze_df(sym, tk, mcx_data.get(tk))
            if not res:
                continue
            key = f"MCX:{sym}"
            ffn = lambda v, s=sym: fmt_mcx_inr(s, v, usdinr_rate)
            process_symbol_grouped(key, res, "MCX", ffn, positions, ban_set, time_str, mcx_updates, mcx_fresh, False)
            mcx_lines.append(format_board_box(sym, res, ffn, pos=positions.get(key), is_banned=False))
        if len(mcx_lines) > 1:
            send_telegram("\n".join(mcx_lines), msg_log=msg_log)
        if mcx_updates:
            send_telegram(f"🔔⚡ <b>MCX UPDATES ({len(mcx_updates)})</b>\n" + "\n".join(mcx_updates), msg_log=msg_log)
        if mcx_fresh:
            send_telegram("✨ <b>MCX FRESH SIGNALS</b>\n" + "\n".join(mcx_fresh), msg_log=msg_log)

    # 3. GLOBAL & CRYPTO ($) — Normal board every 10 min; Full Trend / Updates INSTANTLY
    now_ts = time.time()
    last_global = positions.get("_meta_last_global", 0)
    send_full_board = (now_ts - last_global) >= GLOBAL_INTERVAL_SEC

    all_global = {**COMMODITIES, **CRYPTO_MARKETS}
    g_data = batch_download(list(all_global.values()), period="10d", interval="15m", chunk_size=10)

    g_lines = [
        f"🌐 <b>GLOBAL & CRYPTO ($) • {time_str}</b>",
        f"💲 DXY: <b>{dxy_val}</b> | 🧭 Crypto F&G: <b>{fg_txt}</b>",
        "",
        "<b>COMMODITIES & CRYPTO</b>",
    ]
    g_updates, g_fresh = [], []
    super_trend_detected = False

    for sym, tk in all_global.items():
        res = analyze_df(sym, tk, g_data.get(tk))
        if not res:
            continue
        cat = "CRYPTO" if sym in CRYPTO_MARKETS else "GLOBAL"
        key = f"{cat}:{sym}"
        ffn = lambda v, s=sym: fmt_global(s, v)

        process_symbol_grouped(key, res, cat, ffn, positions, ban_set, time_str, g_updates, g_fresh, False)
        g_lines.append(format_board_box(sym, res, ffn, pos=positions.get(key), is_banned=False))

        if res["side"] in ("BUY", "SELL") and res["score"] >= 85:
            super_trend_detected = True

    if (send_full_board or g_updates or g_fresh or super_trend_detected) and len(g_lines) > 4:
        tag_hdr = "🚀 <b>FULL TREND ALERT • </b>" if (not send_full_board and (g_fresh or super_trend_detected)) else ""
        send_telegram(tag_hdr + "\n".join(g_lines), msg_log=msg_log)
        positions["_meta_last_global"] = now_ts

    if g_updates:
        send_telegram(f"🔔⚡ <b>GLOBAL UPDATES ({len(g_updates)})</b>\n" + "\n".join(g_updates), msg_log=msg_log)
    if g_fresh:
        send_telegram("✨ <b>FRESH SIGNALS</b>\n" + "\n".join(g_fresh), msg_log=msg_log)


def main():
    positions = load_json(POSITIONS_FILE, {})
    msg_log = cleanup_old_messages(load_json(MSG_LOG_FILE, []))
    ban_set = get_nse_fo_ban_set()

    for c in range(1, LOOP_CYCLES + 1):
        run_one_cycle(positions, msg_log, ban_set, c)
        save_json(POSITIONS_FILE, positions)
        save_json(MSG_LOG_FILE, msg_log)
        if c < LOOP_CYCLES:
            time.sleep(LOOP_SLEEP_SEC)

    print(f"[SCAN DONE] Positions={len(positions)} | Msgs={len(msg_log)}", flush=True)


if __name__ == "__main__":
    main()
