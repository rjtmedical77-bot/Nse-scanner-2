import streamlit as st
import yfinance as yf
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

st.set_page_config(page_title="Master Blaster Pro V3", layout="wide")

st.title("🚀 Master Blaster Pro V3 — Intraday & Valuation Terminal")
st.caption("Supertrend(10,3) + EMA(9/21/50/200) + VWAP + Closed-Candle Super Buy/Sell + Fundamental Valuation")

MARKETS = {
    "NSE / BSE Top Stocks": [
        "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS", "INFY.NS",
        "SBIN.NS", "BHARTIARTL.NS", "ITC.NS", "LT.NS", "KOTAKBANK.NS",
        "AXISBANK.NS", "BAJFINANCE.NS", "TATAMOTORS.NS", "TATASTEEL.NS",
        "SUNPHARMA.NS", "MARUTI.NS", "NTPC.NS", "ONGC.NS", "POWERGRID.NS",
        "M&M.NS", "HINDALCO.NS", "JSWSTEEL.NS", "COALINDIA.NS", "ADANIENT.NS",
        "ADANIPORTS.NS", "BEL.NS", "TRENT.NS", "WIPRO.NS", "HCLTECH.NS",
        "MCX.NS", "HAL.NS", "BHEL.NS", "ZOMATO.NS", "DLF.NS", "ZYDUSLIFE.NS"
    ],
    "Long-Term Value & Growth Watchlist": [
        "HDFCBANK.NS", "ICICIBANK.NS", "SBIN.NS", "TCS.NS", "INFY.NS",
        "RELIANCE.NS", "ITC.NS", "COALINDIA.NS", "NTPC.NS", "ONGC.NS",
        "POWERGRID.NS", "BEL.NS", "HAL.NS", "LT.NS", "SUNPHARMA.NS",
        "ZYDUSLIFE.NS", "M&M.NS", "TATAMOTORS.NS", "ACE.NS", "WAAREEENER.NS",
        "INOXINDIA.NS", "SHARDAMOTR.NS", "SHILCHAR.NS", "FRONTIER.BO"
    ],
    "Indices (F&O Direction)": [
        "^NSEI", "^NSEBANK", "^BSESN", "^CNXFIN", "^INDIAVIX"
    ],
    "Commodities (MCX Global Proxy)": [
        "GC=F", "SI=F", "CL=F", "NG=F", "HG=F"
    ],
    "Crypto (24x7)": [
        "BTC-USD", "ETH-USD", "BNB-USD", "SOL-USD"
    ]
}

SYMBOL_NAMES = {
    "^NSEI": "NIFTY 50", "^NSEBANK": "BANKNIFTY", "^BSESN": "SENSEX",
    "^CNXFIN": "FINNIFTY", "^INDIAVIX": "INDIA VIX",
    "GC=F": "GOLD (USD)", "SI=F": "SILVER (USD)", "CL=F": "CRUDE OIL (WTI)",
    "NG=F": "NATURAL GAS", "HG=F": "COPPER"
}

def clean_name(sym):
    return SYMBOL_NAMES.get(sym, sym.replace(".NS", "").replace(".BO", ""))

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
    tr = pd.concat([hl, hc, lc], axis=1).max(axis=1)
    return tr.rolling(period).mean()

def calc_vwap(df):
    tp = (df["High"] + df["Low"] + df["Close"]) / 3
    vol = df["Volume"].replace(0, np.nan)
    return (tp * vol).cumsum() / vol.cumsum()

def calc_supertrend(df, period=10, multiplier=3.0):
    atr = calc_atr(df, period)
    hl2 = (df["High"] + df["Low"]) / 2
    upper = hl2 + (multiplier * atr)
    lower = hl2 - (multiplier * atr)
    direction = np.ones(len(df), dtype=int)
    st_line = np.zeros(len(df))

    for i in range(1, len(df)):
        if df["Close"].iloc[i] > upper.iloc[i - 1]:
            direction[i] = 1
        elif df["Close"].iloc[i] < lower.iloc[i - 1]:
            direction[i] = -1
        else:
            direction[i] = direction[i - 1]
            if direction[i] == 1 and lower.iloc[i] < lower.iloc[i - 1]:
                lower.iloc[i] = lower.iloc[i - 1]
            if direction[i] == -1 and upper.iloc[i] > upper.iloc[i - 1]:
                upper.iloc[i] = upper.iloc[i - 1]
        st_line[i] = lower.iloc[i] if direction[i] == 1 else upper.iloc[i]

    return pd.Series(st_line, index=df.index), pd.Series(direction, index=df.index)

