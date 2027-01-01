import os
import io
import json
import time
import math
import html
import random
import warnings
import xml.etree.ElementTree as ET
from urllib.parse import quote
from datetime import datetime, timezone, timedelta

import pyotp
import requests
import numpy as np
import pandas as pd
import yfinance as yf
from SmartApi import SmartConnect

from contract_resolver import resolve_mcx_contract

try:
    from diamond_filters import check_diamond_rules
except Exception:
    check_diamond_rules = None

try:
    from focus_engine import (
        FOCUS_CHAT_ID, load_focus_state, save_focus_state,
        calc_efficiency_ratio, calc_van_tharp_qty,
        get_expiry_and_compliance_note, get_hold_or_intraday_verdict,
        can_enter_focus, record_focus_entry, record_focus_target_hit, record_focus_exit,
    )
except Exception:
    FOCUS_CHAT_ID = os.getenv("FOCUS_CHAT_ID", "").strip()
    load_focus_state = None

warnings.filterwarnings("ignore")

# ==============================================================================
# 1. CONFIGURATION & DUAL-CHAT (MY ALERT + DHAVAL SETUP + FOCUS DESK)
#    MASTER CHAKRAVARTI ULTRA — POC + EQH/EQL + DONCHIAN + IBS + CORR GUARD
# ==============================================================================
TG_TOKEN = (os.getenv("TG_TOKEN") or os.getenv("TELEGRAM_TOKEN") or "").strip()
PERSONAL_CHAT_ID = (os.getenv("TG_CHAT_ID") or os.getenv("TELEGRAM_CHAT_ID") or "").strip()
GROUP_CHAT_ID = os.getenv("GROUP_CHAT_ID", "-1005626177574").strip()

TOPICS = {
    "MCX": 2,
    "NSE": 4,
    "BSE": 4,
    "INDEX": 4,
    "GLOBAL": 6,
    "CRYPTO": 6,
    "LONGTERM": 8,
}

CORR_GROUPS = {
    "INDEX": ("NIFTY", "BANKNIFTY", "SENSEX"),
    "BULLION": ("GOLD", "SILVER"),
    "CRYPTO": ("BTC", "ETH", "BNB", "SOL"),
}

PERSONAL_MIN_GAP_SEC = 1.1
GROUP_MIN_GAP_SEC = 3.1
LAST_SENT_BY_CHAT = {}

POSITIONS_FILE = "positions.json"
MSG_LOG_FILE = "message_log.json"
IST = timezone(timedelta(hours=5, minutes=30))

CAPITAL_INR = 100000.0
RISK_PCT = 1.0
MAX_EXT_50EMA_PCT = 10.0
REVERSAL_MIN_SCORE = 70
SUPER_SCORE = 85

ENABLE_LIVE_PRICE_FOLLOW = True
PRICE_FOLLOW_MIN_PCT = 0.25
PRICE_FOLLOW_COOLDOWN_SEC = 600

EVENT_ONLY_MODE = True
SUMMARY_INTERVAL_SEC = 900
AUTO_DELETE_HOURS = 46
SL_COOLDOWN_SEC = 1800
GLOBAL_INTERVAL_SEC = 600
LOOP_CYCLES = 2
LOOP_SLEEP_SEC = 150
API_CALL_GAP = 2.0
NSE_BAN_URL = "https://nsearchives.nseindia.com/content/fo/fo_secban.csv"
NSE_EQUITY_CSV_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
BROAD_BATCH_SIZE = 150

BINANCE_PUBLIC_BASE = "https://data-api.binance.vision/api/v3/klines"
BINANCE_SYMBOL_MAP = {
    "BTC": "BTCUSDT",
    "ETH": "ETHUSDT",
    "BNB": "BNBUSDT",
    "SOL": "SOLUSDT",
}

WEB_HTTP = requests.Session()
WEB_HTTP.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
NEWS_CACHE = {}

INDIAN_INDICES = {"NIFTY": "^NSEI", "BANKNIFTY": "^NSEBANK", "SENSEX": "^BSESN"}
INDEX_LOT_SIZES = {"NIFTY": 65, "BANKNIFTY": 30, "SENSEX": 25}

CORE_NSE_STOCKS = [
    "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS", "INFY.NS",
    "SBIN.NS", "BHARTIARTL.NS", "ITC.NS", "LT.NS", "KOTAKBANK.NS",
    "AXISBANK.NS", "TATASTEEL.NS", "SUNPHARMA.NS", "DRREDDY.NS", "TITAN.NS",
    "TRENT.NS", "ETERNAL.NS", "BEL.NS", "HAL.NS", "ADANIENT.NS",
    "ADANIPORTS.NS", "BAJFINANCE.NS", "MARUTI.NS", "M&M.NS", "NTPC.NS",
    "POWERGRID.NS", "COALINDIA.NS", "ONGC.NS", "HINDALCO.NS", "JSWSTEEL.NS",
    "WIPRO.NS", "HCLTECH.NS", "TECHM.NS", "ULTRACEMCO.NS", "ASIANPAINT.NS",
    "NESTLEIND.NS", "INDUSINDBK.NS", "BANKBARODA.NS", "PNB.NS", "DLF.NS",
    "VEDL.NS", "SIEMENS.NS", "ABB.NS", "CGPOWER.NS", "IRCTC.NS", "TVSMOTOR.NS",
    "CROMPTON.NS", "DIVISLAB.NS", "KALYANKJIL.NS", "GLENMARK.NS", "BOSCHLTD.NS",
    "DIXON.NS", "POLYCAB.NS", "VOLTAS.NS", "HAVELLS.NS", "CUMMINSIND.NS",
    "LUPIN.NS", "CIPLA.NS", "AUROPHARMA.NS", "PERSISTENT.NS", "COFORGE.NS",
    "MUTHOOTFIN.NS", "CHOLAFIN.NS", "SHRIRAMFIN.NS", "PFC.NS", "RECLTD.NS",
    "TATAPOWER.NS", "BHEL.NS", "SAIL.NS", "LTF.NS", "DATAPATTNS.NS",
    "BSE.NS", "CDSL.NS", "MCX.NS", "JIOFIN.NS", "SUZLON.NS",
    "LAURUSLABS.NS", "BIOCON.NS", "MANAPPURAM.NS", "NATIONALUM.NS", "CANBK.NS",
    "FEDERALBNK.NS", "IDFCFIRSTB.NS", "RBLBANK.NS", "BANDHANBNK.NS", "DABUR.NS",
]

CORE_BSE_STOCKS = [
    "RELIANCE.BO", "TCS.BO", "HDFCBANK.BO", "ICICIBANK.BO", "SBIN.BO",
    "INFY.BO", "BHARTIARTL.BO", "LT.BO", "TATAPOWER.BO", "SUZLON.BO",
    "JIOFIN.BO", "ETERNAL.BO", "TRENT.BO", "DIXON.BO", "HAL.BO",
    "BEL.BO", "CDSL.BO", "MCX.BO", "IRCTC.BO", "PFC.BO",
    "RECLTD.BO", "CROMPTON.BO", "DIVISLAB.BO", "KALYANKJIL.BO", "GLENMARK.BO",
]

COMMODITIES = {
    "GOLD": "GC=F",
    "SILVER": "SI=F",
    "CRUDEOIL": "CL=F",
    "NATGAS": "NG=F",
    "COPPER": "HG=F",
    "ZINC": "ZNC=F",
    "LEAD": "PB=F",
    "ALUMINIUM": "ALI=F",
}
ANGEL_MCX_MAP = {
    "GOLD": "GOLD",
    "SILVER": "SILVER",
    "CRUDEOIL": "CRUDEOIL",
    "NATGAS": "NATURALGAS",
    "COPPER": "COPPER",
    "ZINC": "ZINC",
    "LEAD": "LEAD",
    "ALUMINIUM": "ALUMINIUM",
}
MCX_LOT_SIZES = {
    "GOLD": 100, "SILVER": 30, "CRUDEOIL": 100, "NATGAS": 1250,
    "COPPER": 2500, "ZINC": 5000, "LEAD": 5000, "ALUMINIUM": 5000,
}
CRYPTO_MARKETS = {"BTC": "BTC-USD", "ETH": "ETH-USD", "BNB": "BNB-USD", "SOL": "SOL-USD"}

