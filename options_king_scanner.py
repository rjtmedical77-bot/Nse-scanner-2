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
from diamond_filters import get_nifty_regime, check_diamond_rules

# SAFE CRASH-PROOF IMPORT: If gamma_blast_radar.py is missing, bot keeps running!
try:
    from gamma_blast_radar import analyze_gamma_blast
except Exception as _ge:
    print(f"[GAMMA RADAR OPTIONAL WARN] {_ge}", flush=True)
    def analyze_gamma_blast(smart, exchange, symbol_key, ce_token, pe_token, spot, strike, opt_type, days_to_exp=1.0):
        return {"summary_html": ""}

warnings.filterwarnings("ignore")

# ==============================================================================
# DHAVAL OPTIONS LION KING — MASTER CHAKRAVARTI ULTRA
# POC_RETEST + EQH/EQL + DONCHIAN_BO + IBS + BOS + FIB_GOLDEN + FVG_RETEST
# Separate Index Download + Zero-Volume RVOL Fallback + Correlation Guard
# ==============================================================================
TG_TOKEN = (os.getenv("TG_TOKEN") or os.getenv("TELEGRAM_TOKEN") or "").strip()
OPTIONS_CHAT_ID = (
    os.getenv("OPTIONS_CHAT_ID")
    or os.getenv("FOCUS_CHAT_ID")
    or os.getenv("TG_CHAT_ID")
    or ""
).strip()

CORR_GROUPS = {
    "INDEX": ("NIFTY", "BANKNIFTY", "SENSEX"),
    "BULLION": ("GOLD", "SILVER"),
}

STATE_FILE = "options_king_state.json"
IST = timezone(timedelta(hours=5, minutes=30))
NSE_BAN_URL = "https://nsearchives.nseindia.com/content/fo/fo_secban.csv"
NSE_FO_LOTS_URL = "https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv"
ANGEL_SCRIP_MASTER_URL = "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"

MIN_LION_SCORE = 55
MIN_ADX = 12.0
MIN_RVOL = 0.30
MAX_DAILY_SIGNALS = None
COOLDOWN_SEC = 1800
API_CALL_GAP = 1.6
CHUNK_SIZE = 40
CHUNK_SLEEP_SEC = 1.0
ROTATE_BATCH_SIZE = 150

ANGEL_MCX_MAP = {
    "GOLD": "GOLD",
    "SILVER": "SILVER",
    "CRUDEOIL": "CRUDEOIL",
    "NATGAS": "NATURALGAS",
    "COPPER": "COPPER",
    "ZINC": "ZINC",
}

MCX_SPECS = {
    "GOLD": {"step": 100, "lot": 100, "note": "MCX Opt (ITM devolves to FUT)"},
    "SILVER": {"step": 500, "lot": 30, "note": "MCX Opt (ITM devolves to FUT)"},
    "CRUDEOIL": {"step": 50, "lot": 100, "note": "MCX Opt (ITM devolves to FUT)"},
    "NATGAS": {"step": 5, "lot": 1250, "note": "MCX Opt (ITM devolves to FUT)"},
    "COPPER": {"step": 5, "lot": 2500, "note": "MCX Opt (ITM devolves to FUT)"},
    "ZINC": {"step": 2.5, "lot": 5000, "note": "MCX Opt (ITM devolves to FUT)"},
}

INDEX_SPECS = {
    "NIFTY": {"ticker": "^NSEI", "step": 50, "lot": 65},
    "BANKNIFTY": {"ticker": "^NSEBANK", "step": 100, "lot": 30},
    "SENSEX": {"ticker": "^BSESN", "step": 100, "lot": 25},
}

