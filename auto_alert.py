import os
import json
import time
import math
import html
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

# ADDITIVE ULTRA PRO AI RISK GUARD (SAFE — NEVER CRASHES MAIN BOT)
try:
    from ai_brain import analyze_trade_setup
except Exception:
    analyze_trade_setup = None

warnings.filterwarnings("ignore")

# ==============================================================================
# 1. CONFIGURATION & DUAL-CHAT (MY ALERT + DHAVAL SETUP) SETTINGS
# ==============================================================================
TG_TOKEN = (os.getenv("TG_TOKEN") or os.getenv("TELEGRAM_TOKEN") or "").strip()
PERSONAL_CHAT_ID = (os.getenv("TG_CHAT_ID") or os.getenv("TELEGRAM_CHAT_ID") or "").strip()
GROUP_CHAT_ID = "-1005626177574"    # DHAVAL SETUP Supergroup ID

TOPICS = {
    "MCX": 2,       # MCX INDIA
    "NSE": 4,       # NSE BSE
    "INDEX": 4,     # NSE BSE
    "GLOBAL": 6,    # GLOBAL AND CRYPTO
    "CRYPTO": 6,    # GLOBAL AND CRYPTO
    "LONGTERM": 8,  # LONG TERM PENNY
}

# Per-chat safe pacing (private ~1 msg/s, group ~20 msg/min)
PERSONAL_MIN_GAP_SEC = 1.1
GROUP_MIN_GAP_SEC = 3.1
LAST_SENT_BY_CHAT = {}

POSITIONS_FILE = "positions.json"
MSG_LOG_FILE = "message_log.json"
IST = timezone(timedelta(hours=5, minutes=30))

# Risk & Quant Settings (Synced with MASTER_V22 / MASTER_V23 + Ultra Pro Diamond)
CAPITAL_INR = 100000.0
RISK_PCT = 1.0
MAX_EXT_50EMA_PCT = 10.0
REVERSAL_MIN_SCORE = 78             # Upgraded from 70 -> 78 (higher win-rate, less chop)
SUPER_SCORE = 85
MAX_NEW_TRADES_PER_DAY = 5          # Overtrading kill switch
VOL_WILD_MAX_PCT = 92.0             # ATR percentile blocker ("Too wild right now")
TP_STEP_MULT = 1.5

# Asset-Wise Dynamic SuperTrend Settings (2026 Research Verified)
ST_PRESETS = {
    "CRYPTO": (10, 3.2),
    "NSE": (10, 2.5),
    "INDIAN_INDICES": (10, 2.5),
    "MCX": (14, 2.8),
    "INTL": (7, 2.5),               # Gold/Silver/Commodities global
}

# Live Tag-Follow Settings
ENABLE_LIVE_PRICE_FOLLOW = True
PRICE_FOLLOW_MIN_PCT = 0.25
PRICE_FOLLOW_COOLDOWN_SEC = 600

# Zero-Spam Summary Timing
EVENT_ONLY_MODE = True
SUMMARY_INTERVAL_SEC = 900
AUTO_DELETE_HOURS = 46
SL_COOLDOWN_SEC = 3600              # 60m cooldown (4 candles on 15m) per symbol
GLOBAL_INTERVAL_SEC = 600
LOOP_CYCLES = 2
LOOP_SLEEP_SEC = 150
API_CALL_GAP = 1.0
NSE_BAN_URL = "https://nsearchives.nseindia.com/content/fo/fo_secban.csv"

# Binance Official Public Market Data Endpoint (Keyless, Zero-Delay Crypto)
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

# ==============================================================================
# 2. UNIVERSAL WATCHLISTS
# ==============================================================================
INDIAN_INDICES = {
    "NIFTY": "^NSEI",
    "BANKNIFTY": "^NSEBANK",
    "SENSEX": "^BSESN",
}

