import os
import json
import math
import time
import urllib.parse
import xml.etree.ElementTree as ET
import requests
import yfinance as yf
import pandas as pd
import numpy as np

# 1. TELEGRAM & RISK SETTINGS (MASTER_PRO_V22 - LIVE STATUS + NO SPAM)
TG_TOKEN = os.environ.get("TG_TOKEN", "").strip()
TG_CHAT_ID = os.environ.get("TG_CHAT_ID", "").strip()

CAPITAL_INR = 100000.0
CAPITAL_USD = 1000.0
RISK_PCT = 1.0
MAX_EXT_PCT = 10.0
ST_LEN = 25
ST_MULT = 3.5
ADX_MIN = 15.0
TP_STEP_MULT = 1.5
MAX_PER_CAT = 5
STATE_FILE = "positions.json"

FALLBACK_NSE = [
    "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS", "INFY.NS",
    "SBIN.NS", "BHARTIARTL.NS", "ITC.NS", "LT.NS", "KOTAKBANK.NS",
    "AXISBANK.NS", "BAJFINANCE.NS", "TATASTEEL.NS", "SUNPHARMA.NS",
    "MARUTI.NS", "NTPC.NS", "M&M.NS", "HINDALCO.NS", "JSWSTEEL.NS",
    "BEL.NS", "HAL.NS", "TRENT.NS", "TITAN.NS", "ETERNAL.NS"
]

