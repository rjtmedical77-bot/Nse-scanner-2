import os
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
# DHAVAL OPTIONS DIAMOND KING — INDICES + STOCK OPTIONS + MCX (2026-2027)
# ==============================================================================
TG_TOKEN = (os.getenv("TG_TOKEN") or os.getenv("TELEGRAM_TOKEN") or "").strip()
OPTIONS_CHAT_ID = (
    os.getenv("OPTIONS_CHAT_ID")
    or os.getenv("FOCUS_CHAT_ID")
    or os.getenv("TG_CHAT_ID")
    or ""
).strip()

STATE_FILE = "options_king_state.json"
IST = timezone(timedelta(hours=5, minutes=30))
NSE_BAN_URL = "https://nsearchives.nseindia.com/content/fo/fo_secban.csv"

# Strict Pro-King Quality Rules (High Delta, No Sideways Theta Decay)
MAX_DAILY_CALLS = 3          # Aakha divas ma khali TOP 2-3 Diamond setups
MIN_ADX = 24.0               # Strong directional trend only
MIN_RVOL = 1.25              # Institutional volume surge
COOLDOWN_HOURS = 4           # Same symbol repeat block

# 2026-2027 Index Specs
INDEX_SPECS = {
    "NIFTY": {"ticker": "^NSEI", "step": 50, "lot": 65, "type": "WEEKLY_TUE"},
    "BANKNIFTY": {"ticker": "^NSEBANK", "step": 100, "lot": 30, "type": "MONTHLY_TUE"},
    "SENSEX": {"ticker": "^BSESN", "step": 100, "lot": 25, "type": "WEEKLY_THU"},
}

# Top High-Beta Liquid Stock Options (F&O Stocks)
STOCK_OPT_SPECS = {
    "ADANIENT": {"ticker": "ADANIENT.NS", "step": 50, "lot": 309},
    "ADANIPORTS": {"ticker": "ADANIPORTS.NS", "step": 20, "lot": 475},
    "RELIANCE": {"ticker": "RELIANCE.NS", "step": 20, "lot": 250},
    "HDFCBANK": {"ticker": "HDFCBANK.NS", "step": 20, "lot": 550},
    "ICICIBANK": {"ticker": "ICICIBANK.NS", "step": 20, "lot": 700},
    "SBIN": {"ticker": "SBIN.NS", "step": 10, "lot": 750},
    "TCS": {"ticker": "TCS.NS", "step": 50, "lot": 175},
    "INFY": {"ticker": "INFY.NS", "step": 20, "lot": 400},
    "AXISBANK": {"ticker": "AXISBANK.NS", "step": 20, "lot": 625},
    "BHARTIARTL": {"ticker": "BHARTIARTL.NS", "step": 20, "lot": 475},
    "BAJFINANCE": {"ticker": "BAJFINANCE.NS", "step": 100, "lot": 750},
    "HAL": {"ticker": "HAL.NS", "step": 50, "lot": 150},
    "BEL": {"ticker": "BEL.NS", "step": 5, "lot": 1425},
    "TRENT": {"ticker": "TRENT.NS", "step": 100, "lot": 100},
    "DIXON": {"ticker": "DIXON.NS", "step": 250, "lot": 50},
    "KALYANKJIL": {"ticker": "KALYANKJIL.NS", "step": 10, "lot": 1175},
    "BSE": {"ticker": "BSE.NS", "step": 50, "lot": 200},
    "CDSL": {"ticker": "CDSL.NS", "step": 20, "lot": 475},
    "MCX": {"ticker": "MCX.NS", "step": 100, "lot": 200},
    "TATASTEEL": {"ticker": "TATASTEEL.NS", "step": 2, "lot": 5500},
    "HINDALCO": {"ticker": "HINDALCO.NS", "step": 10, "lot": 1400},
    "DLF": {"ticker": "DLF.NS", "step": 10, "lot": 950},
    "LT": {"ticker": "LT.NS", "step": 50, "lot": 150},
    "SUNPHARMA": {"ticker": "SUNPHARMA.NS", "step": 20, "lot": 350},
    "DRREDDY": {"ticker": "DRREDDY.NS", "step": 20, "lot": 625},
}

# MCX Commodity Options
MCX_SPECS = {
    "GOLD": {"ticker": "GC=F", "step": 100, "lot": 100, "note": "MCX Option (3d before Tender)"},
    "SILVER": {"ticker": "SI=F", "step": 500, "lot": 30, "note": "MCX Option (Devolves to FUT)"},
    "CRUDEOIL": {"ticker": "CL=F", "step": 50, "lot": 100, "note": "MCX Option (2d before FUT)"},
    "NATGAS": {"ticker": "NG=F", "step": 5, "lot": 1250, "note": "MCX Option (2d before FUT)"},
}


def get_ist_now():
    return datetime.now(IST)


def _next_weekday(dt, target_wd):
    days_ahead = (target_wd - dt.weekday()) % 7
    return dt + timedelta(days=days_ahead)