st.sidebar.header("⚙️ Terminal Controls")
market_choice = st.sidebar.selectbox("Market Select Karo:", list(MARKETS.keys()))
use_closed_candle = st.sidebar.checkbox("Full Candle Close Confirmation (Anti-Fakeout)", value=True)
tf = st.sidebar.selectbox("Timeframe:", ["5m", "15m", "30m", "1h", "1d", "1wk"], index=1)

if tf in ["5m", "15m"]:
    period = "5d"
elif tf in ["30m", "1h"]:
    period = "1mo"
elif tf == "1d":
    period = "1y"
else:
    period = "5y"

if st.sidebar.button("🔄 Refresh Live Data"):
    st.cache_data.clear()

@st.cache_data(ttl=120)
def scan_technical(symbols, period, tf, closed_only):
    results = []
    data = yf.download(symbols, period=period, interval=tf, group_by="ticker", progress=False, threads=True)
    single = len(symbols) == 1

    for sym in symbols:
        try:
            df = data.copy() if single else data[sym].copy()
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            df = df.dropna(subset=["Open", "High", "Low", "Close"])
            if len(df) < 35:
                continue

            idx = -2 if closed_only else -1
            close = df["Close"]
            vol = df["Volume"].fillna(0)

            ema9 = close.ewm(span=9, adjust=False).mean()
            ema21 = close.ewm(span=21, adjust=False).mean()
            ema50 = close.ewm(span=50, adjust=False).mean()
            ema200 = close.ewm(span=200, adjust=False).mean()
            vwap = calc_vwap(df)
            rsi = calc_rsi(close, 14)
            atr = calc_atr(df, 14)
            _, st_dir = calc_supertrend(df, 10, 3.0)
            avg_vol = vol.rolling(20).mean()

            ltp = float(close.iloc[-1])
            sig_c = float(close.iloc[idx])
            prev_c = float(close.iloc[idx - 1])
            chg_pct = ((sig_c - prev_c) / prev_c) * 100

            c_e9 = float(ema9.iloc[idx])
            c_e21 = float(ema21.iloc[idx])
            c_e50 = float(ema50.iloc[idx])
            c_e200 = float(ema200.iloc[idx])
            c_vwap = float(vwap.iloc[idx]) if not np.isnan(vwap.iloc[idx]) else c_e21
            c_rsi = float(rsi.iloc[idx]) if not np.isnan(rsi.iloc[idx]) else 50.0
            c_atr = float(atr.iloc[idx]) if not np.isnan(atr.iloc[idx]) else ltp * 0.01
            c_st = int(st_dir.iloc[idx])
            vol_ratio = float(vol.iloc[idx] / avg_vol.iloc[idx]) if avg_vol.iloc[idx] > 0 else 1.0

            # Multi-Factor Confluence Score (-100 to +100)
            score = 0
            if tf in ["1d", "1wk"]:
                score += 25 if sig_c > c_e200 else -25
                score += 20 if c_e50 > c_e200 else -20
                score += 20 if c_st == 1 else -20
                score += 15 if c_e21 > c_e50 else -15
                if 50 <= c_rsi <= 74:
                    score += 10
                elif c_rsi < 35:
                    score += 10
                if vol_ratio >= 1.2:
                    score += 10 if chg_pct >= 0 else -10
            else:
                score += 20 if c_st == 1 else -20
                score += 20 if c_e9 > c_e21 else -20
                score += 15 if sig_c > c_e50 else -15
                score += 15 if sig_c > c_vwap else -15
                if 55 <= c_rsi <= 76:
                    score += 15
                elif 24 <= c_rsi <= 45:
                    score -= 15
                if vol_ratio >= 1.3:
                    score += 15 if chg_pct >= 0 else -15

            if score >= 80:
                signal = "SUPER BUY 🔥"
            elif score >= 45:
                signal = "BUY ✅"
            elif score <= -80:
                signal = "SUPER SELL 🔻"
            elif score <= -45:
                signal = "SELL ❌"
            else:
                signal = "WAIT / SIDEWAYS"

            if score >= 0:
                sl, tp1, tp2, tp3 = ltp - 1.5*c_atr, ltp + 1.5*c_atr, ltp + 2.5*c_atr, ltp + 4.0*c_atr
            else:
                sl, tp1, tp2, tp3 = ltp + 1.5*c_atr, ltp - 1.5*c_atr, ltp - 2.5*c_atr, ltp - 4.0*c_atr

            results.append({
                "Symbol": sym,
                "Name": clean_name(sym),
                "LTP": round(ltp, 2),
                "Chg %": round(chg_pct, 2),
                "Supertrend": "BULL 🟢" if c_st == 1 else "BEAR 🔴",
                "RSI": round(c_rsi, 1),
                "Vol Ratio": round(vol_ratio, 2),
                "Score": score,
                "Signal": signal,
                "SL": round(sl, 2),
                "TP1": round(tp1, 2),
                "TP2": round(tp2, 2),
                "TP3": round(tp3, 2)
            })
        except Exception:
            continue
    return pd.DataFrame(results)

