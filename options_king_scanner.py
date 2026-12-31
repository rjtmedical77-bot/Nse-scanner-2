import os
import io
import json
import time
import math
import random
import warnings
from datetime import datetime, timezone, timedelta

import pyotp
import requests
import numpy as np
import pandas as pd
import yfinance as yf
from SmartApi import SmartConnect

from contract_resolver import resolve_mcx_contract

warnings.filterwarnings("ignore")

# ==============================================================================
# DHAVAL OPTIONS LION KING — LIVE OPTION LTP (NFO/BFO/MCX) + 225+ F&O + INDICES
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
ANGEL_SCRIP_MASTER_URL = "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"

MIN_LION_SCORE = 80
MIN_ADX = 24.0
MIN_RVOL = 1.25
COOLDOWN_SEC = 1800
API_CALL_GAP = 2.5
CHUNK_SIZE = 40
CHUNK_SLEEP_SEC = 1.2
ROTATE_BATCH_SIZE = 120

ANGEL_MCX_MAP = {
    "GOLD": "GOLD",
    "SILVER": "SILVER",
    "CRUDEOIL": "CRUDEOIL",
    "NATGAS": "NATURALGAS",
    "COPPER": "COPPER",
}

MCX_SPECS = {
    "GOLD": {"step": 100, "lot": 100, "note": "MCX Opt (ITM devolves to FUT)"},
    "SILVER": {"step": 500, "lot": 30, "note": "MCX Opt (ITM devolves to FUT)"},
    "CRUDEOIL": {"step": 50, "lot": 100, "note": "MCX Opt (ITM devolves to FUT)"},
    "NATGAS": {"step": 5, "lot": 1250, "note": "MCX Opt (ITM devolves to FUT)"},
    "COPPER": {"step": 5, "lot": 2500, "note": "MCX Opt (ITM devolves to FUT)"},
}

INDEX_SPECS = {
    "NIFTY": {"ticker": "^NSEI", "step": 50, "lot": 65},
    "BANKNIFTY": {"ticker": "^NSEBANK", "step": 100, "lot": 30},
    "SENSEX": {"ticker": "^BSESN", "step": 100, "lot": 25},
}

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
    "VOLTAS": 475, "POLYCAB": 125, "SWIGGY": 1925,
}

HTTP = requests.Session()
HTTP.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})

_SCRIP_MASTER_CACHE = None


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


def get_angel_session():
    api_key = os.getenv("ANGEL_API_KEY", "").strip()
    client_id = os.getenv("ANGEL_CLIENT_ID", "").strip()
    password = os.getenv("ANGEL_PASSWORD", "").strip()
    totp_secret = os.getenv("ANGEL_TOTP_SECRET", "").replace(" ", "").upper()
    if not (api_key and client_id and password and totp_secret):
        return None
    try:
        smart = SmartConnect(api_key=api_key)
        data = smart.generateSession(client_id, password, pyotp.TOTP(totp_secret).now())
        if data and data.get("status"):
            return smart
    except Exception as e:
        print(f"[ANGEL LOGIN ERR] {e}", flush=True)
    return None


def load_option_scrip_master():
    """Downloads Angel One Scrip Master once per run for NFO/BFO/MCX option tokens."""
    global _SCRIP_MASTER_CACHE
    if _SCRIP_MASTER_CACHE is not None:
        return _SCRIP_MASTER_CACHE
    try:
        r = HTTP.get(ANGEL_SCRIP_MASTER_URL, timeout=25)
        if r.status_code == 200:
            raw = r.json()
            opts = [
                x for x in raw
                if x.get("exch_seg") in ("NFO", "BFO", "MCX")
                and x.get("instrumenttype") in ("OPTSTK", "OPTIDX", "OPTFUT")
            ]
            _SCRIP_MASTER_CACHE = opts
            print(f"[SCRIP MASTER] Loaded {len(opts)} option contracts.", flush=True)
            return opts
    except Exception as e:
        print(f"[SCRIP MASTER WARN] {e}", flush=True)
    _SCRIP_MASTER_CACHE = []
    return []