def _last_weekday_of_month(year, month, target_wd):
    last_day = (datetime(year + 1, 1, 1, tzinfo=IST) if month == 12 else datetime(year, month + 1, 1, tzinfo=IST)) - timedelta(days=1)
    return last_day - timedelta(days=(last_day.weekday() - target_wd) % 7)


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


def get_expiry_label(sym, category):
    now = get_ist_now()
    if category == "MCX":
        return MCX_SPECS[sym]["note"]
    if sym == "NIFTY":
        exp = _next_weekday(now, 1)  # Tuesday
        return f"{exp.strftime('%d %b %Y')} (Tue Weekly)"
    if sym == "SENSEX":
        exp = _next_weekday(now, 3)  # Thursday
        return f"{exp.strftime('%d %b %Y')} (Thu Weekly)"
    # Monthly Tuesday for BANKNIFTY & Stock Options (E-4 Safety)
    exp = _last_weekday_of_month(now.year, now.month, 1)
    days_left = (exp.date() - now.date()).days
    if days_left <= 5:
        nm, ny = (1, now.year + 1) if now.month == 12 else (now.month + 1, now.year)
        exp = _last_weekday_of_month(ny, nm, 1)
        return f"{exp.strftime('%d %b %Y')} (Next Month • E-4 Safe)"
    return f"{exp.strftime('%d %b %Y')} (Monthly Tue)"


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"date": "", "count": 0, "cooldown": {}}


def save_state(state):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
    except Exception:
        pass


def ema(s, n): return s.ewm(span=n, adjust=False).mean()
def rsi(s, n=14):
    d = s.diff()
    g = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    l = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - (100 / (1 + g / l.replace(0, np.nan)))
def atr(df, n=14):
    h, l, c = df["High"], df["Low"], df["Close"]
    return pd.concat([h - l, (h - c.shift(1)).abs(), (l - c.shift(1)).abs()], axis=1).max(axis=1).ewm(alpha=1 / n, adjust=False).mean()
def adx(df, n=14):
    h, l, c = df["High"], df["Low"], df["Close"]
    up, dn = h.diff(), -l.diff()
    pdm, mdm = np.where((up > dn) & (up > 0), up, 0.0), np.where((dn > up) & (dn > 0), dn, 0.0)
    trs = atr(df, n).replace(0, np.nan)
    pdi = 100 * pd.Series(pdm, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / trs
    mdi = 100 * pd.Series(mdm, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / trs
    return (100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)).ewm(alpha=1 / n, adjust=False).mean()


def calc_supertrend_dir(df, length=25, mult=3.5):
    if len(df) < length + 5: return 0
    hl2 = (df["High"] + df["Low"]) / 2.0
    st_atr = atr(df, length)
    up, dn, close = (hl2 - mult * st_atr).values, (hl2 + mult * st_atr).values, df["Close"].values
    f_up, f_dn, tr = float(up[length]), float(dn[length]), 1
    for i in range(length + 1, len(df)):
        c_prev, c_cur, u_i, d_i = float(close[i - 1]), float(close[i]), float(up[i]), float(dn[i])
        f_up = u_i if (u_i > f_up or c_prev < f_up) else f_up
        f_dn = d_i if (d_i < f_dn or c_prev > f_dn) else f_dn
        if tr == 1 and c_cur < f_up: tr = -1
        elif tr == -1 and c_cur > f_dn: tr = 1
    return tr


def send_tg(text):
    if not (TG_TOKEN and OPTIONS_CHAT_ID):
        print(text, flush=True)
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
            json={"chat_id": OPTIONS_CHAT_ID, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True},
            timeout=15,
        )
    except Exception as e:
        print(f"[TG ERR] {e}", flush=True)


def analyze_diamond_option(sym, ticker, step, lot, category):
    try:
        df = yf.download(ticker, period="10d", interval="15m", progress=False, auto_adjust=True)
        if df is None or len(df) < 60:
            return None
        if isinstance(df.columns, pd.MultiIndex):
            df = df.droplevel(0, axis=1)
        close, vol = df["Close"], df["Volume"]
        price = float(close.iloc[-1])
        e9, e21, e50 = float(ema(close, 9).iloc[-1]), float(ema(close, 21).iloc[-1]), float(ema(close, 50).iloc[-1])
        cur_rsi = float(rsi(close, 14).iloc[-1])
        cur_adx = float(adx(df, 14).iloc[-1])
        cur_atr = float(atr(df, 14).iloc[-1])
        st_dir = calc_supertrend_dir(df, 25, 3.5)

        tp = (df["High"] + df["Low"] + df["Close"]) / 3.0
        v = vol.replace(0, np.nan)
        vwap_val = float((tp * v).iloc[-24:].sum() / v.iloc[-24:].sum()) if v.iloc[-24:].sum() > 0 else price
        avg_vol = float(vol.iloc[-21:-1].mean()) if len(vol) > 21 else float(vol.mean())
        rvol = (float(vol.iloc[-1]) / avg_vol) if avg_vol > 0 else 1.0

        if cur_adx < MIN_ADX or rvol < MIN_RVOL:
            return None

        # Diamond King Alignment
        if e9 > e21 > e50 and price > vwap_val and st_dir == 1 and 54 <= cur_rsi <= 74:
            opt_type = "CE"
            bias = "BULLISH RALLY"
            strike = int(math.floor(price / step) * step)   # ATM / slight ITM CE
            sl_spot = price - 1.5 * cur_atr
            t1_spot, t2_spot = price + 1.8 * cur_atr, price + 3.0 * cur_atr
        elif e9 < e21 < e50 and price < vwap_val and st_dir == -1 and 26 <= cur_rsi <= 46:
            opt_type = "PE"
            bias = "BEARISH CRASH"
            strike = int(math.ceil(price / step) * step)    # ATM / slight ITM PE
            sl_spot = price + 1.5 * cur_atr
            t1_spot, t2_spot = price - 1.8 * cur_atr, price - 3.0 * cur_atr
        else:
            return None

        return {
            "sym": sym, "category": category, "opt_type": opt_type, "strike": strike,
            "bias": bias, "spot": price, "sl_spot": sl_spot, "t1_spot": t1_spot,
            "t2_spot": t2_spot, "adx": cur_adx, "rsi": cur_rsi, "rvol": rvol, "lot": lot,
        }
    except Exception:
        return None


