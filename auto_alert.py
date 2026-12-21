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
IST = timezone(timedelta(hours=5, minutes=30))

# Position Sizing Settings
CAPITAL_INR = 100000.0
RISK_PER_TRADE_PCT = 1.0  # 1% risk per trade

# HTTP Session ONLY for Telegram & Fear/Greed API (DO NOT pass to yfinance!)
WEB_HTTP = requests.Session()
WEB_HTTP.headers.update({"User-Agent": "Mozilla/5.0"})

# ==============================================================================
# 2. WATCHLISTS (NSE/BSE, INDICES, MCX, INTL, CRYPTO, LONG-TERM GOLD)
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

MCX_PROXY = {
    "MCX_GOLD": "GC=F",
    "MCX_SILVER": "SI=F",
    "MCX_CRUDEOIL": "CL=F",
    "MCX_NATGAS": "NG=F",
    "MCX_COPPER": "HG=F"
}

INTL_MARKETS = {
    "EURUSD": "EURUSD=X",
    "GBPUSD": "GBPUSD=X",
    "USDINR": "INR=X",
    "DXY": "DX-Y.NYB",
    "SP500": "^GSPC",
    "NASDAQ": "^IXIC",
    "GOLD_SPOT": "GC=F"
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
    # NSE / BSE / Indian Indices: Mon-Fri, 09:00 AM - 03:45 PM IST
    if weekday < 5 and 900 <= hhmm <= 1545:
        open_cats.extend(["NSE", "INDIAN_INDICES"])

    # MCX Commodities: Mon-Fri, 09:00 AM - 11:35 PM IST
    if weekday < 5 and 900 <= hhmm <= 2335:
        open_cats.append("MCX")

    # International Forex/Indices: Mon-Fri
    if weekday < 5:
        open_cats.append("INTL")

    # Crypto: 24x7
    open_cats.append("CRYPTO")
    return open_cats

# ==============================================================================
# 4. 2026 BATCH DOWNLOADER (AVOIDS 429 RATE LIMITS)
# ==============================================================================
def batch_download(tickers, period="10d", interval="15m", retries=2):
    tickers = list(dict.fromkeys(tickers))
    if not tickers:
        return {}
    result = {}
    for attempt in range(retries):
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
                time.sleep(2.5)
                continue

            if len(tickers) == 1:
                t = tickers[0]
                df = raw.dropna()
                if not df.empty:
                    result[t] = df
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
            time.sleep(2.5)
    return result

# Approximate MCX INR Base Parity Converter (excludes Indian import duty/GST)
def mcx_inr_parity(name, usd_price, usdinr_rate):
    if not usdinr_rate or usdinr_rate <= 0:
        return ""
    if name == "MCX_GOLD":
        inr_10g = (usd_price / 31.1035) * 10.0 * usdinr_rate
        return f"~₹{inr_10g:,.0f}/10g"
    if name == "MCX_SILVER":
        inr_1kg = usd_price * 32.1507 * usdinr_rate
        return f"~₹{inr_1kg:,.0f}/kg"
    if name == "MCX_CRUDEOIL":
        inr_bbl = usd_price * usdinr_rate
        return f"~₹{inr_bbl:,.0f}/bbl"
    if name == "MCX_NATGAS":
        inr_mmbtu = usd_price * usdinr_rate
        return f"~₹{inr_mmbtu:,.2f}/mmbtu"
    if name == "MCX_COPPER":
        inr_kg = (usd_price / 0.4535) * usdinr_rate
        return f"~₹{inr_kg:,.2f}/kg"
    return ""

# ==============================================================================
# 5. TELEGRAM & STATE HELPERS
# ==============================================================================
def send_telegram(text):
    if not TG_TOKEN or not TG_CHAT_ID:
        print("[TG SKIPPED] Missing TG_TOKEN or TG_CHAT_ID")
        print(text)
        return False
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    max_len = 3900
    chunks = [text[i:i + max_len] for i in range(0, len(text), max_len)]
    ok = True
    for ch in chunks:
        for attempt in range(3):
            try:
                r = WEB_HTTP.post(
                    url,
                    json={
                        "chat_id": TG_CHAT_ID,
                        "text": ch,
                        "parse_mode": "HTML",
                        "disable_web_page_preview": True
                    },
                    timeout=15
                )
                if r.status_code == 200:
                    break
                print(f"[TG ERROR] {r.status_code}: {r.text}")
                ok = False
            except Exception as e:
                print(f"[TG RETRY {attempt+1}] {e}")
                time.sleep(1.5)
                ok = False
    return ok

def load_positions():
    if os.path.exists(POSITIONS_FILE):
        try:
            with open(POSITIONS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_positions(pos):
    try:
        with open(POSITIONS_FILE, "w", encoding="utf-8") as f:
            json.dump(pos, f, indent=2)
    except Exception as e:
        print(f"[SAVE ERR] {e}")

# ==============================================================================
# 6. LIVE MACRO RADAR & NEWS HEADLINES
# ==============================================================================
def get_macro_radar():
    parts = []
    usdinr_rate = 85.0
    macro_data = batch_download(["^INDIAVIX", "DX-Y.NYB", "INR=X"], period="5d", interval="1d", retries=2)

    if "^INDIAVIX" in macro_data and not macro_data["^INDIAVIX"].empty:
        parts.append(f"India VIX: <b>{float(macro_data['^INDIAVIX']['Close'].iloc[-1]):.2f}</b>")

    if "DX-Y.NYB" in macro_data and not macro_data["DX-Y.NYB"].empty:
        parts.append(f"DXY: <b>{float(macro_data['DX-Y.NYB']['Close'].iloc[-1]):.2f}</b>")

    if "INR=X" in macro_data and not macro_data["INR=X"].empty:
        usdinr_rate = float(macro_data["INR=X"]["Close"].iloc[-1])
        parts.append(f"USD/INR: <b>{usdinr_rate:.2f}</b>")

    try:
        fg = WEB_HTTP.get("https://api.alternative.me/fng/?limit=1", timeout=8).json()
        if "data" in fg and len(fg["data"]) > 0:
            val = fg["data"][0]["value"]
            cls = fg["data"][0]["value_classification"]
            parts.append(f"Crypto F&G: <b>{val} ({cls})</b>")
    except Exception:
        pass

    text = " | ".join(parts) if parts else "Macro data updating..."
    return text, usdinr_rate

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
# 7. TECHNICAL INDICATORS & INSTITUTIONAL SCORING (0-100)
# ==============================================================================
def ema(series, n):
    return series.ewm(span=n, adjust=False).mean()

def rsi(series, n=14):
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))