NEWS_QUERY_MAP = {
    "GOLD": "gold price XAUUSD OR COMEX OR MCX",
    "SILVER": "silver price XAGUSD OR COMEX OR MCX",
    "CRUDEOIL": "crude oil price WTI OR Brent",
    "NATGAS": "natural gas price futures",
    "COPPER": "copper price futures LME OR COMEX",
    "ZINC": "zinc price futures MCX OR LME",
    "LEAD": "lead price futures MCX OR LME",
    "ALUMINIUM": "aluminium price futures MCX OR LME",
    "BTC": "bitcoin BTC price crypto",
    "ETH": "ethereum ETH price crypto",
    "BNB": "binance coin BNB crypto",
    "SOL": "solana SOL crypto",
    "ETERNAL": "Eternal Zomato share price NSE",
}

IMPACT_WORDS = ("fed", "rbi", "rate", "cut", "hike", "inflation", "cpi", "gdp", "war", "crash", "surge", "rally", "ban", "sec", "etf", "earnings", "profit", "loss", "tariff", "opec", "sanction", "hack", "record", "billion", "trillion")
BULLISH_NEWS_WORDS = ("surge", "rally", "jump", "soar", "record high", "gain", "buy", "upgrade", "profit", "beat", "bullish", "breakout", "rate cut", "approval", "inflow")
BEARISH_NEWS_WORDS = ("crash", "fall", "drop", "plunge", "slump", "loss", "miss", "downgrade", "bearish", "ban", "sanction", "war", "hack", "rate hike", "outflow", "selloff")


def fetch_full_nse_bse_universe():
    nse_tickers = []
    try:
        r = WEB_HTTP.get(NSE_EQUITY_CSV_URL, timeout=12)
        if r.status_code == 200 and "SYMBOL" in r.text[:200]:
            df_eq = pd.read_csv(io.StringIO(r.text))
            df_eq.columns = [c.strip() for c in df_eq.columns]
            if "SERIES" in df_eq.columns and "SYMBOL" in df_eq.columns:
                eq = df_eq[df_eq["SERIES"].astype(str).str.strip() == "EQ"]["SYMBOL"].astype(str).str.strip()
                nse_tickers = list(dict.fromkeys([f"{s}.NS" for s in eq if s.isalpha() or "-" in s or "&" in s]))
    except Exception as e:
        print(f"[NSE/BSE UNIVERSE WARN] {e}", flush=True)
    bse_broad = [t.replace(".NS", ".BO") for t in nse_tickers[:600]]
    return list(dict.fromkeys(nse_tickers + CORE_BSE_STOCKS + bse_broad))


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
        print(f"[ANGEL LOGIN ERROR] {e}", flush=True)
    return None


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
        "exchange": contract["exchange"], "symboltoken": contract["token"],
        "interval": interval,
        "fromdate": (now_ist - timedelta(days=days)).strftime("%Y-%m-%d %H:%M"),
        "todate": now_ist.strftime("%Y-%m-%d %H:%M"),
    }
    for attempt in range(3):
        try:
            time.sleep(API_CALL_GAP + (attempt * 1.2) + random.uniform(0.2, 0.6))
            res = smart.getCandleData(params)
            if isinstance(res, dict) and not res.get("status"):
                msg = str(res.get("message", "")).lower()
                err_code = str(res.get("errorcode", "")).lower()
                if any(k in msg or k in err_code for k in ("rate", "many", "ab1021", "access denied")):
                    wait_sec = 4.0 * (2 ** attempt) + random.uniform(0.3, 1.0)
                    time.sleep(wait_sec)
                    continue
            rows = res.get("data") if isinstance(res, dict) else None
            if not rows:
                continue
            df = pd.DataFrame(rows, columns=["DateTime", "Open", "High", "Low", "Close", "Volume"])
            for col in ["Open", "High", "Low", "Close", "Volume"]:
                df[col] = pd.to_numeric(df[col], errors="coerce")
            return contract["label"], df.dropna()
        except Exception:
            time.sleep(2.0 * (attempt + 1) + random.uniform(0.2, 0.6))
    return name, None


def fetch_binance_crypto_df(name, interval="15m", limit=220):
    symbol = BINANCE_SYMBOL_MAP.get(name.upper())
    if not symbol:
        return None
    try:
        r = WEB_HTTP.get(BINANCE_PUBLIC_BASE, params={"symbol": symbol, "interval": interval, "limit": limit}, timeout=10)
        if r.status_code == 200:
            rows = r.json()
            if isinstance(rows, list) and len(rows) >= 60:
                df = pd.DataFrame(rows, columns=["OpenTime", "Open", "High", "Low", "Close", "Volume", "CloseTime", "QAV", "Trades", "TBBV", "TBQV", "Ignore"])
                for col in ["Open", "High", "Low", "Close", "Volume"]:
                    df[col] = pd.to_numeric(df[col], errors="coerce")
                return df[["Open", "High", "Low", "Close", "Volume"]].dropna()
    except Exception:
        pass
    return None


def get_nse_fo_ban_set():
    banned = set()
    try:
        r = WEB_HTTP.get(NSE_BAN_URL, timeout=8)
        if r.status_code == 200:
            for ln in r.text.splitlines()[1:]:
                parts = ln.strip().split(",")
                if len(parts) >= 2 and parts[1].strip().isalpha():
                    banned.add(parts[1].strip().upper())
    except Exception:
        pass
    return banned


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


def batch_download(tickers, period="10d", interval="15m", retries=2, chunk_size=30):
    tickers = list(dict.fromkeys(tickers))
    if not tickers:
        return {}
    result = {}
    for i in range(0, len(tickers), chunk_size):
        chunk = tickers[i:i + chunk_size]
        for attempt in range(retries):
            try:
                raw = yf.download(tickers=chunk, period=period, interval=interval, group_by="ticker", threads=False, progress=False, auto_adjust=True)
                if raw is None or raw.empty:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                if len(chunk) == 1:
                    df = (raw[chunk[0]] if (isinstance(raw.columns, pd.MultiIndex) and chunk[0] in raw.columns.get_level_values(0)) else (raw.droplevel(0, axis=1) if isinstance(raw.columns, pd.MultiIndex) else raw)).dropna()
                    if not df.empty:
                        result[chunk[0]] = df
                else:
                    lvl0 = raw.columns.get_level_values(0)
                    for t in chunk:
                        if t in lvl0:
                            df = raw[t].dropna()
                            if not df.empty:
                                result[t] = df
                break
            except Exception:
                time.sleep(2.0 * (attempt + 1))
        time.sleep(0.35)
    return result


def fmt_inr(val):
    return f"₹{val:,.2f}"


def fmt_global(sym, val):
    return f"${val:,.2f}"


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
        tmp = f"{path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
    except Exception:
        pass


def _split_html_safe(text, max_len=3800):
    if not text or len(text) <= max_len:
        return [text]
    parts, cur = [], ""
    for block in text.split("\n\n"):
        if len(cur) + len(block) + 2 <= max_len:
            cur = f"{cur}\n\n{block}".strip()
        else:
            if cur: parts.append(cur)
            cur = block
    if cur: parts.append(cur)
    return parts if parts else [text]