NSE_STOCKS = [
    "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS", "INFY.NS",
    "SBIN.NS", "BHARTIARTL.NS", "ITC.NS", "LT.NS", "KOTAKBANK.NS",
    "AXISBANK.NS", "TATAMOTORS.NS", "TATASTEEL.NS", "SUNPHARMA.NS",
    "DRREDDY.NS", "TITAN.NS", "TRENT.NS", "ZOMATO.NS", "BEL.NS",
    "HAL.NS", "DATAPATTNS.NS", "ADANIENT.NS", "ADANIPORTS.NS",
    "LTF.NS", "SAIL.NS", "BAJFINANCE.NS", "MARUTI.NS", "M&M.NS",
    "NTPC.NS", "POWERGRID.NS", "COALINDIA.NS", "ONGC.NS", "HINDALCO.NS",
    "JSWSTEEL.NS", "WIPRO.NS", "HCLTECH.NS", "TECHM.NS", "ULTRACEMCO.NS",
    "ASIANPAINT.NS", "NESTLEIND.NS", "INDUSINDBK.NS", "BANKBARODA.NS",
    "PNB.NS", "DLF.NS", "VEDL.NS", "SIEMENS.NS", "ABB.NS", "CGPOWER.NS",
    "IRCTC.NS", "TVSMOTOR.NS",
]

COMMODITIES = {
    "GOLD": "GC=F",
    "SILVER": "SI=F",
    "CRUDEOIL": "CL=F",
    "NATGAS": "NG=F",
    "COPPER": "HG=F",
}

ANGEL_MCX_MAP = {
    "GOLD": "GOLD",
    "SILVER": "SILVER",
    "CRUDEOIL": "CRUDEOIL",
    "NATGAS": "NATURALGAS",
    "COPPER": "COPPER",
}

MCX_LOT_SIZES = {
    "GOLD": 100,
    "SILVER": 30,
    "CRUDEOIL": 100,
    "NATGAS": 1250,
    "COPPER": 2500,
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
}

IMPACT_WORDS = (
    "fed", "rbi", "rate", "cut", "hike", "inflation", "cpi", "gdp", "war",
    "crash", "surge", "rally", "ban", "sec", "etf", "earnings", "profit",
    "loss", "tariff", "opec", "sanction", "hack", "record", "billion", "trillion",
)


# ==============================================================================
# 3. LIVE DATA FEEDS: ANGEL ONE MCX + BINANCE PUBLIC CRYPTO (ZERO DELAY)
# ==============================================================================
def get_angel_session():
    api_key = os.getenv("ANGEL_API_KEY", "").strip()
    client_id = os.getenv("ANGEL_CLIENT_ID", "").strip()
    password = os.getenv("ANGEL_PASSWORD", "").strip()
    totp_secret = os.getenv("ANGEL_TOTP_SECRET", "").replace(" ", "").upper()
    if not (api_key and client_id and password and totp_secret):
        return None
    try:
        smart = SmartConnect(api_key=api_key)
        totp = pyotp.TOTP(totp_secret).now()
        data = smart.generateSession(client_id, password, totp)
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
    from_dt = (now_ist - timedelta(days=days)).strftime("%Y-%m-%d %H:%M")
    to_dt = now_ist.strftime("%Y-%m-%d %H:%M")
    params = {
        "exchange": contract["exchange"],
        "symboltoken": contract["token"],
        "interval": interval,
        "fromdate": from_dt,
        "todate": to_dt,
    }
    for attempt in range(3):
        try:
            time.sleep(API_CALL_GAP)
            res = smart.getCandleData(params)
            if isinstance(res, dict) and not res.get("status"):
                msg = str(res.get("message", "")).lower()
                err_code = str(res.get("errorcode", "")).lower()
                if any(k in msg or k in err_code for k in ("rate", "many", "ab1021", "access denied")):
                    wait_sec = 2.0 * (2 ** attempt)
                    print(f"[ANGEL AB1021] {name} — backing off {wait_sec:.1f}s", flush=True)
                    time.sleep(wait_sec)
                    continue
            rows = res.get("data") if isinstance(res, dict) else None
            if not rows:
                continue
            df = pd.DataFrame(rows, columns=["DateTime", "Open", "High", "Low", "Close", "Volume"])
            for col in ["Open", "High", "Low", "Close", "Volume"]:
                df[col] = pd.to_numeric(df[col], errors="coerce")
            return contract["label"], df.dropna()
        except Exception as e:
            err_s = str(e).lower()
            wait_sec = 2.5 * (2 ** attempt) if ("rate" in err_s or "access denied" in err_s) else 1.5 * (attempt + 1)
            print(f"[ANGEL MCX ERROR] {name}: {e} (wait {wait_sec:.1f}s)", flush=True)
            time.sleep(wait_sec)
    return name, None