FALLBACK_FO_LOTS = {
    "ADANIENT": 309, "ADANIPORTS": 475, "RELIANCE": 250, "HDFCBANK": 750,
    "ICICIBANK": 700, "SBIN": 750, "TCS": 250, "INFY": 500, "AXISBANK": 625,
    "BHARTIARTL": 475, "BAJFINANCE": 750, "HAL": 150, "BEL": 1425, "TRENT": 100,
    "DIXON": 50, "KALYANKJIL": 1175, "BSE": 200, "CDSL": 475, "MCX": 225,
    "TATASTEEL": 5500, "HINDALCO": 1400, "DLF": 950, "LT": 150,
    "SUNPHARMA": 350, "DRREDDY": 625, "MARUTI": 50, "M&M": 200,
    "KOTAKBANK": 400, "ITC": 1975, "NTPC": 1600, "POWERGRID": 1800,
    "COALINDIA": 1350, "ONGC": 2250, "JSWSTEEL": 675, "WIPRO": 3000,
    "HCLTECH": 400, "TECHM": 600, "ULTRACEMCO": 50, "ASIANPAINT": 250,
    "VOLTAS": 475, "POLYCAB": 75, "SWIGGY": 1925, "PFC": 1525, "VEDL": 1975,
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


def detect_candle_pattern(df):
    if df is None or len(df) < 3:
        return None
    prev, last = df.iloc[-2], df.iloc[-1]
    o1, h1, l1, c1 = float(prev["Open"]), float(prev["High"]), float(prev["Low"]), float(prev["Close"])
    o2, h2, l2, c2 = float(last["Open"]), float(last["High"]), float(last["Low"]), float(last["Close"])
    body2 = abs(c2 - o2)
    rng2 = max(h2 - l2, 1e-6)
    upper_wick = h2 - max(o2, c2)
    lower_wick = min(o2, c2) - l2
    if c1 < o1 and c2 > o2 and c2 >= o1 and o2 <= c1:
        return "BULL_ENGULF"
    if c1 > o1 and c2 < o2 and c2 <= o1 and o2 >= c1:
        return "BEAR_ENGULF"
    if lower_wick >= 2.0 * body2 and upper_wick <= 0.30 * rng2:
        return "BULL_PIN"
    if upper_wick >= 2.0 * body2 and lower_wick <= 0.30 * rng2:
        return "BEAR_PIN"
    return None


def detect_inside_bar(df):
    if df is None or len(df) < 3:
        return False
    prev, last = df.iloc[-2], df.iloc[-1]
    return bool(float(last["High"]) < float(prev["High"]) and float(last["Low"]) > float(prev["Low"]))


def detect_ict_fvg_displacement(df, cur_atr):
    if df is None or len(df) < 6 or cur_atr <= 0:
        return None
    p1, p2, p3, cur = df.iloc[-4], df.iloc[-3], df.iloc[-2], df.iloc[-1]
    p_mid_body = abs(float(p2["Close"]) - float(p2["Open"]))
    if p_mid_body >= (1.1 * cur_atr):
        if float(p1["High"]) < float(p3["Low"]) and float(p2["Close"]) > float(p2["Open"]):
            gap_lo, gap_hi = float(p1["High"]), float(p3["Low"])
            if float(cur["Low"]) <= gap_hi and float(cur["Close"]) >= gap_lo:
                return "BULL_FVG_RETEST"
        if float(p1["Low"]) > float(p3["High"]) and float(p2["Close"]) < float(p2["Open"]):
            gap_lo, gap_hi = float(p3["High"]), float(p1["Low"])
            if float(cur["High"]) >= gap_lo and float(cur["Close"]) <= gap_hi:
                return "BEAR_FVG_RETEST"

    c1, c2, c3 = df.iloc[-3], df.iloc[-2], df.iloc[-1]
    mid_body = abs(float(c2["Close"]) - float(c2["Open"]))
    if mid_body < (1.2 * cur_atr):
        return None
    if float(c1["High"]) < float(c3["Low"]) and float(c2["Close"]) > float(c2["Open"]):
        return "BULL_FVG"
    if float(c1["Low"]) > float(c3["High"]) and float(c2["Close"]) < float(c2["Open"]):
        return "BEAR_FVG"
    return None


def detect_ultra_quant_confluences(df, side):
    if df is None or len(df) < 26 or side not in ("BUY", "SELL"):
        return []
    tags = []
    cur = df.iloc[-1]
    cur_close, cur_high, cur_low = float(cur["Close"]), float(cur["High"]), float(cur["Low"])

    prev_swing_h = float(df["High"].iloc[-12:-2].max())
    prev_swing_l = float(df["Low"].iloc[-12:-2].min())
    if side == "BUY" and cur_close > prev_swing_h:
        tags.append("BOS_UP")
    elif side == "SELL" and cur_close < prev_swing_l:
        tags.append("BOS_DN")

    win20 = df.iloc[-20:]
    hi20, lo20 = float(win20["High"].max()), float(win20["Low"].min())
    rng20 = max(hi20 - lo20, 1e-6)
    retrace = ((hi20 - cur_close) / rng20) if side == "BUY" else ((cur_close - lo20) / rng20)
    if 0.38 <= retrace <= 0.65:
        tags.append("FIB_GOLDEN")

    try:
        sub = df.iloc[-25:-1]
        vols = sub["Volume"].values
        if np.nansum(vols) > 0:
            prices = ((sub["High"] + sub["Low"] + sub["Close"]) / 3.0).values
            hist, edges = np.histogram(prices, bins=10, weights=vols)
            max_idx = int(np.argmax(hist))
            poc_price = 0.5 * (edges[max_idx] + edges[max_idx + 1])
            if poc_price > 0 and abs(cur_close - poc_price) / poc_price <= 0.0025:
                tags.append("POC_RETEST")
    except Exception:
        pass

    highs = df["High"].iloc[-21:-1].values
    lows = df["Low"].iloc[-21:-1].values
    h_top = np.sort(highs)[-3:]
    l_bot = np.sort(lows)[:3]
    if side == "SELL" and h_top[-1] > 0 and (h_top[-1] - h_top[0]) / h_top[-1] <= 0.0020 and cur_high >= h_top[0]:
        tags.append("EQH_POOL")
    if side == "BUY" and l_bot[0] > 0 and (l_bot[-1] - l_bot[0]) / l_bot[0] <= 0.0020 and cur_low <= l_bot[-1]:
        tags.append("EQL_POOL")

    prev20_hi = float(df["High"].iloc[-21:-1].max())
    prev20_lo = float(df["Low"].iloc[-21:-1].min())
    if side == "BUY" and cur_close >= prev20_hi:
        tags.append("DONCHIAN_BO")
    elif side == "SELL" and cur_close <= prev20_lo:
        tags.append("DONCHIAN_BO")

    bar_rng = max(cur_high - cur_low, 1e-6)
    ibs = (cur_close - cur_low) / bar_rng
    if side == "BUY" and ibs <= 0.20:
        tags.append("IBS_BULL")
    elif side == "SELL" and ibs >= 0.80:
        tags.append("IBS_BEAR")

    return tags


def is_institutional_killzone(hhmm, is_mcx_or_global=False):
    if is_mcx_or_global:
        return (1330 <= hhmm <= 1530) or (1800 <= hhmm <= 2130)
    return (930 <= hhmm <= 1115) or (1400 <= hhmm <= 1515)


def check_corr_option(positions, sym, opt_type):
    clean = sym.upper().split()[0]
    for grp, members in CORR_GROUPS.items():
        if clean not in members:
            continue
        for k, v in positions.items():
            if not isinstance(v, dict) or v.get("status") != "OPEN" or v.get("opt_type") != opt_type:
                continue
            other = k.split(":", 1)[-1].upper()
            if other != clean and other in members:
                return f"{grp} ({other})"
    return None


def get_angel_session():
    api_key = os.getenv("ANGEL_API_KEY", "").strip()
    client_id = os.getenv("ANGEL_CLIENT_ID", "").strip()
    password = (os.getenv("ANGEL_PASSWORD") or os.getenv("ANGEL_PIN") or "").strip()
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
            return opts
    except Exception as e:
        print(f"[SCRIP MASTER WARN] {e}", flush=True)
    _SCRIP_MASTER_CACHE = []
    return []


def find_option_contract(sym, strike, opt_type, category):
    master = load_option_scrip_master()
    if not master:
        return None
    target_name = ANGEL_MCX_MAP.get(sym.upper(), sym.upper()) if category == "MCX" else sym.upper()
    exch = "MCX" if category == "MCX" else ("BFO" if sym.upper() == "SENSEX" else "NFO")
    now_date = get_ist_now().date()
    matches = []
    for item in master:
        if item.get("exch_seg") != exch or str(item.get("name", "")).upper() != target_name:
            continue
        tsym = str(item.get("symbol", "")).upper()
        if not tsym.endswith(opt_type.upper()):
            continue
        try:
            st_val = float(item.get("strike", 0)) / 100.0
            exp_dt = datetime.strptime(str(item.get("expiry", "")).strip(), "%d%b%Y").date()
        except Exception:
            continue
        if exp_dt < now_date:
            continue
        if category == "STOCK_OPT" and (exp_dt - now_date).days <= 5:
            continue
        strike_diff = abs(st_val - float(strike))
        matches.append((exp_dt, strike_diff, tsym, str(item.get("token", "")), exch, st_val))
    if not matches:
        return None
    matches.sort(key=lambda x: (x[0], x[1]))
    exp_dt, _, tradingsymbol, token, exch, matched_strike = matches[0]
    days_left = max(0.08, float((exp_dt - now_date).days))
    return {
        "symbol": tradingsymbol,
        "token": token,
        "exch": exch,
        "strike": matched_strike,
        "days_to_exp": days_left,
    }


def fetch_live_option_ltp(smart, opt_meta):
    if not (smart and opt_meta):
        return None
    try:
        time.sleep(0.30)
        res = smart.ltpData(opt_meta["exch"], opt_meta["symbol"], opt_meta["token"])
        if isinstance(res, dict) and res.get("status") and res.get("data"):
            ltp = float(res["data"].get("ltp", 0))
            if ltp > 0:
                return ltp
    except Exception:
        pass
    return None


def fetch_mcx_angel_df(smart, name, interval="FIFTEEN_MINUTE", days=7):
    if not smart:
        return name, None
    base = ANGEL_MCX_MAP.get(name.upper())
    contract = resolve_mcx_contract(base) if base else None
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
            time.sleep(API_CALL_GAP + (attempt * 1.2) + random.uniform(0.2, 0.5))
            res = smart.getCandleData(params)
            if isinstance(res, dict) and not res.get("status"):
                msg = str(res.get("message", "")).lower()
                if any(k in msg for k in ("rate", "many", "ab1021", "access denied")):
                    time.sleep(4.0 * (2 ** attempt) + random.uniform(0.3, 1.0))
                    continue
            rows = res.get("data") if isinstance(res, dict) else None
            if not rows:
                continue
            df = pd.DataFrame(rows, columns=["DateTime", "Open", "High", "Low", "Close", "Volume"])
            for col in ["Open", "High", "Low", "Close", "Volume"]:
                df[col] = pd.to_numeric(df[col], errors="coerce")
            return contract["label"], df.dropna()
        except Exception:
            time.sleep(2.0 * (attempt + 1))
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
    if exp.month == 1 and exp.day == 26 and exp.year == 2027:
        exp = exp - timedelta(days=1)
    days_left = (exp.date() - now.date()).days
    is_e4 = (days_left <= 5) and (category == "STOCK_OPT")
    if days_left <= 5:
        nm, ny = (1, now.year + 1) if now.month == 12 else (now.month + 1, now.year)
        exp = _last_weekday_of_month(ny, nm, 1)
        return f"{exp.strftime('%d %b %Y')} (Next Month • E-4 Safe)", is_e4
    return f"{exp.strftime('%d %b %Y')} (Monthly)", False


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"positions": {}, "offset": 0, "daily_date": "", "daily_count": 0}