def cleanup_old_messages(msg_log):
    now_ts, cutoff, kept = time.time(), AUTO_DELETE_HOURS * 3600, []
    for item in msg_log:
        if item.get("permanent", False) or (now_ts - item.get("ts", now_ts)) < cutoff:
            kept.append(item)
        else:
            try:
                WEB_HTTP.post(f"https://api.telegram.org/bot{TG_TOKEN}/deleteMessage", json={"chat_id": item.get("chat_id") or PERSONAL_CHAT_ID, "message_id": item["id"]}, timeout=10)
            except Exception:
                pass
    return kept


def _send_single_chat(url, chat_id, text, reply_id=None, topic_id=None, min_gap=1.1, label="TG"):
    elapsed = time.time() - LAST_SENT_BY_CHAT.get(chat_id, 0.0)
    if elapsed < min_gap:
        time.sleep(min_gap - elapsed)
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    if topic_id is not None: payload["message_thread_id"] = int(topic_id)
    if reply_id: payload["reply_parameters"] = {"message_id": int(reply_id), "allow_sending_without_reply": True}
    for _ in range(3):
        try:
            r = WEB_HTTP.post(url, json=payload, timeout=15)
            LAST_SENT_BY_CHAT[chat_id] = time.time()
            if r.status_code == 200:
                return r.json().get("result", {}).get("message_id")
            elif r.status_code == 429:
                time.sleep(r.json().get("parameters", {}).get("retry_after", 3) + 1)
            elif r.status_code == 400 and "can't parse entities" in r.text.lower():
                p2 = dict(payload); p2.pop("parse_mode", None)
                r2 = WEB_HTTP.post(url, json=p2, timeout=15)
                return r2.json().get("result", {}).get("message_id") if r2.status_code == 200 else None
            else:
                return None
        except Exception:
            time.sleep(1.2)
    return None


def send_telegram(text, msg_log=None, permanent=False, reply_to_msg_id=None, topic_id=None):
    if not TG_TOKEN:
        return {"personal": None, "group": None}
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    p_reply = reply_to_msg_id.get("personal") if isinstance(reply_to_msg_id, dict) else reply_to_msg_id
    g_reply = reply_to_msg_id.get("group") if isinstance(reply_to_msg_id, dict) else None
    result_ids = {"personal": None, "group": None}
    for idx, ch in enumerate(_split_html_safe(text, max_len=3800)):
        if PERSONAL_CHAT_ID:
            pmid = _send_single_chat(url, PERSONAL_CHAT_ID, ch, reply_id=p_reply if idx == 0 else None, min_gap=PERSONAL_MIN_GAP_SEC, label="PERSONAL")
            if pmid:
                result_ids["personal"] = pmid
                if msg_log is not None: msg_log.append({"id": pmid, "chat_id": PERSONAL_CHAT_ID, "ts": time.time(), "permanent": permanent})
        if GROUP_CHAT_ID and GROUP_CHAT_ID != PERSONAL_CHAT_ID:
            gmid = _send_single_chat(url, GROUP_CHAT_ID, ch, reply_id=g_reply if idx == 0 else None, topic_id=topic_id, min_gap=GROUP_MIN_GAP_SEC, label="GROUP")
            if gmid:
                result_ids["group"] = gmid
                if msg_log is not None: msg_log.append({"id": gmid, "chat_id": GROUP_CHAT_ID, "ts": time.time(), "permanent": permanent})
    return result_ids


def get_macro_data():
    vix_num, vix_val, dxy_chg, dxy_val, usdinr_rate, fg_txt = 14.0, "-", 0.0, "-", 85.00, "-"
    m = batch_download(["^INDIAVIX", "DX-Y.NYB", "INR=X"], period="5d", interval="1d")
    if "^INDIAVIX" in m and len(m["^INDIAVIX"]) >= 1:
        vix_num = float(m["^INDIAVIX"]["Close"].iloc[-1])
        vix_val = f"{vix_num:.1f}"
    if "DX-Y.NYB" in m and len(m["DX-Y.NYB"]) >= 1:
        d_close = m["DX-Y.NYB"]["Close"]
        d_now = float(d_close.iloc[-1])
        d_prev = float(d_close.iloc[-2]) if len(d_close) >= 2 else d_now
        dxy_chg = ((d_now - d_prev) / d_prev * 100.0) if d_prev > 0 else 0.0
        dxy_val = f"{d_now:.2f} ({dxy_chg:+.2f}%)"
    if "INR=X" in m and len(m["INR=X"]) >= 1:
        usdinr_rate = float(m["INR=X"]["Close"].iloc[-1])
    try:
        fg = WEB_HTTP.get("https://api.alternative.me/fng/?limit=1", timeout=8).json()
        if fg.get("data"): fg_txt = f"{fg['data'][0]['value']} ({fg['data'][0]['value_classification']})"
    except Exception:
        pass
    return vix_num, vix_val, dxy_chg, dxy_val, usdinr_rate, fg_txt


def get_latest_news_title(ticker, display_name=""):
    key = display_name.upper().split()[0] if display_name else ticker
    if key in NEWS_CACHE: return NEWS_CACHE[key]
    found = ""
    try:
        q = NEWS_QUERY_MAP.get(key, display_name or ticker.replace(".NS", "").replace(".BO", ""))
        r = WEB_HTTP.get(f"https://news.google.com/rss/search?q={quote(f'{q} when:1d', safe='')}&hl=en-IN&gl=IN&ceid=IN:en", timeout=8)
        if r.status_code == 200:
            item = ET.fromstring(r.content).find(".//item")
            if item is not None:
                title = (item.findtext("title", "") or "").split(" - ")[0].strip()
                found = title[:90] + ("..." if len(title) > 90 else "")
    except Exception:
        pass
    NEWS_CACHE[key] = found
    return found


def format_news_badge(title):
    if not title: return ""
    tl = title.lower()
    b = sum(1 for w in BULLISH_NEWS_WORDS if w in tl)
    s = sum(1 for w in BEARISH_NEWS_WORDS if w in tl)
    sent = "BULLISH 🟢" if b > s else ("BEARISH 🔴" if s > b else "NEUTRAL ⚪")
    return f"{'🗞️🔥' if any(w in tl for w in IMPACT_WORDS) else '📰'} [{sent}] <i>{html.escape(title)}</i>"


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


def ttm_squeeze(df, n=20):
    c = df["Close"]
    b, std, ka = c.rolling(n).mean(), c.rolling(n).std(), atr(df, n)
    return bool(((b + 2.0 * std).iloc[-1] < (b + 1.5 * ka).iloc[-1]) and ((b - 2.0 * std).iloc[-1] > (b - 1.5 * ka).iloc[-1]))


def detect_vcp(a14, vol, rvol):
    if len(a14) < 12 or len(vol) < 12: return False
    vol_sma = vol.rolling(20).mean()
    return bool(float(a14.iloc[-2]) < (float(a14.iloc[-11]) * 0.90) and (not np.isnan(vol_sma.iloc[-11]) and float(vol_sma.iloc[-2]) < float(vol_sma.iloc[-11]) * 0.90) and rvol >= 1.2)