def fetch_binance_crypto_df(name, interval="15m", limit=220):
    symbol = BINANCE_SYMBOL_MAP.get(name.upper())
    if not symbol:
        return None
    try:
        r = WEB_HTTP.get(
            BINANCE_PUBLIC_BASE,
            params={"symbol": symbol, "interval": interval, "limit": limit},
            timeout=10,
        )
        if r.status_code == 200:
            rows = r.json()
            if isinstance(rows, list) and len(rows) >= 60:
                df = pd.DataFrame(rows, columns=[
                    "OpenTime", "Open", "High", "Low", "Close", "Volume",
                    "CloseTime", "QAV", "Trades", "TBBV", "TBQV", "Ignore"
                ])
                for col in ["Open", "High", "Low", "Close", "Volume"]:
                    df[col] = pd.to_numeric(df[col], errors="coerce")
                return df[["Open", "High", "Low", "Close", "Volume"]].dropna()
        elif r.status_code == 429:
            retry_after = int(r.headers.get("Retry-After", 3))
            print(f"[BINANCE 429] {name} waiting {retry_after}s...", flush=True)
            time.sleep(retry_after)
    except Exception as e:
        print(f"[BINANCE WARN] {name} fallback to yfinance: {e}", flush=True)
    return None


# ==============================================================================
# 4. HELPERS (BAN LIST, HOURS, COMPLIANCE, DOWNLOAD, FORMATTERS)
# ==============================================================================
def get_nse_fo_ban_set():
    banned = set()
    try:
        r = WEB_HTTP.get(NSE_BAN_URL, timeout=8)
        if r.status_code == 200:
            lines = [ln.strip() for ln in r.text.splitlines() if ln.strip()]
            for ln in lines[1:]:
                parts = ln.split(",")
                if len(parts) >= 2 and parts[1].strip().isalpha():
                    banned.add(parts[1].strip().upper())
    except Exception:
        pass
    return banned


def get_ist_now():
    return datetime.now(IST)


def is_nse_opening_trap(now_ist=None):
    if now_ist is None:
        now_ist = get_ist_now()
    return now_ist.hour == 9 and 15 <= now_ist.minute < 30


def is_nse_squareoff_window(now_ist=None):
    if now_ist is None:
        now_ist = get_ist_now()
    return (now_ist.hour == 15 and now_ist.minute >= 10) or now_ist.hour > 15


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
                    tickers=chunk, period=period, interval=interval,
                    group_by="ticker", threads=False, progress=False, auto_adjust=True,
                )
                if raw is None or raw.empty:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                if len(chunk) == 1:
                    if isinstance(raw.columns, pd.MultiIndex):
                        df = raw[chunk[0]].dropna() if chunk[0] in raw.columns.get_level_values(0) else raw.droplevel(0, axis=1).dropna()
                    else:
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
                break
            except Exception:
                time.sleep(2.0 * (attempt + 1))
        time.sleep(0.4)
    return result


def fmt_inr(val):
    return f"₹{val:,.2f}"


def fmt_global(sym, val):
    return f"${val:,.2f}"


# ==============================================================================
# 5. JSON, TELEGRAM & DUAL PERMANENT CALL-CHAIN REPLY THREADING + PACING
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


def delete_telegram_msg(msg_id, chat_id=None):
    target_chat = chat_id or PERSONAL_CHAT_ID
    if not TG_TOKEN or not target_chat:
        return False
    try:
        r = WEB_HTTP.post(
            f"https://api.telegram.org/bot{TG_TOKEN}/deleteMessage",
            json={"chat_id": target_chat, "message_id": msg_id}, timeout=10,
        )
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
            delete_telegram_msg(item["id"], chat_id=item.get("chat_id"))
        else:
            kept.append(item)
    return kept


