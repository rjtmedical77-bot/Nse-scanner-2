import os
import json
import time
import warnings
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

# HTTP Session ONLY for Telegram & Fear/Greed API (DO NOT pass to yfinance!)
WEB_HTTP = requests.Session()
WEB_HTTP.headers.update({"User-Agent": "Mozilla/5.0"})

DIVIDER = "┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈"

# ==============================================================================
# 2. WATCHLISTS (SEPARATED: INDIAN ₹ vs GLOBAL $)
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
    "XAUUSD": "GC=F",
    "XAGUSD": "SI=F",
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
# 4. BATCH DOWNLOADER (AVOIDS 429 RATE LIMITS)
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
# 5. PRO SIGNAL TAGS & CLEAN AI NOTE
# ==============================================================================
def get_pro_tag(side, score):
    if side == "BUY":
        return "🟢 <b>SUPER BUY</b>" if score >= 85 else "🟢 <b>BUY</b>"
    if side == "SELL":
        return "🔴 <b>SUPER SELL</b>" if score >= 85 else "🔴 <b>SELL</b>"
    return "⚪ <b>AVOID</b>"

def get_setup_note(side, rsi_val):
    if not side:
        return "Sideways / Low edge — Avoid entry."
    if side == "BUY":
        if rsi_val >= 72:
            return "Strong momentum, extended move — book 50% at T1."
        return "Bullish alignment — book 50% at T1, trail SL to Entry."
    if rsi_val <= 28:
        return "Strong drop, oversold move — book 50% at T1."
    return "Bearish alignment — book 50% at T1, trail SL to Entry."

# ==============================================================================
# 6. TELEGRAM + AUTO-DELETE ENGINE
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

def send_telegram(text, msg_log=None, permanent=False):
    if not TG_TOKEN or not TG_CHAT_ID:
        print(text)
        return False
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    max_len = 3900
    chunks = [text[i:i + max_len] for i in range(0, len(text), max_len)]
    for ch in chunks:
        for _ in range(3):
            try:
                r = WEB_HTTP.post(
                    url,
                    json={"chat_id": TG_CHAT_ID, "text": ch, "parse_mode": "HTML", "disable_web_page_preview": True},
                    timeout=15
                )
                if r.status_code == 200:
                    if msg_log is not None:
                        mid = r.json().get("result", {}).get("message_id")
                        if mid:
                            msg_log.append({"id": mid, "ts": time.time(), "permanent": permanent})
                    break
            except Exception:
                time.sleep(1.5)
    return True

# ==============================================================================
# 7. LIVE MACRO & NEWS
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

def get_latest_news_title(ticker):
    try:
        news = yf.Ticker(ticker).news
        if news and isinstance(news, list):
            item = news[0]
            title = item.get("title") or (item.get("content", {}) or {}).get("title")
            if title:
                return title[:90] + ("..." if len(title) > 90 else "")
    except Exception:
        pass
    return ""

# ==============================================================================
# 8. TECHNICAL ENGINE (RUNS IN BACKGROUND — HIDDEN FROM MESSAGE)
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

def analyze_df(name, ticker, df, min_score=60):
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
        if bull >= min_score and bull > bear + 10: side, score = "BUY", min(100, bull)
        elif bear >= min_score and bear > bull + 10: side, score = "SELL", min(100, bear)

        tags = []
        if sqz: tags.append("SQZ")
        if sweep: tags.append("SWEEP")
        if abs(roc_10) >= 1.5: tags.append("MOMENTUM")

        if side == "BUY":
            sl, t1, t2, t3 = price - 1.5 * cur_atr, price + 1.2 * cur_atr, price + 2.4 * cur_atr, price + 3.6 * cur_atr
        elif side == "SELL":
            sl, t1, t2, t3 = price + 1.5 * cur_atr, price - 1.2 * cur_atr, price - 2.4 * cur_atr, price - 3.6 * cur_atr
        else:
            sl = t1 = t2 = t3 = 0.0

        return {
            "name": name, "ticker": ticker, "price": price, "side": side,
            "score": score, "tags": tags, "rsi": cur_rsi, "adx": cur_adx,
            "vol_ratio": vol_ratio, "sl": sl, "t1": t1, "t2": t2, "t3": t3
        }
    except Exception:
        return None

def build_signal_card(s, cat_label, fmt_fn):
    tag = get_pro_tag(s["side"], s["score"])
    setup = " • ".join(s["tags"]) if s["tags"] else "TREND"
    note = get_setup_note(s["side"], s["rsi"])
    news_line = get_latest_news_title(s["ticker"])
    news_txt = f"\n📰 {news_line}" if news_line else ""
    return (
        f"<blockquote>"
        f"{tag} — <b>[{cat_label}] {s['name']}</b> ({s['score']}/100 | {setup})\n"
        f"📍 Entry: <b>{fmt_fn(s['price'])}</b> | 🛡️ SL: <b>{fmt_fn(s['sl'])}</b>\n"
        f"🎯 T1: {fmt_fn(s['t1'])} | T2: {fmt_fn(s['t2'])} | T3: {fmt_fn(s['t3'])}\n"
        f"💡 {note}{news_txt}"
        f"</blockquote>"
    )

