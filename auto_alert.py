import os
import math
import requests
import yfinance as yf
import pandas as pd
import numpy as np

# 1. TELEGRAM & RISK SETTINGS (MASTER_PRO_V20 RULES)
TG_TOKEN = os.environ.get("TG_TOKEN", "").strip()
TG_CHAT_ID = os.environ.get("TG_CHAT_ID", "").strip()

CAPITAL_INR = 100000.0   # Tamari capital (₹) for NSE/BSE/FUT
CAPITAL_USD = 1000.0     # Reference capital ($) for MCX/Global/Crypto
RISK_PCT = 1.0           # Van Tharp 1% Risk Rule per trade
MAX_EXT_PCT = 10.0       # Anti-Chase: Max distance from 50 EMA (%)
ST_LEN = 25
ST_MULT = 3.5
ADX_MIN = 20.0           # Skip sideways market
TP_STEP_MULT = 1.5       # 1.5R step for T1, T2, T3, T4+ AUTO
MAX_PER_CAT = 5          # Dar category mathi TOP 5 signals

# Format: (Ticker, Display Name, Category, Currency, MCX_Conv_Factor)
MARKETS = [
    # --- FUTURES PROXY (INDICES) ---
    ("^NSEI", "NIFTY 50", "FUT", "₹", None),
    ("^NSEBANK", "BANKNIFTY", "FUT", "₹", None),
    ("^BSESN", "SENSEX", "FUT", "₹", None),
    ("^CNXFIN", "FINNIFTY", "FUT", "₹", None),

    # --- NSE & BSE TOP STOCKS ---
    ("RELIANCE.NS", "RELIANCE", "NSE", "₹", None),
    ("TCS.NS", "TCS", "NSE", "₹", None),
    ("HDFCBANK.NS", "HDFCBANK", "NSE", "₹", None),
    ("ICICIBANK.NS", "ICICIBANK", "NSE", "₹", None),
    ("INFY.NS", "INFY", "NSE", "₹", None),
    ("SBIN.NS", "SBIN", "NSE", "₹", None),
    ("BHARTIARTL.NS", "BHARTIARTL", "NSE", "₹", None),
    ("ITC.NS", "ITC", "NSE", "₹", None),
    ("LT.NS", "LT", "NSE", "₹", None),
    ("KOTAKBANK.NS", "KOTAKBANK", "NSE", "₹", None),
    ("AXISBANK.NS", "AXISBANK", "NSE", "₹", None),
    ("BAJFINANCE.NS", "BAJFINANCE", "NSE", "₹", None),
    ("TATASTEEL.NS", "TATASTEEL", "NSE", "₹", None),
    ("SUNPHARMA.NS", "SUNPHARMA", "NSE", "₹", None),
    ("MARUTI.NS", "MARUTI", "NSE", "₹", None),
    ("NTPC.NS", "NTPC", "NSE", "₹", None),
    ("M&M.NS", "M&M", "NSE", "₹", None),
    ("HINDALCO.NS", "HINDALCO", "NSE", "₹", None),
    ("JSWSTEEL.NS", "JSWSTEEL", "NSE", "₹", None),
    ("BEL.NS", "BEL", "NSE", "₹", None),
    ("HAL.NS", "HAL", "NSE", "₹", None),
    ("TRENT.NS", "TRENT", "NSE", "₹", None),
    ("TITAN.NS", "TITAN", "NSE", "₹", None),
    ("ETERNAL.NS", "ETERNAL", "NSE", "₹", None),

    # --- MCX (INDIAN ₹ APPROX + INTL $) ---
    ("CL=F", "CRUDE OIL", "MCX", "$", 1.0),
    ("NG=F", "NATURAL GAS", "MCX", "$", 1.0),
    ("GC=F", "GOLD (10g)", "MCX", "$", 10.0 / 31.1035),
    ("SI=F", "SILVER (1kg)", "MCX", "$", 1000.0 / 31.1035),
    ("HG=F", "COPPER (1kg)", "MCX", "$", 2.20462),

    # --- INTERNATIONAL INDICES & CRYPTO ---
    ("^GSPC", "S&P 500", "INTL", "$", None),
    ("^IXIC", "NASDAQ", "INTL", "$", None),
    ("BTC-USD", "BITCOIN", "INTL", "$", None),
    ("ETH-USD", "ETHEREUM", "INTL", "$", None),
    ("BNB-USD", "BNB", "INTL", "$", None),
]

TICKERS = [m[0] for m in MARKETS]
META = {m[0]: (m[1], m[2], m[3], m[4]) for m in MARKETS}

def get_usdinr():
    try:
        fx = yf.download("USDINR=X", period="5d", interval="1d", progress=False)
        if fx is not None and len(fx) > 0:
            col = fx["Close"]
            if isinstance(col, pd.DataFrame):
                col = col.iloc[:, 0]
            return float(col.dropna().iloc[-1])
    except Exception:
        pass
    return 86.0