def liquidity_sweep(df, lb=15):
    if len(df) < lb + 3: return None
    ph, pl = df["High"].iloc[-(lb + 1):-1].max(), df["Low"].iloc[-(lb + 1):-1].min()
    last = df.iloc[-1]
    if last["Low"] < pl and last["Close"] > pl: return "BULL_SWEEP"
    if last["High"] > ph and last["Close"] < ph: return "BEAR_SWEEP"
    return None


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
    """
    10000% Ultra Confluence Engine:
    1) BOS_UP / BOS_DN (Break of Structure)
    2) FIB_GOLDEN (0.38 - 0.65 Fibonacci Retracement)
    3) POC_RETEST (Volume Profile Point of Control Retest ±0.25%)
    4) EQH_POOL / EQL_POOL (Equal Highs / Lows Liquidity Rejection)
    5) DONCHIAN_BO (20-bar High/Low Breakout)
    6) IBS_BULL / IBS_BEAR (Internal Bar Strength Mean Reversion)
    """
    if df is None or len(df) < 26 or side not in ("BUY", "SELL"):
        return []
    tags = []
    cur = df.iloc[-1]
    cur_close, cur_high, cur_low = float(cur["Close"]), float(cur["High"]), float(cur["Low"])

    # 1) BOS / CHoCH
    prev_swing_h = float(df["High"].iloc[-12:-2].max())
    prev_swing_l = float(df["Low"].iloc[-12:-2].min())
    if side == "BUY" and cur_close > prev_swing_h:
        tags.append("BOS_UP")
    elif side == "SELL" and cur_close < prev_swing_l:
        tags.append("BOS_DN")

    # 2) Fibonacci Golden Pocket (0.38 - 0.65)
    win20 = df.iloc[-20:]
    hi20, lo20 = float(win20["High"].max()), float(win20["Low"].min())
    rng20 = max(hi20 - lo20, 1e-6)
    retrace = ((hi20 - cur_close) / rng20) if side == "BUY" else ((cur_close - lo20) / rng20)
    if 0.38 <= retrace <= 0.65:
        tags.append("FIB_GOLDEN")

    # 3) Volume Profile POC (Point of Control) Retest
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

    # 4) Equal Highs / Equal Lows (EQH / EQL) Liquidity Pool
    highs = df["High"].iloc[-21:-1].values
    lows = df["Low"].iloc[-21:-1].values
    h_top = np.sort(highs)[-3:]
    l_bot = np.sort(lows)[:3]
    if side == "SELL" and h_top[-1] > 0 and (h_top[-1] - h_top[0]) / h_top[-1] <= 0.0020 and cur_high >= h_top[0]:
        tags.append("EQH_POOL")
    if side == "BUY" and l_bot[0] > 0 and (l_bot[-1] - l_bot[0]) / l_bot[0] <= 0.0020 and cur_low <= l_bot[-1]:
        tags.append("EQL_POOL")

    # 5) Donchian 20-bar Breakout
    prev20_hi = float(df["High"].iloc[-21:-1].max())
    prev20_lo = float(df["Low"].iloc[-21:-1].min())
    if side == "BUY" and cur_close >= prev20_hi:
        tags.append("DONCHIAN_BO")
    elif side == "SELL" and cur_close <= prev20_lo:
        tags.append("DONCHIAN_BO")

    # 6) Internal Bar Strength (IBS)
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


def check_correlated_exposure(positions, sym, side):
    clean = sym.upper().split()[0]
    for grp, members in CORR_GROUPS.items():
        if clean not in members:
            continue
        for k, v in positions.items():
            if not isinstance(v, dict) or v.get("side") != side:
                continue
            other = k.split(":", 1)[-1].upper()
            if other != clean and other in members:
                return f"{grp} ({other})"
    return None


def _get_conviction_badge(score, adx_val, rvol_val):
    if score >= 85 and adx_val >= 25 and rvol_val >= 1.35:
        return "💎 <b>PLATINUM A+</b>"
    if score >= 78 and adx_val >= 20 and rvol_val >= 1.0:
        return "🌙🔥 <b>DIAMOND PRO</b>"
    return "⭐ <b>GOLD SETUP</b>"


def analyze_df(name, ticker, df, min_score=70, atr_mult=2.0, data_src="YF", is_mcx_or_global=False, is_index=False):
    try:
        if df is None or len(df) < 60: return None
        if isinstance(df.columns, pd.MultiIndex): df = df.droplevel(0, axis=1)
        close, vol = df["Close"], df["Volume"]
        e9, e21, e50 = ema(close, 9), ema(close, 21), ema(close, 50)
        e200 = ema(close, 200) if len(df) >= 200 else e50
        r14, a14, adx14 = rsi(close, 14), atr(df, 14), adx(df, 14)
        st_dir = calc_supertrend_dir(df, length=25, mult=3.5)
        price = float(close.iloc[-1])
        ce9, ce21, ce50, ce200 = float(e9.iloc[-1]), float(e21.iloc[-1]), float(e50.iloc[-1]), float(e200.iloc[-1])
        cur_rsi = float(r14.iloc[-1]) if not np.isnan(r14.iloc[-1]) else 50.0
        cur_atr = float(a14.iloc[-1]) if not np.isnan(a14.iloc[-1]) else price * 0.01
        cur_adx = float(adx14.iloc[-1]) if not np.isnan(adx14.iloc[-1]) else 15.0
        tp = (df["High"] + df["Low"] + df["Close"]) / 3.0
        v = vol.replace(0, np.nan)
        vwap_val = float((tp * v).iloc[-24:].sum() / v.iloc[-24:].sum()) if v.iloc[-24:].sum() > 0 else price

        avg_vol = float(vol.iloc[-21:-1].mean()) if len(vol) > 21 else float(vol.mean())
        last_vol = float(vol.iloc[-1])
        if is_index and (avg_vol <= 0 or last_vol <= 0):
            rvol = 1.0
        else:
            rvol = (last_vol / avg_vol) if avg_vol > 0 else 1.0

        sqz, is_vcp, sweep = ttm_squeeze(df), detect_vcp(a14, vol, rvol), liquidity_sweep(df)
        candle = detect_candle_pattern(df)
        fvg = detect_ict_fvg_displacement(df, cur_atr)
        is_ib = detect_inside_bar(df)
        in_kz = is_institutional_killzone(int(get_ist_now().strftime("%H%M")), is_mcx_or_global=is_mcx_or_global)
        roc_10 = ((price / float(close.iloc[-11])) - 1) * 100 if len(close) > 11 else 0.0
        dist50_pct = (abs(price - ce50) / ce50 * 100.0) if ce50 > 0 else 0.0
        is_extended = dist50_pct > MAX_EXT_50EMA_PCT
        is_dip_buy = (cur_rsi <= 42 and price >= ce200 * 0.98)
        lt_status = "LONG TERM HOLD" if (price > ce200 and ce50 > ce200) else ("LONG TERM EXIT" if (price < ce200 and ce50 < ce200) else "SIDEWAYS")

        bull = (20 if ce9 > ce21 else 0) + (15 if ce21 > ce50 else 0) + (15 if price > ce200 else 0)
        bear = (20 if ce9 <= ce21 else 0) + (15 if ce21 <= ce50 else 0) + (15 if price <= ce200 else 0)
        if st_dir == 1: bull += 10
        elif st_dir == -1: bear += 10
        if price > vwap_val: bull += 10
        elif price < vwap_val: bear += 10
        if 52 <= cur_rsi <= 74: bull += 15
        elif 26 <= cur_rsi <= 48: bear += 15
        if cur_adx >= 20:
            bull += 10 if ce9 > ce21 else 0
            bear += 10 if ce9 <= ce21 else 0
        if rvol >= 1.5:
            bull += 10 if price >= float(df["Open"].iloc[-1]) else 0
            bear += 10 if price < float(df["Open"].iloc[-1]) else 0
        if sweep == "BULL_SWEEP": bull += 15
        elif sweep == "BEAR_SWEEP": bear += 15
        if candle in ("BULL_ENGULF", "BULL_PIN"): bull += 10
        elif candle in ("BEAR_ENGULF", "BEAR_PIN"): bear += 10
        if fvg == "BULL_FVG_RETEST": bull += 12
        elif fvg == "BEAR_FVG_RETEST": bear += 12
        elif fvg == "BULL_FVG": bull += 10
        elif fvg == "BEAR_FVG": bear += 10
        if is_ib:
            if bull > bear: bull += 6
            elif bear > bull: bear += 6
        if in_kz:
            if bull > bear: bull += 5
            elif bear > bull: bear += 5
        if is_vcp:
            bull += 5 if ce9 > ce21 else 0
            bear += 5 if ce9 <= ce21 else 0
        if is_dip_buy: bull += 5

        side, score = None, min(100, max(bull, bear))
        if not is_extended:
            if bull >= min_score and bull > bear + 12: side, score = "BUY", min(100, bull)
            elif bear >= min_score and bear > bull + 12: side, score = "SELL", min(100, bear)

        ultra_tags = detect_ultra_quant_confluences(df, side) if side else []
        if ultra_tags:
            score = min(100, score + (5 * len(ultra_tags)))

        tags = []
        tags.extend(ultra_tags)
        if fvg: tags.append(fvg)
        if is_ib: tags.append("INSIDE_BAR")
        if in_kz: tags.append("KZ-PRIME")
        if sweep: tags.append("SWEEP")
        if candle: tags.append(candle)
        if st_dir == 1 and side == "BUY": tags.append("ST-UP")
        elif st_dir == -1 and side == "SELL": tags.append("ST-DN")
        if is_vcp: tags.append("VCP")
        if sqz: tags.append("SQZ")
        if is_dip_buy and side == "BUY": tags.append("DIP")
        if rvol >= 1.8: tags.append(f"RVOL {rvol:.1f}x")
        if abs(roc_10) >= 1.5: tags.append("MOMENTUM")
        if not tags: tags.append("TREND")

        swing_low, swing_high = float(df["Low"].iloc[-8:].min()), float(df["High"].iloc[-8:].max())
        safe_qty = 0
        if side == "BUY":
            sl = min(price - atr_mult * cur_atr, swing_low - 0.5 * cur_atr)
            risk = max(price - sl, 0.8 * cur_atr)
            t1, t2, t3, t4, t5 = price + 0.8*risk, price + 1.4*risk, price + 2.0*risk, price + 2.8*risk, price + 3.8*risk
            safe_qty = max(1, math.floor((CAPITAL_INR * (RISK_PCT / 100.0)) / max(risk, 0.01)))
        elif side == "SELL":
            sl = max(price + atr_mult * cur_atr, swing_high + 0.5 * cur_atr)
            risk = max(sl - price, 0.8 * cur_atr)
            t1, t2, t3, t4, t5 = price - 0.8*risk, price - 1.4*risk, price - 2.0*risk, price - 2.8*risk, price - 3.8*risk
            safe_qty = max(1, math.floor((CAPITAL_INR * (RISK_PCT / 100.0)) / max(risk, 0.01)))
        else:
            sl = t1 = t2 = t3 = t4 = t5 = 0.0

        day_pct = ((price - float(close.iloc[-26])) / float(close.iloc[-26]) * 100.0) if (len(close) >= 26 and float(close.iloc[-26]) > 0) else 0.0
        htf_ok = (side == "BUY" and price > ce200) or (side == "SELL" and price < ce200)
        is_carry = bool(side and htf_ok and cur_adx >= 22 and score >= 80)

        return {
            "name": name, "ticker": ticker, "price": price, "side": side, "score": score,
            "tags": tags, "rsi": cur_rsi, "adx": cur_adx, "atr": cur_atr, "vwap": vwap_val,
            "rvol": rvol, "ema50": ce50, "ema200": ce200, "dist50": dist50_pct,
            "is_extended": is_extended, "lt_status": lt_status, "st_dir": st_dir,
            "data_src": data_src, "day_pct": day_pct, "htf_ok": htf_ok, "is_carry": is_carry,
            "safe_qty": safe_qty, "sl": sl, "t1": t1, "t2": t2, "t3": t3, "t4": t4, "t5": t5,
        }
    except Exception:
        return None


