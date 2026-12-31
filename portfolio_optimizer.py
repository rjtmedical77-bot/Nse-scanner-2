import numpy as np
import pandas as pd
import yfinance as yf

# ==============================================================================
# DHAVAL PORTFOLIO RISK-SPLITTER (PyPortfolioOpt Zero-Install Pro Alternative)
# Caps single stock at max 35% | Balances Risk using Annualized Sharpe + Vol
# ==============================================================================
CAPITAL_INR = 100000.0
MAX_WEIGHT = 0.35   # No single stock > 35%
PERIOD = "1y"

# Tamari long-term watchlist ahiya update karo
HOLDINGS = [
    "RELIANCE.NS",
    "HDFCBANK.NS",
    "ICICIBANK.NS",
    "TCS.NS",
    "SUNPHARMA.NS",
    "BEL.NS",
    "HAL.NS",
]


def calc_smart_weights(tickers, period=PERIOD, max_w=MAX_WEIGHT):
    data = yf.download(tickers, period=period, interval="1d", progress=False, auto_adjust=True)["Close"]
    data = data.dropna(axis=1, how="all").ffill().dropna()
    if data.empty or len(data.columns) < 2:
        print("Not enough data to optimize.")
        return {}

    returns = data.pct_change().dropna()
    ann_ret = returns.mean() * 252
    ann_vol = returns.std() * np.sqrt(252)

    # Risk-free rate ~6.5% (India)
    sharpe = (ann_ret - 0.065) / ann_vol.replace(0, np.nan)
    raw_score = sharpe.clip(lower=0.05) / ann_vol.replace(0, np.nan)

    weights = raw_score / raw_score.sum()
    for _ in range(5):
        over = weights > max_w
        if not over.any():
            break
        excess = (weights[over] - max_w).sum()
        weights[over] = max_w
        under = ~over
        if under.any():
            weights[under] += excess * (weights[under] / weights[under].sum())

    weights = weights / weights.sum()
    return weights.sort_values(ascending=False).to_dict()


def main():
    print(f"\n=== DHAVAL SMART PORTFOLIO ALLOCATION (₹{CAPITAL_INR:,.0f}) ===")
    weights = calc_smart_weights(HOLDINGS)
    for sym, w in weights.items():
        amt = CAPITAL_INR * w
        print(f"• {sym.replace('.NS', ''):<12} | {w*100:5.1f}% | ₹{amt:,.0f}")
    print("========================================================\n")


if __name__ == "__main__":
    main()
