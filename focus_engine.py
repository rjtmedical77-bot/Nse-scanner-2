import os
import json
import math
from datetime import datetime, timezone, timedelta
import numpy as np
import pandas as pd

IST = timezone(timedelta(hours=5, minutes=30))
FOCUS_STATE_FILE = "focus_desk.json"

# ==============================================================================
# WORLD-CLASS INSTITUTIONAL FOCUS DESK CONFIG (2026 SEBI + ZERODHA + QUANT)
# ==============================================================================
FOCUS_CHAT_ID = os.getenv("FOCUS_CHAT_ID", "").strip()

CAPITAL_INR = float(os.getenv("CAPITAL_INR", "100000.0"))
RISK_PCT_PER_TRADE = 1.0          # Van Tharp 1% Capital Risk Rule
DAILY_MAX_LOSS_PCT = 2.5          # Prop-desk daily drawdown circuit breaker
MAX_CONSECUTIVE_LOSSES = 3        # Mark Douglas 3-loss tilt protection

# Daily Slot Caps (Max 8 Ultra-Top Setups Across All Markets)
FOCUS_LIMITS = {
    "NSE": 3,
    "INDEX": 1,
    "MCX": 2,
    "GLOBAL": 2,
}

FOCUS_MIN_SCORE = 85              # Only SUPER-tier setups enter Focus Desk
FOCUS_MIN_ER = 0.30               # Kaufman Efficiency Ratio (>=0.30 = clean trend)
FOCUS_MIN_RVOL = 1.35             # Institutional volume participation
FOCUS_MIN_RR = 2.0                # Paul Tudor Jones minimum 1:2 R:R

