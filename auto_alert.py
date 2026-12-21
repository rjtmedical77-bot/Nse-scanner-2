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

CAPITAL_INR = 100000.0
RISK_PER_TRADE_PCT = 1.0

# HTTP Session ONLY for Telegram & Fear/Greed API (DO NOT pass to yfinance!)
WEB_HTTP = requests.Session()
WEB_HTTP.headers.update({"User-Agent": "Mozilla/5.0"})

# ==============================================================================
# 2. WATCHLISTS (NSE/BSE, INDICES, INDIAN/INTL MCX, FOREX, CRYPTO, LONG-TERM)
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

MCX_COMMODITIES = {
    "GOLD": "GC=F",
    "SILVER": "SI=F",
    "CRUDEOIL": "CL=F",
    "NATGAS": "NG=F",
    "COPPER": "HG=F"
}

INTL_MARKETS = {
    "EURUSD": "EURUSD=X",
    "GBPUSD": "GBPUSD=X",
    "USDINR": "INR=X",
    "DXY": "DX-Y.NYB",
    "SP500": "^GSPC",
    "NASDAQ": "^IXIC"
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
    if weekday < 5 and 900 <= hhmm <= 1545:
        open_cats.extend(["NSE", "INDIAN_INDICES"])
    if weekday < 5 and 900 <= hhmm <= 2335:
        open_cats.append("MCX")
    if weekday < 5:
        open_cats.append("INTL")
    open_cats.append("CRYPTO")
    return open_cats

# ==============================================================================
# 4. 2026 BATCH DOWNLOADER (CURL_CFFI COMPATIBLE, AVOIDS 429)
# ==============================================================================
def batch_download(tickers, period="10d", interval="15m", retries=2):
    tickers = list(dict.fromkeys(tickers))
    if not tickers:
        return {}
    result = {}
    for _ in range(retries):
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
                time.sleep(2.0)
                continue
            if len(tickers) == 1:
                df = raw.dropna()
                if not df.empty:
                    result[tickers[0]] = df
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
            time.sleep(2.0)
    return result

def mcx_inr_value(name, usd_price, usdinr_rate):
    if not usdinr_rate or usdinr_rate <= 0:
        return 0.0, ""
    if name == "GOLD":
        val = (usd_price / 31.1035) * 10.0 * usdinr_rate
        return val, f"~₹{val:,.0f}/10g"
    if name == "SILVER":
        val = usd_price * 32.1507 * usdinr_rate
        return val, f"~₹{val:,.0f}/kg"
    if name == "CRUDEOIL":
        val = usd_price * usdinr_rate
        return val, f"~₹{val:,.0f}/bbl"
    if name == "NATGAS":
        val = usd_price * usdinr_rate
        return val, f"~₹{val:,.2f}/mmbtu"
    if name == "COPPER":
        val = (usd_price / 0.4535) * usdinr_rate
        return val, f"~₹{val:,.2f}/kg"
    return 0.0, ""

# ==============================================================================
# 5. TELEGRAM & STATE HELPERS
# ==============================================================================
def send_telegram(text):
    if not TG_TOKEN or not TG_CHAT_ID:
        print(text)
        return False
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    max_len = 3900
    chunks = [text[i:i + max_len] for i in range(0, len(text), max_len)]
    for ch in chunks:
        for _ in range(3):
            try:
                r = WEB_HTTP.post(
                    url,
                    json={"chat_id": TG_CHAT_ID, "text": ch, "parse_mode": "HTML", "disable_web_page_preview": True},
                    timeout=15
                )
                if r.status_code == 200:
                    break
            except Exception:
                time.sleep(1.5)
    return True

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
    except Exception:
        pass

# ==============================================================================
# 6. LIVE MACRO RADAR & NEWS
# ==============================================================================
def get_macro_radar():
    parts = []
    usdinr_rate = 92.36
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
            parts.append(f"Crypto F&G: <b>{fg['data'][0]['value']} ({fg['data'][0]['value_classification']})</b>")
    except Exception:
        pass

    return (" | ".join(parts) if parts else "Macro updating..."), usdinr_rate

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
# 7. TECHNICAL INDICATORS & SCORING
# ==============================================================================
def ema(s, n): return s.ewm(span=n, adjust=False).mean()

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

def ttm_squeeze(df, n=20):
    c = df["Close"]
    b, std, ka = c.rolling(n).mean(), c.rolling(n).std(), atr(df, n)
    return bool(((b + 2.0 * std).iloc[-1] < (b + 1.5 * ka).iloc[-1]) and ((b - 2.0 * std).iloc[-1] > (b - 1.5 * ka).iloc[-1]))

def liquidity_sweep(df, lb=15):
    if len(df) < lb + 3: return None
    ph = df["High"].iloc[-(lb + 1):-1].max()
    pl = df["Low"].iloc[-(lb + 1):-1].min()
    last = df.iloc[-1]
    if last["Low"] < pl and last["Close"] > pl: return "BULL_SWEEP"
    if last["High"] > ph and last["Close"] < ph: return "BEAR_SWEEP"
    return None

def analyze_df(name, ticker, df, currency="₹", min_score=65):
    try:
        if df is None or len(df) < 60:
            return None
        close, vol = df["Close"], df["Volume"]
        e9, e21, e50 = ema(close, 9), ema(close, 21), ema(close, 50)
        e200 = ema(close, 200) if len(df) >= 200 else e50
        r14, a14, adx14 = rsi(close, 14), atr(df, 14), adx(df, 14)

        price = float(close.iloc[-1])
        ce9, ce21, ce50, ce200 = float(e9.iloc[-1]), float(e21.iloc[-1]), float(e50.iloc[-1]), float(e200.iloc[-1])
        cur_rsi = float(r14.iloc[-1]) if not np.isnan(r14.iloc[-1]) else 50.0
        cur_atr = float(a14.iloc[-1]) if not np.isnan(a14.iloc[-1]) else price * 0.01
        cur_adx = float(adx14.iloc[-1]) if not np.isnan(adx14.iloc[-1]) else 15.0

        avg_vol = float(vol.iloc[-21:-1].mean()) if len(vol) > 21 else float(vol.mean())
        vol_ratio = (float(vol.iloc[-1]) / avg_vol) if avg_vol > 0 else 1.0
        sqz, sweep = ttm_squeeze(df), liquidity_sweep(df)
        roc_10 = ((price / float(close.iloc[-11])) - 1) * 100 if len(close) > 11 else 0.0

        bull = (20 if ce9 > ce21 else 0) + (15 if ce21 > ce50 else 0) + (15 if price > ce200 else 0)
        bear = (20 if ce9 <= ce21 else 0) + (15 if ce21 <= ce50 else 0) + (15 if price <= ce200 else 0)
        if 52 <= cur_rsi <= 74: bull += 15
        elif 26 <= cur_rsi <= 48: bear += 15
        if cur_adx >= 20:
            if ce9 > ce21: bull += 10
            else: bear += 10
        if vol_ratio >= 1.25:
            if price >= float(df["Open"].iloc[-1]): bull += 10
            else: bear += 10
        if sweep == "BULL_SWEEP": bull += 15
        elif sweep == "BEAR_SWEEP": bear += 15
        if roc_10 > 1.0: bull += 5
        elif roc_10 < -1.0: bear += 5

        side, score = None, max(bull, bear)
        bias = "BUY" if bull > bear else "SELL"
        if bull >= min_score and bull > bear + 10:
            side, score = "BUY", min(100, bull)
        elif bear >= min_score and bear > bull + 10:
            side, score = "SELL", min(100, bear)

        tags = []
        if sqz: tags.append("SQZ")
        if sweep: tags.append("SWEEP")
        if abs(roc_10) >= 1.5: tags.append("RS+")
        grade = "A+" if score >= 85 else ("A" if score >= 75 else "B")

        if side == "BUY":
            sl, t1, t2, t3 = price - 1.5 * cur_atr, price + 1.2 * cur_atr, price + 2.4 * cur_atr, price + 3.6 * cur_atr
        elif side == "SELL":
            sl, t1, t2, t3 = price + 1.5 * cur_atr, price - 1.2 * cur_atr, price - 2.4 * cur_atr, price - 3.6 * cur_atr
        else:
            sl = t1 = t2 = t3 = 0.0

        rpu = abs(price - sl) if side else 0.0
        qty = max(1, int((CAPITAL_INR * (RISK_PER_TRADE_PCT / 100.0)) / rpu)) if rpu > 0 else 1

        return {
            "name": name, "ticker": ticker, "currency": currency, "price": price,
            "side": side, "bias": bias, "score": score, "grade": grade, "tags": tags,
            "rsi": cur_rsi, "adx": cur_adx, "vol_ratio": vol_ratio,
            "sl": sl, "t1": t1, "t2": t2, "t3": t3, "qty": qty
        }
    except Exception:
        return None

# ==============================================================================
# 8. POSITION TRACKING
# ==============================================================================
def update_positions_and_alerts(all_results, positions):
    updates, fresh_signals = [], []
    for r in all_results:
        sym, price, cur = r["name"], r["price"], r["currency"]
        prev = positions.get(sym)
        if prev and prev.get("side") in ("BUY", "SELL"):
            ps, entry, sl, t1, t3, t1_hit = prev["side"], prev["entry"], prev["sl"], prev["t1"], prev["t3"], prev.get("t1_hit", False)
            if ps == "BUY":
                if price <= sl:
                    updates.append(f"🛑 <b>{'TRAIL SL HIT' if t1_hit else 'SL HIT'}: {sym}</b> | Exit: {cur}{price:.2f} (Entry: {cur}{entry:.2f})")
                    positions[sym] = {"side": "FLAT", "last_price": price}
                elif price >= t3:
                    updates.append(f"🏆 <b>T3 FULL HIT: {sym}</b> | Exit: {cur}{price:.2f} (Entry: {cur}{entry:.2f})")
                    positions[sym] = {"side": "FLAT", "last_price": price}
                elif not t1_hit and price >= t1:
                    prev["t1_hit"], prev["sl"] = True, entry
                    positions[sym] = prev
                    updates.append(f"✅ <b>T1 HIT (BOOK 50%): {sym}</b> | {cur}{price:.2f} | 🛡️ SL → Entry ({cur}{entry:.2f})")
            else:
                if price >= sl:
                    updates.append(f"🛑 <b>{'TRAIL SL HIT' if t1_hit else 'SL HIT'}: {sym}</b> | Exit: {cur}{price:.2f} (Entry: {cur}{entry:.2f})")
                    positions[sym] = {"side": "FLAT", "last_price": price}
                elif price <= t3:
                    updates.append(f"🏆 <b>T3 FULL HIT: {sym}</b> | Exit: {cur}{price:.2f} (Entry: {cur}{entry:.2f})")
                    positions[sym] = {"side": "FLAT", "last_price": price}
                elif not t1_hit and price <= t1:
                    prev["t1_hit"], prev["sl"] = True, entry
                    positions[sym] = prev
                    updates.append(f"✅ <b>T1 HIT (BOOK 50%): {sym}</b> | {cur}{price:.2f} | 🛡️ SL → Entry ({cur}{entry:.2f})")

        prev_side = positions.get(sym, {}).get("side", "FLAT")
        if r["side"] in ("BUY", "SELL") and prev_side != r["side"]:
            positions[sym] = {
                "side": r["side"], "entry": price, "sl": r["sl"], "t1": r["t1"],
                "t2": r["t2"], "t3": r["t3"], "t1_hit": False,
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

    print(f"[{now_ist.strftime('%Y-%m-%d %H:%M IST')}] Open: {open_cats}")

    jobs = []
    if "NSE" in open_cats:
        for t in NSE_STOCKS:
            jobs.append(("NSE", t.replace(".NS", ""), t, "₹", 65))
    if "INDIAN_INDICES" in open_cats:
        for name, t in INDIAN_INDICES.items():
            jobs.append(("INDICES", name, t, "₹", 65))
    if "MCX" in open_cats:
        for name, t in MCX_COMMODITIES.items():
            jobs.append(("MCX", name, t, "$", 55))
    if "INTL" in open_cats:
        for name, t in INTL_MARKETS.items():
            jobs.append(("INTL", name, t, "$", 65))
    if "CRYPTO" in open_cats:
        for name, t in CRYPTO_MARKETS.items():
            jobs.append(("CRYPTO", name, t, "$", 65))

    data_map = batch_download([j[2] for j in jobs], period="10d", interval="15m", retries=2)

    all_results = []
    mcx_board = []
    crypto_board = []

    for cat, name, ticker, cur, min_sc in jobs:
        df = data_map.get(ticker)
        if df is None: continue
        res = analyze_df(name, ticker, df, currency=cur, min_score=min_sc)
        if not res: continue
        res["cat"] = cat
        if cat == "MCX":
            _, inr_str = mcx_inr_value(name, res["price"], usdinr_rate)
            res["inr_hint"] = inr_str
            st = f"🟢 BUY" if res["side"] == "BUY" else (f"🔴 SELL" if res["side"] == "SELL" else f"⏳ {res['bias']}/WAIT")
            mcx_board.append(f"• <b>{name}:</b> {inr_str} | ${res['price']:.2f} | {st} ({res['score']}/100, RSI {res['rsi']:.0f})")
        else:
            res["inr_hint"] = ""
        if cat == "CRYPTO" and name in ("BTC-USDT", "ETH-USDT", "SOL-USDT"):
            st = f"🟢 BUY" if res["side"] == "BUY" else (f"🔴 SELL" if res["side"] == "SELL" else f"⏳ WAIT")
            crypto_board.append(f"• <b>{name.split('-')[0]}:</b> ${res['price']:,.2f} | {st} ({res['score']}/100)")
        all_results.append(res)

    updates, fresh_signals = update_positions_and_alerts(all_results, positions)
    save_positions(positions)

    time_str = now_ist.strftime("%I:%M %p IST")
    cats_str = " + ".join(open_cats)

    msg = [
        f"👑 <b>MASTER PRO V26 • ALL-MARKET LIVE</b>",
        f"🕒 {time_str} | Live: <b>{cats_str}</b>",
        f"🌍 {macro_text}"
    ]

    if mcx_board:
        msg.append("\n🇮🇳/🌐 <b>INDIAN MCX (₹) & INTL COMMODITIES ($)</b>")
        msg.extend(mcx_board)

    if crypto_board:
        msg.append("\n₿ <b>CRYPTO 24x7 BOARD</b>")
        msg.extend(crypto_board)

    if updates:
        msg.append("\n⚡ <b>OPEN TRADE UPDATES (SL / TP / CLOSE)</b>")
        msg.extend(updates)

    if fresh_signals:
        fresh_signals.sort(key=lambda x: x["score"], reverse=True)
        msg.append("\n🔥 <b>FRESH SIGNALS</b>")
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

    send_telegram("\n".join(msg))

if __name__ == "__main__":
    main()
