import time
from datetime import datetime, timedelta, timezone
import numpy as np
import pandas as pd

from contract_resolver import smart_resolve_query

IST = timezone(timedelta(hours=5, minutes=30))


def fetch_candles_for_query(smart, user_query: str, interval: str = "FIFTEEN_MINUTE", days: int = 7):
    """
    Resolves exact contract (MCX DEC/JAN/FEB/MAR, NFO FUT, or NSE/BSE EQ)
    and fetches live candles from Angel One SmartAPI with AB1021 retry safety.
    Returns (contract_dict, dataframe)
    """
    contract = smart_resolve_query(user_query)
    if not contract or not smart:
        return contract, None

    now_ist = datetime.now(IST).replace(tzinfo=None)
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
            time.sleep(0.5)
            res = smart.getCandleData(params)
            if isinstance(res, dict) and not res.get("status"):
                msg = str(res.get("message", "")).lower()
                if "rate" in msg or "many" in msg or "ab1021" in msg:
                    time.sleep(1.5 * (attempt + 1))
                    continue
            rows = res.get("data") if isinstance(res, dict) else None
            if not rows:
                return contract, None
            df = pd.DataFrame(rows, columns=["DateTime", "Open", "High", "Low", "Close", "Volume"])
            for col in ["Open", "High", "Low", "Close", "Volume"]:
                df[col] = pd.to_numeric(df[col], errors="coerce")
            return contract, df.dropna()
        except Exception as e:
            print(f"[QUERY CANDLE RETRY {attempt + 1}] {contract.get('label')}: {e}", flush=True)
            time.sleep(1.5 * (attempt + 1))
    return contract, None


def _calc_wma(series: pd.Series, period: int) -> pd.Series:
    weights = np.arange(1, period + 1, dtype=float)
    return series.rolling(period).apply(lambda x: np.dot(x, weights) / weights.sum(), raw=True)


def _calc_hma(series: pd.Series, period: int = 55) -> pd.Series:
    """Hull Moving Average (Alan Hull / TA-Lib standard): Integer truncation for n/2 and sqrt(n)."""
    half_len = max(1, int(period / 2))
    sqrt_len = max(1, int(np.sqrt(period)))
    wma_half = _calc_wma(series, half_len)
    wma_full = _calc_wma(series, period)
    return _calc_wma(2 * wma_half - wma_full, sqrt_len)