def fetch_live_option_ltp(smart, sym, strike, opt_type, category):
    """Fetches exact live Option Premium (₹) from Angel One ltpData()."""
    if not smart:
        return None, ""
    master = load_option_scrip_master()
    if not master:
        return None, ""

    target_name = ANGEL_MCX_MAP.get(sym.upper(), sym.upper()) if category == "MCX" else sym.upper()
    exch = "MCX" if category == "MCX" else ("BFO" if sym.upper() == "SENSEX" else "NFO")
    now_date = get_ist_now().date()

    matches = []
    for item in master:
        if item.get("exch_seg") != exch:
            continue
        if str(item.get("name", "")).upper() != target_name:
            continue
        tsym = str(item.get("symbol", "")).upper()
        if not tsym.endswith(opt_type.upper()):
            continue
        try:
            st_val = float(item.get("strike", 0)) / 100.0
        except Exception:
            continue
        if abs(st_val - float(strike)) > 0.5:
            continue
        exp_raw = str(item.get("expiry", "")).strip()
        try:
            exp_dt = datetime.strptime(exp_raw, "%d%b%Y").date()
        except Exception:
            continue
        if exp_dt < now_date:
            continue
        # E-4 safety for stock options: prefer next month if <= 5 days left
        if category == "STOCK_OPT" and (exp_dt - now_date).days <= 5:
            continue
        matches.append((exp_dt, tsym, str(item.get("token", ""))))

    if not matches:
        return None, ""
    matches.sort(key=lambda x: x[0])
    _, tradingsymbol, token = matches[0]
    try:
        time.sleep(0.35)
        res = smart.ltpData(exch, tradingsymbol, token)
        if isinstance(res, dict) and res.get("status") and res.get("data"):
            ltp = float(res["data"].get("ltp", 0))
            if ltp > 0:
                return ltp, tradingsymbol
    except Exception as e:
        print(f"[LTP WARN] {tradingsymbol}: {e}", flush=True)
    return None, tradingsymbol


def fetch_mcx_angel_df(smart, name, interval="FIFTEEN_MINUTE", days=7):
    if not smart:
        return name, None
    base = ANGEL_MCX_MAP.get(name.upper())
    if not base:
        return name, None
    contract = resolve_mcx_contract(base)
    if not contract:
        return name, None
    now_ist = get_ist_now().replace(tzinfo=None)
    params = {
        "exchange": contract["exchange"],
        "symboltoken": contract["token"],
        "interval": interval,
        "fromdate": (now_ist - timedelta(days=days)).strftime("%Y-%m-%d %H:%M"),
        "todate": now_ist.strftime("%Y-%m-%d %H:%M"),
    }
    for attempt in range(3):
        try:
            time.sleep(API_CALL_GAP + (attempt * 1.5) + random.uniform(0.2, 0.7))
            res = smart.getCandleData(params)
            if isinstance(res, dict) and not res.get("status"):
                msg = str(res.get("message", "")).lower()
                if any(k in msg for k in ("rate", "many", "ab1021", "access denied")):
                    time.sleep(4.5 * (2 ** attempt) + random.uniform(0.3, 1.2))
                    continue
            rows = res.get("data") if isinstance(res, dict) else None
            if not rows:
                continue
            df = pd.DataFrame(rows, columns=["DateTime", "Open", "High", "Low", "Close", "Volume"])
            for col in ["Open", "High", "Low", "Close", "Volume"]:
                df[col] = pd.to_numeric(df[col], errors="coerce")
            return contract["label"], df.dropna()
        except Exception:
            time.sleep(2.5 * (attempt + 1))
    return name, None


def fetch_all_fo_lots():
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
    except Exception:
        pass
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
        except Exception:
            pass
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


