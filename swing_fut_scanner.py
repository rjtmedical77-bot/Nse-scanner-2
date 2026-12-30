import os
import io
import json
import time
import math
import warnings
from datetime import datetime, timezone, timedelta

import requests
import numpy as np
import pandas as pd
import yfinance as yf

warnings.filterwarnings("ignore")

# ==============================================================================
# DHAVAL SWING FUTURES & CASH SCANNER — FULL MARKET MTF EDITION (2026)
# ==============================================================================
TG_TOKEN = (os.getenv("TG_TOKEN") or os.getenv("TELEGRAM_TOKEN") or "").strip()
PERSONAL_CHAT_ID = (os.getenv("TG_CHAT_ID") or os.getenv("TELEGRAM_CHAT_ID") or "").strip()
FOCUS_CHAT_ID = os.getenv("FOCUS_CHAT_ID", "-5318639368").strip()

STATE_FILE = "swing_fut_state.json"
IST = timezone(timedelta(hours=5, minutes=30))
NSE_BAN_URL = "https://nsearchives.nseindia.com/content/fo/fo_secban.csv"
NSE_EQUITY_CSV_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"

CAPITAL_INR = 100000.0
RISK_PCT = 1.0
COOLDOWN_DAYS = 5

# Rate-limit safe full market rotation settings
BROAD_BATCH_SIZE = 250   # Rotating Cash/F&O stocks per run (after Core F&O)
DOWNLOAD_CHUNK_SIZE = 45 # Safe chunk size for yfinance to avoid 429
CHUNK_SLEEP_SEC = 1.5

# Core Liquid F&O Universe (Always scanned every run)
FO_SWING_STOCKS = [
    "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS", "INFY.NS",
    "SBIN.NS", "BHARTIARTL.NS", "ITC.NS", "LT.NS", "KOTAKBANK.NS",
    "AXISBANK.NS", "TATASTEEL.NS", "SUNPHARMA.NS", "DRREDDY.NS", "TITAN.NS",
    "TRENT.NS", "ETERNAL.NS", "BEL.NS", "HAL.NS", "ADANIENT.NS",
    "ADANIPORTS.NS", "BAJFINANCE.NS", "MARUTI.NS", "M&M.NS", "NTPC.NS",
    "POWERGRID.NS", "COALINDIA.NS", "ONGC.NS", "HINDALCO.NS", "JSWSTEEL.NS",
    "WIPRO.NS", "HCLTECH.NS", "TECHM.NS", "ULTRACEMCO.NS", "ASIANPAINT.NS",
    "NESTLEIND.NS", "DABUR.NS", "INDUSINDBK.NS", "BANKBARODA.NS", "PNB.NS",
    "DLF.NS", "VEDL.NS", "SIEMENS.NS", "ABB.NS", "CGPOWER.NS",
    "IRCTC.NS", "TVSMOTOR.NS", "CROMPTON.NS", "DIVISLAB.NS", "KALYANKJIL.NS",
    "GLENMARK.NS", "BOSCHLTD.NS", "DIXON.NS", "POLYCAB.NS", "VOLTAS.NS",
    "HAVELLS.NS", "CUMMINSIND.NS", "LUPIN.NS", "CIPLA.NS", "AUROPHARMA.NS",
    "PERSISTENT.NS", "COFORGE.NS", "MUTHOOTFIN.NS", "CHOLAFIN.NS",
    "SHRIRAMFIN.NS", "PFC.NS", "RECLTD.NS", "TATAPOWER.NS", "BHEL.NS",
    "SAIL.NS", "LTF.NS", "DATAPATTNS.NS", "BSE.NS", "CDSL.NS", "MCX.NS",
    "JIOFIN.NS", "SUZLON.NS", "LAURUSLABS.NS", "BIOCON.NS", "MANAPPURAM.NS",
    "NATIONALUM.NS", "CANBK.NS", "FEDERALBNK.NS", "IDFCFIRSTB.NS",
    "RBLBANK.NS", "BANDHANBNK.NS",
]