def save_state(state):
    try:
        tmp = f"{STATE_FILE}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        os.replace(tmp, STATE_FILE)
    except Exception:
        pass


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
        payload["reply_parameters"] = {"message_id": int(reply_to_msg_id), "allow_sending_without_reply": True}
    try:
        r = HTTP.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", json=payload, timeout=15)
        time.sleep(1.5)
        if r.status_code == 200:
            return r.json().get("result", {}).get("message_id")
    except Exception as e:
        print(f"[TG ERR] {e}", flush=True)
    return None


def _get_grade_badge(score, adx_val, rvol_val):
    if score >= 85 and adx_val >= 25 and rvol_val >= 1.35:
        return "💎 <b>PLATINUM A+</b>"
    if score >= 75 and adx_val >= 20 and rvol_val >= 1.0:
        return "🌙🔥 <b>DIAMOND PRO</b>"
    return "⭐ <b>GOLD SETUP</b>"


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
    candle = detect_candle_pattern(df)
    fvg = detect_ict_fvg_displacement(df, cur_atr)
    is_ib = detect_inside_bar(df)
    in_kz = is_institutional_killzone(int(get_ist_now().strftime("%H%M")), is_mcx_or_global=(category == "MCX"))

    tp = (df["High"] + df["Low"] + df["Close"]) / 3.0
    v = vol.replace(0, np.nan)
    vwap_val = float((tp * v).iloc[-24:].sum() / v.iloc[-24:].sum()) if v.iloc[-24:].sum() > 0 else price

    avg_vol = float(vol.iloc[-21:-1].mean()) if len(vol) > 21 else float(vol.mean())
    last_vol = float(vol.iloc[-1])
    if category == "INDEX" and (avg_vol <= 0 or last_vol <= 0):
        rvol = 1.0
    else:
        rvol = (last_vol / avg_vol) if avg_vol > 0 else 1.0

    bull = (
        (20 if e9 > e21 else 0) + (15 if e21 > e50 else 0) + (15 if price > e200 else 0) +
        (10 if st_dir == 1 else 0) + (10 if price > vwap_val else 0) +
        (15 if 45 <= cur_rsi <= 82 else 0) + (10 if cur_adx >= MIN_ADX else 0) +
        (5 if rvol >= MIN_RVOL else 0)
    )
    bear = (
        (20 if e9 < e21 else 0) + (15 if e21 < e50 else 0) + (15 if price < e200 else 0) +
        (10 if st_dir == -1 else 0) + (10 if price < vwap_val else 0) +
        (15 if 18 <= cur_rsi <= 55 else 0) + (10 if cur_adx >= MIN_ADX else 0) +
        (5 if rvol >= MIN_RVOL else 0)
    )

    if candle in ("BULL_ENGULF", "BULL_PIN"):
        bull += 10
    elif candle in ("BEAR_ENGULF", "BEAR_PIN"):
        bear += 10
    if fvg == "BULL_FVG_RETEST":
        bull += 12
    elif fvg == "BEAR_FVG_RETEST":
        bear += 12
    elif fvg == "BULL_FVG":
        bull += 10
    elif fvg == "BEAR_FVG":
        bear += 10
    if is_ib:
        if bull > bear: bull += 6
        elif bear > bull: bear += 6
    if in_kz:
        if bull > bear: bull += 5
        elif bear > bull: bear += 5

    opt_type, score, bias = None, max(bull, bear), ""
    if bull >= MIN_LION_SCORE and bull > bear + 5 and cur_adx >= MIN_ADX and rvol >= MIN_RVOL:
        opt_type, score, bias = "CE", min(100, bull), "BULLISH RALLY"
        strike = math.floor(price / step) * step
        spot_risk = 1.5 * cur_atr
        htf_ok = price > e200
        ultra_tags = detect_ultra_quant_confluences(df, "BUY")
    elif bear >= MIN_LION_SCORE and bear > bull + 5 and cur_adx >= MIN_ADX and rvol >= MIN_RVOL:
        opt_type, score, bias = "PE", min(100, bear), "BEARISH CRASH"
        strike = math.ceil(price / step) * step
        spot_risk = 1.5 * cur_atr
        htf_ok = price < e200
        ultra_tags = detect_ultra_quant_confluences(df, "SELL")
    else:
        return None

    if ultra_tags:
        score = min(100, score + (5 * len(ultra_tags)))

    if isinstance(step, int) or step == int(step):
        strike = int(strike)

    exp_lbl, is_e4 = get_expiry_info(sym, category)
    if category == "MCX" and contract_label:
        exp_lbl = f"{contract_label} • {exp_lbl}"
    is_carry = bool(htf_ok and cur_adx >= 25 and score >= 82 and not is_banned and not is_e4)

    return {
        "sym": sym, "category": category, "opt_type": opt_type, "strike": strike,
        "score": score, "bias": bias, "spot": price, "spot_risk": spot_risk,
        "adx": cur_adx, "rsi": cur_rsi, "rvol": rvol, "lot": lot,
        "exp_lbl": exp_lbl, "is_carry": is_carry, "candle": candle,
        "fvg": fvg, "is_ib": is_ib, "in_kz": in_kz, "ultra_tags": ultra_tags,
    }