def send_tg(msg):
    if not TG_TOKEN or not TG_CHAT_ID:
        print("Telegram credentials missing!")
        return
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    try:
        r = requests.post(
            url,
            data={"chat_id": TG_CHAT_ID, "text": msg, "parse_mode": "Markdown"},
            timeout=15
        )
        print("TG Status:", r.status_code)
    except Exception as e:
        print("TG Error:", e)

def calc_atr(df, period=14):
    hl = df["High"] - df["Low"]
    hc = (df["High"] - df["Close"].shift()).abs()
    lc = (df["Low"] - df["Close"].shift()).abs()
    tr = pd.concat([hl, hc, lc], axis=1).max(axis=1)
    return tr.ewm(alpha=1/period, adjust=False).mean()

def calc_adx(df, period=14):
    up = df["High"].diff()
    down = -df["Low"].diff()
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    tr = pd.concat([
        df["High"] - df["Low"],
        (df["High"] - df["Close"].shift()).abs(),
        (df["Low"] - df["Close"].shift()).abs()
    ], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1/period, adjust=False).mean().replace(0, np.nan)
    plus_di = 100 * (pd.Series(plus_dm, index=df.index).ewm(alpha=1/period, adjust=False).mean() / atr)
    minus_di = 100 * (pd.Series(minus_dm, index=df.index).ewm(alpha=1/period, adjust=False).mean() / atr)
    dx = 100 * ((plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan))
    return dx.ewm(alpha=1/period, adjust=False).mean()

def calc_supertrend(df, period=25, mult=3.5):
    hl2 = (df["High"] + df["Low"]) / 2.0
    atr = calc_atr(df, period)
    up_band = (hl2 - mult * atr).to_numpy()
    dn_band = (hl2 + mult * atr).to_numpy()
    close = df["Close"].to_numpy()

    n = len(df)
    final_up = np.copy(up_band)
    final_dn = np.copy(dn_band)
    trend = np.ones(n, dtype=int)

    for i in range(1, n):
        if np.isnan(final_up[i - 1]):
            final_up[i - 1] = up_band[i]
        if np.isnan(final_dn[i - 1]):
            final_dn[i - 1] = dn_band[i]

        final_up[i] = up_band[i] if (up_band[i] > final_up[i - 1] or close[i - 1] < final_up[i - 1]) else final_up[i - 1]
        final_dn[i] = dn_band[i] if (dn_band[i] < final_dn[i - 1] or close[i - 1] > final_dn[i - 1]) else final_dn[i - 1]

        prev_t = trend[i - 1]
        if prev_t == 1 and close[i] < final_up[i]:
            trend[i] = -1
        elif prev_t == -1 and close[i] > final_dn[i]:
            trend[i] = 1
        else:
            trend[i] = prev_t

    st_line = np.where(trend == 1, final_up, final_dn)
    return pd.Series(trend, index=df.index), pd.Series(st_line, index=df.index)