def _send_single_chat(url, chat_id, text, reply_id=None, topic_id=None, min_gap=1.1, label="TG"):
    last_ts = LAST_SENT_BY_CHAT.get(chat_id, 0.0)
    elapsed = time.time() - last_ts
    if elapsed < min_gap:
        time.sleep(min_gap - elapsed)

    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if topic_id is not None:
        payload["message_thread_id"] = int(topic_id)
    if reply_id:
        payload["reply_parameters"] = {
            "message_id": int(reply_id),
            "allow_sending_without_reply": True,
        }

    for _ in range(3):
        try:
            r = WEB_HTTP.post(url, json=payload, timeout=15)
            LAST_SENT_BY_CHAT[chat_id] = time.time()
            if r.status_code == 200:
                return r.json().get("result", {}).get("message_id")
            elif r.status_code == 429:
                wait = r.json().get("parameters", {}).get("retry_after", 3)
                print(f"[{label} 429] Waiting {wait}s...", flush=True)
                time.sleep(wait + 1)
            else:
                print(f"[{label} ERROR {r.status_code}] {r.text[:160]}", flush=True)
                return None
        except Exception as e:
            print(f"[{label} EXC] {e}", flush=True)
            time.sleep(1.2)
    return None


def send_telegram(text, msg_log=None, permanent=False, reply_to_msg_id=None, topic_id=None):
    if not TG_TOKEN:
        print(text, flush=True)
        return {"personal": None, "group": None}

    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    max_len = 3900
    chunks = [text[i:i + max_len] for i in range(0, len(text), max_len)]

    p_reply = reply_to_msg_id.get("personal") if isinstance(reply_to_msg_id, dict) else reply_to_msg_id
    g_reply = reply_to_msg_id.get("group") if isinstance(reply_to_msg_id, dict) else None

    result_ids = {"personal": None, "group": None}

    for idx, ch in enumerate(chunks):
        if PERSONAL_CHAT_ID:
            pmid = _send_single_chat(
                url, PERSONAL_CHAT_ID, ch,
                reply_id=p_reply if idx == 0 else None,
                topic_id=None, min_gap=PERSONAL_MIN_GAP_SEC, label="PERSONAL",
            )
            if pmid:
                result_ids["personal"] = pmid
                if msg_log is not None:
                    msg_log.append({
                        "id": pmid, "chat_id": PERSONAL_CHAT_ID,
                        "ts": time.time(), "permanent": permanent,
                    })

        if GROUP_CHAT_ID and GROUP_CHAT_ID != PERSONAL_CHAT_ID:
            gmid = _send_single_chat(
                url, GROUP_CHAT_ID, ch,
                reply_id=g_reply if idx == 0 else None,
                topic_id=topic_id, min_gap=GROUP_MIN_GAP_SEC, label="GROUP",
            )
            if gmid:
                result_ids["group"] = gmid
                if msg_log is not None:
                    msg_log.append({
                        "id": gmid, "chat_id": GROUP_CHAT_ID,
                        "ts": time.time(), "permanent": permanent,
                    })

    return result_ids


# ==============================================================================
# 6. MACRO & DEDUPLICATED BREAKING NEWS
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
        if "data" in fg and fg["data"]:
            fg_txt = f"{fg['data'][0]['value']} ({fg['data'][0]['value_classification']})"
    except Exception:
        pass
    return vix_val, dxy_val, usdinr_rate, fg_txt


def get_latest_news_title(ticker, display_name=""):
    key = display_name.upper().split()[0] if display_name else ticker
    if key in NEWS_CACHE:
        return NEWS_CACHE[key]
    found = ""
    try:
        q_name = NEWS_QUERY_MAP.get(key, display_name or ticker.replace(".NS", ""))
        url = f"https://news.google.com/rss/search?q={quote(f'{q_name} when:1d', safe='')}&hl=en-IN&gl=IN&ceid=IN:en"
        r = WEB_HTTP.get(url, timeout=8)
        if r.status_code == 200:
            root = ET.fromstring(r.content)
            item = root.find(".//item")
            if item is not None:
                title = (item.findtext("title", "") or "").split(" - ")[0].strip()
                found = title[:90] + ("..." if len(title) > 90 else "")
    except Exception:
        pass
    NEWS_CACHE[key] = found
    return found


