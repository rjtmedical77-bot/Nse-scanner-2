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
# DHAVAL OPTIONS LION KING — MASTER EDITION (FULL 225+ F&O + INDICES + MCX)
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
NSE_FO_LOTS_URL = "https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv"

# Quality Gate (No artificial 2-3 cap; only high-conviction setups enter)
MIN_LION_SCORE = 80          # Out of 100
MIN_ADX = 24.0               # Filters out sideways theta decay
MIN_RVOL = 1.25              # Institutional volume surge
COOLDOWN_SEC = 1800          # 30 min cooldown after SL/Exit
CHUNK_SIZE = 40              # Safe yfinance batch size (avoids 429)
CHUNK_SLEEP_SEC = 1.2
ROTATE_BATCH_SIZE = 120      # Scans active open positions + 120 rotating F&O stocks per run

# Fallback core F&O lot sizes (Dec 2026 / Jan 2027 verified)
FALLBACK_FO_LOTS = {
    "ADANIENT": 309, "ADANIPORTS": 475, "RELIANCE": 250, "HDFCBANK": 550,
    "ICICIBANK": 700, "SBIN": 750, "TCS": 175, "INFY": 400, "AXISBANK": 625,
    "BHARTIARTL": 475, "BAJFINANCE": 750, "HAL": 150, "BEL": 1425, "TRENT": 100,
    "DIXON": 50, "KALYANKJIL": 1175, "BSE": 200, "CDSL": 475, "MCX": 200,
    "TATASTEEL": 5500, "HINDALCO": 1400, "DLF": 950, "LT": 150,
    "SUNPHARMA": 350, "DRREDDY": 625, "MARUTI": 50, "M&M": 200,
    "KOTAKBANK": 400, "ITC": 1600, "NTPC": 1500, "POWERGRID": 1800,
    "COALINDIA": 1350, "ONGC": 2250, "JSWSTEEL": 675, "WIPRO": 3000,
    "HCLTECH": 400, "TECHM": 600, "ULTRACEMCO": 50, "ASIANPAINT": 250,
    "NESTLEIND": 200, "INDUSINDBK": 500, "BANKBARODA": 2925, "PNB": 8000,
    "VEDL": 1150, "SIEMENS": 125, "ABB": 125, "IRCTC": 875, "TVSMOTOR": 350,
    "TATAPOWER": 1450, "BHEL": 1250, "SAIL": 4700, "PFC": 1300, "RECLTD": 1400,
    "JIOFIN": 2350, "POLYCAB": 125, "VOLTAS": 375, "HAVELLS": 500, "LUPIN": 425,
    "CIPLA": 425, "AUROPHARMA": 550, "PERSISTENT": 100, "COFORGE": 475,
    "MUTHOOTFIN": 275, "CHOLAFIN": 300, "SHRIRAMFIN": 825,
    "CUPID": 1200, "TDPOWERSYS": 800,
}

# Verified Dec 2026 / Jan 2027 Index Specs (NSE=Tuesday, BSE=Thursday)
INDEX_SPECS = {
    "NIFTY": {"ticker": "^NSEI", "step": 50, "lot": 65},
    "BANKNIFTY": {"ticker": "^NSEBANK", "step": 100, "lot": 30},
    "SENSEX": {"ticker": "^BSESN", "step": 100, "lot": 25},
}

# MCX Commodity Options
MCX_SPECS = {
    "GOLD": {"ticker": "GC=F", "step": 100, "lot": 100, "note": "MCX Opt (ITM devolves to FUT)"},
    "SILVER": {"ticker": "SI=F", "step": 500, "lot": 30, "note": "MCX Opt (ITM devolves to FUT)"},
    "CRUDEOIL": {"ticker": "CL=F", "step": 50, "lot": 100, "note": "MCX Opt (ITM devolves to FUT)"},
    "NATGAS": {"ticker": "NG=F", "step": 5, "lot": 1250, "note": "MCX Opt (ITM devolves to FUT)"},
    "COPPER": {"ticker": "HG=F", "step": 5, "lot": 2500, "note": "MCX Opt (ITM devolves to FUT)"},
}