FO_SET = {t.replace(".NS", "").upper() for t in FO_SWING_STOCKS}

INDEX_SYMBOLS = {
    "NIFTY": "^NSEI",
    "BANKNIFTY": "^NSEBANK",
    "SENSEX": "^BSESN",
}


def get_ist_now():
    return datetime.now(IST)


def fetch_full_nse_universe():
    """Fetches complete 2,000+ NSE EQ list for rotating swing scan."""
    try:
        r = requests.get(NSE_EQUITY_CSV_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=12)
        if r.status_code == 200 and "SYMBOL" in r.text[:200]:
            df_eq = pd.read_csv(io.StringIO(r.text))
            df_eq.columns = [c.strip() for c in df_eq.columns]
            if "SERIES" in df_eq.columns and "SYMBOL" in df_eq.columns:
                eq = df_eq[df_eq["SERIES"].astype(str).str.strip() == "EQ"]["SYMBOL"].astype(str).str.strip()
                tickers = [f"{s}.NS" for s in eq if s.isalpha() or "-" in s or "&" in s]
                return list(dict.fromkeys(tickers))
    except Exception as e:
        print(f"[UNIVERSE WARN] {e}", flush=True)
    return list(FO_SWING_STOCKS)


def _last_weekday_of_month(year, month, target_weekday):
    if month == 12:
        last_day = datetime(year + 1, 1, 1, tzinfo=IST) - timedelta(days=1)
    else:
        last_day = datetime(year, month + 1, 1, tzinfo=IST) - timedelta(days=1)
    offset = (last_day.weekday() - target_weekday) % 7
    return last_day - timedelta(days=offset)


def get_instrument_badge(sym, is_banned=False):
    """Returns exact FUT expiry badge (E-4 rollover safe) or CASH SWING badge."""
    clean = sym.upper()
    if clean not in INDEX_SYMBOLS and clean not in FO_SET:
        return "💵 <b>CASH SWING (Positional / Delivery)</b>"
    if is_banned:
        return "🚫 <b>F&O BAN • CASH SWING ONLY</b>"

    now = get_ist_now()
    target_wd = 3 if clean == "SENSEX" else 1  # NSE=Last Tuesday, BSE=Last Thursday
    exp_dt = _last_weekday_of_month(now.year, now.month, target_wd)
    days_left = (exp_dt.date() - now.date()).days

    if days_left <= 5:
        nm, ny = (1, now.year + 1) if now.month == 12 else (now.month + 1, now.year)
        exp_dt = _last_weekday_of_month(ny, nm, target_wd)
        return f"📊 <b>{exp_dt.strftime('%b %Y').upper()} FUT (Exp: {exp_dt.strftime('%d %b')}) • Rollover Safe</b>"
    return f"📊 <b>{exp_dt.strftime('%b %Y').upper()} FUT (Exp: {exp_dt.strftime('%d %b')})</b>"


def get_fo_ban_set():
    banned = set()
    try:
        r = requests.get(NSE_BAN_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=8)
        if r.status_code == 200:
            for ln in r.text.splitlines()[1:]:
                parts = ln.strip().split(",")
                if len(parts) >= 2 and parts[1].strip().isalpha():
                    banned.add(parts[1].strip().upper())
    except Exception:
        pass
    return banned


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"alerted": {}, "_meta_offset": 0}


def save_state(state):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
    except Exception:
        pass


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