# Sector Correlation Guard (Max 1 leader per sector in Focus Desk)
SECTOR_MAP = {
    "HDFCBANK": "BANK", "ICICIBANK": "BANK", "SBIN": "BANK",
    "AXISBANK": "BANK", "KOTAKBANK": "BANK", "INDUSINDBK": "BANK",
    "BANKBARODA": "BANK", "PNB": "BANK", "BANKNIFTY": "BANK",
    "TCS": "IT", "INFY": "IT", "WIPRO": "IT", "HCLTECH": "IT", "TECHM": "IT",
    "TATASTEEL": "METAL", "HINDALCO": "METAL", "JSWSTEEL": "METAL", "VEDL": "METAL", "SAIL": "METAL",
    "TATAMOTORS": "AUTO", "MARUTI": "AUTO", "M&M": "AUTO", "TVSMOTOR": "AUTO",
    "HAL": "DEFENSE", "BEL": "DEFENSE", "DATAPATTNS": "DEFENSE",
    "RELIANCE": "ENERGY", "ONGC": "ENERGY", "NTPC": "ENERGY", "POWERGRID": "ENERGY", "COALINDIA": "ENERGY",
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
    """Kaufman Efficiency Ratio: 1.0 = straight institutional trend, <0.30 = noisy chop."""
    if df is None or len(df) < period + 2:
        return 0.0
    col = "Close" if "Close" in df.columns else "close"
    c = df[col].iloc[-(period + 1):]
    net_move = abs(float(c.iloc[-1]) - float(c.iloc[0]))
    path_len = float(c.diff().abs().sum())
    return round(net_move / path_len, 3) if path_len > 0 else 0.0


def calc_van_tharp_qty(entry: float, sl: float, capital: float = CAPITAL_INR, risk_pct: float = RISK_PCT_PER_TRADE) -> int:
    """Van Tharp Position Sizing: Shares = (Capital * Risk%) / |Entry - SL|"""
    risk_per_share = max(abs(entry - sl), 0.01)
    return max(1, math.floor((capital * (risk_pct / 100.0)) / risk_per_share))


def get_expiry_and_compliance_note(cat_label: str, is_banned: bool = False) -> str:
    """2026 SEBI & Zerodha Kite compliance badge (Expiry calendar + Ban + Square-Off)."""
    now = _ist_now()
    wd = now.weekday()  # Mon=0, Tue=1, Wed=2, Thu=3, Fri=4
    notes = []
    if is_banned:
        notes.append("F&O BAN (>95% MWPL): CASH ONLY — NO F&O (1% Penalty)")
    if cat_label in ("NSE", "INDEX"):
        if wd == 1:
            notes.append("NSE TUESDAY EXPIRY DAY (2:45-3:30 PM Peak Margin Snapshot)")
        elif wd == 3:
            notes.append("BSE THURSDAY EXPIRY DAY")
        notes.append("Zerodha MIS Auto Sq-Off: 3:25 PM EQ / 3:26 PM F&O")
    elif cat_label == "MCX":
        notes.append("Zerodha MCX Auto Sq-Off: 10 mins before market close")
    else:
        notes.append("24x7 Global/Crypto Liquidity")
    return " | ".join(notes)


def get_hold_or_intraday_verdict(adx: float, er: float, htf_aligned: bool, tp_stage: int, is_banned: bool = False) -> str:
    """Decides Intraday MIS vs Strong-Trend HOLD/TRAIL (CNC/NRML)."""
    if tp_stage >= 2 and adx >= 25.0 and er >= 0.40 and htf_aligned:
        prod = "CNC DELIVERY ONLY" if is_banned else "CNC / NRML TRAIL"
        return f"HOLD / TRAIL (STRONG TREND — Convert MIS -> {prod})"
    return "INTRADAY (MIS — Close before Zerodha 3:25 PM / MCX cut-off)"


def can_enter_focus(
    sym: str,
    cat_label: str,
    score: int,
    er: float,
    rvol: float,
    rr: float,
    is_banned: bool,
    state: dict,
) -> tuple[bool, str]:
    """Multi-gate institutional filter: only top 5-8 cleanest setups pass."""
    if not FOCUS_CHAT_ID:
        return False, "FOCUS_CHAT_ID missing"

    now = _ist_now()
    hhmm = now.hour * 100 + now.minute

    # SEBI/Zerodha Intraday Time Windows for Indian Equities/Indices
    if cat_label in ("NSE", "INDEX"):
        if 915 <= hhmm < 930:
            return False, "9:15-9:30 AM Opening Trap Filter"
        if hhmm >= 1505:
            return False, "Post-3:05 PM Pre-Square-Off Block"

    if state.get("daily_pnl_pct", 0.0) <= -DAILY_MAX_LOSS_PCT:
        return False, f"Daily Max Loss Circuit Breaker (-{DAILY_MAX_LOSS_PCT}%)"
    if state.get("consecutive_losses", 0) >= MAX_CONSECUTIVE_LOSSES:
        return False, f"3 Consecutive Losses Tilt Guard"
    if score < FOCUS_MIN_SCORE:
        return False, f"Score {score} < {FOCUS_MIN_SCORE}"
    if er < FOCUS_MIN_ER:
        return False, f"Choppy ER {er:.2f} < {FOCUS_MIN_ER}"
    if rvol < FOCUS_MIN_RVOL:
        return False, f"Low RVOL {rvol:.2f}x < {FOCUS_MIN_RVOL}x"
    if rr < FOCUS_MIN_RR:
        return False, f"Low R:R {rr:.1f} < {FOCUS_MIN_RR}"

    if state["counts"].get(cat_label, 0) >= FOCUS_LIMITS.get(cat_label, 2):
        return False, f"Daily slot full for {cat_label}"

    base_sym = sym.replace(".NS", "").replace("MCX_ANGEL:", "").replace("GLOBAL:", "").replace("NSE:", "").replace("IDX:", "").upper()
    sector = SECTOR_MAP.get(base_sym)
    if sector and state["sectors_used"].get(sector):
        return False, f"Sector correlation lock ({sector} already active)"

    return True, "APPROVED"


def record_focus_entry(sym: str, cat_label: str, msg_id: int, adx: float, er: float, htf_aligned: bool, is_banned: bool, state: dict):
    base_sym = sym.replace(".NS", "").replace("MCX_ANGEL:", "").replace("GLOBAL:", "").replace("NSE:", "").replace("IDX:", "").upper()
    sector = SECTOR_MAP.get(base_sym)
    state["counts"][cat_label] = state["counts"].get(cat_label, 0) + 1
    state["active"][sym] = {
        "cat": cat_label,
        "adx": adx,
        "er": er,
        "htf": htf_aligned,
        "banned": is_banned,
        "tp_stage": 0,
    }
    if msg_id:
        state["msg_ids"][sym] = msg_id
    if sector:
        state["sectors_used"][sector] = sym
    save_focus_state(state)


def record_focus_target_hit(sym: str, tp_num: int, state: dict) -> str:
    """Upgrades Intraday trade to HOLD / TRAIL when T2+ hits in a strong trend."""
    info = state.get("active", {}).get(sym)
    if not isinstance(info, dict):
        return ""
    info["tp_stage"] = max(int(info.get("tp_stage", 0)), tp_num)
    state["active"][sym] = info
    save_focus_state(state)
    return get_hold_or_intraday_verdict(
        adx=float(info.get("adx", 20.0)),
        er=float(info.get("er", 0.30)),
        htf_aligned=bool(info.get("htf", True)),
        tp_stage=info["tp_stage"],
        is_banned=bool(info.get("banned", False)),
    )


def record_focus_exit(sym: str, pnl_pct: float, state: dict):
    state["active"].pop(sym, None)
    state["daily_pnl_pct"] = round(state.get("daily_pnl_pct", 0.0) + pnl_pct, 2)
    if pnl_pct < 0:
        state["consecutive_losses"] = state.get("consecutive_losses", 0) + 1
    else:
        state["consecutive_losses"] = 0
    save_focus_state(state)