def atr(df, n=14):
    high, low, close = df["High"], df["Low"], df["Close"]
    tr = pd.concat([
        high - low,
        (high - close.shift(1)).abs(),
        (low - close.shift(1)).abs()
    ], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()

def adx(df, n=14):
    high, low, close = df["High"], df["Low"], df["Close"]
    up = high.diff()
    down = -low.diff()
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    tr = pd.concat([
        high - low,
        (high - close.shift(1)).abs(),
        (low - close.shift(1)).abs()
    ], axis=1).max(axis=1)
    tr_s = tr.ewm(alpha=1 / n, adjust=False).mean().replace(0, np.nan)
    plus_di = 100 * pd.Series(plus_dm, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / tr_s
    minus_di = 100 * pd.Series(minus_dm, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / tr_s
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.ewm(alpha=1 / n, adjust=False).mean()

def ttm_squeeze(df, n=20):
    close = df["Close"]
    basis = close.rolling(n).mean()
    std = close.rolling(n).std()
    bb_u, bb_l = basis + 2.0 * std, basis - 2.0 * std
    kc_atr = atr(df, n)
    kc_u, kc_l = basis + 1.5 * kc_atr, basis - 1.5 * kc_atr
    return bool((bb_u.iloc[-1] < kc_u.iloc[-1]) and (bb_l.iloc[-1] > kc_l.iloc[-1]))

def liquidity_sweep(df, lookback=15):
    if len(df) < lookback + 3:
        return None
    prev_high = df["High"].iloc[-(lookback + 1):-1].max()
    prev_low = df["Low"].iloc[-(lookback + 1):-1].min()
    last = df.iloc[-1]
    if last["Low"] < prev_low and last["Close"] > prev_low:
        return "BULL_SWEEP"
    if last["High"] > prev_high and last["Close"] < prev_high:
        return "BEAR_SWEEP"
    return None

def analyze_df(name, ticker, df, currency="₹"):
    try:
        if df is None or len(df) < 60:
            return None

        close = df["Close"]
        vol = df["Volume"]

        e9 = ema(close, 9)
        e21 = ema(close, 21)
        e50 = ema(close, 50)
        e200 = ema(close, 200) if len(df) >= 200 else e50
        r14 = rsi(close, 14)
        a14 = atr(df, 14)
        adx14 = adx(df, 14)

        price = float(close.iloc[-1])
        cur_e9, cur_e21, cur_e50, cur_e200 = float(e9.iloc[-1]), float(e21.iloc[-1]), float(e50.iloc[-1]), float(e200.iloc[-1])
        cur_rsi = float(r14.iloc[-1]) if not np.isnan(r14.iloc[-1]) else 50.0
        cur_atr = float(a14.iloc[-1]) if not np.isnan(a14.iloc[-1]) else price * 0.01
        cur_adx = float(adx14.iloc[-1]) if not np.isnan(adx14.iloc[-1]) else 15.0

        avg_vol = float(vol.iloc[-21:-1].mean()) if len(vol) > 21 else float(vol.mean())
        vol_ratio = (float(vol.iloc[-1]) / avg_vol) if avg_vol > 0 else 1.0

        sqz = ttm_squeeze(df)
        sweep = liquidity_sweep(df)
        roc_10 = ((price / float(close.iloc[-11])) - 1) * 100 if len(close) > 11 else 0.0

        bull_score = 0
        bear_score = 0

        if cur_e9 > cur_e21: bull_score += 20
        else: bear_score += 20

        if cur_e21 > cur_e50: bull_score += 15
        else: bear_score += 15

        if price > cur_e200: bull_score += 15
        else: bear_score += 15

        if 52 <= cur_rsi <= 74: bull_score += 15
        elif 26 <= cur_rsi <= 48: bear_score += 15

        if cur_adx >= 20:
            if cur_e9 > cur_e21: bull_score += 10
            else: bear_score += 10

        if vol_ratio >= 1.25:
            if price >= float(df["Open"].iloc[-1]): bull_score += 10
            else: bear_score += 10

        if sweep == "BULL_SWEEP": bull_score += 15
        elif sweep == "BEAR_SWEEP": bear_score += 15

        if roc_10 > 1.0: bull_score += 5
        elif roc_10 < -1.0: bear_score += 5

        side = None
        score = 0
        if bull_score >= 65 and bull_score > bear_score + 15:
            side = "BUY"
            score = min(100, bull_score)
        elif bear_score >= 65 and bear_score > bull_score + 15:
            side = "SELL"
            score = min(100, bear_score)

        tags = []
        if sqz: tags.append("SQZ")
        if sweep: tags.append("SWEEP")
        if abs(roc_10) >= 1.5: tags.append("RS+")

        grade = "A+" if score >= 85 else ("A" if score >= 75 else "B")

        if side == "BUY":
            sl = price - (1.5 * cur_atr)
            t1 = price + (1.2 * cur_atr)
            t2 = price + (2.4 * cur_atr)
            t3 = price + (3.6 * cur_atr)
        elif side == "SELL":
            sl = price + (1.5 * cur_atr)
            t1 = price - (1.2 * cur_atr)
            t2 = price - (2.4 * cur_atr)
            t3 = price - (3.6 * cur_atr)
        else:
            sl = t1 = t2 = t3 = 0.0

        risk_per_unit = abs(price - sl) if side else 0.0
        qty = max(1, int((CAPITAL_INR * (RISK_PER_TRADE_PCT / 100.0)) / risk_per_unit)) if risk_per_unit > 0 else 1

        return {
            "name": name,
            "ticker": ticker,
            "currency": currency,
            "price": price,
            "side": side,
            "score": score,
            "grade": grade,
            "tags": tags,
            "rsi": cur_rsi,
            "adx": cur_adx,
            "vol_ratio": vol_ratio,
            "sl": sl,
            "t1": t1,
            "t2": t2,
            "t3": t3,
            "qty": qty
        }
    except Exception:
        return None

# ==============================================================================
# 8. POSITION TRACKING (SL / T1 / T2 / T3 / NO-SPAM)
# ==============================================================================
def update_positions_and_alerts(all_results, positions):
    updates = []
    fresh_signals = []

    for r in all_results:
        sym = r["name"]
        price = r["price"]
        cur = r["currency"]
        prev = positions.get(sym)

        if prev and prev.get("side") in ("BUY", "SELL"):
            p_side = prev["side"]
            entry = prev["entry"]
            sl = prev["sl"]
            t1 = prev["t1"]
            t3 = prev["t3"]
            t1_hit = prev.get("t1_hit", False)

            if p_side == "BUY":
                if price <= sl:
                    lbl = "TRAIL SL HIT" if t1_hit else "SL HIT / FULL CLOSE"
                    updates.append(f"🛑 <b>{lbl}: {sym}</b>\nExit: {cur}{price:.2f} (Entry: {cur}{entry:.2f})")
                    positions[sym] = {"side": "FLAT", "last_price": price}
                elif price >= t3:
                    updates.append(f"🏆 <b>T3 FULL TARGET HIT: {sym}</b>\nExit: {cur}{price:.2f} (Entry: {cur}{entry:.2f})")
                    positions[sym] = {"side": "FLAT", "last_price": price}
                elif (not t1_hit) and price >= t1:
                    prev["t1_hit"] = True
                    prev["sl"] = entry
                    positions[sym] = prev
                    updates.append(f"✅ <b>T1 HIT (BOOK 50%): {sym}</b>\nPrice: {cur}{price:.2f} | 🛡️ SL → Entry ({cur}{entry:.2f})")
            else:
                if price >= sl:
                    lbl = "TRAIL SL HIT" if t1_hit else "SL HIT / FULL CLOSE"
                    updates.append(f"🛑 <b>{lbl}: {sym}</b>\nExit: {cur}{price:.2f} (Entry: {cur}{entry:.2f})")
                    positions[sym] = {"side": "FLAT", "last_price": price}
                elif price <= t3:
                    updates.append(f"🏆 <b>T3 FULL TARGET HIT: {sym}</b>\nExit: {cur}{price:.2f} (Entry: {cur}{entry:.2f})")
                    positions[sym] = {"side": "FLAT", "last_price": price}
                elif (not t1_hit) and price <= t1:
                    prev["t1_hit"] = True
                    prev["sl"] = entry
                    positions[sym] = prev
                    updates.append(f"✅ <b>T1 HIT (BOOK 50%): {sym}</b>\nPrice: {cur}{price:.2f} | 🛡️ SL → Entry ({cur}{entry:.2f})")

        prev_side = positions.get(sym, {}).get("side", "FLAT")
        if r["side"] in ("BUY", "SELL") and prev_side != r["side"]:
            positions[sym] = {
                "side": r["side"],
                "entry": price,
                "sl": r["sl"],
                "t1": r["t1"],
                "t2": r["t2"],
                "t3": r["t3"],
                "t1_hit": False,
                "time": get_ist_now().strftime("%Y-%m-%d %H:%M IST")
            }
            fresh_signals.append(r)

    return updates, fresh_signals

# ==============================================================================
# 9. MAIN EXECUTION
# ==============================================================================
def main():
    now_ist = get_ist_now()
    open_cats = get_open_categories(now_ist)
    positions = load_positions()
    macro_text, usdinr_rate = get_macro_radar()

    print(f"[{now_ist.strftime('%Y-%m-%d %H:%M IST')}] Open Categories: {open_cats}")

    jobs = []
    if "NSE" in open_cats:
        for t in NSE_STOCKS:
            jobs.append(("NSE", t.replace(".NS", ""), t, "₹"))
    if "INDIAN_INDICES" in open_cats:
        for name, t in INDIAN_INDICES.items():
            jobs.append(("INDICES", name, t, "₹"))
    if "MCX" in open_cats:
        for name, t in MCX_PROXY.items():
            jobs.append(("MCX", name, t, "$"))
    if "INTL" in open_cats:
        for name, t in INTL_MARKETS.items():
            jobs.append(("INTL", name, t, "$"))
    if "CRYPTO" in open_cats:
        for name, t in CRYPTO_MARKETS.items():
            jobs.append(("CRYPTO", name, t, "$"))

    all_tickers = [j[2] for j in jobs]
    data_map = batch_download(all_tickers, period="10d", interval="15m", retries=2)

    all_results = []
    hb_pulses = []

    for cat, name, ticker, cur in jobs:
        df = data_map.get(ticker)
        if df is None:
            continue
        res = analyze_df(name, ticker, df, currency=cur)
        if res:
            res["cat"] = cat
            if cat == "MCX":
                res["inr_hint"] = mcx_inr_parity(name, res["price"], usdinr_rate)
            else:
                res["inr_hint"] = ""
            all_results.append(res)

            if cat == "MCX" and name in ("MCX_GOLD", "MCX_CRUDEOIL", "MCX_NATGAS", "MCX_COPPER"):
                inr_tag = f" ({res['inr_hint']})" if res["inr_hint"] else ""
                hb_pulses.append(f"{name.replace('MCX_', '')}: ${res['price']:.2f}{inr_tag}")
            if cat == "CRYPTO" and name in ("BTC-USDT", "ETH-USDT"):
                hb_pulses.append(f"{name.split('-')[0]}: ${res['price']:,.0f}")

    updates, fresh_signals = update_positions_and_alerts(all_results, positions)
    save_positions(positions)

    # Long-Term Gold List (Daily 1D check — sent once per fresh run window or during NSE hours)
    gold_lines = []
    if "NSE" in open_cats or now_ist.minute < 5:
        gold_map = batch_download(LONG_TERM_GOLD, period="6mo", interval="1d", retries=2)
        for gt in LONG_TERM_GOLD:
            gdf = gold_map.get(gt)
            if gdf is not None and len(gdf) >= 20:
                gclose = float(gdf["Close"].iloc[-1])
                ge20 = float(ema(gdf["Close"], 20).iloc[-1])
                status = "STRONG HOLD" if gclose >= ge20 else "ACCUMULATE"
                gold_lines.append(f"🏆 {gt.replace('.NS', '')} | ₹{gclose:.2f} | {status}")

    time_str = now_ist.strftime("%I:%M %p IST")
    cats_str = " + ".join(open_cats)

    if updates or fresh_signals:
        msg = [
            f"👑 <b>MASTER PRO V25 • INSTITUTIONAL PACK</b>",
            f"🕒 {time_str} | Live: <b>{cats_str}</b>",
            f"🌍 {macro_text}",
            ""
        ]

        if updates:
            msg.append("⚡ <b>OPEN TRADE UPDATES (SL / TP / CLOSE)</b>")
            msg.extend(updates)
            msg.append("")

        if fresh_signals:
            fresh_signals.sort(key=lambda x: x["score"], reverse=True)
            msg.append("🔥 <b>FRESH INSTITUTIONAL SIGNALS</b>")
            for s in fresh_signals[:10]:
                icon = "🟢 BUY" if s["side"] == "BUY" else "🔴 SELL"
                tag_str = " ".join([f"[{tg}]" for tg in s["tags"]])
                c = s["currency"]
                inr_txt = f" ({s['inr_hint']})" if s.get("inr_hint") else ""
                news_line = get_latest_news_title(s["ticker"])
                news_txt = f"\n📰 {news_line}" if news_line else ""
                msg.append(
                    f"\n<b>{icon} [{s['cat']}] {s['name']}</b> | Grade: <b>{s['grade']} ({s['score']}/100)</b> {tag_str}\n"
                    f"Entry: {c}{s['price']:.2f}{inr_txt} | Qty: {s['qty']} | 🛡️ SL: {c}{s['sl']:.2f}\n"
                    f"🎯 T1: {c}{s['t1']:.2f} | T2: {c}{s['t2']:.2f} | T3: {c}{s['t3']:.2f}\n"
                    f"📊 RSI: {s['rsi']:.1f} | ADX: {s['adx']:.1f} | Vol: {s['vol_ratio']:.1f}x{news_txt}"
                )

        if gold_lines:
            msg.append("\n🏆 <b>LONG-TERM GOLD LIST (SAFE 1D)</b>")
            msg.extend(gold_lines)

        send_telegram("\n".join(msg))
    else:
        pulse_line = " | ".join(hb_pulses[:5]) if hb_pulses else "All open markets scanned cleanly."
        hb_msg = (
            f"📡 <b>V25 LIVE RADAR</b> ({time_str})\n"
            f"Live: <b>{cats_str}</b> | No new A+ trigger\n"
            f"🌍 {macro_text}\n"
            f"💹 {pulse_line}"
        )
        if gold_lines:
            hb_msg += "\n\n🏆 <b>LONG-TERM GOLD LIST (1D)</b>\n" + "\n".join(gold_lines)
        send_telegram(hb_msg)

if __name__ == "__main__":
    main()