FIXED_MARKETS = [
    # --- INDIAN FUTURES PROXY (INDICES) ---
    ("^NSEI", "NIFTY 50", "FUT", "₹", None),
    ("^NSEBANK", "BANKNIFTY", "FUT", "₹", None),
    ("^BSESN", "SENSEX", "FUT", "₹", None),
    ("^CNXFIN", "FINNIFTY", "FUT", "₹", None),

    # --- MCX (INDIAN ₹ APPROX + INTERNATIONAL $) ---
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

GOLD_LIST_STOCKS = [
    "WAAREEENER.NS", "ACE.NS", "SHILCTECH.NS", "INOXINDIA.NS",
    "SHARDAMOTR.NS", "FRONTSP.NS", "RELIANCE.NS", "TCS.NS",
    "HDFCBANK.NS", "ICICIBANK.NS", "INFY.NS", "SBIN.NS",
    "BHARTIARTL.NS", "LT.NS", "SUNPHARMA.NS", "BEL.NS",
    "HAL.NS", "TITAN.NS", "TRENT.NS", "ITC.NS"
]

def load_positions():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_positions(pos_dict):
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(pos_dict, f, indent=2)
    except Exception as e:
        print("Error saving positions:", e)

def get_dynamic_nse_stocks():
    dynamic = []
    try:
        from nsetools import Nse
        nse = Nse()
        for fn in (lambda: nse.get_top_gainers(index="NIFTY"),
                   lambda: nse.get_top_losers(index="NIFTY"),
                   lambda: nse.get_top_gainers(index="FNO")):
            rows = fn() or []
            for row in rows[:8]:
                sym = row.get("symbol") or row.get("SYMBOL")
                if sym:
                    tkr = f"{sym.strip().upper()}.NS"
                    if tkr not in dynamic:
                        dynamic.append(tkr)
    except Exception as e:
        print("Dynamic NSE fetch fallback:", e)
    return list(dict.fromkeys(dynamic + FALLBACK_NSE))[:28]

def get_news_effect(query_name):
    q = urllib.parse.quote_plus(f"{query_name} stock market price India")
    url = f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"
    try:
        r = requests.get(url, timeout=6, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code != 200:
            return ""
        root = ET.fromstring(r.content)
        item = root.find("./channel/item")
        if item is None:
            return ""
        title = (item.findtext("title") or "").strip()
        if " - " in title:
            title = title.rsplit(" - ", 1)[0].strip()
        if len(title) > 65:
            title = title[:62] + "..."
        tl = title.lower()
        bull_w = ["surge", "jump", "gain", "rally", "profit", "beat", "buy", "high", "boom", "upgrade", "order", "win", "rise"]
        bear_w = ["fall", "drop", "slump", "loss", "crash", "sell", "cut", "downgrade", "low", "decline", "dip", "risk", "miss"]
        b_score = sum(1 for w in bull_w if w in tl)
        s_score = sum(1 for w in bear_w if w in tl)
        tag = "🟢Bull" if b_score > s_score else "🔴Bear" if s_score > b_score else "⚪Neut"
        return f"\n   📰 [{tag}] {title}"
    except Exception:
        return ""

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
    chunks = [msg[i:i+3900] for i in range(0, len(msg), 3900)]
    for ch in chunks:
        try:
            r = requests.post(
                url,
                data={"chat_id": TG_CHAT_ID, "text": ch, "parse_mode": "Markdown"},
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

def check_open_positions(positions, data_15m):
    exit_alerts = []
    live_summary = []
    updated = dict(positions)
    for sym, pos in list(positions.items()):
        if sym not in data_15m:
            continue
        df = data_15m[sym].dropna(subset=["High", "Low", "Close"]).copy()
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        if len(df) < 2:
            continue
        cur_high = float(df["High"].iloc[-1])
        cur_low = float(df["Low"].iloc[-1])
        cur_close = float(df["Close"].iloc[-1])
        name = pos.get("name", sym.replace(".NS", "").replace(".BO", ""))
        cur = pos.get("cur", "₹")
        side = pos.get("side")
        entry = float(pos["entry"])
        sl = float(pos["sl"])
        t1, t2, t3 = float(pos["t1"]), float(pos["t2"]), float(pos["t3"])
        stage = int(pos.get("stage", 0))

        # Check SL HIT
        if side == "BUY" and cur_low <= sl:
            tag = "🛑 *SL HIT / FULL CLOSE*" if stage == 0 else "💰 *TRAIL SL HIT / FULL PROFIT*"
            exit_alerts.append(f"{tag}: *{name}*\n   Exit: {cur}{sl:.2f} (Entry: {cur}{entry:.2f})")
            del updated[sym]
            continue
        if side == "SELL" and cur_high >= sl:
            tag = "🛑 *SL HIT / FULL CLOSE*" if stage == 0 else "💰 *TRAIL SL HIT / FULL PROFIT*"
            exit_alerts.append(f"{tag}: *{name}*\n   Exit: {cur}{sl:.2f} (Entry: {cur}{entry:.2f})")
            del updated[sym]
            continue

        # Check Targets
        hit_event = False
        if side == "BUY":
            if stage < 1 and cur_high >= t1:
                updated[sym]["stage"] = 1
                updated[sym]["sl"] = entry
                exit_alerts.append(f"✅ *T1 HIT (BOOK 50%): {name}*\n   Price: {cur}{cur_close:.2f} | 🛡 SL → Entry ({cur}{entry:.2f})")
                hit_event = True
            elif stage < 2 and cur_high >= t2:
                updated[sym]["stage"] = 2
                updated[sym]["sl"] = t1
                exit_alerts.append(f"🎯 *T2 HIT: {name}*\n   Price: {cur}{cur_close:.2f} | 🛡 SL → T1 ({cur}{t1:.2f})")
                hit_event = True
            elif stage < 3 and cur_high >= t3:
                exit_alerts.append(f"🚀 *T3 HIT / FULL CLOSE: {name}*\n   Price: {cur}{cur_close:.2f} (Entry: {cur}{entry:.2f})")
                del updated[sym]
                hit_event = True
        elif side == "SELL":
            if stage < 1 and cur_low <= t1:
                updated[sym]["stage"] = 1
                updated[sym]["sl"] = entry
                exit_alerts.append(f"✅ *T1 HIT (BOOK 50%): {name}*\n   Price: {cur}{cur_close:.2f} | 🛡 SL → Entry ({cur}{entry:.2f})")
                hit_event = True
            elif stage < 2 and cur_low <= t2:
                updated[sym]["stage"] = 2
                updated[sym]["sl"] = t1
                exit_alerts.append(f"🎯 *T2 HIT: {name}*\n   Price: {cur}{cur_close:.2f} | 🛡 SL → T1 ({cur}{t1:.2f})")
                hit_event = True
            elif stage < 3 and cur_low <= t3:
                exit_alerts.append(f"🚀 *T3 HIT / FULL CLOSE: {name}*\n   Price: {cur}{cur_close:.2f} (Entry: {cur}{entry:.2f})")
                del updated[sym]
                hit_event = True

        # Build live P&L heartbeat line for open trades
        if not hit_event and sym in updated:
            pnl_pct = ((cur_close - entry) / entry * 100.0) if side == "BUY" else ((entry - cur_close) / entry * 100.0)
            p_icon = "🟢" if pnl_pct >= 0 else "🔴"
            s_icon = "📈" if side == "BUY" else "📉"
            live_summary.append(f"{s_icon} *{name}* ({side}) | {cur}{cur_close:.2f} | {p_icon} `{pnl_pct:+.2f}%` | SL: {cur}{sl:.2f}")

    return updated, exit_alerts, live_summary

def scan_gold_list():
    data_1d = yf.download(GOLD_LIST_STOCKS, period="1y", interval="1d", group_by="ticker", progress=False, threads=False)
    picks = []
    for sym in GOLD_LIST_STOCKS:
        try:
            df = data_1d[sym].dropna(subset=["Close"]).copy() if sym in data_1d else None
            if df is None:
                continue
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            if len(df) < 200:
                continue
            close = df["Close"]
            ltp = float(close.iloc[-1])
            ema50 = float(close.ewm(span=50, adjust=False).mean().iloc[-1])
            ema200 = float(close.ewm(span=200, adjust=False).mean().iloc[-1])
            name = sym.replace(".NS", "").replace(".BO", "")
            if ltp > ema200 and ema50 > ema200:
                dist_50 = ((ltp - ema50) / ema50) * 100
                status = "💎 *STRONG HOLD*" if dist_50 <= 12 else "⚠️ *HOLD (EXT)*"
                picks.append((dist_50, f"🏆 *{name}* | ₹{ltp:.2f} | {status}"))
        except Exception:
            continue
    picks.sort(key=lambda x: x[0])
    return [p[1] for p in picks[:5]]

def get_mcx_pulse(data_15m, usdinr):
    """Compact live snapshot for MCX / International commodities."""
    lines = []
    for sym, name, cat, cur, factor in FIXED_MARKETS:
        if cat != "MCX" or sym not in data_15m:
            continue
        try:
            df = data_15m[sym].dropna(subset=["Close"]).copy()
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            if len(df) < 2:
                continue
            ltp = float(df["Close"].iloc[-1])
            prev = float(df["Close"].iloc[-2])
            chg = ((ltp - prev) / prev) * 100 if prev > 0 else 0.0
            ico = "🟢" if chg >= 0 else "🔴"
            inr = ltp * usdinr * factor
            lines.append(f"{ico} *{name}*: ${ltp:.2f} (₹{inr:,.0f}) `{chg:+.2f}%`")
        except Exception:
            continue
    return lines

def analyze_symbol(sym, meta, df_15m, df_60m, usdinr, positions):
    if df_15m is None or len(df_15m) < 60:
        return None, None
    df = df_15m.dropna(subset=["Open", "High", "Low", "Close"]).copy()
    if len(df) < 60:
        return None, None

    name, cat, cur, mcx_factor = meta
    close = df["Close"]
    vol = df["Volume"].fillna(0)
    ema50 = close.ewm(span=50, adjust=False).mean()
    ema200 = close.ewm(span=200, adjust=False).mean()
    atr14 = calc_atr(df, 14)
    adx14 = calc_adx(df, 14)
    vol_sma = vol.rolling(20).mean()
    trend, st_line = calc_supertrend(df, ST_LEN, ST_MULT)

    idx = -2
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
        return None, None

    vcp_tight = float(atr14.iloc[idx - 1]) < float(atr14.iloc[idx - 10]) * 0.90
    vcp_dry = float(vol_sma.iloc[idx - 1]) < float(vol_sma.iloc[idx - 10]) * 0.90
    vcp_tag = " [VCP]" if (vcp_tight and vcp_dry and vol_strong) else ""

    flip_up = (c_trend == 1 and p_trend == -1)
    flip_dn = (c_trend == -1 and p_trend == 1)
    lt_bull = sig_c > c_e200 and c_e50 > c_e200
    lt_bear = sig_c < c_e200 and c_e50 < c_e200
    prev_side = positions.get(sym, {}).get("side")

    cont_buy = (not flip_up) and c_trend == 1 and lt_bull and htf_bull and c_adx >= 22.0 and prev_side != "BUY"
    cont_sell = (not flip_dn) and c_trend == -1 and lt_bear and htf_bear and c_adx >= 22.0 and prev_side != "SELL"

    step_risk = c_atr * TP_STEP_MULT
    cap = CAPITAL_INR if cur == "₹" else CAPITAL_USD
    risk_per_share = max(abs(ltp - c_st), 0.0001)
    safe_qty = max(1, math.floor((cap * (RISK_PCT / 100.0)) / risk_per_share))
    mcx_line = f" (₹{ltp * usdinr * mcx_factor:,.0f})" if mcx_factor is not None else ""

    if (flip_up or cont_buy) and prev_side != "BUY":
        is_super = lt_bull and htf_bull and vol_strong
        rev_tag = "FULL SELL → " if prev_side == "SELL" else ""
        mode_tag = "" if flip_up else " (TREND)"
        icon = "🔥★" if is_super else "🟢"
        label = rev_tag + ("SUPER BUY" if is_super else "BUY") + mode_tag
        t1, t2, t3 = ltp + step_risk, ltp + step_risk * 2, ltp + step_risk * 3
        msg_core = (
            f"{icon} *{label}: {name}{vcp_tag}*\n"
            f"   💰 Entry: {cur}{ltp:.2f}{mcx_line} | 📦 Qty: *{safe_qty}* | 🛡 SL: {cur}{c_st:.2f}\n"
            f"   🎯 T1: {cur}{t1:.2f} | T2: {cur}{t2:.2f} | T3: {cur}{t3:.2f}"
        )
        new_pos = {"name": name, "cur": cur, "side": "BUY", "entry": ltp, "sl": c_st, "t1": t1, "t2": t2, "t3": t3, "stage": 0}
        score = c_adx + (30 if flip_up else 0) + (20 if is_super else 0)
        return (cat, score, name, msg_core), new_pos

    if (flip_dn or cont_sell) and prev_side != "SELL":
        is_super = lt_bear and htf_bear and vol_strong
        rev_tag = "FULL BUY → " if prev_side == "BUY" else ""
        mode_tag = "" if flip_dn else " (TREND)"
        icon = "🔻★" if is_super else "🔴"
        label = rev_tag + ("SUPER SELL" if is_super else "SELL") + mode_tag
        t1, t2, t3 = ltp - step_risk, ltp - step_risk * 2, ltp - step_risk * 3
        msg_core = (
            f"{icon} *{label}: {name}{vcp_tag}*\n"
            f"   💰 Entry: {cur}{ltp:.2f}{mcx_line} | 📦 Qty: *{safe_qty}* | 🛡 SL: {cur}{c_st:.2f}\n"
            f"   🎯 T1: {cur}{t1:.2f} | T2: {cur}{t2:.2f} | T3: {cur}{t3:.2f}"
        )
        new_pos = {"name": name, "cur": cur, "side": "SELL", "entry": ltp, "sl": c_st, "t1": t1, "t2": t2, "t3": t3, "stage": 0}
        score = c_adx + (30 if flip_dn else 0) + (20 if is_super else 0)
        return (cat, score, name, msg_core), new_pos

    return None, None

def run_scan():
    positions = load_positions()
    nse_dynamic = get_dynamic_nse_stocks()
    markets = [(t, t.replace(".NS", ""), "NSE", "₹", None) for t in nse_dynamic] + FIXED_MARKETS
    tickers = [m[0] for m in markets]
    meta_map = {m[0]: (m[1], m[2], m[3], m[4]) for m in markets}

    usdinr = get_usdinr()
    time.sleep(1)
    data_15m = yf.download(tickers, period="10d", interval="15m", group_by="ticker", progress=False, threads=False)
    time.sleep(1)
    data_60m = yf.download(tickers, period="30d", interval="60m", group_by="ticker", progress=False, threads=False)

    positions, exit_alerts, live_summary = check_open_positions(positions, data_15m)

    buckets = {"NSE": [], "FUT": [], "MCX": [], "INTL": []}
    for sym in tickers:
        try:
            df15 = data_15m[sym].copy() if sym in data_15m else None
            df60 = data_60m[sym].copy() if sym in data_60m else None
            if df15 is not None and isinstance(df15.columns, pd.MultiIndex):
                df15.columns = df15.columns.get_level_values(0)
            if df60 is not None and isinstance(df60.columns, pd.MultiIndex):
                df60.columns = df60.columns.get_level_values(0)

            res, new_pos = analyze_symbol(sym, meta_map[sym], df15, df60, usdinr, positions)
            if res:
                cat, score, name, text = res
                buckets[cat].append((score, name, text))
            if new_pos:
                positions[sym] = new_pos
        except Exception as e:
            print(f"Skip {sym}: {e}")
            continue

    save_positions(positions)

    sections = []
    if exit_alerts:
        sections.append("⚡ *OPEN TRADE UPDATES (SL / TP / CLOSE)*\n" + "\n\n".join(exit_alerts))

    titles = [
        ("NSE", "🇮🇳 *NSE / BSE DYNAMIC TOP*"),
        ("FUT", "📈 *INDIAN FUTURES PROXY*"),
        ("MCX", "🛢 *MCX INDIAN + INTL*"),
        ("INTL", "🌍 *GLOBAL & CRYPTO*"),
    ]
    for key, title in titles:
        items = buckets[key]
        if items:
            items.sort(key=lambda x: x[0], reverse=True)
            top_blocks = []
            for _, name, core_text in items[:MAX_PER_CAT]:
                top_blocks.append(core_text + get_news_effect(name))
            sections.append(f"{title}\n" + "\n\n".join(top_blocks))

    if sections:
        gold_picks = scan_gold_list()
        if gold_picks:
            sections.append("🏆 *LONG-TERM GOLD LIST (SAFE 1D)*\n" + "\n".join(gold_picks))
        final_msg = "🌐 *MASTER PRO V22 • ALL-MARKET TOP PACK*\n\n" + "\n\n━━━━━━━━━━━━━━\n".join(sections)
        send_tg(final_msg)
    else:
        # Koi fresh signal na hoy to pan Live Heartbeat (MCX + Open Trades P&L) moklo!
        hb_parts = []
        if live_summary:
            hb_parts.append("📊 *LIVE OPEN TRADES (P&L)*\n" + "\n".join(live_summary[:10]))
        mcx_lines = get_mcx_pulse(data_15m, usdinr)
        if mcx_lines:
            hb_parts.append("🛢 *MCX / INTL LIVE PULSE*\n" + "\n".join(mcx_lines))
        if hb_parts:
            send_tg("⏱ *V22 LIVE STATUS (No New Flip)*\n\n" + "\n\n".join(hb_parts))
        else:
            print("No signals and no open trades right now.")

if __name__ == "__main__":
    run_scan()