def _get_last_weekday_of_month(year, month, target_weekday):
    last_day = (datetime(year + 1, 1, 1, tzinfo=IST) if month == 12 else datetime(year, month + 1, 1, tzinfo=IST)) - timedelta(days=1)
    return last_day - timedelta(days=(last_day.weekday() - target_weekday) % 7)


def get_futures_expiry_badge(cat_label, ticker_name, is_banned=False):
    clean_sym = ticker_name.replace(" (BSE)", "").strip()
    if cat_label == "MCX": return "📊 <b>MCX FUT (Live Expiry Contract)</b>"
    if cat_label not in ("NSE", "BSE", "INDEX"): return "🌐 <b>GLOBAL / SPOT</b>"
    if not ((cat_label == "INDEX") or (f"{clean_sym}.NS" in CORE_NSE_STOCKS)): return "💵 <b>CASH ONLY</b>"
    if is_banned: return "🚫 <b>F&O BAN • CASH ONLY</b>"
    now = get_ist_now()
    wd = 3 if (cat_label == "BSE" or clean_sym == "SENSEX") else 1
    exp_dt = _get_last_weekday_of_month(now.year, now.month, wd)
    if exp_dt.year == 2027 and exp_dt.month == 1 and exp_dt.day == 26:
        exp_dt = exp_dt - timedelta(days=1)
    if now.date() > exp_dt.date():
        nm, ny = (1, now.year + 1) if now.month == 12 else (now.month + 1, now.year)
        exp_dt = _get_last_weekday_of_month(ny, nm, wd)
    return f"📊 <b>FUT/F&O OK • Exp: {exp_dt.strftime('%d %b %Y')}</b>"


def get_pro_tag(side, score, is_extended=False):
    if is_extended and not side: return "🟠⏳ <b>WAIT (EXT)</b>"
    if side == "BUY": return "🟩🚀 <b>SUPER BUY</b>" if score >= SUPER_SCORE else "🟢📈 <b>BUY</b>"
    if side == "SELL": return "🟥⚡ <b>SUPER SELL</b>" if score >= SUPER_SCORE else "🔴📉 <b>SELL</b>"
    return "⬜⏸️ <b>AVOID</b>"


def format_board_box(sym, r, ffn, pos=None, is_banned=False):
    ban_badge = " ⚠️ <b>F&O BAN</b>" if is_banned else ""
    vwap_tag = "↑VWAP" if r["price"] >= r["vwap"] else "↓VWAP"
    st_tag = "ST↑" if r.get("st_dir") == 1 else ("ST↓" if r.get("st_dir") == -1 else "")
    setup_short = " • ".join(r["tags"][:2])
    if pos and pos.get("side") in ("BUY", "SELL"):
        ps, entry = pos["side"], pos["entry"]
        pnl = ((r["price"] - entry) / entry * 100.0) if ps == "BUY" else ((entry - r["price"]) / entry * 100.0)
        hold_badge = "🟦⏳" if ps == "BUY" else "🟪⏳"
        nxt = next((f"T{i}: {ffn(pos[f't{i}'])}" for i in range(1, 6) if not pos.get(f"t{i}_hit", False) and pos.get(f"t{i}")), "T5 Done")
        return f"<blockquote>{hold_badge} <b>{sym} — HOLD {ps}</b>{ban_badge} ({'💚' if pnl >= 0 else '🧡'} {pnl:+.2f}%)\n📍 Entry: {ffn(entry)} → Now: <b>{ffn(r['price'])}</b> | {vwap_tag} {st_tag}\n🛡️ SL: {ffn(pos['sl'])} | 🎯 Next {nxt}</blockquote>"
    return f"<blockquote>{get_pro_tag(r['side'], r['score'], r.get('is_extended', False))} • <b>{sym}</b>{ban_badge} {ffn(r['price'])} (<b>{r['score']}/100</b> | {setup_short} | {vwap_tag} {st_tag})</blockquote>"


