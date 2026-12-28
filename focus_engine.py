import os
import json
import time
import math
from datetime import datetime, timezone, timedelta
import pandas as pd

IST = timezone(timedelta(hours=5, minutes=30))
FOCUS_STATE_FILE = "focus_desk.json"

# ==============================================================================
# 500% PRO INSTITUTIONAL FOCUS DESK CONFIG (PLATINUM + QUANT RULES)
# ==============================================================================
FOCUS_CHAT_ID = os.getenv("FOCUS_CHAT_ID", "").strip()

CAPITAL_INR = float(os.getenv("CAPITAL_INR", "100000.0"))
RISK_PCT_PER_TRADE = 1.0          # Van Tharp 1% Rule
DAILY_MAX_LOSS_PCT = 2.5          # Stop new entries after -2.5% day loss
MAX_CONSECUTIVE_LOSSES = 3        # Stop new entries after 3 straight losses

# Daily Focus Slot Caps (Max 8 Ultra-Top Calls Across All Markets)
FOCUS_LIMITS = {
    "NSE": 3,
    "INDIAN_INDICES": 1,
    "MCX": 2,
    "CRYPTO": 2,
    "INTL": 1,
}

FOCUS_MIN_SCORE = 85              # Only SUPER-tier setups enter Focus Desk
FOCUS_MIN_ER = 0.30               # Kaufman Efficiency Ratio (2026 verified >= 0.30)
FOCUS_MIN_RR = 2.0                # Paul Tudor Jones minimum 1:2 R:R

# Sector Correlation Guard (Prevents taking 2 identical sector risks)
SECTOR_MAP = {
    "HDFCBANK": "BANK", "ICICIBANK": "BANK", "SBIN": "BANK",
    "AXISBANK": "BANK", "KOTAKBANK": "BANK", "INDUSINDBK": "BANK",
    "BANKBARODA": "BANK", "PNB": "BANK", "BANKNIFTY": "BANK",
    "TCS": "IT", "INFY": "IT", "WIPRO": "IT", "HCLTECH": "IT", "TECHM": "IT",
    "TATASTEEL": "METAL", "HINDALCO": "METAL", "JSWSTEEL": "METAL", "VEDL": "METAL", "SAIL": "METAL",
    "TATAMOTORS": "AUTO", "MARUTI": "AUTO", "M&M": "AUTO", "TVSMOTOR": "AUTO",
    "HAL": "DEFENSE", "BEL": "DEFENSE", "DATAPATTNS": "DEFENSE",
    "BTC": "CRYPTO", "ETH": "CRYPTO", "SOL": "CRYPTO", "BNB": "CRYPTO",
}


def _ist_now():
    return datetime.now(IST)


def load_focus_state() -> dict:
    today = _ist_now().strftime("%Y-%m-%d")
    default = {
        "date": today,
        "daily_pnl_pct": 0.0,
        "consecutive_losses": 0,
        "counts": {},
        "sectors_used": {},
        "active": {},
        "msg_ids": {},
    }
    if os.path.exists(FOCUS_STATE_FILE):
        try:
            with open(FOCUS_STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("date") == today:
                return data
        except Exception:
            pass
    return default


def save_focus_state(state: dict):
    try:
        with open(FOCUS_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
    except Exception:
        pass


def calc_efficiency_ratio(df: pd.DataFrame, period: int = 20) -> float:
    """Kaufman Efficiency Ratio (0 = pure chop, 1 = pure straight trend)."""
    if df is None or len(df) < period + 2:
        return 0.0
    col = "Close" if "Close" in df.columns else "close"
    c = df[col].iloc[-(period + 1):]
    net_move = abs(float(c.iloc[-1]) - float(c.iloc[0]))
    path_len = float(c.diff().abs().sum())
    return round(net_move / path_len, 3) if path_len > 0 else 0.0


def calc_van_tharp_qty(entry: float, sl: float, capital: float = CAPITAL_INR, risk_pct: float = RISK_PCT_PER_TRADE) -> int:
    """Shares = (Capital * Risk%) / |Entry - SL|"""
    risk_per_share = max(abs(entry - sl), 0.01)
    return max(1, math.floor((capital * (risk_pct / 100.0)) / risk_per_share))


def get_hold_or_intraday_verdict(adx: float, er: float, htf_aligned: bool, tp_stage: int) -> str:
    """Decides whether to keep trade strictly Intraday (MIS) or HOLD trail (Strong Trend)."""
    if tp_stage >= 2 and adx >= 25.0 and er >= 0.40 and htf_aligned:
        return "HOLD / TRAIL (STRONG TREND — Convert to CNC/NRML if margin allows)"
    return "INTRADAY (MIS — Respect 3:10 PM IST Square-Off)"


def can_enter_focus(sym: str, category: str, score: int, er: float, rr: float, state: dict) -> tuple[bool, str]:
    if not FOCUS_CHAT_ID:
        return False, "FOCUS_CHAT_ID not configured"
    if state.get("daily_pnl_pct", 0.0) <= -DAILY_MAX_LOSS_PCT:
        return False, f"Circuit Breaker: Day loss {state['daily_pnl_pct']:.1f}% <= -{DAILY_MAX_LOSS_PCT}%"
    if state.get("consecutive_losses", 0) >= MAX_CONSECUTIVE_LOSSES:
        return False, f"Circuit Breaker: {MAX_CONSECUTIVE_LOSSES} consecutive losses"
    if score < FOCUS_MIN_SCORE:
        return False, f"Score {score} < {FOCUS_MIN_SCORE}"
    if er < FOCUS_MIN_ER:
        return False, f"Choppy ER {er:.2f} < {FOCUS_MIN_ER}"
    if rr < FOCUS_MIN_RR:
        return False, f"R:R {rr:.1f} < {FOCUS_MIN_RR}"

    if state["counts"].get(category, 0) >= FOCUS_LIMITS.get(category, 2):
        return False, f"Daily slot full for {category}"

    base_sym = sym.replace(".NS", "").replace("MCX_", "").replace("GLB_", "").upper()
    sector = SECTOR_MAP.get(base_sym)
    if sector and state["sectors_used"].get(sector):
        return False, f"Sector correlation lock: {sector} already active"

    return True, "APPROVED"


def record_focus_entry(sym: str, category: str, msg_id: int, state: dict):
    base_sym = sym.replace(".NS", "").replace("MCX_", "").replace("GLB_", "").upper()
    sector = SECTOR_MAP.get(base_sym)
    state["counts"][category] = state["counts"].get(category, 0) + 1
    state["active"][sym] = True
    if msg_id:
        state["msg_ids"][sym] = msg_id
    if sector:
        state["sectors_used"][sector] = sym
    save_focus_state(state)


def record_focus_exit(sym: str, pnl_pct: float, state: dict):
    state["active"].pop(sym, None)
    state["daily_pnl_pct"] = round(state.get("daily_pnl_pct", 0.0) + pnl_pct, 2)
    if pnl_pct < 0:
        state["consecutive_losses"] = state.get("consecutive_losses", 0) + 1
    else:
        state["consecutive_losses"] = 0
    save_focus_state(state)
