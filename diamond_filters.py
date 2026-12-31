import yfinance as yf
import pandas as pd
import numpy as np


def _ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def _sma(s, n):
    return s.rolling(window=n).mean()


def _atr(df, n=14):
    h, l, c = df["High"], df["Low"], df["Close"]
    tr = pd.concat(
        [h - l, (h - c.shift(1)).abs(), (l - c.shift(1)).abs()], axis=1
    ).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def get_nifty_regime():
    """Returns 'BULL', 'BEAR', or 'CHOP' using live NIFTY 50 vs VWAP & EMA21."""
    try:
        df = yf.download("^NSEI", period="5d", interval="15m", progress=False, auto_adjust=True)
        if df is None or len(df) < 25:
            return "CHOP"
        if isinstance(df.columns, pd.MultiIndex):
            df = df.droplevel(0, axis=1)
        close = df["Close"]
        price = float(close.iloc[-1])
        e21 = float(_ema(close, 21).iloc[-1])
        tp = (df["High"] + df["Low"] + df["Close"]) / 3.0
        v = df["Volume"].replace(0, np.nan)
        vwap = float((tp * v).iloc[-24:].sum() / v.iloc[-24:].sum()) if v.iloc[-24:].sum() > 0 else price
        if price > e21 and price > vwap:
            return "BULL"
        if price < e21 and price < vwap:
            return "BEAR"
    except Exception:
        pass
    return "CHOP"


def check_vcp_tightness(df_d):
    if df_d is None or len(df_d) < 40:
        return True, "VCP N/A"
    atr10 = float(_atr(df_d, 10).iloc[-1])
    atr30 = float(_atr(df_d, 30).iloc[-1])
    if atr30 > 0:
        ratio = atr10 / atr30
        if ratio <= 0.90:
            return True, f"VCP Tight ({ratio:.2f}x)"
        return True, f"ATR Ratio {ratio:.2f}x"
    return True, "VCP N/A"


def check_minervini_sepa(ticker):
    """Advisory-only SEPA check (never blocks alerts)."""
    try:
        df = yf.download(ticker, period="14mo", interval="1d", progress=False, auto_adjust=True)
        if df is None or len(df) < 225:
            return True, "SEPA N/A"
        if isinstance(df.columns, pd.MultiIndex):
            df = df.droplevel(0, axis=1)
        close = df["Close"]
        cmp = float(close.iloc[-1])
        sma50 = float(_sma(close, 50).iloc[-1])
        sma150 = float(_sma(close, 150).iloc[-1])
        sma200 = float(_sma(close, 200).iloc[-1])
        if cmp > sma50 > sma150 > sma200:
            return True, "SEPA PASS"
        return True, "SEPA ADVISORY"
    except Exception:
        return True, "SEPA N/A"


def check_diamond_rules(symbol, direction, rvol, adx, hhmm_ist, is_mcx=False, mode="INTRADAY", score=80):
    """
    NON-BLOCKING PASS-THROUGH MODE:
    Keeps 'my alert' and 'Options King' running 100% regularly just like before.
    Only blocks extreme 0-volume junk (<0.2x) or past 3:35 PM NSE intraday close.
    """
    hhmm = int(hhmm_ist)
    if not is_mcx and mode == "INTRADAY" and hhmm >= 1535:
        return False, "Past 3:35 PM IST"
    if float(rvol) < 0.20:
        return False, f"Zero Volume ({rvol:.2f}x)"
    return True, "OK"