def analyze_lion_option(sym, df, step, lot, category, is_banned=False, contract_label=""):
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
        strike = int(math.floor(price / step) * step)
        sl = price - 1.5 * cur_atr
        t1, t2, t3, t4 = price + 1.5 * cur_atr, price + 2.5 * cur_atr, price + 3.5 * cur_atr, price + 4.8 * cur_atr
        htf_ok = price > e200
    elif bear >= MIN_LION_SCORE and bear > bull + 15 and cur_adx >= MIN_ADX and rvol >= MIN_RVOL:
        opt_type, score, bias = "PE", min(100, bear), "BEARISH CRASH"
        strike = int(math.ceil(price / step) * step)
        sl = price + 1.5 * cur_atr
        t1, t2, t3, t4 = price - 1.5 * cur_atr, price - 2.5 * cur_atr, price - 3.5 * cur_atr, price - 4.8 * cur_atr
        htf_ok = price < e200
    else:
        return None

    exp_lbl, is_e4 = get_expiry_info(sym, category)
    if category == "MCX" and contract_label:
        exp_lbl = f"{contract_label} • {exp_lbl}"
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

    if is_eod_window and pos["category"] in ("INDEX", "STOCK_OPT") and not is_carry:
        positions[key] = {"cooldown_until": now_ts + COOLDOWN_SEC}
        reply(
            f"<blockquote>⏰ <b>3:15 PM EOD AUTO-CLOSE — {label}</b> ({pnl_pct:+.2f}% Spot)\n"
            f"📍 Entry: <b>{unit}{entry:,.2f}</b> → Now/Close: <b>{unit}{cur_price:,.2f}</b>\n"
            f"<i>Intraday option closed safely to reduce overnight gap/theta decay.</i></blockquote>"
        )
        return

    if (cur_price <= sl) if opt_type == "CE" else (cur_price >= sl):
        sl_lbl = "TRAILING SL HIT (PROFIT)" if pos.get("t2_hit") else ("COST-TO-COST EXIT" if pos.get("t1_hit") else "SL HIT")
        positions[key] = {"cooldown_until": now_ts + COOLDOWN_SEC}
        reply(
            f"<blockquote>🛑 <b>{sl_lbl} — {label}</b> ({pnl_pct:+.2f}% Spot)\n"
            f"📍 Entry: <b>{unit}{entry:,.2f}</b> → Exit: <b>{unit}{cur_price:,.2f}</b> (SL: {unit}{sl:,.2f})</blockquote>"
        )
        return

    if cur_sig and cur_sig["opt_type"] != opt_type and cur_sig["score"] >= 85:
        lbl = "CLOSE (PROFIT LOCK)" if pnl_pct >= 0 else "EARLY EXIT (REVERSAL)"
        positions[key] = {"cooldown_until": now_ts + COOLDOWN_SEC}
        reply(
            f"<blockquote>🛡️ <b>{lbl} — {label}</b> ({pnl_pct:+.2f}% Spot)\n"
            f"📍 Entry: <b>{unit}{entry:,.2f}</b> → Exit: <b>{unit}{cur_price:,.2f}</b>\n"
            f"Rev Score: <b>{cur_sig['score']}/100</b></blockquote>"
        )
        return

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