def is_breaking_news(title):
    return bool(title and any(w in title.lower() for w in IMPACT_WORDS))


def format_news_badge(title):
    if not title:
        return ""
    safe_t = html.escape(title)
    icon = "🗞️🔥" if is_breaking_news(title) else "📰"
    return f"{icon} <i>{safe_t}</i>"


# ==============================================================================
# 7. QUANT ENGINE (ASSET-WISE SUPERTREND + ATR VOLATILITY GUARD + 0-100 SCORE)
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
    return dx.ewm(alpha=1 / n, adjust=False).mean(), pdi, mdi


def supertrend(df, period=10, mult=2.5):
    hl2 = (df["High"] + df["Low"]) / 2.0
    st_atr = atr(df, period)
    up_b = hl2 - mult * st_atr
    dn_b = hl2 + mult * st_atr

    f_up = np.zeros(len(df))
    f_dn = np.zeros(len(df))
    trend = np.ones(len(df), dtype=int)
    close = df["Close"].values

    for i in range(len(df)):
        if i == 0:
            f_up[i], f_dn[i], trend[i] = up_b.iloc[i], dn_b.iloc[i], 1
        else:
            pu, pd_ = f_up[i - 1], f_dn[i - 1]
            cp = close[i - 1]
            f_up[i] = up_b.iloc[i] if (up_b.iloc[i] > pu or cp < pu) else pu
            f_dn[i] = dn_b.iloc[i] if (dn_b.iloc[i] < pd_ or cp > pd_) else pd_
            pt = trend[i - 1]
            if pt == 1 and close[i] < f_up[i]:
                trend[i] = -1
            elif pt == -1 and close[i] > f_dn[i]:
                trend[i] = 1
            else:
                trend[i] = pt

    st_line = np.where(trend == 1, f_up, f_dn)
    return pd.Series(trend, index=df.index), pd.Series(st_line, index=df.index)


def analyze_df(df, category="NSE"):
    if df is None or len(df) < 120:
        return None
    df = df.copy()
    st_len, st_mult = ST_PRESETS.get(category, (10, 2.5))
    df["st_trend"], df["st_line"] = supertrend(df, st_len, st_mult)
    df["ema20"] = ema(df["Close"], 20)
    df["ema50"] = ema(df["Close"], 50)
    df["ema200"] = ema(df["Close"], 200)
    df["rsi"] = rsi(df["Close"], 14)
    df["atr14"] = atr(df, 14)
    df["adx"], df["pdi"], df["mdi"] = adx(df, 14)
    df["vol_sma"] = df["Volume"].rolling(20).mean()
    df["rvol"] = np.where(df["vol_sma"] > 0, df["Volume"] / df["vol_sma"], 1.0)
    df["atr_rank"] = df["atr14"].rolling(100).apply(
        lambda s: pd.Series(s).rank(pct=True).iloc[-1] * 100.0, raw=False
    ).fillna(50.0)

    row = df.iloc[-2]  # Confirmed candle (no repaint)
    c, o = float(row["Close"]), float(row["Open"])
    t = int(row["st_trend"])
    e20, e50, e200 = float(row["ema20"]), float(row["ema50"]), float(row["ema200"])
    adx_v, pdi, mdi = float(row["adx"]), float(row["pdi"]), float(row["mdi"])
    rvol_v, rsi_v, atr_v = float(row["rvol"]), float(row["rsi"]), float(row["atr14"])
    atr_rank = float(row["atr_rank"])
    st_line = float(row["st_line"])

    l_trend = (15 if t == 1 else 0) + (8 if c > e20 else 0) + (8 if c > e50 else 0) + (9 if c > e200 else 0)
    s_trend = (15 if t == -1 else 0) + (8 if c < e20 else 0) + (8 if c < e50 else 0) + (9 if c < e200 else 0)
    l_str = min(25, int(round((adx_v / 40.0) * 25))) if (adx_v >= 22 and pdi > mdi) else 0
    s_str = min(25, int(round((adx_v / 40.0) * 25))) if (adx_v >= 22 and mdi > pdi) else 0
    v_pts = 20 if rvol_v >= 2.0 else (15 if rvol_v >= 1.3 else (10 if rvol_v >= 1.0 else 4))
    l_vol = v_pts if c >= o else v_pts // 2
    s_vol = v_pts if c <= o else v_pts // 2
    l_mom = 15 if (52 <= rsi_v <= 70) else (8 if 45 <= rsi_v < 52 else 3)
    s_mom = 15 if (30 <= rsi_v <= 48) else (8 if 48 < rsi_v <= 55 else 3)

    l_score = min(100, l_trend + l_str + l_vol + l_mom)
    s_score = min(100, s_trend + s_str + s_vol + s_mom)
    htf_trend = "BUY" if c > e200 else "SELL"

    return {
        "price": c, "high": float(row["High"]), "low": float(row["Low"]),
        "st_trend": t, "st_line": st_line, "atr": atr_v, "atr_rank": atr_rank,
        "rsi": rsi_v, "rvol": rvol_v, "adx": adx_v,
        "l_score": l_score, "s_score": s_score, "htf_trend": htf_trend,
        "st_cfg": f"{st_len}/{st_mult}",
    }