def build_ultra_signal_card(s, cat_label, fmt_fn, call_date, call_time, is_banned=False, lot_size=0, vix_num=14.0, dxy_chg=0.0, corr_warn=""):
    tag = get_pro_tag(s["side"], s["score"])
    grade = _get_conviction_badge(s["score"], s["adx"], s["rvol"])
    fo_badge = get_futures_expiry_badge(cat_label, s["name"], is_banned=is_banned)
    hold_tag = "🦁 <b>STRONG HOLD / CARRY FORWARD</b>" if (s.get("is_carry") and not is_banned) else "⚡ <b>INTRADAY ONLY (3:15 PM EXIT)</b>"

    qty_use = s.get("safe_qty", 0)
    risk_warn = ""
    if cat_label in ("NSE", "BSE", "INDEX") and vix_num >= 18.0:
        qty_use = max(1, qty_use // 2) if qty_use else 0
        risk_warn += f"\n⚠️ <b>HIGH VIX ({vix_num:.1f}) — Use HALF Qty (0.5% Risk)</b>"

    sym_u = s["name"].upper().split()[0]
    if sym_u in ("GOLD", "SILVER", "CRUDEOIL", "BTC", "ETH", "BNB", "SOL"):
        if s["side"] == "BUY" and dxy_chg >= 0.35:
            risk_warn += f"\n⚠️ <b>DXY HEADWIND ({dxy_chg:+.2f}%) — Strict SL on BUY</b>"
        elif s["side"] == "SELL" and dxy_chg <= -0.35:
            risk_warn += f"\n⚠️ <b>DXY TAILWIND FOR BULLS ({dxy_chg:+.2f}%) — Strict SL on SELL</b>"

    if corr_warn:
        risk_warn += f"\n⚠️ <b>CORRELATED TRADE: Same bet open in {corr_warn}</b>"

    qty_txt = f" | 📦 Qty: <b>{qty_use}</b>" if cat_label in ("NSE", "BSE") and qty_use > 0 else ""
    lot_txt = f" | 📦 Lot: <b>{lot_size}</b>" if lot_size and lot_size > 0 else ""
    news_line = format_news_badge(get_latest_news_title(s["ticker"], s["name"]))
    vwap_side = "↑VWAP" if s["price"] >= s["vwap"] else "↓VWAP"
    st_txt = "ST↑" if s.get("st_dir") == 1 else ("ST↓" if s.get("st_dir") == -1 else "ST-")
    setup_str = " • ".join(s.get("tags", [])[:5])

    main_card = (
        f"<blockquote>{tag} — <b>{s['name']} ({cat_label})</b> • {grade}\n"
        f"{fo_badge}\n"
        f"{hold_tag}\n"
        f"🏆 Score: <b>{s['score']}/100</b> | Day: <b>{s.get('day_pct', 0):+.2f}%</b> | {call_time}\n"
        f"📌 Setup: <b>{setup_str}</b>{risk_warn}\n\n"
        f"📍 Entry: <b>{fmt_fn(s['price'])}</b>\n"
        f"🛑 SL: <b>{fmt_fn(s['sl'])}</b>{qty_txt}{lot_txt}\n\n"
        f"🎯 T1: <b>{fmt_fn(s['t1'])}</b> | T2: <b>{fmt_fn(s['t2'])}</b> | T3: <b>{fmt_fn(s['t3'])}</b>\n"
        f"🚀 T4: {fmt_fn(s['t4'])} | 🏆 T5: {fmt_fn(s['t5'])}</blockquote>"
    )
    details = (
        f"<blockquote expandable>📋 <b>DETAILS & NEWS (Tap to Expand)</b>\n"
        f"• Tech: {st_txt} | {vwap_side} | RSI: {s['rsi']:.1f} | ADX: {s['adx']:.1f} | RVOL: {s['rvol']:.2f}x\n"
        f"• Trend: {s['lt_status']} | Feed: {s.get('data_src', 'YF')}\n"
        f"• News: {news_line if news_line else 'No breaking news in last 24h.'}</blockquote>"
    )
    return f"{main_card}\n{details}"


def update_position(positions, key, r, ffn, lot_size=0, is_banned=False, is_eod_window=False):
    now_ts = time.time()
    pos = positions.get(key)
    if pos and pos.get("cooldown_until", 0) > now_ts:
        return None, None, None, ""
    if pos and pos.get("side") in ("BUY", "SELL"):
        side, price, entry = pos["side"], r["price"], pos["entry"]
        pnl = ((price - entry) / entry * 100.0) if side == "BUY" else ((entry - price) / entry * 100.0)
        pts = (price - entry) if side == "BUY" else (entry - price)
        pts_info = f"{pts:+.2f} pts" + (f" | Est 1 Lot: <b>₹{pts * lot_size:,.0f}</b>" if (lot_size and pts > 0) else "")
        base_mid, base_stamp = pos.get("entry_msg_id"), f"{pos.get('entry_date', '')} • {pos.get('entry_time', '')}".strip(" •")

        if is_eod_window and key.startswith(("NSE:", "BSE:", "IDX:")) and not pos.get("is_carry", False):
            positions[key] = {"cooldown_until": now_ts + SL_COOLDOWN_SEC}
            return None, (
                f"<blockquote>⏰ <b>3:15 PM EOD AUTO-CLOSE (INTRADAY) — {r['name']}</b> ({pnl:+.2f}%)\n"
                f"📍 Entry: <b>{ffn(entry)}</b> → Close: <b>{ffn(price)}</b> | {pts_info}\n"
                f"<i>Intraday call closed safely to reduce overnight gap risk.</i></blockquote>"
            ), base_mid, base_stamp

        if (price <= pos["sl"]) if side == "BUY" else (price >= pos["sl"]):
            t_done = [f"T{i}" for i in range(1, 6) if pos.get(f"t{i}_hit")]
            done_line = f"\n✅ Already Hit: <b>{', '.join(t_done)}</b> (Partial Profit Booked)" if t_done else ""
            sl_label = "TRAILING SL HIT (PROFIT)" if pos.get("t2_hit") else ("COST-TO-COST EXIT (T1 DONE)" if pos.get("t1_hit") else "SL HIT")
            positions[key] = {"cooldown_until": now_ts + SL_COOLDOWN_SEC}
            return None, (
                f"<blockquote>🛑 <b>{sl_label} — {r['name']}</b> ({pnl:+.2f}%)\n"
                f"📍 Entry: <b>{ffn(entry)}</b> → Exit: <b>{ffn(price)}</b> (SL: {ffn(pos['sl'])})\n"
                f"{pts_info}{done_line}</blockquote>"
            ), base_mid, base_stamp

        if r["side"] in ("BUY", "SELL") and r["side"] != side and r["score"] >= REVERSAL_MIN_SCORE:
            label = "CLOSE (PROFIT LOCK)" if pnl >= 0 else "EARLY EXIT (REVERSAL)"
            positions[key] = {"cooldown_until": now_ts + SL_COOLDOWN_SEC}
            return None, f"<blockquote>🛡️💙 <b>{label}: {r['name']}</b> ({pnl:+.2f}%)\n📍 Entry ({side}): <b>{ffn(entry)}</b> → Exit: <b>{ffn(price)}</b>\n{pts_info} | Rev Score: {r['score']}/100</blockquote>", base_mid, base_stamp

        events = []
        for i in range(1, 6):
            if pos.get(f"t{i}_hit", False): continue
            tv = pos.get(f"t{i}", 0)
            if (price >= tv) if side == "BUY" else (price <= tv):
                pos[f"t{i}_hit"] = True
                if i == 1:
                    pos["sl"] = entry
                    events.append(f"<blockquote>🎯🔥 <b>T1 HIT — {r['name']}</b> ({pnl:+.2f}%)\n📍 Entry: <b>{ffn(entry)}</b> → T1: <b>{ffn(tv)}</b> (Now: <b>{ffn(price)}</b>)\n{pts_info}\nAction: <b>Book 25%</b> | 🛡️ SL → <b>Cost ({ffn(entry)})</b></blockquote>")
                elif i == 2:
                    pos["sl"] = pos["t1"]
                    events.append(f"<blockquote>💰🔥 <b>T2 HIT — {r['name']}</b> ({pnl:+.2f}%)\n📍 Entry: <b>{ffn(entry)}</b> → T2: <b>{ffn(tv)}</b> (Now: <b>{ffn(price)}</b>)\n{pts_info}\nAction: <b>HALF BOOK (50%)</b> | 🛡️ SL → <b>T1 ({ffn(pos['t1'])})</b></blockquote>")
                elif i == 3:
                    pos["sl"] = pos["t2"]
                    events.append(f"<blockquote>🚀🔥 <b>T3 HIT — {r['name']}</b> ({pnl:+.2f}%)\n📍 Entry: <b>{ffn(entry)}</b> → T3: <b>{ffn(tv)}</b> (Now: <b>{ffn(price)}</b>)\n{pts_info}\nAction: <b>Book 75%</b> | 🛡️ SL → <b>T2 ({ffn(pos['t2'])})</b></blockquote>")
                elif i == 4:
                    pos["sl"] = pos["t3"]
                    events.append(f"<blockquote>🔥🔥 <b>T4 HIT — {r['name']}</b> ({pnl:+.2f}%)\n📍 Entry: <b>{ffn(entry)}</b> → T4: <b>{ffn(tv)}</b> (Now: <b>{ffn(price)}</b>)\n{pts_info}\nAction: <b>Trail SL → T3 ({ffn(pos['t3'])})</b> | Hold for T5</blockquote>")
                elif i == 5:
                    positions[key] = {"cooldown_until": now_ts + SL_COOLDOWN_SEC}
                    return None, f"<blockquote>🏆🔥 <b>T5 FULL HIT — {r['name']}</b> ({pnl:+.2f}%)\n📍 Entry: <b>{ffn(entry)}</b> → T5: <b>{ffn(tv)}</b> (Exit: <b>{ffn(price)}</b>)\n{pts_info}\nAction: <b>FULL CLOSE</b></blockquote>", base_mid, base_stamp
        if events:
            pos["last_alert_price"] = price
            return pos, "\n".join(events), base_mid, base_stamp
        return pos, None, base_mid, base_stamp

    if r["side"] in ("BUY", "SELL") and not is_eod_window:
        new_pos = {
            "side": r["side"], "entry": r["price"], "sl": r["sl"],
            "t1": r["t1"], "t2": r["t2"], "t3": r["t3"], "t4": r["t4"], "t5": r["t5"],
            "is_carry": bool(r.get("is_carry") and not is_banned),
            "ts": now_ts, "last_alert_price": r["price"], "last_price_alert_ts": now_ts,
            "super_alerted": (r["score"] >= SUPER_SCORE),
        }
        positions[key] = new_pos
        return new_pos, "NEW", None, ""
    return None, None, None, ""


def _route_to_focus_desk(key, cat_label, r, df, card_or_ev, is_entry=False, is_banned=False):
    if not (FOCUS_CHAT_ID and load_focus_state and TG_TOKEN): return
    try:
        f_state = load_focus_state()
        url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
        if is_entry:
            er_val = calc_efficiency_ratio(df, period=20)
            rr_val = abs(r["t3"] - r["price"]) / max(abs(r["price"] - r["sl"]), 0.01)
            ok, reason = can_enter_focus(key, cat_label, r["score"], er_val, r["rvol"], rr_val, is_banned, f_state, df=df)
            if ok:
                vt_qty = calc_van_tharp_qty(r["price"], r["sl"])
                mode_txt = get_hold_or_intraday_verdict(r["adx"], er_val, r.get("htf_ok", False), tp_stage=1, is_banned=is_banned)
                grade_short = reason.split("|")[0].strip() if "|" in reason else reason
                f_txt = f"{card_or_ev}\n<blockquote>⭐ <b>{grade_short}</b> | R:R <b>1:{rr_val:.1f}</b> | 1% Qty: <b>{vt_qty}</b>\n🧭 <b>{mode_txt}</b></blockquote>"
                f_mid = _send_single_chat(url, FOCUS_CHAT_ID, f_txt, min_gap=3.1, label="FOCUS_DESK")
                record_focus_entry(key, cat_label, f_mid, r["adx"], er_val, r.get("htf_ok", False), is_banned, f_state)
        elif f_state.get("active", {}).get(key):
            extra_hold = ""
            for t_num in (2, 3, 4):
                if f"T{t_num} HIT" in card_or_ev:
                    hv = record_focus_target_hit(key, t_num, f_state)
                    if hv: extra_hold = f"\n🧭 <b>Trend Verdict:</b> {hv}"
                    break
            _send_single_chat(url, FOCUS_CHAT_ID, card_or_ev + extra_hold, reply_id=f_state.get("msg_ids", {}).get(key), min_gap=3.1, label="FOCUS_DESK")
            if any(w in card_or_ev for w in ("SL HIT", "COST-TO-COST", "TRAILING SL HIT", "FULL CLOSE", "T5 FULL HIT", "EARLY EXIT", "CLOSE (PROFIT LOCK)", "EOD AUTO-CLOSE")):
                record_focus_exit(key, 0.0, f_state)
    except Exception:
        pass


def dispatch_event(positions, msg_log, key, cat_label, r, ffn, call_date, call_time, ev, base_mid, base_stamp, is_banned=False, lot_size=0, df=None, vix_num=14.0, dxy_chg=0.0):
    topic_id = TOPICS.get(cat_label)
    if ev == "NEW":
        if check_diamond_rules and cat_label in ("NSE", "BSE", "INDEX", "MCX"):
            now_hhmm = int(get_ist_now().strftime("%H%M"))
            clean_sym = r["name"].replace(" (BSE)", "").strip()
            ok_d, d_reason = check_diamond_rules(
                clean_sym, r["side"], r["rvol"], r["adx"], now_hhmm,
                is_mcx=(cat_label == "MCX"), mode="INTRADAY", score=r["score"]
            )
            if not ok_d:
                print(f"[SOFT FILTER] {r['name']} ({r['side']}): {d_reason}", flush=True)
                positions.pop(key, None)
                return

        corr_warn = check_correlated_exposure(positions, r["name"], r["side"]) or ""
        card_txt = build_ultra_signal_card(r, cat_label, ffn, call_date, call_time, is_banned=is_banned, lot_size=lot_size, vix_num=vix_num, dxy_chg=dxy_chg, corr_warn=corr_warn)
        mids = send_telegram(card_txt, msg_log=msg_log, permanent=True, topic_id=topic_id)
        if key in positions and isinstance(positions[key], dict):
            positions[key]["entry_msg_id"] = mids
            positions[key]["entry_date"] = call_date
            positions[key]["entry_time"] = call_time
        _route_to_focus_desk(key, cat_label, r, df, card_txt, is_entry=True, is_banned=is_banned)
    elif ev:
        full_ev = (f"↩️ <i>Base Call: {base_stamp}</i>\n" if base_stamp else "") + ev
        send_telegram(full_ev, msg_log=msg_log, permanent=True, reply_to_msg_id=base_mid, topic_id=topic_id)
        _route_to_focus_desk(key, cat_label, r, df, full_ev, is_entry=False, is_banned=is_banned)


def run_scan(smart, positions, msg_log, broad_universe):
    NEWS_CACHE.clear()
    now_ist = get_ist_now()
    hhmm = now_ist.hour * 100 + now_ist.minute
    is_eod_window = (1515 <= hhmm <= 1535)
    time_str, call_date = now_ist.strftime("%I:%M %p IST"), now_ist.strftime("%d %b %Y")
    open_cats, ban_set = get_open_categories(now_ist), get_nse_fo_ban_set()
    vix_num, vix_val, dxy_chg, dxy_val, usdinr_rate, fg_txt = get_macro_data()
    send_summary = (not EVENT_ONLY_MODE) or ((time.time() - positions.get("_meta_last_summary_ts", 0)) >= SUMMARY_INTERVAL_SEC)

    if "MCX" in open_cats or "NSE" in open_cats:
        in_boxes, nse_boxes, nse_movers = [], [], []
        for name, ticker in COMMODITIES.items():
            label, a_df = fetch_mcx_angel_df(smart, name)
            if a_df is not None and len(a_df) >= 60:
                r = analyze_df(label, ticker, a_df, data_src="ANGEL", is_mcx_or_global=True)
                if not r: continue
                lot_sz = MCX_LOT_SIZES.get(name.upper(), 0)
                pos, ev, base_mid, base_stamp = update_position(positions, f"MCX_ANGEL:{name}", r, fmt_inr, lot_size=lot_sz)
                dispatch_event(positions, msg_log, f"MCX_ANGEL:{name}", "MCX", r, fmt_inr, call_date, time_str, ev, base_mid, base_stamp, lot_size=lot_sz, df=a_df, vix_num=vix_num, dxy_chg=dxy_chg)
                in_boxes.append(format_board_box(r["name"], r, fmt_inr, pos=pos))

        if "INDIAN_INDICES" in open_cats:
            idx_data = batch_download(list(INDIAN_INDICES.values()), period="10d", interval="15m")
            for sym, ticker in INDIAN_INDICES.items():
                i_df = idx_data.get(ticker)
                r = analyze_df(sym, ticker, i_df, data_src="YF", is_mcx_or_global=False, is_index=True)
                if not r: continue
                lot_sz = INDEX_LOT_SIZES.get(sym.upper(), 0)
                pos, ev, base_mid, base_stamp = update_position(positions, f"IDX:{sym}", r, fmt_inr, lot_size=lot_sz, is_eod_window=is_eod_window)
                dispatch_event(positions, msg_log, f"IDX:{sym}", "INDEX", r, fmt_inr, call_date, time_str, ev, base_mid, base_stamp, lot_size=lot_sz, df=i_df, vix_num=vix_num, dxy_chg=dxy_chg)
                nse_boxes.append(format_board_box(sym, r, fmt_inr, pos=pos))

        if "NSE" in open_cats:
            offset = int(positions.get("_meta_broad_offset", 0))
            broad_slice = broad_universe[offset:offset + BROAD_BATCH_SIZE] if broad_universe else []
            if broad_universe:
                positions["_meta_broad_offset"] = 0 if (offset + BROAD_BATCH_SIZE >= len(broad_universe)) else (offset + BROAD_BATCH_SIZE)
            scan_tickers = list(dict.fromkeys(CORE_NSE_STOCKS + CORE_BSE_STOCKS + broad_slice))
            nse_data = batch_download(scan_tickers, period="10d", interval="15m", chunk_size=30)
            for ticker in scan_tickers:
                is_bse = ticker.endswith(".BO")
                exch_label, sym = ("BSE" if is_bse else "NSE"), ticker.replace(".NS", "").replace(".BO", "")
                n_df = nse_data.get(ticker)
                r = analyze_df(f"{sym} (BSE)" if is_bse else sym, ticker, n_df, data_src="YF", is_mcx_or_global=False)
                if not r: continue
                is_banned = sym in ban_set
                key = f"{exch_label}:{sym}"
                pos, ev, base_mid, base_stamp = update_position(positions, key, r, fmt_inr, is_banned=is_banned, is_eod_window=is_eod_window)
                dispatch_event(positions, msg_log, key, exch_label, r, fmt_inr, call_date, time_str, ev, base_mid, base_stamp, is_banned=is_banned, df=n_df, vix_num=vix_num, dxy_chg=dxy_chg)
                if abs(r.get("day_pct", 0.0)) >= 1.2 and r["score"] >= 65:
                    nse_movers.append(r)
                if pos or r["side"]:
                    nse_boxes.append(format_board_box(r["name"], r, fmt_inr, pos=pos, is_banned=is_banned))

            if FOCUS_CHAT_ID and nse_movers and (time.time() - positions.get("_meta_last_movers_ts", 0)) >= 1800:
                positions["_meta_last_movers_ts"] = time.time()
                gainers = sorted([x for x in nse_movers if x["day_pct"] > 0], key=lambda x: x["day_pct"], reverse=True)[:5]
                losers = sorted([x for x in nse_movers if x["day_pct"] < 0], key=lambda x: x["day_pct"])[:5]
                lines = [f"🔥 <b>INTRADAY NSE/BSE TOP MOVERS • {time_str}</b>"]
                if gainers:
                    lines.append("\n🟢 <b>TOP GAINERS:</b>")
                    for g in gainers: lines.append(f"• <b>{g['name']}</b> ₹{g['price']:,.2f} (<b>+{g['day_pct']:.2f}%</b> | Score {g['score']})")
                if losers:
                    lines.append("\n🔴 <b>TOP LOSERS:</b>")
                    for l in losers: lines.append(f"• <b>{l['name']}</b> ₹{l['price']:,.2f} (<b>{l['day_pct']:.2f}%</b> | Score {l['score']})")
                _send_single_chat(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", FOCUS_CHAT_ID, "\n".join(lines), min_gap=3.1, label="FOCUS_MOVERS")

        if send_summary and in_boxes:
            send_telegram("\n\n".join([f"🇮🇳 <b>INDIAN MCX SUMMARY (₹) • {time_str}</b>\n📊 VIX: <b>{vix_val}</b> | 💵 USD/INR: <b>₹{usdinr_rate:.2f}</b>", *in_boxes]), msg_log=msg_log, permanent=False, topic_id=TOPICS["MCX"])
        if send_summary and nse_boxes:
            send_telegram("\n\n".join([f"📈 <b>NSE / BSE SUMMARY (₹) • {time_str}</b>\n📊 VIX: <b>{vix_val}</b>", *nse_boxes[:12]]), msg_log=msg_log, permanent=False, topic_id=TOPICS["NSE"])

    if (time.time() - positions.get("_meta_last_global_ts", 0)) >= GLOBAL_INTERVAL_SEC:
        positions["_meta_last_global_ts"] = time.time()
        g_data = batch_download(list(COMMODITIES.values()) + list(CRYPTO_MARKETS.values()), period="10d", interval="15m")
        g_boxes = []
        for name, ticker in {**COMMODITIES, **CRYPTO_MARKETS}.items():
            b_df = fetch_binance_crypto_df(name) if name in BINANCE_SYMBOL_MAP else None
            use_df = b_df if b_df is not None else g_data.get(ticker)
            r = analyze_df(name, ticker, use_df, data_src="BINANCE" if b_df is not None else "YF", is_mcx_or_global=True)
            if not r: continue
            ffn = lambda v, s=name: fmt_global(s, v)
            pos, ev, base_mid, base_stamp = update_position(positions, f"GLOBAL:{name}", r, ffn)
            dispatch_event(positions, msg_log, f"GLOBAL:{name}", "GLOBAL", r, ffn, call_date, time_str, ev, base_mid, base_stamp, df=use_df, vix_num=vix_num, dxy_chg=dxy_chg)
            g_boxes.append(format_board_box(name, r, ffn, pos=pos))
        if send_summary and g_boxes:
            send_telegram("\n\n".join([f"🌐 <b>GLOBAL & CRYPTO SUMMARY ($) • {time_str}</b>\n💲 DXY: <b>{dxy_val}</b> | 🧭 Crypto F&G: <b>{fg_txt}</b>", *g_boxes]), msg_log=msg_log, permanent=False, topic_id=TOPICS["GLOBAL"])

    if send_summary:
        positions["_meta_last_summary_ts"] = time.time()


def main():
    positions, msg_log = load_json(POSITIONS_FILE, {}), cleanup_old_messages(load_json(MSG_LOG_FILE, []))
    broad_universe = fetch_full_nse_bse_universe()
    smart = get_angel_session()
    for i in range(LOOP_CYCLES):
        run_scan(smart, positions, msg_log, broad_universe)
        save_json(POSITIONS_FILE, positions)
        save_json(MSG_LOG_FILE, msg_log)
        if i < LOOP_CYCLES - 1:
            time.sleep(LOOP_SLEEP_SEC)


if __name__ == "__main__":
    main()
