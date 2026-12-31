import os
import json
import math
import time
from datetime import datetime, timezone, timedelta

IST = timezone(timedelta(hours=5, minutes=30))
OI_STATE_FILE = "oi_baseline.json"


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def calc_bs_greeks(spot: float, strike: float, days_to_exp: float, opt_type: str = "CE", iv: float = 0.16, r: float = 0.065) -> dict:
    """
    Black-Scholes exact Greeks for Indian Options (NSE / BSE / MCX).
    Returns: delta, gamma, theta_per_hour (₹), gamma_blast_100pts (₹)
    """
    T = max(days_to_exp, 0.08) / 365.0  # Safe floor for expiry-day afternoon (~2 hrs)
    sigma = max(iv, 0.05)
    S, K = max(spot, 1.0), max(strike, 1.0)

    d1 = (math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)

    gamma = _norm_pdf(d1) / (S * sigma * math.sqrt(T))
    if opt_type.upper() == "CE":
        delta = _norm_cdf(d1)
        theta_annual = -(S * _norm_pdf(d1) * sigma) / (2.0 * math.sqrt(T)) - r * K * math.exp(-r * T) * _norm_cdf(d2)
    else:
        delta = _norm_cdf(d1) - 1.0
        theta_annual = -(S * _norm_pdf(d1) * sigma) / (2.0 * math.sqrt(T)) + r * K * math.exp(-r * T) * _norm_cdf(-d2)

    theta_per_day = theta_annual / 365.0
    theta_per_hour = theta_per_day / 6.25  # Indian market ~6.25 trading hours/day

    # Expected ₹ gain for a 100-pt move (Delta + 0.5 * Gamma * 100^2)
    move = 100.0
    gamma_boost_100 = 0.5 * gamma * (move ** 2)
    delta_gain_100 = abs(delta) * move

    return {
        "delta": round(delta, 3),
        "gamma": round(gamma, 5),
        "theta_hr": round(theta_per_hour, 2),
        "delta_gain_100": round(delta_gain_100, 1),
        "gamma_boost_100": round(gamma_boost_100, 1),
    }


def _load_oi_state() -> dict:
    if os.path.exists(OI_STATE_FILE):
        try:
            with open(OI_STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("date") == datetime.now(IST).strftime("%Y-%m-%d"):
                return data
        except Exception:
            pass
    return {"date": datetime.now(IST).strftime("%Y-%m-%d"), "oi": {}}


def _save_oi_state(state: dict):
    try:
        tmp = f"{OI_STATE_FILE}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        os.replace(tmp, OI_STATE_FILE)
    except Exception:
        pass


def fetch_live_oi(smart, exchange: str, token: str) -> float | None:
    """
    Uses Angel One SmartAPI getMarketData('FULL', ...) to fetch real-time Open Interest (OI).
    """
    if not (smart and token):
        return None
    try:
        res = smart.getMarketData("FULL", {exchange: [str(token)]})
        if isinstance(res, dict) and res.get("status") and res.get("data"):
            fetched = res["data"].get("fetched") or []
            if fetched:
                return float(fetched[0].get("opnInterest", 0) or fetched[0].get("openInterest", 0) or 0)
    except Exception:
        pass
    return None


def analyze_gamma_blast(
    smart,
    exchange: str,
    symbol_key: str,
    ce_token: str,
    pe_token: str,
    spot: float,
    strike: float,
    opt_type: str,
    days_to_exp: float,
) -> dict:
    """
    Combines Video's Exact Short-Covering OI Rules + Black-Scholes Greeks:
    - Morning OTM Theta Trap Shield (9:15 - 11:30 AM IST)
    - Call OI Drop + Put OI Rise = SHORT COVERING TRIGGER (Gamma Blast!)
    - Call OI Rising again = EXIT WARNING
    """
    now_ist = datetime.now(IST)
    hhmm = now_ist.hour * 100 + now_ist.minute

    greeks = calc_bs_greeks(spot, strike, days_to_exp, opt_type=opt_type)
    ce_oi = fetch_live_oi(smart, exchange, ce_token) if ce_token else None
    pe_oi = fetch_live_oi(smart, exchange, pe_token) if pe_token else None

    state = _load_oi_state()
    prev = state["oi"].get(symbol_key, {})

    ce_chg_pct = 0.0
    pe_chg_pct = 0.0
    if ce_oi is not None and prev.get("ce_oi", 0) > 0:
        ce_chg_pct = ((ce_oi - prev["ce_oi"]) / prev["ce_oi"]) * 100.0
    if pe_oi is not None and prev.get("pe_oi", 0) > 0:
        pe_chg_pct = ((pe_oi - prev["pe_oi"]) / prev["pe_oi"]) * 100.0

    # Save baseline for next cycle
    if ce_oi is not None or pe_oi is not None:
        state["oi"][symbol_key] = {
            "ce_oi": ce_oi if ce_oi is not None else prev.get("ce_oi", 0),
            "pe_oi": pe_oi if pe_oi is not None else prev.get("pe_oi", 0),
            "ts": time.time(),
        }
        _save_oi_state(state)

    # Video Rules Check
    is_morning_otm = (915 <= hhmm <= 1130) and (abs(greeks["delta"]) < 0.35)
    short_covering_bull = (ce_chg_pct <= -5.0 and pe_chg_pct >= 5.0)
    short_covering_bear = (pe_chg_pct <= -5.0 and ce_chg_pct >= 5.0)
    exit_warning = (opt_type.upper() == "CE" and ce_chg_pct >= 10.0) or (opt_type.upper() == "PE" and pe_chg_pct >= 10.0)

    blast_badge = ""
    if opt_type.upper() == "CE" and short_covering_bull:
        blast_badge = "💥🚀 <b>GAMMA BLAST TRIGGER (CALL SHORT COVERING!)</b>"
    elif opt_type.upper() == "PE" and short_covering_bear:
        blast_badge = "💥🔻 <b>GAMMA CRASH TRIGGER (PUT UNWINDING!)</b>"
    elif exit_warning:
        blast_badge = "⚠️ <b>OI BUILDUP — BOOK / EXIT FAST</b>"
    elif is_morning_otm:
        blast_badge = "⏳ <b>MORNING OTM THETA WARNING (Prefer ATM/ITM)</b>"

    summary = (
        f"⚡ <b>Greeks:</b> Δ <b>{greeks['delta']:+.2f}</b> | Γ <b>{greeks['gamma']:.4f}</b> | "
        f"Θ <b>₹{greeks['theta_hr']:.1f}/hr</b>\n"
    )
    if ce_oi or pe_oi:
        summary += f"📊 <b>OI Δ:</b> CE <b>{ce_chg_pct:+.1f}%</b> | PE <b>{pe_chg_pct:+.1f}%</b>\n"
    if blast_badge:
        summary += f"{blast_badge}\n"

    return {
        "greeks": greeks,
        "ce_oi": ce_oi,
        "pe_oi": pe_oi,
        "ce_chg_pct": ce_chg_pct,
        "pe_chg_pct": pe_chg_pct,
        "is_morning_otm": is_morning_otm,
        "short_covering_bull": short_covering_bull,
        "short_covering_bear": short_covering_bear,
        "exit_warning": exit_warning,
        "summary_html": summary,
    }