def chunked_download(tickers, period, interval):
    result = {}
    for i in range(0, len(tickers), DOWNLOAD_CHUNK_SIZE):
        chunk = tickers[i:i + DOWNLOAD_CHUNK_SIZE]
        try:
            raw = yf.download(
                tickers=chunk, period=period, interval=interval,
                group_by="ticker", threads=False, progress=False, auto_adjust=True,
            )
            if raw is None or raw.empty:
                continue
            if len(chunk) == 1:
                df = raw.dropna()
                if not df.empty:
                    result[chunk[0]] = df
            else:
                lvl0 = raw.columns.get_level_values(0)
                for t in chunk:
                    if t in lvl0:
                        df = raw[t].dropna()
                        if not df.empty:
                            result[t] = df
        except Exception as e:
            print(f"[DL WARN {interval}] {e}", flush=True)
        time.sleep(CHUNK_SLEEP_SEC)
    return result


def send_tg(chat_id, text):
    if not (TG_TOKEN and chat_id):
        return
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    try:
        requests.post(url, json={
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }, timeout=15)
        time.sleep(1.5)
    except Exception:
        pass


def analyze_swing_mtf(sym, d_df, w_df):
    """Institutional Multi-Timeframe Swing Engine (Weekly Trend + Daily Demand/Breakout)."""
    if d_df is None or len(d_df) < 120 or w_df is None or len(w_df) < 30:
        return None
    if isinstance(d_df.columns, pd.MultiIndex):
        d_df = d_df.droplevel(0, axis=1)
    if isinstance(w_df.columns, pd.MultiIndex):
        w_df = w_df.droplevel(0, axis=1)

    dc = d_df["Close"]
    wc = w_df["Close"]
    price = float(dc.iloc[-1])

    # Weekly Structure
    we20 = float(ema(wc, 20).iloc[-1])
    w_bull = price >= we20
    w_bear = price < we20

    # Daily Structure
    de20 = float(ema(dc, 20).iloc[-1])
    de50 = float(ema(dc, 50).iloc[-1])
    de200 = float(ema(dc, 200).iloc[-1]) if len(dc) >= 200 else de50
    d_rsi = float(rsi(dc, 14).iloc[-1])
    d_atr = float(atr(d_df, 14).iloc[-1])
    d_adx = float(adx(d_df, 14).iloc[-1])

    avg_vol = float(d_df["Volume"].iloc[-21:-1].mean()) if len(d_df) > 21 else float(d_df["Volume"].mean())
    rvol = (float(d_df["Volume"].iloc[-1]) / avg_vol) if avg_vol > 0 else 1.0

    # Setup 1: Demand Zone Reversal
    d_low20 = float(d_df["Low"].iloc[-21:-1].min())
    near_demand = price <= d_low20 * 1.035
    bull_candle = float(dc.iloc[-1]) > float(d_df["Open"].iloc[-1])

    # Setup 2: Supply Zone Rejection
    d_high20 = float(d_df["High"].iloc[-21:-1].max())
    near_supply = price >= d_high20 * 0.965
    bear_candle = float(dc.iloc[-1]) < float(d_df["Open"].iloc[-1])

    side, setup_name = None, ""
    if w_bull and de50 >= de200 and price > de20 and d_adx >= 20 and 50 <= d_rsi <= 72 and rvol >= 1.1:
        side, setup_name = "BUY", "POSITIONAL BREAKOUT"
    elif near_demand and d_rsi <= 40 and bull_candle and price >= de200 * 0.94:
        side, setup_name = "BUY", "DEMAND ZONE REVERSAL"
    elif w_bear and de50 <= de200 and price < de20 and d_adx >= 20 and 28 <= d_rsi <= 50 and rvol >= 1.1:
        side, setup_name = "SELL", "POSITIONAL BREAKDOWN"
    elif near_supply and d_rsi >= 64 and bear_candle and price <= de200 * 1.06:
        side, setup_name = "SELL", "SUPPLY ZONE REJECTION"

    if not side:
        return None

    if side == "BUY":
        sl = min(price - 1.8 * d_atr, float(d_df["Low"].iloc[-10:].min()) - 0.3 * d_atr)
        risk = max(price - sl, 0.5 * d_atr)
        t1, t2, t3 = price + 1.5 * risk, price + 2.5 * risk, price + 3.5 * risk
    else:
        sl = max(price + 1.8 * d_atr, float(d_df["High"].iloc[-10:].max()) + 0.3 * d_atr)
        risk = max(sl - price, 0.5 * d_atr)
        t1, t2, t3 = price - 1.5 * risk, price - 2.5 * risk, price - 3.5 * risk

    qty = max(1, math.floor((CAPITAL_INR * (RISK_PCT / 100.0)) / max(risk, 0.01)))
    return {
        "sym": sym, "side": side, "setup": setup_name, "price": price,
        "sl": sl, "t1": t1, "t2": t2, "t3": t3, "qty": qty,
        "rsi": d_rsi, "adx": d_adx, "rvol": rvol,
    }