def format_board_line(sym, r, ffn):
    tag = get_pro_tag(r["side"], r["score"])
    if r["side"] in ("BUY", "SELL"):
        return f"<b>{sym}</b>  {ffn(r['price'])} → {tag} ({r['score']}/100)\n🛡️ SL: {ffn(r['sl'])} | 🎯 T1: {ffn(r['t1'])}"
    return f"<b>{sym}</b>  {ffn(r['price'])} → {tag} ({r['score']}/100)"

def check_pos_updates(key, sym, price, fmt_fn, positions, new_side, r):
    updates, is_fresh = [], False
    prev = positions.get(key)
    if prev and prev.get("side") in ("BUY", "SELL"):
        ps, entry, sl, t1, t3, t1_hit = prev["side"], prev["entry"], prev["sl"], prev["t1"], prev["t3"], prev.get("t1_hit", False)
        if ps == "BUY":
            if price <= sl:
                updates.append(f"🛑 <b>CLOSE ({'TRAIL SL' if t1_hit else 'SL HIT'}): {sym}</b> → {fmt_fn(price)}")
                positions[key] = {"side": "FLAT"}
            elif price >= t3:
                updates.append(f"🏆 <b>CLOSE (T3 FULL HIT): {sym}</b> → {fmt_fn(price)}")
                positions[key] = {"side": "FLAT"}
            elif not t1_hit and price >= t1:
                prev["t1_hit"], prev["sl"] = True, entry
                positions[key] = prev
                updates.append(f"✅ <b>BOOK 50% (T1 HIT): {sym}</b> → {fmt_fn(price)} | SL → Entry")
        else:
            if price >= sl:
                updates.append(f"🛑 <b>CLOSE ({'TRAIL SL' if t1_hit else 'SL HIT'}): {sym}</b> → {fmt_fn(price)}")
                positions[key] = {"side": "FLAT"}
            elif price <= t3:
                updates.append(f"🏆 <b>CLOSE (T3 FULL HIT): {sym}</b> → {fmt_fn(price)}")
                positions[key] = {"side": "FLAT"}
            elif not t1_hit and price <= t1:
                prev["t1_hit"], prev["sl"] = True, entry
                positions[key] = prev
                updates.append(f"✅ <b>BOOK 50% (T1 HIT): {sym}</b> → {fmt_fn(price)} | SL → Entry")

    prev_side = positions.get(key, {}).get("side", "FLAT")
    if new_side in ("BUY", "SELL") and prev_side != new_side:
        positions[key] = {
            "side": new_side, "entry": price, "sl": r["sl"], "t1": r["t1"],
            "t2": r["t2"], "t3": r["t3"], "t1_hit": False,
            "time": get_ist_now().strftime("%Y-%m-%d %H:%M IST")
        }
        is_fresh = True
    return updates, is_fresh