def _calc_option_levels(opt_entry, spot_risk=None):
    if spot_risk and spot_risk > 0:
        raw_risk = spot_risk * 0.50
        opt_risk = max(opt_entry * 0.12, min(opt_entry * 0.25, raw_risk))
    else:
        opt_risk = opt_entry * 0.18

    sl = max(0.05, round(opt_entry - opt_risk, 2))
    t1 = round(opt_entry + 1.0 * opt_risk, 2)
    t2 = round(opt_entry + 1.8 * opt_risk, 2)
    t3 = round(opt_entry + 2.8 * opt_risk, 2)
    t4 = round(opt_entry + 4.0 * opt_risk, 2)
    return sl, t1, t2, t3, t4


def manage_option_position(smart, positions, key, is_eod_window, now_ts):
    pos = positions.get(key)
    if not pos or pos.get("cooldown_until", 0) > now_ts or pos.get("status") != "OPEN":
        return

    opt_meta = pos.get("opt_meta")
    cur_opt_ltp = fetch_live_option_ltp(smart, opt_meta) if opt_meta else None
    if not cur_opt_ltp:
        return

    entry, sl = float(pos["entry"]), float(pos["sl"])
    label, base_mid, base_stamp = pos["label"], pos.get("msg_id"), pos.get("stamp", "")
    is_carry = pos.get("is_carry", False)
    pnl_pct = (cur_opt_ltp - entry) / entry * 100.0 if entry > 0 else 0.0

    def reply(msg):
        full = (f"↩️ <i>Base Call: {base_stamp}</i>\n" if base_stamp else "") + msg
        send_tg(full, reply_to_msg_id=base_mid)

    if is_eod_window and pos["category"] in ("INDEX", "STOCK_OPT") and not is_carry:
        positions[key] = {"cooldown_until": now_ts + COOLDOWN_SEC}
        reply(f"<blockquote>⏰ <b>3:15 PM EOD AUTO-CLOSE — {label}</b> ({pnl_pct:+.1f}% Option)\n📍 Buy: <b>₹{entry:,.2f}</b> → Exit: <b>₹{cur_opt_ltp:,.2f}</b></blockquote>")
        return

    if cur_opt_ltp <= sl:
        t_done = [f"T{i}" for i in range(1, 5) if pos.get(f"t{i}_hit")]
        done_line = f"\n✅ Already Hit: <b>{', '.join(t_done)}</b> (Partial Profit Booked)" if t_done else ""
        sl_lbl = "TRAILING SL HIT (PROFIT)" if pos.get("t2_hit") else ("COST-TO-COST EXIT (T1 DONE)" if pos.get("t1_hit") else "OPTION SL HIT")
        positions[key] = {"cooldown_until": now_ts + COOLDOWN_SEC}
        reply(
            f"<blockquote>🛑 <b>{sl_lbl} — {label}</b> ({pnl_pct:+.1f}% Option)\n"
            f"📍 Buy: <b>₹{entry:,.2f}</b> → Exit: <b>₹{cur_opt_ltp:,.2f}</b> (SL: ₹{sl:,.2f}){done_line}</blockquote>"
        )
        return

    for i in range(1, 5):
        if pos.get(f"t{i}_hit"): continue
        tv = float(pos[f"t{i}"])
        if cur_opt_ltp >= tv:
            pos[f"t{i}_hit"] = True
            if i == 1:
                pos["sl"] = entry
                reply(f"<blockquote>🎯🔥 <b>OPTION T1 HIT — {label}</b> ({pnl_pct:+.1f}%)\n📍 Buy: <b>₹{entry:,.2f}</b> → Now: <b>₹{cur_opt_ltp:,.2f}</b> | Trail SL → <b>Cost (₹{entry:,.2f})</b></blockquote>")
            elif i == 2:
                pos["sl"] = pos["t1"]
                reply(f"<blockquote>💰🔥 <b>OPTION T2 HIT — {label}</b> ({pnl_pct:+.1f}%)\n📍 Buy: <b>₹{entry:,.2f}</b> → Now: <b>₹{cur_opt_ltp:,.2f}</b> | Trail SL → <b>T1 (₹{pos['t1']:,.2f})</b></blockquote>")
            elif i == 3:
                pos["sl"] = pos["t2"]
                reply(f"<blockquote>🚀🔥 <b>OPTION T3 HIT — {label}</b> ({pnl_pct:+.1f}%)\n📍 Buy: <b>₹{entry:,.2f}</b> → Now: <b>₹{cur_opt_ltp:,.2f}</b> | Trail SL → <b>T2 (₹{pos['t2']:,.2f})</b></blockquote>")
            elif i == 4:
                positions[key] = {"cooldown_until": now_ts + COOLDOWN_SEC}
                reply(f"<blockquote>🏆🔥 <b>OPTION T4 FULL HIT — {label}</b> ({pnl_pct:+.1f}%)\n📍 Buy: <b>₹{entry:,.2f}</b> → Exit: <b>₹{cur_opt_ltp:,.2f}</b> | FULL BOOK!</blockquote>")
                return