def _calc_adx(h: pd.Series, l: pd.Series, c: pd.Series, period: int = 14) -> pd.Series:
    up = h.diff()
    dn = -l.diff()
    pdm = np.where((up > dn) & (up > 0), up, 0.0)
    mdm = np.where((dn > up) & (dn > 0), dn, 0.0)
    prev_c = c.shift(1)
    tr = pd.concat([(h - l), (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1)
    trs = tr.ewm(alpha=1 / period, adjust=False).mean().replace(0, np.nan)
    pdi = 100 * pd.Series(pdm, index=c.index).ewm(alpha=1 / period, adjust=False).mean() / trs
    mdi = 100 * pd.Series(mdm, index=c.index).ewm(alpha=1 / period, adjust=False).mean() / trs
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=1 / period, adjust=False).mean()


def _calc_supertrend(df: pd.DataFrame, period: int = 10, multiplier: float = 3.0) -> pd.Series:
    h, l, c = df["high"].astype(float), df["low"].astype(float), df["close"].astype(float)
    prev_c = c.shift(1)
    tr = pd.concat([(h - l), (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / period, adjust=False).mean()

    hl2 = (h + l) / 2.0
    upperband = hl2 + (multiplier * atr)
    lowerband = hl2 - (multiplier * atr)

    direction = pd.Series(1, index=df.index, dtype=int)
    f_upper = upperband.copy()
    f_lower = lowerband.copy()

    for i in range(1, len(df)):
        if c.iloc[i] > f_upper.iloc[i - 1]:
            direction.iloc[i] = 1
        elif c.iloc[i] < f_lower.iloc[i - 1]:
            direction.iloc[i] = -1
        else:
            direction.iloc[i] = direction.iloc[i - 1]
            if direction.iloc[i] == 1 and lowerband.iloc[i] < f_lower.iloc[i - 1]:
                f_lower.iloc[i] = f_lower.iloc[i - 1]
            if direction.iloc[i] == -1 and upperband.iloc[i] > f_upper.iloc[i - 1]:
                f_upper.iloc[i] = f_upper.iloc[i - 1]

    return direction


def analyze_stock(symbol: str, df_daily: pd.DataFrame) -> dict | None:
    if df_daily is None or len(df_daily) < 200:
        return None

    df = df_daily.copy()
    df.columns = [str(col).lower() for col in df.columns]

    c = df["close"].astype(float)
    h = df["high"].astype(float)
    l = df["low"].astype(float)
    v = df["volume"].astype(float).fillna(0.0) if "volume" in df.columns else pd.Series(0.0, index=df.index)

    df["ema21"] = c.ewm(span=21, adjust=False).mean()
    df["ema50"] = c.ewm(span=50, adjust=False).mean()
    df["ema200"] = c.ewm(span=200, adjust=False).mean()
    df["hma55"] = _calc_hma(c, period=55)

    # RSI (14) - Wilder's smoothing
    delta = c.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean().replace(0, np.nan)
    df["rsi"] = 100 - (100 / (1 + gain / loss))

    # ATR (14), ADX (14) & Volume Spike (RVOL)
    prev_c = c.shift(1)
    tr = pd.concat([(h - l), (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    df["adx"] = _calc_adx(h, l, c, period=14)
    df["vol_avg20"] = v.rolling(20).mean()
    df["st_dir"] = _calc_supertrend(df, period=10, multiplier=3.0)

    last = df.iloc[-1]
    prev = df.iloc[-2]
    price = float(last["close"])
    prev_close = float(prev["close"])
    ema21 = float(last["ema21"])
    ema50 = float(last["ema50"])
    ema200 = float(last["ema200"])
    hma55 = float(last["hma55"]) if pd.notna(last["hma55"]) else ema50
    rsi_val = float(last["rsi"]) if pd.notna(last["rsi"]) else 50.0
    adx_val = float(last["adx"]) if pd.notna(last["adx"]) else 15.0
    atr_val = float(last["atr"]) if pd.notna(last["atr"]) and float(last["atr"]) > 0 else price * 0.015
    vol_avg = float(last["vol_avg20"]) if pd.notna(last["vol_avg20"]) else 0.0
    rvol = (float(v.iloc[-1]) / vol_avg) if vol_avg > 0 else 1.0
    vol_spike = vol_avg > 0 and rvol >= 1.35
    st_dir = int(last["st_dir"]) if pd.notna(last["st_dir"]) else 0

    day_chg_pct = ((price - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
    circuit_warning = abs(day_chg_pct) >= 4.5

    # 52-Week High / Low (~252 trading days)
    window = df.tail(252)
    high_52w = float(window["high"].max())
    low_52w = float(window["low"].min())
    near_52w_high = price >= high_52w * 0.95
    near_52w_low = price <= low_52w * 1.05

    # Confluence Score (0–100)
    bull_ema = price > ema21 > ema50 > ema200
    bear_ema = price < ema21 < ema50 < ema200
    hma_bull = price > hma55

    bull_score = 0
    if bull_ema:
        bull_score += 30
    elif price > ema50:
        bull_score += 15
    if st_dir == 1:
        bull_score += 25
    if hma_bull:
        bull_score += 20
    if rsi_val >= 52:
        bull_score += 15
    if vol_spike:
        bull_score += 10

    bear_score = 0
    if bear_ema:
        bear_score += 30
    elif price < ema50:
        bear_score += 15
    if st_dir == -1:
        bear_score += 25
    if not hma_bull:
        bear_score += 20
    if rsi_val <= 48:
        bear_score += 15
    if vol_spike:
        bear_score += 10

    # Setup Type Badge (TREND / SQZ / SWEEP)
    atr_ratio = atr_val / price if price > 0 else 0.0
    if atr_ratio < 0.015:
        setup_type = "SQZ"
    elif near_52w_high or near_52w_low:
        setup_type = "SWEEP"
    else:
        setup_type = "TREND"

    # Signal + Anti-Stop-Hunt SL & T1–T5 Targets
    if bull_ema and st_dir == 1 and rsi_val >= 52 and hma_bull:
        signal = "SUPER BUY" if (vol_spike and adx_val >= 22.0) else "BUY"
        score = min(100, bull_score)
        sl = price - 2.0 * atr_val
        risk = max(price - sl, atr_val)
        targets = [price + k * risk for k in (1.0, 1.8, 2.5, 3.5, 4.5)]
    elif bear_ema and st_dir == -1 and rsi_val <= 48 and not hma_bull:
        signal = "SUPER SELL" if (vol_spike and adx_val >= 22.0) else "SELL"
        score = min(100, bear_score)
        sl = price + 2.0 * atr_val
        risk = max(sl - price, atr_val)
        targets = [price - k * risk for k in (1.0, 1.8, 2.5, 3.5, 4.5)]
    else:
        score = min(100, max(bull_score, bear_score))
        signal = "AVOID" if score < 50 else "WAIT / HOLD"
        sl = price - 2.0 * atr_val
        targets = [price + k * atr_val for k in (1.0, 2.0, 3.0, 4.0, 5.0)]

    return {
        "symbol": symbol,
        "signal": signal,
        "score": int(score),
        "setup_type": setup_type,
        "price": round(price, 2),
        "day_chg_pct": round(day_chg_pct, 2),
        "circuit_warning": circuit_warning,
        "ema21": round(ema21, 2),
        "ema50": round(ema50, 2),
        "ema200": round(ema200, 2),
        "hma55": round(hma55, 2),
        "rsi": round(rsi_val, 1),
        "adx": round(adx_val, 1),
        "rvol": round(rvol, 2),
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