@st.cache_data(ttl=1800)
def scan_valuation(symbols):
    rows = []
    for sym in symbols:
        if sym.startswith("^") or "=F" in sym or "-USD" in sym:
            continue
        try:
            info = yf.Ticker(sym).info
            pe = info.get("trailingPE")
            fpe = info.get("forwardPE")
            pb = info.get("priceToBook")
            roe = info.get("returnOnEquity")
            de = info.get("debtToEquity")
            div_y = info.get("dividendYield")
            ltp = info.get("currentPrice") or info.get("regularMarketPrice")
            high52 = info.get("fiftyTwoWeekHigh")

            if pe is None and pb is None:
                continue

            roe_pct = round(roe * 100, 1) if roe is not None else None
            de_ratio = round(de / 100, 2) if de is not None else None
            div_pct = round(div_y * 100, 2) if div_y is not None else None
            disc_52w = round(((high52 - ltp) / high52) * 100, 1) if (high52 and ltp) else None

            vscore = 0
            if pe is not None:
                if 0 < pe <= 20: vscore += 30
                elif 20 < pe <= 35: vscore += 18
                elif 35 < pe <= 50: vscore += 8
            if pb is not None:
                if 0 < pb <= 3: vscore += 20
                elif 3 < pb <= 6: vscore += 10
            if roe_pct is not None:
                if roe_pct >= 18: vscore += 25
                elif roe_pct >= 12: vscore += 15
            if de_ratio is not None:
                if de_ratio <= 0.5: vscore += 15
                elif de_ratio <= 1.0: vscore += 8
            if disc_52w is not None and 10 <= disc_52w <= 35:
                vscore += 10

            verdict = "STRONG VALUE 💎" if vscore >= 70 else ("FAIR VALUE ✅" if vscore >= 50 else "EXPENSIVE / WATCH")
            rows.append({
                "Stock": clean_name(sym),
                "LTP (₹)": round(ltp, 2) if ltp else None,
                "P/E": round(pe, 1) if pe else None,
                "Fwd P/E": round(fpe, 1) if fpe else None,
                "P/B": round(pb, 2) if pb else None,
                "ROE %": roe_pct,
                "Debt/Eq": de_ratio,
                "Div %": div_pct,
                "From 52W High %": disc_52w,
                "Val Score": vscore,
                "Verdict": verdict
            })
        except Exception:
            continue
    return pd.DataFrame(rows)

symbols = MARKETS[market_choice]
tab1, tab2, tab3, tab4 = st.tabs([
    "🔥 Live Super Buy / Sell",
    "💎 Best Valuation (Long-Term)",
    "📈 Pro Chart (TradingView Style)",
    "📘 Rules & Risk"
])

with tab1:
    with st.spinner(f"Scanning {market_choice} ({tf})..."):
        df_res = scan_technical(symbols, period, tf, use_closed_candle)
    if not df_res.empty:
        c1, c2 = st.columns(2)
        with c1:
            st.subheader("🟢 SUPER BUY & BUY")
            buy_df = df_res[df_res["Score"] >= 45].sort_values(["Score", "Vol Ratio"], ascending=False)
            if buy_df.empty:
                st.info("Atyare strong confirmed BUY nathi. Positive momentum list:")
                buy_df = df_res[df_res["Score"] > 0].sort_values(["Score", "Vol Ratio"], ascending=False)
            st.dataframe(buy_df.drop(columns=["Symbol"]), use_container_width=True, hide_index=True)
        with c2:
            st.subheader("🔴 SUPER SELL & SELL")
            sell_df = df_res[df_res["Score"] <= -45].sort_values(["Score", "Vol Ratio"], ascending=[True, False])
            if sell_df.empty:
                st.info("Atyare strong confirmed SELL nathi. Negative momentum list:")
                sell_df = df_res[df_res["Score"] < 0].sort_values(["Score", "Vol Ratio"], ascending=[True, False])
            st.dataframe(sell_df.drop(columns=["Symbol"]), use_container_width=True, hide_index=True)
    else:
        st.warning("Data fetch nathi thayo. Refresh dabavi fari try karo.")