def count_today_entries(positions):
    today_str = get_ist_now().strftime("%Y-%m-%d")
    meta = positions.get("_meta", {})
    if meta.get("date") != today_str:
        return 0
    return int(meta.get("new_entries", 0))


def bump_today_entries(positions):
    today_str = get_ist_now().strftime("%Y-%m-%d")
    meta = positions.get("_meta", {})
    if meta.get("date") != today_str:
        meta = {"date": today_str, "new_entries": 0}
    meta["new_entries"] = int(meta.get("new_entries", 0)) + 1
    positions["_meta"] = meta


# ==============================================================================
# 8. PROCESS SYMBOL & BROADCAST DUAL-CHAT HTML ALERTS
# ==============================================================================
def process_symbol(sym, label, df, category, topic_id, ban_set, positions, msg_log, is_inr=True):
    info = analyze_df(df, category=category)
    if not info:
        return

    now_ist = get_ist_now()
    now_str = now_ist.strftime("%d %b %H:%M IST")
    fmt_p = fmt_inr if is_inr else (lambda v: fmt_global(sym, v))
    active = positions.get(sym)

    # 1) Manage Active Position
    if active and isinstance(active, dict) and "side" in active:
        side = active["side"]
        entry = float(active["entry"])
        sl = float(active["sl"])
        next_tp = float(active["next_tp"])
        step = float(active["step"])
        tp_stage = int(active["tp_stage"])
        reply_ids = active.get("msg_ids")

        # SEBI 3:10 PM Auto Square-Off Warning
        if category in ("NSE", "INDIAN_INDICES") and is_nse_squareoff_window(now_ist) and not active.get("sq_warned"):
            txt = (
                f"⏰ <b>3:10 PM AUTO SQUARE-OFF — {html.escape(label)}</b>\n"
                f"Side: <code>{side}</code> | LTP: <code>{fmt_p(info['price'])}</code> (Entry: <code>{fmt_p(entry)}</code>)\n"
                f"<i>SEBI peak-margin window (2:45–3:30 PM). Close intraday before broker 3:20 PM cut-off.</i>"
            )
            send_telegram(txt, msg_log, permanent=True, reply_to_msg_id=reply_ids, topic_id=topic_id)
            active["sq_warned"] = True
            positions[sym] = active
            return

        # Target Hit
        if (side == "BUY" and info["high"] >= next_tp) or (side == "SELL" and info["low"] <= next_tp):
            new_sl = entry if tp_stage == 1 else (
                entry + step * (tp_stage - 1) if side == "BUY" else entry - step * (tp_stage - 1)
            )
            new_tp = (next_tp + step) if side == "BUY" else (next_tp - step)
            pct = ((next_tp - entry) / entry * 100.0) if side == "BUY" else ((entry - next_tp) / entry * 100.0)
            txt = (
                f"🎯 <b>T{tp_stage} HIT — {html.escape(label)}</b>\n"
                f"Side: <code>{side}</code> | Hit: <code>{fmt_p(next_tp)}</code> (<code>{pct:+.2f}%</code>)\n"
                f"Locked SL: <code>{fmt_p(new_sl)}</code> | Next TP: <code>{fmt_p(new_tp)}</code>\n"
                f"⏰ {now_str}"
            )
            send_telegram(txt, msg_log, permanent=True, reply_to_msg_id=reply_ids, topic_id=topic_id)
            active["sl"], active["next_tp"], active["tp_stage"] = new_sl, new_tp, tp_stage + 1
            positions[sym] = active
            return

        # Stop-Loss / Trailing Profit Exit
        if (side == "BUY" and info["price"] <= sl) or (side == "SELL" and info["price"] >= sl):
            pct = ((info["price"] - entry) / entry * 100.0) if side == "BUY" else ((entry - info["price"]) / entry * 100.0)
            tag = "PROFIT BOOKED" if pct >= 0 else "STOPPED OUT"
            icon = "✅" if pct >= 0 else "🛑"
            txt = (
                f"{icon} <b>{tag} — {html.escape(label)}</b>\n"
                f"Side: <code>{side}</code> | Exit: <code>{fmt_p(info['price'])}</code> (Entry: <code>{fmt_p(entry)}</code>)\n"
                f"Return: <code>{pct:+.2f}%</code> | ⏰ {now_str}"
            )
            send_telegram(txt, msg_log, permanent=True, reply_to_msg_id=reply_ids, topic_id=topic_id)
            positions[sym] = {"cooldown_until": time.time() + SL_COOLDOWN_SEC}
            return
        return

    # 2) Hard Entry Filters (Anti-Chop, Anti-Overtrading, SEBI Compliance)
    clean_base = sym.replace(".NS", "").upper()
    if clean_base in ban_set:
        return
    if active and isinstance(active, dict) and time.time() < active.get("cooldown_until", 0):
        return
    if category in ("NSE", "INDIAN_INDICES") and (is_nse_opening_trap(now_ist) or is_nse_squareoff_window(now_ist)):
        return
    if info["atr_rank"] >= VOL_WILD_MAX_PCT:
        return
    if count_today_entries(positions) >= MAX_NEW_TRADES_PER_DAY:
        return

    side, score = None, 0
    if info["st_trend"] == 1 and info["htf_trend"] == "BUY" and info["l_score"] >= REVERSAL_MIN_SCORE and info["adx"] >= 22:
        side, score = "BUY", info["l_score"]
    elif info["st_trend"] == -1 and info["htf_trend"] == "SELL" and info["s_score"] >= REVERSAL_MIN_SCORE and info["adx"] >= 22:
        side, score = "SELL", info["s_score"]

    if not side:
        return

    risk_dist = max(abs(info["price"] - info["st_line"]), 0.01)
    qty = max(1, math.floor((CAPITAL_INR * (RISK_PCT / 100.0)) / risk_dist))
    step = info["atr"] * TP_STEP_MULT
    tp1 = info["price"] + step if side == "BUY" else info["price"] - step
    tp2 = info["price"] + step * 2 if side == "BUY" else info["price"] - step * 2
    icon = "🟢" if side == "BUY" else "🔴"
    badge = "🔥 SUPER " if score >= SUPER_SCORE else "ULTRA PRO "

    news_title = get_latest_news_title(sym, label)
    news_line = f"\n{format_news_badge(news_title)}" if news_title else ""

    ai_line = ""
    if analyze_trade_setup is not None:
        try:
            ai_raw = analyze_trade_setup(
                symbol=label, side=side, price=info["price"],
                score=score, rsi=info["rsi"], rvol=info["rvol"],
                adx=info["adx"], htf_trend=info["htf_trend"], vol_rank=info["atr_rank"],
            )
            if ai_raw:
                ai_line = f"\n{html.escape(ai_raw.replace('*', '').replace('`', ''))}"
        except Exception as e:
            print(f"[AI GUARD SKIP] {label}: {e}", flush=True)

    txt = (
        f"{icon} <b>{badge}{side} — {html.escape(label)}</b>\n"
        f"Score: <code>{score}/100</code> | Entry: <code>{fmt_p(info['price'])}</code> | Qty: <code>{qty}</code>\n"
        f"SL: <code>{fmt_p(info['st_line'])}</code> | T1: <code>{fmt_p(tp1)}</code> | T2: <code>{fmt_p(tp2)}</code>\n"
        f"RVOL: <code>{info['rvol']:.1f}x</code> | RSI: <code>{info['rsi']:.1f}</code> | ADX: <code>{info['adx']:.1f}</code>\n"
        f"HTF: <code>{info['htf_trend']}</code> | ST: <code>{info['st_cfg']}</code> | Vol: <code>{info['atr_rank']:.0f}%</code>"
        f"{news_line}{ai_line}\n"
        f"⏰ {now_str}"
    )
    msg_ids = send_telegram(txt, msg_log, permanent=True, topic_id=topic_id)
    positions[sym] = {
        "side": side, "entry": info["price"], "sl": info["st_line"],
        "next_tp": tp1, "step": step, "tp_stage": 1, "qty": qty,
        "opened_at": now_str, "msg_ids": msg_ids, "sq_warned": False,
    }
    bump_today_entries(positions)