HTTP = requests.Session()
HTTP.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})


def get_ist_now():
    return datetime.now(IST)


def _next_weekday(dt, target_wd):
    return dt + timedelta(days=(target_wd - dt.weekday()) % 7)


def _last_weekday_of_month(year, month, target_wd):
    last_day = (datetime(year + 1, 1, 1, tzinfo=IST) if month == 12 else datetime(year, month + 1, 1, tzinfo=IST)) - timedelta(days=1)
    return last_day - timedelta(days=(last_day.weekday() - target_wd) % 7)


def auto_strike_step(price):
    if price >= 10000: return 250
    if price >= 5000: return 100
    if price >= 2000: return 50
    if price >= 1000: return 20
    if price >= 400: return 10
    if price >= 150: return 5
    return 2


def fetch_all_fo_lots():
    """Fetches LIVE 225+ NSE F&O stock list + exact lot sizes."""
    lots = dict(FALLBACK_FO_LOTS)
    try:
        r = HTTP.get(NSE_FO_LOTS_URL, timeout=12)
        if r.status_code == 200 and "SYMBOL" in r.text[:300]:
            df = pd.read_csv(io.StringIO(r.text))
            df.columns = [c.strip().upper() for c in df.columns]
            if "SYMBOL" in df.columns:
                for _, row in df.iterrows():
                    sym = str(row["SYMBOL"]).strip().upper()
                    if not sym or sym in ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "SENSEX", "BANKEX", "SYMBOL"):
                        continue
                    if not (sym.isalpha() or "-" in sym or "&" in sym):
                        continue
                    for val in row.values[2:]:
                        try:
                            lv = int(str(val).strip())
                            if 10 <= lv <= 50000:
                                lots[sym] = lv
                                break
                        except Exception:
                            continue
    except Exception as e:
        print(f"[FO LOTS WARN] Using fallback list: {e}", flush=True)
    return lots


def get_fo_ban_set():
    banned = set()
    try:
        r = HTTP.get(NSE_BAN_URL, timeout=8)
        if r.status_code == 200:
            for ln in r.text.splitlines()[1:]:
                parts = ln.strip().split(",")
                if len(parts) >= 2 and parts[1].strip().isalpha():
                    banned.add(parts[1].strip().upper())
    except Exception:
        pass
    return banned


def get_expiry_info(sym, category):
    now = get_ist_now()
    if category == "MCX":
        return MCX_SPECS[sym]["note"], False
    if sym == "NIFTY":
        exp = _next_weekday(now, 1)
        return f"{exp.strftime('%d %b %Y')} (Tue Weekly)", False
    if sym == "SENSEX":
        exp = _next_weekday(now, 3)
        return f"{exp.strftime('%d %b %Y')} (Thu Weekly)", False
    exp = _last_weekday_of_month(now.year, now.month, 1)
    days_left = (exp.date() - now.date()).days
    is_e4 = (days_left <= 5) and (category == "STOCK_OPT")
    if days_left <= 5:
        nm, ny = (1, now.year + 1) if now.month == 12 else (now.month + 1, now.year)
        exp = _last_weekday_of_month(ny, nm, 1)
        return f"{exp.strftime('%d %b %Y')} (Next Month • E-4 Safe)", is_e4
    return f"{exp.strftime('%d %b %Y')} (Monthly Tue)", False


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"positions": {}, "offset": 0}


def save_state(state):
    try:
        tmp = f"{STATE_FILE}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        os.replace(tmp, STATE_FILE)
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


