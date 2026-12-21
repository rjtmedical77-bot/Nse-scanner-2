import streamlit as st
import yfinance as yf
import pandas as pd
import numpy as np

st.set_page_config(page_title="NSE Intraday Top Screener", layout="wide")
st.title("🔥 NSE Intraday Top Peaking & Sell Screener")
st.caption("15-min timeframe | EMA 9/21 + RSI 14 + Volume Spike sorting")

# Top liquid Nifty 50 stocks (tame ahi vadhare add kari shako)
NIFTY_STOCKS = [
    "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS", "INFY.NS",
    "SBIN.NS", "BHARTIARTL.NS", "ITC.NS", "LT.NS", "KOTAKBANK.NS",
    "AXISBANK.NS", "BAJFINANCE.NS", "TATAMOTORS.NS", "TATASTEEL.NS",
    "SUNPHARMA.NS", "MARUTI.NS", "NTPC.NS", "ONGC.NS", "POWERGRID.NS",
    "M&M.NS", "HINDALCO.NS", "JSWSTEEL.NS", "COALINDIA.NS", "ADANIENT.NS",
    "ADANIPORTS.NS", "BEL.NS", "TRENT.NS", "WIPRO.NS", "HCLTECH.NS"
]

def calculate_rsi(series, period=14):
    delta = series.diff()
    gain = delta.where(delta > 0, 0.0).rolling(window=period).mean()
    loss = (-delta.where(delta < 0, 0.0)).rolling(window=period).mean()
    rs = gain / (loss.replace(0, np.nan))
    return 100 - (100 / (1 + rs))

@st.cache_data(ttl=120)  # Dar 2 minute auto-refresh cache
def scan_stocks(timeframe="15m"):
    results = []
    data = yf.download(NIFTY_STOCKS, period="5d", interval=timeframe, group_by="ticker", progress=False)

    for symbol in NIFTY_STOCKS:
        try:
            df = data[symbol].dropna()
            if len(df) < 30:
                continue

            close = df["Close"]
            vol = df["Volume"]

            ema9 = close.ewm(span=9, adjust=False).mean()
            ema21 = close.ewm(span=21, adjust=False).mean()
            rsi = calculate_rsi(close, 14)
            avg_vol = vol.rolling(20).mean()

            ltp = float(close.iloc[-1])
            prev_close = float(close.iloc[-2])
            pct_chg = ((ltp - prev_close) / prev_close) * 100
            curr_ema9 = float(ema9.iloc[-1])
            curr_ema21 = float(ema21.iloc[-1])
            curr_rsi = float(rsi.iloc[-1])
            vol_ratio = float(vol.iloc[-1] / avg_vol.iloc[-1]) if avg_vol.iloc[-1] > 0 else 1.0

            # Momentum Score (-100 to +100)
            score = 0
            if curr_ema9 > curr_ema21:
                score += 35
            else:
                score -= 35

            if ltp > curr_ema9:
                score += 20
            else:
                score -= 20

            if curr_rsi >= 60 and curr_rsi <= 78:
                score += 25
            elif curr_rsi <= 40 and curr_rsi >= 22:
                score -= 25

            if vol_ratio >= 1.5:
                score += 20 if pct_chg > 0 else -20

            if score >= 80:
                signal = "STRONG BUY 🚀"
            elif score >= 40:
                signal = "BUY"
            elif score <= -80:
                signal = "STRONG SELL 🔻"
            elif score <= -40:
                signal = "SELL"
            else:
                signal = "WAIT / SIDEWAYS"

            results.append({
                "Stock": symbol.replace(".NS", ""),
                "LTP (₹)": round(ltp, 2),
                "Candle %": round(pct_chg, 2),
                "RSI (14)": round(curr_rsi, 1),
                "Vol Ratio": round(vol_ratio, 2),
                "Score": score,
                "Signal": signal
            })
        except Exception:
            continue

    return pd.DataFrame(results)

timeframe = st.selectbox("Timeframe select karo:", ["5m", "15m", "30m"], index=1)

if st.button("🔄 Scan Live Market"):
    st.cache_data.clear()

with st.spinner("NSE market scan thai rahyu che..."):
    df_res = scan_stocks(timeframe)

if not df_res.empty:
    col1, col2 = st.columns(2)

    with col1:
        st.subheader("📈 Top Peaking (BUY List)")
        buy_df = df_res[df_res["Score"] > 0].sort_values(by=["Score", "Vol Ratio"], ascending=False)
        st.dataframe(buy_df, use_container_width=True, hide_index=True)

    with col2:
        st.subheader("📉 Top Dropping (SELL List)")
        sell_df = df_res[df_res["Score"] < 0].sort_values(by=["Score", "Vol Ratio"], ascending=[True, False])
        st.dataframe(sell_df, use_container_width=True, hide_index=True)
else:
    st.warning("Data fetch nathi thayo. Market hours ma athva network check karine fari try karo.")
    
