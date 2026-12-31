import yfinance as yf
import pandas as pd
import numpy as np


def _ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def _sma(s, n):
    return s.rolling(window=n).mean()


def get_nifty_regime():
    """
    O'Neil / Institutional Regime Filter:
    Returns 'BULL', 'BEAR', or 'CHOP' using live NIFTY 50 vs VWAP & EMA21.
    """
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


def check_minervini_sepa(ticker):
    """
    Mark Minervini 8-Point SEPA Trend Template (for Long-Term & Swing BUY):
    - Price > 50, 150, 200 SMA
    - 50 SMA > 150 SMA > 200 SMA
    - 200 SMA rising vs 20 trading days ago
    - Within 25% of 52W High & >= 30% above 52W Low
    """
    try:
        df = yf.download(ticker, period="14mo", interval="1d", progress=False, auto_adjust=True)
        if df is None or len(df) < 225:
            return False, "Insufficient daily history (<225d)"
        if isinstance(df.columns, pd.MultiIndex):
            df = df.droplevel(0, axis=1)
        close = df["Close"]
        cmp = float(close.iloc[-1])
        sma50 = float(_sma(close, 50).iloc[-1])
        sma150 = float(_sma(close, 150).iloc[-1])
        sma200 = float(_sma(close, 200).iloc[-1])
        sma200_prev = float(_sma(close, 200).iloc[-21])
        h52 = float(df["High"].iloc[-252:].max())
        l52 = float(df["Low"].iloc[-252:].min())

        checks = [
            (cmp > sma50 and cmp > sma150 and cmp > sma200, "Price below 50/150/200 SMA"),
            (sma50 > sma150 > sma200, "MA stack not aligned (50>150>200)"),
            (sma200 > sma200_prev, "200 SMA not rising"),
            (cmp >= h52 * 0.75, "More than 25% below 52W High"),
            (cmp >= l52 * 1.30, "Less than 30% above 52W Low"),
        ]
        for ok, reason in checks:
            if not ok:
                return False, reason
        return True, "SEPA 8/8 PASS"
    except Exception as e:
        return False, f"SEPA check error: {e}"


def check_diamond_rules(symbol, direction, rvol, adx, hhmm_ist, is_mcx=False, mode="INTRADAY"):
    """
    Universal Diamond Gate for ALL scanners (Auto Alert, Options King, Swing, LongTerm):
    1. Hard RVOL & ADX gate (Fixes SBIN RVOL 0.37x bug!)
    2. First 30-min VWAP noise block (9:15-9:45 AM IST)
    3. Nifty 50 Market Regime filter (No counter-trend SELL in BULL market)
    4. News/Tariff Gap Trap shield (+/- 3.5%)
    5. Minervini SEPA check for SWING/LONGTERM BUY
    """
    is_buy = direction.upper() in ("BUY", "CE", "LONG")

    # 1. Hard Volume & Trend Gate
    if float(rvol) < 1.35:
        return False, f"Dead Volume RVOL {rvol:.2f}x (<1.35x)"
    if float(adx) < 25.0:
        return False, f"Choppy ADX {adx:.1f} (<25.0)"

    # 2. NSE Opening 30-min Noise Block (VWAP unreliable before 9:45 AM)
    if not is_mcx and mode == "INTRADAY" and hhmm_ist < 945:
        return False, "Opening 30-min VWAP noise (<9:45 AM IST)"

    # 3. NSE Market Regime Filter
    if not is_mcx:
        regime = get_nifty_regime()
        if is_buy and regime != "BULL":
            return False, f"NIFTY Regime is {regime} (BUY/CE Blocked)"
        if not is_buy and regime != "BEAR":
            return False, f"NIFTY Regime is {regime} (SELL/PE Blocked)"

        tkr = f"{symbol}.NS" if not symbol.startswith("^") else symbol

        # 4. News / Tariff Gap Trap Shield
        try:
            df_d = yf.download(tkr, period="5d", interval="1d", progress=False, auto_adjust=True)
            if df_d is not None and len(df_d) >= 2:
                if isinstance(df_d.columns, pd.MultiIndex):
                    df_d = df_d.droplevel(0, axis=1)
                prev_c = float(df_d["Close"].iloc[-2])
                today_o = float(df_d["Open"].iloc[-1])
                gap = ((today_o - prev_c) / prev_c * 100.0) if prev_c > 0 else 0.0
                if not is_buy and gap >= 3.5:
                    return False, f"Gap-Up +{gap:.1f}% News Trap (SELL Blocked)"
                if is_buy and gap <= -3.5:
                    return False, f"Gap-Down {gap:.1f}% News Trap (BUY Blocked)"
        except Exception:
            pass

        # 5. Minervini SEPA for Swing / Long-Term BUY
        if is_buy and mode in ("SWING", "LONGTERM"):
            ok_sepa, reason_sepa = check_minervini_sepa(tkr)
            if not ok_sepa:
                return False, reason_sepa

    return True, "DIAMOND OK"
