import os
import json
import math
from datetime import datetime, timezone, timedelta

# ==============================================================================
# DHAVAL FOCUS 5-8 — ULTRA-PRO DIAMOND PLATINUM INSTITUTIONAL ENGINE (2026)
# Dual Chop Gate (ER + Choppiness Index 14) | Hard RVOL >= 1.35x | Atomic JSON
# ==============================================================================
FOCUS_CHAT_ID = os.getenv("FOCUS_CHAT_ID", "-5318639368").strip()
FOCUS_STATE_FILE = "focus_desk.json"
IST = timezone(timedelta(hours=5, minutes=30))

CAPITAL_INR = 100000.0
RISK_PCT = 1.0

MIN_FOCUS_SCORE = 78
MIN_ER_NORMAL = 0.25
MAX_CHOP_INDEX = 61.8
MIN_RVOL_SOFT = 1.35
MIN_RR_RATIO = 1.80

MAX_DAILY_TRADES = 8
MAX_ACTIVE_TRADES = 6
COOLDOWN_SEC = 1800

OPENING_TRAP_START = 915
OPENING_TRAP_END = 945


def _get_ist_now():
    return datetime.now(IST)


def _today_str():
    return _get_ist_now().strftime("%Y-%m-%d")


def load_focus_state():
    default = {
        "date": _today_str(),
        "daily_count": 0,
        "daily_symbols": [],
        "active": {},
        "msg_ids": {},
        "cooldowns": {},
        "stats": {"wins": 0, "losses": 0, "total_exits": 0},
    }
    if not os.path.exists(FOCUS_STATE_FILE):
        return default
    try:
        with open(FOCUS_STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return default
        if data.get("date") != _today_str():
            data["date"] = _today_str()
            data["daily_count"] = 0
            data["daily_symbols"] = []
        for k, v in default.items():
            data.setdefault(k, v)
        return data
    except Exception:
        return default


def save_focus_state(state):
    try:
        tmp = f"{FOCUS_STATE_FILE}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        os.replace(tmp, FOCUS_STATE_FILE)
    except Exception:
        try:
            with open(FOCUS_STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2)
        except Exception:
            pass


def calc_efficiency_ratio(df, period=20):
    try:
        if df is None or len(df) < period + 2:
            return 0.0
        closes = df["Close"].astype(float).values[-(period + 1):]
        net_change = abs(closes[-1] - closes[0])
        volatility = sum(abs(closes[i] - closes[i - 1]) for i in range(1, len(closes)))
        if volatility <= 0:
            return 0.0
        return round(float(net_change / volatility), 3)
    except Exception:
        return 0.0


def calc_choppiness_index(df, period=14):
    try:
        if df is None or len(df) < period + 2:
            return 50.0
        h = df["High"].astype(float).values[-(period + 1):]
        l = df["Low"].astype(float).values[-(period + 1):]
        c = df["Close"].astype(float).values[-(period + 1):]
        tr_sum = 0.0
        for i in range(1, len(c)):
            tr = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
            tr_sum += tr
        rng = max(h[1:]) - min(l[1:])
        if rng <= 0 or tr_sum <= 0:
            return 50.0
        ci = 100.0 * math.log10(tr_sum / rng) / math.log10(period)
        return round(max(0.0, min(100.0, ci)), 1)
    except Exception:
        return 50.0


def calc_time_normalized_rvol(raw_rvol, candle_minutes=15):
    try:
        now = _get_ist_now()
        elapsed_min = (now.minute % candle_minutes) + (now.second / 60.0)
        safe_elapsed = max(2.5, min(float(candle_minutes), elapsed_min))
        factor = float(candle_minutes) / safe_elapsed
        return round(float(raw_rvol) * min(factor, 3.5), 2)
    except Exception:
        return round(float(raw_rvol), 2)


def calc_van_tharp_qty(entry_price, stop_loss, capital=CAPITAL_INR, risk_pct=RISK_PCT):
    try:
        risk_per_share = abs(float(entry_price) - float(stop_loss))
        if risk_per_share <= 0:
            return 1
        return max(1, math.floor((float(capital) * (float(risk_pct) / 100.0)) / risk_per_share))
    except Exception:
        return 1


def get_conviction_grade(score, er_val, rvol_val, rr_val, chop_val=50.0):
    if score >= 85 and er_val >= 0.30 and chop_val <= 45.0 and rvol_val >= 1.50 and rr_val >= 2.0:
        return "💎 PLATINUM (A+ INSTITUTIONAL)"
    if score >= 80 and er_val >= 0.25 and chop_val <= 55.0:
        return "🔥 DIAMOND (HIGH CONVICTION)"
    return "⭐ GOLD (CLEAN TREND SETUP)"


def get_expiry_and_compliance_note(cat_label, is_banned=False):
    now = _get_ist_now()
    if is_banned:
        return "⚠️ F&O BAN Active: Fresh F&O positions restricted — prefer CASH equity only."
    if cat_label in ("NSE", "INDEX"):
        if now.weekday() == 1:
            return "NIFTY Weekly/Monthly Expiry Day (Tue): Manage theta decay & strict SL."
        if now.weekday() == 3:
            return "SENSEX Weekly Expiry Day (Thu): Manage volatility & trail SL at T1."
        return "Standard NSE session (Intraday Exit 3:15 PM IST): Follow 1% Van Tharp risk."
    if cat_label == "MCX":
        return "MCX Session (9:00 AM–11:55 PM IST): Respect lot-size margin & watch US data volatility."
    if cat_label in ("GLOBAL", "CRYPTO"):
        return "24x7 Global/Crypto feed: Use strict stop-loss; watch DXY & BTC correlation."
    return "Follow disciplined risk management (1% max risk per trade)."


def get_hold_or_intraday_verdict(adx_val, er_val, htf_ok, tp_stage=1, is_banned=False):
    if is_banned:
        return "CASH INTRADAY / EXIT AT T2 (F&O Ban)"
    if adx_val >= 25 and er_val >= 0.35 and htf_ok:
        if tp_stage >= 3:
            return "🚀 STRONG TREND — Trail SL & HOLD for T4/T5"
        return "💎 POSITIONAL / SWING ELIGIBLE (Strong HTF + ADX)"
    if adx_val >= 20 and er_val >= 0.25:
        return "⚡ INTRADAY MOMENTUM — Book 50% at T2 & Trail SL"
    return "🎯 QUICK INTRADAY — Book 25% at T1, 50% at T2"


def can_enter_focus(key, cat_label, score, er_val, rvol_val, rr_val, is_banned, state, df=None):
    now_ist = _get_ist_now()
    now_ts = now_ist.timestamp()
    hhmm = now_ist.hour * 100 + now_ist.minute

    if cat_label in ("NSE", "INDEX") and OPENING_TRAP_START <= hhmm <= OPENING_TRAP_END:
        return False, "Opening VWAP noise block (9:15-9:45 AM IST)"
    if state.get("active", {}).get(key):
        return False, "Already active in Focus Desk"
    if state.get("cooldowns", {}).get(key, 0) > now_ts:
        return False, "Post-exit cooldown active"
    if state.get("daily_count", 0) >= MAX_DAILY_TRADES:
        return False, f"Daily Focus cap reached ({MAX_DAILY_TRADES})"
    if len(state.get("active", {})) >= MAX_ACTIVE_TRADES:
        return False, f"Active Focus cap reached ({MAX_ACTIVE_TRADES})"

    chop_val = calc_choppiness_index(df, period=14) if df is not None else 50.0
    norm_rvol = calc_time_normalized_rvol(rvol_val, candle_minutes=15)

    if score < MIN_FOCUS_SCORE:
        return False, f"Score {score} < {MIN_FOCUS_SCORE}"
    if er_val < MIN_ER_NORMAL:
        return False, f"Choppy ER {er_val:.2f} < {MIN_ER_NORMAL}"
    if chop_val > MAX_CHOP_INDEX:
        return False, f"High CHOP {chop_val:.1f} > {MAX_CHOP_INDEX} (consolidation)"
    if norm_rvol < MIN_RVOL_SOFT:
        return False, f"Low Norm-RVOL {norm_rvol:.2f}x < {MIN_RVOL_SOFT}x"
    if rr_val < MIN_RR_RATIO:
        return False, f"R:R {rr_val:.2f} < {MIN_RR_RATIO}"

    grade = get_conviction_grade(score, er_val, norm_rvol, rr_val, chop_val=chop_val)
    return True, f"{grade} | CHOP:{chop_val:.1f} | NRVOL:{norm_rvol:.2f}x"


def record_focus_entry(key, cat_label, msg_id, adx_val, er_val, htf_ok, is_banned, state):
    now_ist = _get_ist_now()
    state.setdefault("active", {})[key] = {
        "cat": cat_label,
        "entry_ts": now_ist.timestamp(),
        "entry_time": now_ist.strftime("%I:%M %p IST"),
        "adx": round(float(adx_val), 2),
        "er": round(float(er_val), 3),
        "htf_ok": bool(htf_ok),
        "is_banned": bool(is_banned),
        "tp_stage": 0,
    }
    if msg_id:
        state.setdefault("msg_ids", {})[key] = msg_id
    state["daily_count"] = int(state.get("daily_count", 0)) + 1
    syms = state.setdefault("daily_symbols", [])
    if key not in syms:
        syms.append(key)
    save_focus_state(state)


def record_focus_target_hit(key, tp_num, state):
    trade = state.get("active", {}).get(key)
    if not trade:
        return ""
    trade["tp_stage"] = max(int(trade.get("tp_stage", 0)), int(tp_num))
    save_focus_state(state)
    return get_hold_or_intraday_verdict(
        trade.get("adx", 20),
        trade.get("er", 0.25),
        trade.get("htf_ok", False),
        tp_stage=tp_num,
        is_banned=trade.get("is_banned", False),
    )


def record_focus_exit(key, pnl_pct, state):
    if key in state.get("active", {}):
        state["active"].pop(key, None)
    state.setdefault("msg_ids", {}).pop(key, None)
    state.setdefault("cooldowns", {})[key] = _get_ist_now().timestamp() + COOLDOWN_SEC
    stats = state.setdefault("stats", {"wins": 0, "losses": 0, "total_exits": 0})
    stats["total_exits"] = int(stats.get("total_exits", 0)) + 1
    if pnl_pct >= 0:
        stats["wins"] = int(stats.get("wins", 0)) + 1
    else:
        stats["losses"] = int(stats.get("losses", 0)) + 1
    save_focus_state(state)