# ==============================================================================
# 9. MAIN EXECUTION
# ==============================================================================
def main():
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
    ind_board, ind_updates, ind_cards = [], [], []
    if "NSE" in open_cats:
        for t in NSE_STOCKS:
            sym = t.replace(".NS", "")
            r = analyze_df(sym, t, data_map.get(t), min_score=65)
            if not r: continue
            ffn = lambda v: f"₹{v:,.2f}"
            up, fr = check_pos_updates(f"IN_{sym}", sym, r["price"], ffn, positions, r["side"], r)
            ind_updates.extend(up)
            if fr: ind_cards.append(build_signal_card(r, "NSE", ffn))

    if "INDIAN_INDICES" in open_cats:
        for sym, t in INDIAN_INDICES.items():
            r = analyze_df(sym, t, data_map.get(t), min_score=65)
            if not r: continue
            ffn = lambda v: f"₹{v:,.2f}"
            up, fr = check_pos_updates(f"IN_{sym}", sym, r["price"], ffn, positions, r["side"], r)
            ind_updates.extend(up)
            if fr: ind_cards.append(build_signal_card(r, "INDEX", ffn))

    if "MCX" in open_cats:
        for sym, t in MCX_COMMODITIES.items():
            r = analyze_df(sym, t, data_map.get(t), min_score=60)
            if not r: continue
            ffn = lambda v, nm=sym: fmt_inr_only(nm, v, usdinr_rate)
            ind_board.append(format_board_line(sym, r, ffn))
            up, fr = check_pos_updates(f"IN_MCX_{sym}", f"MCX {sym}", r["price"], ffn, positions, r["side"], r)
            ind_updates.extend(up)
            if fr: ind_cards.append(build_signal_card(r, "MCX", ffn))

    ind_msg = [
        f"🇮🇳 <b>INDIAN MARKET (₹)</b> • {time_str}",
        f"VIX: <b>{vix_val}</b> | USD/INR: <b>₹{usdinr_rate:.2f}</b>"
    ]
    if ind_board:
        ind_msg.append(f"\n<b>MCX LIVE (₹)</b>\n" + f"\n{DIVIDER}\n".join(ind_board))
    if ind_updates:
        ind_msg.append("\n<b>UPDATES</b>\n" + "\n".join(ind_updates))
    if ind_cards:
        ind_msg.append("\n<b>FRESH SIGNALS</b>\n" + "\n".join(ind_cards[:6]))
    send_telegram("\n".join(ind_msg), msg_log=msg_log, permanent=False)

    time.sleep(1.0)

    # MESSAGE 2: GLOBAL & CRYPTO ($)
    intl_board, intl_updates, intl_cards = [], [], []
    if "MCX" in open_cats:
        for sym, t in MCX_COMMODITIES.items():
            r = analyze_df(sym, t, data_map.get(t), min_score=60)
            if not r: continue
            ffn = lambda v, s=sym: fmt_global(s, v)
            intl_board.append(format_board_line(sym, r, ffn))
            up, fr = check_pos_updates(f"GL_COM_{sym}", f"COMEX {sym}", r["price"], ffn, positions, r["side"], r)
            intl_updates.extend(up)
            if fr: intl_cards.append(build_signal_card(r, "GLOBAL", ffn))

    if "INTL" in open_cats:
        for sym, t in INTL_MARKETS.items():
            r = analyze_df(sym, t, data_map.get(t), min_score=65)
            if not r: continue
            ffn = lambda v, s=sym: fmt_global(s, v)
            up, fr = check_pos_updates(f"GL_FX_{sym}", sym, r["price"], ffn, positions, r["side"], r)
            intl_updates.extend(up)
            if fr: intl_cards.append(build_signal_card(r, "INTL", ffn))

    if "CRYPTO" in open_cats:
        for sym, t in CRYPTO_MARKETS.items():
            r = analyze_df(sym, t, data_map.get(t), min_score=65)
            if not r: continue
            ffn = lambda v, s=sym: fmt_global(s, v)
            intl_board.append(format_board_line(sym.split("-")[0], r, ffn))
            up, fr = check_pos_updates(f"GL_CR_{sym}", sym, r["price"], ffn, positions, r["side"], r)
            intl_updates.extend(up)
            if fr: intl_cards.append(build_signal_card(r, "CRYPTO", ffn))

    intl_msg = [
        f"🌐 <b>GLOBAL & CRYPTO ($)</b> • {time_str}",
        f"DXY: <b>{dxy_val}</b> | Crypto F&G: <b>{fg_txt}</b>"
    ]
    if intl_board:
        intl_msg.append(f"\n<b>COMMODITIES & CRYPTO</b>\n" + f"\n{DIVIDER}\n".join(intl_board))
    if intl_updates:
        intl_msg.append("\n<b>UPDATES</b>\n" + "\n".join(intl_updates))
    if intl_cards:
        intl_msg.append("\n<b>FRESH SIGNALS</b>\n" + "\n".join(intl_cards[:6]))
    send_telegram("\n".join(intl_msg), msg_log=msg_log, permanent=False)

    # MESSAGE 3: LONG-TERM GOLD LIST (PERMANENT — NEVER AUTO-DELETED)
    today_key = now_ist.strftime("%Y-%m-%d")
    if "NSE" in open_cats and positions.get("_LT_LAST_DATE") != today_key:
        gold_map = batch_download(LONG_TERM_GOLD, period="6mo", interval="1d", retries=2)
        lt_lines = []
        for gt in LONG_TERM_GOLD:
            gdf = gold_map.get(gt)
            if gdf is not None and len(gdf) >= 20:
                gclose = float(gdf["Close"].iloc[-1])
                ge20 = float(ema(gdf["Close"], 20).iloc[-1])
                status = "🟢 <b>STRONG HOLD</b>" if gclose >= ge20 else "🟡 <b>ACCUMULATE</b>"
                lt_lines.append(f"<b>{gt.replace('.NS', '')}</b>  ₹{gclose:,.2f} → {status}")
        if lt_lines:
            lt_msg = [
                f"👑 <b>LONG-TERM GOLD LIST (1D • ₹)</b> • {now_ist.strftime('%d %b %Y')}",
                f"\n{DIVIDER}\n".join(lt_lines)
            ]
            send_telegram("\n".join(lt_msg), msg_log=msg_log, permanent=True)
            positions["_LT_LAST_DATE"] = today_key

    save_json(POSITIONS_FILE, positions)
    save_json(MSG_LOG_FILE, msg_log)

if __name__ == "__main__":
    main()