def _process_signal(smart, state, positions, key, sym, cat, sig, is_eod_window, now_ts, stamp, hhmm):
    if positions.get(key, {}).get("status") == "OPEN":
        manage_option_position(smart, positions, key, is_eod_window, now_ts)
        return
    if not sig or is_eod_window or positions.get(key, {}).get("cooldown_until", 0) > now_ts:
        return
    if MAX_DAILY_SIGNALS is not None and state.get("daily_count", 0) >= MAX_DAILY_SIGNALS:
        return

    ok_d, d_reason = check_diamond_rules(
        sym, sig["opt_type"], sig["rvol"], sig["adx"], hhmm,
        is_mcx=(cat == "MCX"), mode="INTRADAY", score=sig["score"]
    )
    if not ok_d:
        print(f"[FILTER] {sym}: {d_reason}", flush=True)
        return

    opt_meta = find_option_contract(sym, sig["strike"], sig["opt_type"], cat)
    opt_ltp = fetch_live_option_ltp(smart, opt_meta) if opt_meta else None

    use_strike = opt_meta["strike"] if (opt_meta and opt_meta.get("strike")) else sig["strike"]
    strike_str = int(use_strike) if float(use_strike) == int(use_strike) else use_strike
    days_to_exp = float(opt_meta["days_to_exp"]) if (opt_meta and opt_meta.get("days_to_exp")) else 1.0

    g_info = analyze_gamma_blast(
        smart,
        opt_meta["exch"] if opt_meta else ("MCX" if cat == "MCX" else "NFO"),
        f"{sym}_{strike_str}",
        opt_meta["token"] if (opt_meta and sig["opt_type"] == "CE") else "",
        opt_meta["token"] if (opt_meta and sig["opt_type"] == "PE") else "",
        sig["spot"],
        float(use_strike),
        sig["opt_type"],
        days_to_exp=days_to_exp,
    )

    label = f"{sym} {strike_str} {sig['opt_type']}"
    icon = "👑💎🟢" if sig["opt_type"] == "CE" else "👑💎🔴"
    grade = _get_grade_badge(sig["score"], sig["adx"], sig["rvol"])
    mode_lbl = "🦁🔥 <b>STRONG HOLD / CARRY FORWARD</b>" if sig["is_carry"] else "⚡ <b>INTRADAY ONLY</b>"
    lot_txt = f" | 📦 Lot: <b>{sig['lot']}</b>" if sig["lot"] else ""

    corr_warn = check_corr_option(positions, sym, sig["opt_type"])
    corr_line = f"\n⚠️ <b>CORRELATED TRADE: Same bet open in {corr_warn}</b>" if corr_warn else ""

    extra_tags = list(sig.get("ultra_tags", []))
    if sig.get("fvg"): extra_tags.append(sig["fvg"])
    if sig.get("is_ib"): extra_tags.append("INSIDE_BAR")
    if sig.get("in_kz"): extra_tags.append("KZ-PRIME")
    if sig.get("candle"): extra_tags.append(sig["candle"])
    extra_line = f" | ⚡ <b>{' • '.join(extra_tags[:5])}</b>" if extra_tags else ""

    if opt_ltp and opt_ltp > 0:
        sl, t1, t2, t3, t4 = _calc_option_levels(opt_ltp, spot_risk=sig["spot_risk"])
        lot_cost = opt_ltp * sig["lot"] if sig["lot"] else 0
        contract_line = f"🧾 <code>{opt_meta['symbol']}</code>\n" if opt_meta else ""
        price_block = (
            f"{contract_line}"
            f"📍 <b>OPTION BUY @ ₹{opt_ltp:,.2f}</b>" + (f" (1 Lot ≈ <b>₹{lot_cost:,.0f}</b>)" if lot_cost else "") + "\n"
            f"🛑 <b>OPTION SL: ₹{sl:,.2f}</b>\n"
            f"🎯 <b>T1: ₹{t1:,.2f}</b> | <b>T2: ₹{t2:,.2f}</b>\n"
            f"🚀 <b>T3: ₹{t3:,.2f}</b> | 🏆 <b>T4: ₹{t4:,.2f}</b>\n"
        )
        pos_entry = opt_ltp
    else:
        sl = t1 = t2 = t3 = t4 = 0.0
        pos_entry = 0.0
        price_block = (
            f"📍 <b>OPTION BUY:</b> <i>Check broker chain CMP (ATM/1-ITM)</i>\n"
            f"🛑 <b>OPTION SL:</b> <b>-18%</b> | 🎯 <b>T1: +18%</b> | <b>T2: +32%</b> | <b>T3: +50%</b> | 🏆 <b>T4: +72%</b>\n"
        )

    card = (
        f"<blockquote>"
        f"{icon} <b>BUY {label}</b> ({cat}) • {grade}\n"
        f"{mode_lbl}{corr_line}\n"
        f"🏆 Score: <b>{sig['score']}/100</b>{extra_line} | 📅 Exp: <b>{sig['exp_lbl']}</b>{lot_txt}\n\n"
        f"{price_block}"
        f"{g_info.get('summary_html', '')}\n"
        f"<i>(Ref Spot/Fut: ₹{sig['spot']:,.2f} | ADX: {sig['adx']:.1f} | RVOL: {sig['rvol']:.2f}x)</i>"
        f"</blockquote>"
    )
    mid = send_tg(card)
    state["daily_count"] = int(state.get("daily_count", 0)) + 1
    if pos_entry > 0:
        positions[key] = {
            "status": "OPEN", "category": cat, "label": label,
            "opt_type": sig["opt_type"], "opt_meta": opt_meta,
            "entry": pos_entry, "sl": sl,
            "t1": t1, "t2": t2, "t3": t3, "t4": t4,
            "is_carry": sig["is_carry"], "msg_id": mid, "stamp": stamp,
        }
    print(f"[OPTION SENT #{state['daily_count']}] {label} | Option Buy: {opt_ltp} | Score {sig['score']}", flush=True)