# ==============================================================================
# 9. MAIN RUNNER (KEEPING ALL ORIGINAL FEEDS & LOOPS)
# ==============================================================================
def run_cycle():
    positions = load_json(POSITIONS_FILE, {})
    msg_log = cleanup_old_messages(load_json(MSG_LOG_FILE, []))
    open_cats = get_open_categories()
    ban_set = get_nse_fo_ban_set()

    # 1. Crypto (Binance Public Zero-Delay + yfinance fallback)
    if "CRYPTO" in open_cats:
        for name, yf_sym in CRYPTO_MARKETS.items():
            df = fetch_binance_crypto_df(name, interval="15m", limit=220)
            if df is None or df.empty:
                df = batch_download([yf_sym], period="10d", interval="15m").get(yf_sym)
            process_symbol(name, f"{name} [CRYPTO]", df, "CRYPTO", TOPICS["CRYPTO"], ban_set, positions, msg_log, is_inr=False)

    # 2. NSE & Indian Indices (yfinance batch)
    if "NSE" in open_cats:
        nse_data = batch_download(NSE_STOCKS, period="10d", interval="15m")
        for sym in NSE_STOCKS:
            label = sym.replace(".NS", "")
            process_symbol(sym, f"{label} [NSE]", nse_data.get(sym), "NSE", TOPICS["NSE"], ban_set, positions, msg_log, is_inr=True)

    if "INDIAN_INDICES" in open_cats:
        idx_data = batch_download(list(INDIAN_INDICES.values()), period="10d", interval="15m")
        for name, sym in INDIAN_INDICES.items():
            process_symbol(name, f"{name} [INDEX]", idx_data.get(sym), "INDIAN_INDICES", TOPICS["INDEX"], ban_set, positions, msg_log, is_inr=True)

    # 3. MCX India (Angel One SmartAPI Live Contracts)
    if "MCX" in open_cats:
        smart = get_angel_session()
        if smart:
            for name in ANGEL_MCX_MAP.keys():
                label, df = fetch_mcx_angel_df(smart, name, interval="FIFTEEN_MINUTE", days=7)
                if df is not None and not df.empty:
                    process_symbol(f"MCX_{name}", f"{label} [MCX]", df, "MCX", TOPICS["MCX"], ban_set, positions, msg_log, is_inr=True)

    # 4. Global Commodities
    if "INTL" in open_cats:
        g_data = batch_download(list(COMMODITIES.values()), period="10d", interval="15m")
        for name, sym in COMMODITIES.items():
            process_symbol(f"GLB_{name}", f"{name} [GLOBAL]", g_data.get(sym), "INTL", TOPICS["GLOBAL"], ban_set, positions, msg_log, is_inr=False)

    save_json(POSITIONS_FILE, positions)
    save_json(MSG_LOG_FILE, msg_log)
    print(f"[DONE] Cycle complete at {get_ist_now().isoformat()} | Ban count: {len(ban_set)}", flush=True)


def main():
    for i in range(LOOP_CYCLES):
        run_cycle()
        if i < LOOP_CYCLES - 1:
            time.sleep(LOOP_SLEEP_SEC)


if __name__ == "__main__":
    main()