def main():
    now_ist = get_ist_now()
    today_str = now_ist.strftime("%Y-%m-%d")
    hhmm = now_ist.hour * 100 + now_ist.minute

    state = load_state()
    if state.get("date") != today_str:
        state = {"date": today_str, "count": 0, "cooldown": {}}

    if state["count"] >= MAX_DAILY_CALLS:
        print(f"[OPTIONS KING] Daily limit reached ({MAX_DAILY_CALLS}/{MAX_DAILY_CALLS}).", flush=True)
        return

    now_ts = time.time()
    cooldown = state.setdefault("cooldown", {})
    ban_set = get_fo_ban_set()
    candidates = []

    if now_ist.weekday() < 5 and 920 <= hhmm <= 1505:
        for sym, spec in INDEX_SPECS.items():
            if cooldown.get(sym, 0) > now_ts: continue
            res = analyze_diamond_option(sym, spec["ticker"], spec["step"], spec["lot"], "INDEX")
            if res: candidates.append(res)

        for sym, spec in STOCK_OPT_SPECS.items():
            if sym in ban_set or cooldown.get(sym, 0) > now_ts: continue
            res = analyze_diamond_option(sym, spec["ticker"], spec["step"], spec["lot"], "STOCK_OPT")
            if res: candidates.append(res)

    if now_ist.weekday() < 5 and 915 <= hhmm <= 2315:
        for sym, spec in MCX_SPECS.items():
            if cooldown.get(sym, 0) > now_ts: continue
            res = analyze_diamond_option(sym, spec["ticker"], spec["step"], spec["lot"], "MCX")
            if res: candidates.append(res)

    candidates.sort(key=lambda x: x["adx"] * x["rvol"], reverse=True)
    slots_left = MAX_DAILY_CALLS - state["count"]

    for c in candidates[:slots_left]:
        exp_lbl = get_expiry_label(c["sym"], c["category"])
        unit = "$" if c["category"] == "MCX" else "₹"
        icon = "👑💎🟢" if c["opt_type"] == "CE" else "👑💎🔴"
        strike_txt = f"{c['sym']} {c['opt_type']}" if c["category"] == "MCX" else f"{c['sym']} {c['strike']} {c['opt_type']}"
        settle_note = "Cash Settled" if c["category"] == "INDEX" else ("Physical Settlement — Exit before E-4!" if c["category"] == "STOCK_OPT" else "Devolves to FUT if ITM at expiry!")

        card = (
            f"<blockquote>"
            f"{icon} <b>OPTIONS KING — BUY {strike_txt}</b>\n"
            f"🏷️ Type: <b>{c['category']}</b> | 📅 Expiry: <b>{exp_lbl}</b> | 📦 Lot: <b>{c['lot']}</b>\n"
            f"🔥 Trend: <b>{c['bias']}</b> | ADX: <b>{c['adx']:.1f}</b> | RVOL: <b>{c['rvol']:.2f}x</b>\n\n"
            f"📍 Spot Entry: <b>{unit}{c['spot']:,.2f}</b>\n"
            f"🛑 Spot SL: <b>{unit}{c['sl_spot']:,.2f}</b>\n"
            f"🎯 Spot T1: <b>{unit}{c['t1_spot']:,.2f}</b> | T2: <b>{unit}{c['t2_spot']:,.2f}</b>\n\n"
            f"<i>{settle_note} • High-Delta ATM/1-ITM only.</i>"
            f"</blockquote>"
        )
        send_tg(card)
        state["count"] += 1
        cooldown[c["sym"]] = now_ts + (COOLDOWN_HOURS * 3600)
        print(f"[OPTIONS KING SENT] {strike_txt}", flush=True)

    save_state(state)


if __name__ == "__main__":
    main()