with tab2:
    st.subheader("💎 Fundamental Valuation Screener (Long-Term Wealth)")
    st.caption("P/E, P/B, ROE %, Debt/Eq, Dividend Yield ane 52W High discount par based sorting.")
    val_universe = MARKETS["Long-Term Value & Growth Watchlist"] if market_choice != "NSE / BSE Top Stocks" else symbols
    with st.spinner("Valuation data load thai rahyu che..."):
        val_df = scan_valuation(val_universe)
    if not val_df.empty:
        st.dataframe(val_df.sort_values("Val Score", ascending=False), use_container_width=True, hide_index=True)
    else:
        st.info("Aa market mate fundamental data available nathi (NSE/BSE Stocks select karo).")

with tab3:
    sel_sym = st.selectbox("Chart select karo:", symbols, format_func=clean_name)
    cdf = yf.download(sel_sym, period=period, interval=tf, progress=False)
    if isinstance(cdf.columns, pd.MultiIndex):
        cdf.columns = cdf.columns.get_level_values(0)
    cdf = cdf.dropna()
    if not cdf.empty:
        cdf["EMA9"] = cdf["Close"].ewm(span=9, adjust=False).mean()
        cdf["EMA21"] = cdf["Close"].ewm(span=21, adjust=False).mean()
        cdf["EMA50"] = cdf["Close"].ewm(span=50, adjust=False).mean()
        cdf["VWAP"] = calc_vwap(cdf)
        st_line, st_dir = calc_supertrend(cdf, 10, 3.0)
        cdf["ST"] = st_line

        fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.03, row_heights=[0.75, 0.25])
        fig.add_trace(go.Candlestick(x=cdf.index, open=cdf["Open"], high=cdf["High"], low=cdf["Low"], close=cdf["Close"], name="Price"), row=1, col=1)
        fig.add_trace(go.Scatter(x=cdf.index, y=cdf["ST"], line=dict(color="#FFD600", width=1.6), name="Supertrend (10,3)"), row=1, col=1)
        fig.add_trace(go.Scatter(x=cdf.index, y=cdf["EMA9"], line=dict(color="#00E676", width=1.2), name="EMA 9"), row=1, col=1)
        fig.add_trace(go.Scatter(x=cdf.index, y=cdf["EMA21"], line=dict(color="#FF9100", width=1.2), name="EMA 21"), row=1, col=1)
        fig.add_trace(go.Scatter(x=cdf.index, y=cdf["EMA50"], line=dict(color="#2979FF", width=1.4), name="EMA 50"), row=1, col=1)
        if tf not in ["1d", "1wk"]:
            fig.add_trace(go.Scatter(x=cdf.index, y=cdf["VWAP"], line=dict(color="#E040FB", width=1.2, dash="dot"), name="VWAP"), row=1, col=1)

        colors = ["#26a69a" if c >= o else "#ef5350" for c, o in zip(cdf["Close"], cdf["Open"])]
        fig.add_trace(go.Bar(x=cdf.index, y=cdf["Volume"], marker_color=colors, name="Volume"), row=2, col=1)
        fig.update_layout(title=f"{clean_name(sel_sym)} ({tf}) — Pro Chart", template="plotly_dark", height=600, xaxis_rangeslider_visible=False, legend=dict(orientation="h", y=1.02))
        st.plotly_chart(fig, use_container_width=True)

with tab4:
    st.markdown("""
    ### 🎯 High-Accuracy Rules & Risk Management
    * **Full Candle Close Confirmation:** Sidebar ma ON rakhvathi chalu candle na fake spikes thi bachai jay che.
    * **SUPER BUY 🔥 (Score ≥ 80):** Supertrend BULL + EMA 9 > EMA 21 + Price > EMA 50 & VWAP + RSI 55–76 + Volume 1.3x+ spike.
    * **SUPER SELL 🔻 (Score ≤ -80):** Supertrend BEAR + Price < EMA 50 & VWAP + EMA 9 < EMA 21 + RSI 24–45 + Volume breakdown.
    * **Trailing Stop-Loss:** **TP1** hit thay etle 50% quantity book karine SL ne Entry (Cost) par lai aavo.
    * **Long-Term Valuation:** `STRONG VALUE 💎` (Score ≥ 70), `ROE ≥ 18%`, ane `Debt/Eq ≤ 0.5` hoy eva stocks ma staggered SIP/accumulation best rahe che.
    * **Execution Check:** `yfinance` data research mate best che pan thoda seconds/minutes delayed hoi shake che. Final trade Zerodha Kite par exact LTP confirm karine j levo.
    """)
