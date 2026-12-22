import pandas as pd
import pandas_ta as ta


def analyze_stock(symbol: str, df_daily: pd.DataFrame) -> dict | None:
    if df_daily is None or len(df_daily) < 200:
        return None

    df = df_daily.copy()
    df.columns = [c.lower() for c in df.columns]

    df["ema21"] = ta.ema(df["close"], length=21)
    df["ema50"] = ta.ema(df["close"], length=50)
    df["ema200"] = ta.ema(df["close"], length=200)
    df["rsi"] = ta.rsi(df["close"], length=14)
    df["atr"] = ta.atr(df["high"], df["low"], df["close"], length=14)
    df["vol_avg20"] = df["volume"].rolling(20).mean()

    st = ta.supertrend(df["high"], df["low"], df["close"], length=10, multiplier=3)
    if st is not None and not st.empty:
        dir_col = [c for c in st.columns if c.startswith("SUPERTd")][0]
        df["st_dir"] = st[dir_col]
    else:
        df["st_dir"] = 0

    last = df.iloc[-1]
    prev = df.iloc[-2]
    price = float(last["close"])
    prev_close = float(prev["close"])
    ema21 = float(last["ema21"])
    ema50 = float(last["ema50"])
    ema200 = float(last["ema200"])
    rsi_val = float(last["rsi"]) if pd.notna(last["rsi"]) else 50.0
    atr_val = float(last["atr"]) if pd.notna(last["atr"]) else price * 0.015
    vol_avg = float(last["vol_avg20"]) if pd.notna(last["vol_avg20"]) else 0.0
    vol_spike = vol_avg > 0 and float(last["volume"]) >= vol_avg * 1.3
    st_dir = int(last["st_dir"]) if pd.notna(last["st_dir"]) else 0

    day_chg_pct = ((price - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
    circuit_warning = abs(day_chg_pct) >= 4.5

    window = df.tail(252)
    high_52w = float(window["high"].max())
    low_52w = float(window["low"].min())
    near_52w_high = price >= high_52w * 0.95
    near_52w_low = price <= low_52w * 1.05

    if price > ema21 > ema50 > ema200 and st_dir == 1 and rsi_val >= 52:
        signal = "SUPER BUY" if vol_spike else "BUY"
        sl = price - 2.0 * atr_val
        risk = max(price - sl, atr_val)
        targets = [price + k * risk for k in (1.0, 1.8, 2.5, 3.5, 4.5)]
    elif price < ema21 < ema50 < ema200 and st_dir == -1 and rsi_val <= 48:
        signal = "SUPER SELL" if vol_spike else "SELL"
        sl = price + 2.0 * atr_val
        risk = max(sl - price, atr_val)
        targets = [price - k * risk for k in (1.0, 1.8, 2.5, 3.5, 4.5)]
    else:
        signal = "WAIT / HOLD"
        sl = price - 2.0 * atr_val
        targets = [price + k * atr_val for k in (1.0, 2.0, 3.0, 4.0, 5.0)]

    return {
        "symbol": symbol,
        "signal": signal,
        "price": round(price, 2),
        "day_chg_pct": round(day_chg_pct, 2),
        "circuit_warning": circuit_warning,
        "ema21": round(ema21, 2),
        "ema50": round(ema50, 2),
        "ema200": round(ema200, 2),
        "rsi": round(rsi_val, 1),
        "supertrend": "BULL" if st_dir == 1 else ("BEAR" if st_dir == -1 else "FLAT"),
        "vol_spike": vol_spike,
        "high_52w": round(high_52w, 2),
        "low_52w": round(low_52w, 2),
        "near_52w_high": near_52w_high,
        "near_52w_low": near_52w_low,
        "sl": round(sl, 2),
        "t1": round(targets[0], 2),
        "t2": round(targets[1], 2),
        "t3": round(targets[2], 2),
        "t4": round(targets[3], 2),
        "t5": round(targets[4], 2),
    }