def main():
    state = load_state()
    alerted = state.setdefault("alerted", {})
    offset = int(state.get("_meta_offset", 0))
    now_ts = time.time()
    ban_set = get_fo_ban_set()

    broad_universe = fetch_full_nse_universe()
    broad_slice = broad_universe[offset:offset + BROAD_BATCH_SIZE]
    state["_meta_offset"] = 0 if (offset + BROAD_BATCH_SIZE >= len(broad_universe)) else (offset + BROAD_BATCH_SIZE)

    all_tickers = list(dict.fromkeys(list(INDEX_SYMBOLS.values()) + FO_SWING_STOCKS + broad_slice))
    print(f"[SWING FULL SCAN] Scanning {len(all_tickers)} symbols (Core F&O + Batch {offset}/{len(broad_universe)})...", flush=True)

    d_map = chunked_download(all_tickers, period="1y", interval="1d")
    w_map = chunked_download(all_tickers, period="2y", interval="1wk")

    hits = []
    for t in all_tickers:
        sym = t.replace(".NS", "").replace("^NSEI", "NIFTY").replace("^NSEBANK", "BANKNIFTY").replace("^BSESN", "SENSEX")
        if alerted.get(sym, 0) > now_ts:
            continue
        res = analyze_swing_mtf(sym, d_map.get(t), w_map.get(t))
        if res:
            hits.append(res)

    now_str = get_ist_now().strftime("%d %b %Y • %I:%M %p IST")
    for h in hits[:10]:
        is_banned = h["sym"].upper() in ban_set
        inst_badge = get_instrument_badge(h["sym"], is_banned=is_banned)
        icon = "🦁🟢" if h["side"] == "BUY" else "🦁🔴"
        card = (
            f"<blockquote>"
            f"{icon} <b>SWING {h['side']} — {h['sym']}</b>\n"
            f"{inst_badge}\n"
            f"🧠 Setup: <b>{h['setup']}</b> (Daily + Weekly Aligned)\n"
            f"📅 {now_str}\n\n"
            f"📍 Entry: <b>₹{h['price']:,.2f}</b>\n"
            f"🛑 Daily Closing SL: <b>₹{h['sl']:,.2f}</b> | 📦 1% Qty: <b>{h['qty']}</b>\n\n"
            f"🎯 T1: <b>₹{h['t1']:,.2f}</b> | T2: <b>₹{h['t2']:,.2f}</b> | T3: <b>₹{h['t3']:,.2f}</b>\n"
            f"📈 Daily RSI: {h['rsi']:.1f} | ADX: {h['adx']:.1f} | RVOL: {h['rvol']:.2f}x"
            f"</blockquote>"
        )
        send_tg(PERSONAL_CHAT_ID, card)
        if FOCUS_CHAT_ID:
            send_tg(FOCUS_CHAT_ID, card)
        alerted[h["sym"]] = now_ts + (COOLDOWN_DAYS * 86400)
        print(f"[SWING SENT] {h['sym']} {h['side']} ({h['setup']})", flush=True)

    save_state(state)
    print(f"[SWING DONE] Sent {min(len(hits), 10)} full-market institutional swing alerts.", flush=True)


if __name__ == "__main__":
    main()
