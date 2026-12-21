import os
import requests
import yfinance as yf
import pandas as pd
import numpy as np

TG_TOKEN = os.environ.get("TG_TOKEN", "").strip()
TG_CHAT_ID = os.environ.get("TG_CHAT_ID", "").strip()

STOCKS = [
    "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS", "INFY.NS",
    "SBIN.NS", "BHARTIARTL.NS", "ITC.NS", "LT.NS", "KOTAKBANK.NS",
    "AXISBANK.NS", "BAJFINANCE.NS", "TATASTEEL.NS", "SUNPHARMA.NS",
    "MARUTI.NS", "NTPC.NS", "ONGC.NS", "POWERGRID.NS", "M&M.NS",
    "HINDALCO.NS", "JSWSTEEL.NS", "COALINDIA.NS", "BEL.NS", "HAL.NS",
    "TRENT.NS", "ZYDUSLIFE.NS", "WIPRO.NS", "HCLTECH.NS"
]

def send_tg(msg):
    if not TG_TOKEN or not TG_CHAT_ID:
        print("Telegram credentials missing!")
        return
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={"chat_id": TG_CHAT_ID, "text": msg, "parse_mode": "Markdown"}, timeout=10)
        print("TG Status:", r.status_code, "| Resp:", r.text)
    except Exception as e:
        print("TG Error:", e)

def calc_rsi(series, period=14):
    delta = series.diff()
    gain = delta.where(delta > 0, 0.0).rolling(period).mean()
    loss = (-delta.where(delta < 0, 0.0)).rolling(period).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))

def calc_atr(df, period=14):
    hl = df["High"] - df["Low"]
    hc = (df["High"] - df["Close"].shift()).abs()
    lc = (df["Low"] - df["Close"].shift()).abs()
    return pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(period).mean()

def calc_vwap(df):
    tp = (df["High"] + df["Low"] + df["Close"]) / 3
    vol = df["Volume"].replace(0, np.nan)
    return (tp * vol).cumsum() / vol.cumsum()

def run_scan():
    data = yf.download(STOCKS, period="5d", interval="15m", group_by="ticker", progress=False, threads=True)
    alerts = []

    for sym in STOCKS:
        try:
            df = data[sym].copy()
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            df = df.dropna(subset=["Open", "High", "Low", "Close"])
            if len(df) < 35:
                continue

            idx = -2  # Full closed candle
            close = df["Close"]
            vol = df["Volume"].fillna(0)
            ema9 = close.ewm(span=9, adjust=False).mean()
            ema21 = close.ewm(span=21, adjust=False).mean()
            ema50 = close.ewm(span=50, adjust=False).mean()
            vwap = calc_vwap(df)
            rsi = calc_rsi(close, 14)
            atr = calc_atr(df, 14)
            avg_vol = vol.rolling(20).mean()

            ltp = float(close.iloc[-1])
            sig_c = float(close.iloc[idx])
            prev_c = float(close.iloc[idx - 1])
            chg_pct = ((sig_c - prev_c) / prev_c) * 100
            c_e9 = float(ema9.iloc[idx])
            c_e21 = float(ema21.iloc[idx])
            c_e50 = float(ema50.iloc[idx])
            c_vwap = float(vwap.iloc[idx]) if not np.isnan(vwap.iloc[idx]) else c_e21
            c_rsi = float(rsi.iloc[idx]) if not np.isnan(rsi.iloc[idx]) else 50.0
            c_atr = float(atr.iloc[idx]) if not np.isnan(atr.iloc[idx]) else ltp * 0.01
            vol_ratio = float(vol.iloc[idx] / avg_vol.iloc[idx]) if avg_vol.iloc[idx] > 0 else 1.0

            score = 0
            score += 25 if c_e9 > c_e21 else -25
            score += 20 if sig_c > c_e50 else -20
            score += 15 if sig_c > c_vwap else -15
            if 55 <= c_rsi <= 76:
                score += 20
            elif 24 <= c_rsi <= 45:
                score -= 20
            if vol_ratio >= 1.3:
                score += 20 if chg_pct >= 0 else -20

            name = sym.replace(".NS", "")
            if score >= 80:
                sl, tp1, tp2 = ltp - 1.5*c_atr, ltp + 1.5*c_atr, ltp + 2.5*c_atr
                alerts.append(f"🔥 *SUPER BUY: {name}*\nLTP: ₹{ltp:.2f} | RSI: {c_rsi:.1f} | Vol: {vol_ratio:.1f}x\nSL: ₹{sl:.2f} | TP1: ₹{tp1:.2f} | TP2: ₹{tp2:.2f}")
            elif score <= -80:
                sl, tp1, tp2 = ltp + 1.5*c_atr, ltp - 1.5*c_atr, ltp - 2.5*c_atr
                alerts.append(f"🔻 *SUPER SELL: {name}*\nLTP: ₹{ltp:.2f} | RSI: {c_rsi:.1f} | Vol: {vol_ratio:.1f}x\nSL: ₹{sl:.2f} | TP1: ₹{tp1:.2f} | TP2: ₹{tp2:.2f}")
        except Exception:
            continue

    if alerts:
        final_msg = "📊 *NSE 15m Auto-Alert*\n\n" + "\n\n".join(alerts[:8])
        send_tg(final_msg)
    else:
        print("No SUPER BUY/SELL signals right now.")
        send_tg("✅ Auto-Scanner Test OK! Market scan thayu, atyare koi SUPER BUY/SELL signal nathi.")

if __name__ == "__main__":
    run_scan()