def _process_signal(smart, positions, key, sym, cat, cur_price, sig, is_eod_window, now_ts, stamp, unit="₹"):
    if positions.get(key, {}).get("status") == "OPEN":
        manage_position(positions, key, cur_price, sig, is_eod_window, now_ts)
        return
    if sig and not is_eod_window and positions.get(key, {}).get("cooldown_until", 0) <= now_ts:
        # Fetch live Option Premium (LTP) from Angel One!
        opt_ltp, opt_tsym = fetch_live_option_ltp(smart, sym, sig["strike"], sig["opt_type"], cat)
        if opt_ltp:
            lot_cost = opt_ltp * sig["lot"] if sig["lot"] else 0
            ltp_line = f"💵 <b>Option Premium (LTP): ₹{opt_ltp:,.2f}</b>" + (f" | 1 Lot: <b>₹{lot_cost:,.0f}</b>" if lot_cost else "") + f"\n"
            if opt_tsym:
                ltp_line += f"🧾 Contract: <code>{opt_tsym}</code>\n"
        else:
            ltp_line = "💵 <b>Option Premium:</b> <i>Check broker chain (ATM/1-ITM)</i>\n"

        label = f"{sym} {sig['strike']} {sig['opt_type']}"
        icon = "👑🦁🟢" if sig["opt_type"] == "CE" else "👑🦁🔴"
        mode_lbl = "🦁🔥 <b>STRONG HOLD / CARRY FORWARD</b>" if sig["is_carry"] else "⚡ <b>INTRADAY ONLY (3:15 PM EXIT)</b>"
        card = (
            f"<blockquote>"
            f"{icon} <b>BUY {label}</b> ({cat})\n"
            f"{mode_lbl}\n"
            f"🏆 Score: <b>{sig['score']}/100</b> | 📅 Exp: <b>{sig['exp_lbl']}</b> | 📦 Lot: <b>{sig['lot']}</b>\n"
            f"{ltp_line}"
            f"🔥 {sig['bias']} | ADX: <b>{sig['adx']:.1f}</b> | RVOL: <b>{sig['rvol']:.2f}x</b>\n\n"
            f"📍 Futures/Spot Entry: <b>{unit}{sig['spot']:,.2f}</b>\n"
            f"🛑 SL: <b>{unit}{sig['sl']:,.2f}</b>\n"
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
        print(f"[LION SENT] {label} | LTP: {opt_ltp} | Score {sig['score']}", flush=True)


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

    smart = get_angel_session()

    # 1. INDIAN MCX (₹) LIVE VIA ANGEL ONE (Mon-Fri 9:00 AM - 11:30 PM IST)
    mcx_scanned = 0
    if now_ist.weekday() < 5 and 900 <= hhmm <= 2330 and smart:
        for sym, spec in MCX_SPECS.items():
            c_label, m_df = fetch_mcx_angel_df(smart, sym)
            if m_df is None or len(m_df) < 60:
                continue
            mcx_scanned += 1
            cur_price = float(m_df["Close"].iloc[-1])
            sig = analyze_lion_option(sym, m_df, spec["step"], spec["lot"], "MCX", contract_label=c_label)
            _process_signal(smart, positions, f"MCX:{sym}", sym, "MCX", cur_price, sig, False, now_ts, stamp, unit="₹")

    # 2. NSE/BSE INDICES & 225+ F&O STOCKS (Mon-Fri 9:15 AM - 3:35 PM IST)
    nse_scanned = 0
    if now_ist.weekday() < 5 and 915 <= hhmm <= 1535:
        fo_lots = fetch_all_fo_lots()
        all_fo_syms = sorted(fo_lots.keys())
        active_stock_syms = [k.split(":", 1)[1] for k, v in positions.items() if k.startswith("STOCK_OPT:") and v.get("status") == "OPEN"]
        rot_slice = all_fo_syms[offset:offset + ROTATE_BATCH_SIZE]
        state["offset"] = 0 if (offset + ROTATE_BATCH_SIZE >= len(all_fo_syms)) else (offset + ROTATE_BATCH_SIZE)

        scan_items = [(sym, spec["ticker"], spec["step"], spec["lot"], "INDEX") for sym, spec in INDEX_SPECS.items()]
        for sym in list(dict.fromkeys(active_stock_syms + rot_slice)):
            if sym in ban_set and sym not in active_stock_syms:
                continue
            scan_items.append((sym, f"{sym}.NS", None, fo_lots.get(sym, 0), "STOCK_OPT"))

        df_map = chunked_download([x[1] for x in scan_items], period="10d", interval="15m")
        nse_scanned = len(df_map)
        for sym, ticker, fixed_step, lot, cat in scan_items:
            df = df_map.get(ticker)
            if df is None or len(df) < 60:
                continue
            cur_price = float(df["Close"].iloc[-1])
            step = fixed_step if fixed_step else auto_strike_step(cur_price)
            sig = analyze_lion_option(sym, df, step, lot, cat, is_banned=(sym in ban_set))
            _process_signal(smart, positions, f"{cat}:{sym}", sym, cat, cur_price, sig, is_eod_window, now_ts, stamp, unit="₹")

    print(f"[OPTIONS LION KING] Done — MCX(₹): {mcx_scanned}/5 | NSE/IDX: {nse_scanned}", flush=True)
    save_state(state)


if __name__ == "__main__":
    main()