def analyze_symbol(sym, df_5m, df_60m, usdinr):
    if df_5m is None or len(df_5m) < 60:
        return None
    df = df_5m.dropna(subset=["Open", "High", "Low", "Close"]).copy()
    if len(df) < 60:
        return None

    name, cat, cur, mcx_factor = META[sym]
    close = df["Close"]
    vol = df["Volume"].fillna(0)
    ema50 = close.ewm(span=50, adjust=False).mean()
    ema200 = close.ewm(span=200, adjust=False).mean()
    atr14 = calc_atr(df, 14)
    adx14 = calc_adx(df, 14)
    vol_sma = vol.rolling(20).mean()
    trend, st_line = calc_supertrend(df, ST_LEN, ST_MULT)

    idx = -2  # Last fully closed 5m candle
    ltp = float(close.iloc[-1])
    sig_c = float(close.iloc[idx])
    c_e50 = float(ema50.iloc[idx])
    c_e200 = float(ema200.iloc[idx])
    c_atr = float(atr14.iloc[idx]) if not np.isnan(atr14.iloc[idx]) else ltp * 0.005
    c_adx = float(adx14.iloc[idx]) if not np.isnan(adx14.iloc[idx]) else 0.0
    c_st = float(st_line.iloc[idx])
    c_trend = int(trend.iloc[idx])
    p_trend = int(trend.iloc[idx - 1])
    vol_strong = float(vol.iloc[idx]) >= float(vol_sma.iloc[idx]) if vol_sma.iloc[idx] > 0 else True

    htf_bull, htf_bear = True, True
    if df_60m is not None and len(df_60m) >= 52:
        df60 = df_60m.dropna(subset=["Close"])
        if len(df60) >= 52:
            h_close = df60["Close"]
            h_ema50 = h_close.ewm(span=50, adjust=False).mean()
            htf_bull = float(h_close.iloc[-2]) > float(h_ema50.iloc[-2])
            htf_bear = float(h_close.iloc[-2]) < float(h_ema50.iloc[-2])

    dist_50_pct = abs(sig_c - c_e50) / c_e50 * 100.0 if c_e50 > 0 else 0.0
    if dist_50_pct > MAX_EXT_PCT or c_adx < ADX_MIN:
        return None

    vcp_tight = float(atr14.iloc[idx - 1]) < float(atr14.iloc[idx - 10]) * 0.90
    vcp_dry = float(vol_sma.iloc[idx - 1]) < float(vol_sma.iloc[idx - 10]) * 0.90
    vcp_tag = " [VCP]" if (vcp_tight and vcp_dry and vol_strong) else ""

    flip_up = (c_trend == 1 and p_trend == -1)
    flip_dn = (c_trend == -1 and p_trend == 1)

    lt_bull = sig_c > c_e200 and c_e50 > c_e200
    lt_bear = sig_c < c_e200 and c_e50 < c_e200
    step_risk = c_atr * TP_STEP_MULT

    cap = CAPITAL_INR if cur == "₹" else CAPITAL_USD
    risk_per_share = max(abs(ltp - c_st), 0.0001)
    safe_qty = max(1, math.floor((cap * (RISK_PCT / 100.0)) / risk_per_share))

    mcx_line = ""
    if mcx_factor is not None:
        inr_px = ltp * usdinr * mcx_factor
        mcx_line = f" (₹{inr_px:,.0f})"

    if flip_up:
        is_super = lt_bull and htf_bull and vol_strong
        icon = "🔥★" if is_super else "🟢"
        label = "SUPER BUY" if is_super else "BUY"
        t1, t2, t3 = ltp + step_risk, ltp + step_risk * 2, ltp + step_risk * 3
        msg = (
            f"{icon} *{label}: {name}{vcp_tag}*\n"
            f"   Entry: {cur}{ltp:.2f}{mcx_line} | Qty: *{safe_qty}* | SL: {cur}{c_st:.2f}\n"
            f"   T1: {cur}{t1:.2f} | T2: {cur}{t2:.2f} | T3: {cur}{t3:.2f} | T4+: AUTO"
        )
        return (cat, c_adx + (20 if is_super else 0), msg)

    if flip_dn:
        is_super = lt_bear and htf_bear and vol_strong
        icon = "🔻★" if is_super else "🔴"
        label = "SUPER SELL" if is_super else "SELL"
        t1, t2, t3 = ltp - step_risk, ltp - step_risk * 2, ltp - step_risk * 3
        msg = (
            f"{icon} *{label}: {name}{vcp_tag}*\n"
            f"   Entry: {cur}{ltp:.2f}{mcx_line} | Qty: *{safe_qty}* | SL: {cur}{c_st:.2f}\n"
            f"   T1: {cur}{t1:.2f} | T2: {cur}{t2:.2f} | T3: {cur}{t3:.2f} | T4+: AUTO"
        )
        return (cat, c_adx + (20 if is_super else 0), msg)

    return None

def run_scan():
    usdinr = get_usdinr()
    data_5m = yf.download(TICKERS, period="5d", interval="5m", group_by="ticker", progress=False, threads=False)
    data_60m = yf.download(TICKERS, period="30d", interval="60m", group_by="ticker", progress=False, threads=False)

    buckets = {"NSE": [], "FUT": [], "MCX": [], "INTL": []}

    for sym in TICKERS:
        try:
            df5 = data_5m[sym].copy() if sym in data_5m else None
            df60 = data_60m[sym].copy() if sym in data_60m else None
            if df5 is not None and isinstance(df5.columns, pd.MultiIndex):
                df5.columns = df5.columns.get_level_values(0)
            if df60 is not None and isinstance(df60.columns, pd.MultiIndex):
                df60.columns = df60.columns.get_level_values(0)

            res = analyze_symbol(sym, df5, df60, usdinr)
            if res:
                cat, score, text = res
                buckets[cat].append((score, text))
        except Exception as e:
            print(f"Skip {sym}: {e}")
            continue

    sections = []
    titles = [
        ("NSE", "🇮🇳 *NSE / BSE TOP*"),
        ("FUT", "📈 *FUTURES PROXY (INDICES)*"),
        ("MCX", "🛢 *MCX + INTL COMMODITIES*"),
        ("INTL", "🌍 *GLOBAL & CRYPTO*"),
    ]

    for key, title in titles:
        items = buckets[key]
        if items:
            # Sort by strongest trend (ADX + Super bonus) and pick TOP 5
            items.sort(key=lambda x: x[0], reverse=True)
            top_items = [x[1] for x in items[:MAX_PER_CAT]]
            sections.append(f"{title}\n" + "\n\n".join(top_items))

    if sections:
        final_msg = "🌐 *MASTER PRO V20 • 5m TOP PACK*\n\n" + "\n\n━━━━━━━━━━━━━━\n".join(sections)
        send_tg(final_msg)
    else:
        print("No fresh 5m V20 signals in any category right now.")

if __name__ == "__main__":
    run_scan()