def chunked_download(tickers, period="10d", interval="15m"):
    out = {}
    tickers = list(dict.fromkeys(tickers))
    for i in range(0, len(tickers), CHUNK_SIZE):
        chunk = tickers[i:i + CHUNK_SIZE]
        try:
            raw = yf.download(tickers=chunk, period=period, interval=interval, group_by="ticker", threads=False, progress=False, auto_adjust=True)
            if raw is None or raw.empty:
                continue
            if len(chunk) == 1:
                df = raw.dropna()
                if not df.empty: out[chunk[0]] = df
            else:
                lvl0 = raw.columns.get_level_values(0)
                for t in chunk:
                    if t in lvl0:
                        df = raw[t].dropna()
                        if not df.empty: out[t] = df
        except Exception as e:
            print(f"[DL WARN] {e}", flush=True)
        time.sleep(CHUNK_SLEEP_SEC)
    return out


def send_tg(text, reply_to_msg_id=None):
    if not (TG_TOKEN and OPTIONS_CHAT_ID):
        print(text, flush=True)
        return None
    payload = {
        "chat_id": OPTIONS_CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_to_msg_id:
        payload["reply_parameters"] = {
            "message_id": int(reply_to_msg_id),
            "allow_sending_without_reply": True,
        }
    try:
        r = HTTP.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", json=payload, timeout=15)
        time.sleep(1.5)
        if r.status_code == 200:
            return r.json().get("result", {}).get("message_id")
    except Exception as e:
        print(f"[TG ERR] {e}", flush=True)
    return None


def analyze_lion_option(sym, df, step, lot, category, is_banned=False):
    if df is None or len(df) < 60:
        return None
    if isinstance(df.columns, pd.MultiIndex):
        df = df.droplevel(0, axis=1)

    close, vol = df["Close"], df["Volume"]
    price = float(close.iloc[-1])
    e9, e21, e50 = float(ema(close, 9).iloc[-1]), float(ema(close, 21).iloc[-1]), float(ema(close, 50).iloc[-1])
    e200 = float(ema(close, 200).iloc[-1]) if len(close) >= 200 else e50
    cur_rsi = float(rsi(close, 14).iloc[-1])
    cur_adx = float(adx(df, 14).iloc[-1])
    cur_atr = float(atr(df, 14).iloc[-1])
    st_dir = calc_supertrend_dir(df, 25, 3.5)

    tp = (df["High"] + df["Low"] + df["Close"]) / 3.0
    v = vol.replace(0, np.nan)
    vwap_val = float((tp * v).iloc[-24:].sum() / v.iloc[-24:].sum()) if v.iloc[-24:].sum() > 0 else price
    avg_vol = float(vol.iloc[-21:-1].mean()) if len(vol) > 21 else float(vol.mean())
    rvol = (float(vol.iloc[-1]) / avg_vol) if avg_vol > 0 else 1.0

    bull = (
        (20 if e9 > e21 else 0) + (15 if e21 > e50 else 0) + (15 if price > e200 else 0) +
        (10 if st_dir == 1 else 0) + (10 if price > vwap_val else 0) +
        (15 if 53 <= cur_rsi <= 74 else 0) + (10 if cur_adx >= MIN_ADX else 0) +
        (5 if rvol >= MIN_RVOL else 0)
    )
    bear = (
        (20 if e9 < e21 else 0) + (15 if e21 < e50 else 0) + (15 if price < e200 else 0) +
        (10 if st_dir == -1 else 0) + (10 if price < vwap_val else 0) +
        (15 if 26 <= cur_rsi <= 47 else 0) + (10 if cur_adx >= MIN_ADX else 0) +
        (5 if rvol >= MIN_RVOL else 0)
    )

    opt_type, score, bias = None, max(bull, bear), ""
    if bull >= MIN_LION_SCORE and bull > bear + 15 and cur_adx >= MIN_ADX and rvol >= MIN_RVOL:
        opt_type, score, bias = "CE", min(100, bull), "BULLISH RALLY"
        strike = int(math.floor(price / step) * step)   # ATM / 1-ITM CE
        sl = price - 1.5 * cur_atr
        t1, t2, t3, t4 = price + 1.5 * cur_atr, price + 2.5 * cur_atr, price + 3.5 * cur_atr, price + 4.8 * cur_atr
        htf_ok = price > e200
    elif bear >= MIN_LION_SCORE and bear > bull + 15 and cur_adx >= MIN_ADX and rvol >= MIN_RVOL:
        opt_type, score, bias = "PE", min(100, bear), "BEARISH CRASH"
        strike = int(math.ceil(price / step) * step)    # ATM / 1-ITM PE
        sl = price + 1.5 * cur_atr
        t1, t2, t3, t4 = price - 1.5 * cur_atr, price - 2.5 * cur_atr, price - 3.5 * cur_atr, price - 4.8 * cur_atr
        htf_ok = price < e200
    else:
        return None

    exp_lbl, is_e4 = get_expiry_info(sym, category)
    is_carry = bool(htf_ok and cur_adx >= 26 and score >= 85 and not is_banned and not is_e4)

    return {
        "sym": sym, "category": category, "opt_type": opt_type, "strike": strike,
        "score": score, "bias": bias, "spot": price, "sl": sl,
        "t1": t1, "t2": t2, "t3": t3, "t4": t4, "adx": cur_adx, "rsi": cur_rsi,
        "rvol": rvol, "lot": lot, "exp_lbl": exp_lbl, "is_carry": is_carry,
    }


def manage_position(positions, key, cur_price, cur_sig, is_eod_window, now_ts):
    pos = positions.get(key)
    if not pos or pos.get("cooldown_until", 0) > now_ts or pos.get("status") != "OPEN":
        return

    opt_type, entry, sl = pos["opt_type"], pos["entry"], pos["sl"]
    unit, label, base_mid, base_stamp = pos["unit"], pos["label"], pos.get("msg_id"), pos.get("stamp", "")
    is_carry = pos.get("is_carry", False)
    pnl_pct = ((cur_price - entry) / entry * 100.0) if opt_type == "CE" else ((entry - cur_price) / entry * 100.0)

    def reply(msg):
        full = (f"↩️ <i>Base Call: {base_stamp}</i>\n" if base_stamp else "") + msg
        send_tg(full, reply_to_msg_id=base_mid)

    # 1. 3:15 PM IST Smart Split: Close INTRADAY only; CARRY FORWARD stays open!
    if is_eod_window and pos["category"] in ("INDEX", "STOCK_OPT") and not is_carry:
        positions[key] = {"cooldown_until": now_ts + COOLDOWN_SEC}
        reply(
            f"<blockquote>⏰ <b>3:15 PM EOD AUTO-CLOSE — {label}</b> ({pnl_pct:+.2f}% Spot)\n"
            f"📍 Entry: <b>{unit}{entry:,.2f}</b> → Now/Close: <b>{unit}{cur_price:,.2f}</b>\n"
            f"<i>Intraday option closed safely to reduce overnight gap/theta decay.</i></blockquote>"
        )
        return

    # 2. Stop Loss / Cost-to-Cost Hit
    if (cur_price <= sl) if opt_type == "CE" else (cur_price >= sl):
        sl_lbl = "COST-TO-COST EXIT" if pos.get("t1_hit") else "SL HIT"
        positions[key] = {"cooldown_until": now_ts + COOLDOWN_SEC}
        reply(
            f"<blockquote>🛑 <b>{sl_lbl} — {label}</b> ({pnl_pct:+.2f}% Spot)\n"
            f"📍 Entry: <b>{unit}{entry:,.2f}</b> → Exit: <b>{unit}{cur_price:,.2f}</b> (SL: {unit}{sl:,.2f})</blockquote>"
        )
        return

    # 3. Opposite High-Score Reversal Exit
    if cur_sig and cur_sig["opt_type"] != opt_type and cur_sig["score"] >= 85:
        lbl = "CLOSE (PROFIT LOCK)" if pnl_pct >= 0 else "EARLY EXIT (REVERSAL)"
        positions[key] = {"cooldown_until": now_ts + COOLDOWN_SEC}
        reply(
            f"<blockquote>🛡️ <b>{lbl} — {label}</b> ({pnl_pct:+.2f}% Spot)\n"
            f"📍 Entry: <b>{unit}{entry:,.2f}</b> → Exit: <b>{unit}{cur_price:,.2f}</b>\n"
            f"Rev Score: <b>{cur_sig['score']}/100</b></blockquote>"
        )
        return

    # 4. Target Trailing (T1 -> T4)
    for i in range(1, 5):
        if pos.get(f"t{i}_hit"): continue
        tv = pos[f"t{i}"]
        if (cur_price >= tv) if opt_type == "CE" else (cur_price <= tv):
            pos[f"t{i}_hit"] = True
            if i == 1:
                pos["sl"] = entry
                reply(f"<blockquote>🎯🔥 <b>T1 HIT — {label}</b> ({pnl_pct:+.2f}% Spot)\n📍 Entry: <b>{unit}{entry:,.2f}</b> → T1: <b>{unit}{tv:,.2f}</b> (Now: <b>{unit}{cur_price:,.2f}</b>)\nAction: <b>Book 25%</b> | 🛡️ Trail SL → <b>Cost ({unit}{entry:,.2f})</b></blockquote>")
            elif i == 2:
                pos["sl"] = pos["t1"]
                reply(f"<blockquote>💰🔥 <b>T2 HIT — {label}</b> ({pnl_pct:+.2f}% Spot)\n📍 Entry: <b>{unit}{entry:,.2f}</b> → T2: <b>{unit}{tv:,.2f}</b> (Now: <b>{unit}{cur_price:,.2f}</b>)\nAction: <b>Book 50%</b> | 🛡️ Trail SL → <b>T1 ({unit}{pos['t1']:,.2f})</b></blockquote>")
            elif i == 3:
                pos["sl"] = pos["t2"]
                reply(f"<blockquote>🚀🔥 <b>T3 HIT — {label}</b> ({pnl_pct:+.2f}% Spot)\n📍 Entry: <b>{unit}{entry:,.2f}</b> → T3: <b>{unit}{tv:,.2f}</b> (Now: <b>{unit}{cur_price:,.2f}</b>)\nAction: <b>Book 75%</b> | 🛡️ Trail SL → <b>T2 ({unit}{pos['t2']:,.2f})</b></blockquote>")
            elif i == 4:
                positions[key] = {"cooldown_until": now_ts + COOLDOWN_SEC}
                reply(f"<blockquote>🏆🔥 <b>T4 FULL HIT — {label}</b> ({pnl_pct:+.2f}% Spot)\n📍 Entry: <b>{unit}{entry:,.2f}</b> → T4: <b>{unit}{tv:,.2f}</b> (Exit: <b>{unit}{cur_price:,.2f}</b>)\nAction: <b>FULL CLOSE</b></blockquote>")
                return


def main():
    now_ist = get_ist_now()
    hhmm = now_ist.hour * 100 + now_ist.minute
    is_eod_window = (1515 <= hhmm <= 1535)
    now_ts = time.time()
    stamp = now_ist.strftime("%d %b %Y • %I:%M %p IST")

    state = load_state()
    positions = state.setdefault("positions", {})
    offset = int(state.get("offset", 0))
    ban_set = get_fo_ban_set()

    fo_lots = fetch_all_fo_lots()
    all_fo_syms = sorted(fo_lots.keys())
    active_stock_syms = [k.split(":", 1)[1] for k, v in positions.items() if k.startswith("STOCK_OPT:") and v.get("status") == "OPEN"]
    rot_slice = all_fo_syms[offset:offset + ROTATE_BATCH_SIZE]
    state["offset"] = 0 if (offset + ROTATE_BATCH_SIZE >= len(all_fo_syms)) else (offset + ROTATE_BATCH_SIZE)

    scan_items = []
    if now_ist.weekday() < 5 and 915 <= hhmm <= 1535:
        for sym, spec in INDEX_SPECS.items():
            scan_items.append((sym, spec["ticker"], spec["step"], spec["lot"], "INDEX"))
        for sym in list(dict.fromkeys(active_stock_syms + rot_slice)):
            if sym in ban_set and sym not in active_stock_syms:
                continue
            scan_items.append((sym, f"{sym}.NS", None, fo_lots.get(sym, 0), "STOCK_OPT"))

    if now_ist.weekday() < 5 and 915 <= hhmm <= 2320:
        for sym, spec in MCX_SPECS.items():
            scan_items.append((sym, spec["ticker"], spec["step"], spec["lot"], "MCX"))

    if not scan_items:
        print("[OPTIONS LION KING] Market closed. Holding carry-forward positions safely.", flush=True)
        save_state(state)
        return

    df_map = chunked_download([x[1] for x in scan_items], period="10d", interval="15m")
    print(f"[OPTIONS LION KING] Scanned {len(df_map)}/{len(scan_items)} instruments.", flush=True)

    for sym, ticker, fixed_step, lot, cat in scan_items:
        df = df_map.get(ticker)
        if df is None or len(df) < 60:
            continue
        cur_price = float(df["Close"].iloc[-1])
        step = fixed_step if fixed_step else auto_strike_step(cur_price)
        key = f"{cat}:{sym}"
        is_banned = sym in ban_set
        sig = analyze_lion_option(sym, df, step, lot, cat, is_banned=is_banned)

        if positions.get(key, {}).get("status") == "OPEN":
            manage_position(positions, key, cur_price, sig, is_eod_window, now_ts)
            continue

        if sig and not is_eod_window and positions.get(key, {}).get("cooldown_until", 0) <= now_ts:
            unit = "$" if cat == "MCX" else "₹"
            label = f"{sym} {sig['opt_type']}" if cat == "MCX" else f"{sym} {sig['strike']} {sig['opt_type']}"
            icon = "👑🦁🟢" if sig["opt_type"] == "CE" else "👑🦁🔴"
            mode_lbl = "🦁🔥 <b>STRONG HOLD / CARRY FORWARD</b>" if sig["is_carry"] else "⚡ <b>INTRADAY ONLY (3:15 PM EXIT)</b>"

            card = (
                f"<blockquote>"
                f"{icon} <b>BUY {label}</b> ({cat})\n"
                f"{mode_lbl}\n"
                f"🏆 Score: <b>{sig['score']}/100</b> | 📅 Exp: <b>{sig['exp_lbl']}</b> | 📦 Lot: <b>{sig['lot']}</b>\n"
                f"🔥 {sig['bias']} | ADX: <b>{sig['adx']:.1f}</b> | RVOL: <b>{sig['rvol']:.2f}x</b>\n\n"
                f"📍 Spot Entry: <b>{unit}{sig['spot']:,.2f}</b>\n"
                f"🛑 Spot SL: <b>{unit}{sig['sl']:,.2f}</b>\n"
                f"🎯 T1: <b>{unit}{sig['t1']:,.2f}</b> | T2: <b>{unit}{sig['t2']:,.2f}</b>\n"
                f"🚀 T3: <b>{unit}{sig['t3']:,.2f}</b> | 🏆 T4: <b>{unit}{sig['t4']:,.2f}</b>"
                f"</blockquote>"
            )
            mid = send_tg(card)
            positions[key] = {
                "status": "OPEN", "category": cat, "label": label, "unit": unit,
                "opt_type": sig["opt_type"], "entry": sig["spot"], "sl": sig["sl"],
                "t1": sig["t1"], "t2": sig["t2"], "t3": sig["t3"], "t4": sig["t4"],
                "is_carry": sig["is_carry"], "msg_id": mid, "stamp": stamp,
            }
            print(f"[LION SENT] {label} | Score {sig['score']}", flush=True)

    save_state(state)


if __name__ == "__main__":
    main()