def main():
    now_ist = get_ist_now()
    hhmm = now_ist.hour * 100 + now_ist.minute
    is_eod_window = (1515 <= hhmm <= 1535)
    now_ts = time.time()
    today_str = now_ist.strftime("%Y-%m-%d")
    stamp = now_ist.strftime("%d %b %Y • %I:%M %p IST")

    state = load_state()
    if state.get("daily_date") != today_str:
        state["daily_date"] = today_str
        state["daily_count"] = 0
    positions = state.setdefault("positions", {})
    offset = int(state.get("offset", 0))
    ban_set = get_fo_ban_set()

    smart = get_angel_session()
    regime = get_nifty_regime()
    print(f"[OPTIONS KING] Regime: {regime} | Daily Calls: {state['daily_count']} (UNLIMITED) | IST: {hhmm}", flush=True)

    mcx_scanned = 0
    if now_ist.weekday() < 5 and 900 <= hhmm <= 2350 and smart:
        for sym, spec in MCX_SPECS.items():
            c_label, m_df = fetch_mcx_angel_df(smart, sym)
            if m_df is None or len(m_df) < 60:
                continue
            mcx_scanned += 1
            sig = analyze_lion_option(sym, m_df, spec["step"], spec["lot"], "MCX", contract_label=c_label)
            _process_signal(smart, state, positions, f"MCX:{sym}", sym, "MCX", sig, False, now_ts, stamp, hhmm)

    nse_scanned = 0
    if now_ist.weekday() < 5 and 915 <= hhmm <= 1545:
        idx_items = [(sym, spec["ticker"], spec["step"], spec["lot"], "INDEX") for sym, spec in INDEX_SPECS.items()]
        idx_map = chunked_download([x[1] for x in idx_items], period="10d", interval="15m")

        fo_lots = fetch_all_fo_lots()
        all_fo_syms = sorted(fo_lots.keys())
        active_stock_syms = [k.split(":", 1)[1] for k, v in positions.items() if k.startswith("STOCK_OPT:") and v.get("status") == "OPEN"]
        rot_slice = all_fo_syms[offset:offset + ROTATE_BATCH_SIZE]
        state["offset"] = 0 if (offset + ROTATE_BATCH_SIZE >= len(all_fo_syms)) else (offset + ROTATE_BATCH_SIZE)

        stk_items = []
        for sym in list(dict.fromkeys(active_stock_syms + rot_slice)):
            if sym in ban_set and sym not in active_stock_syms:
                continue
            stk_items.append((sym, f"{sym}.NS", None, fo_lots.get(sym, 0), "STOCK_OPT"))

        stk_map = chunked_download([x[1] for x in stk_items], period="10d", interval="15m")
        df_map = {**idx_map, **stk_map}
        scan_items = idx_items + stk_items
        nse_scanned = len(df_map)

        for sym, ticker, fixed_step, lot, cat in scan_items:
            df = df_map.get(ticker)
            if df is None or len(df) < 60:
                continue
            cur_price = float(df["Close"].iloc[-1])
            step = fixed_step if fixed_step else auto_strike_step(cur_price)
            sig = analyze_lion_option(sym, df, step, lot, cat, is_banned=(sym in ban_set))
            _process_signal(smart, state, positions, f"{cat}:{sym}", sym, cat, sig, is_eod_window, now_ts, stamp, hhmm)

    print(f"[OPTIONS KING DONE] Regime: {regime} | MCX: {mcx_scanned}/6 | NSE/IDX: {nse_scanned}", flush=True)
    save_state(state)


if __name__ == "__main__":
    main()
