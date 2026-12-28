import os
import io
import json
import time
import math
import html
import warnings
from datetime import datetime, timezone, timedelta

import numpy as np
import pandas as pd
import yfinance as yf
import requests

# ADDITIVE ULTRA PRO AI RISK GUARD (SAFE — NEVER CRASHES MAIN BOT)
try:
    from ai_brain import analyze_trade_setup
except Exception:
    analyze_trade_setup = None

warnings.filterwarnings("ignore")

# ==============================================================================
# 1. CONFIGURATION (FULL NSE + PENNY + SMALLCAP + LEADER | DUAL-CHAT + TOPIC 8)
# ==============================================================================
TG_TOKEN = (os.getenv("TG_TOKEN") or os.getenv("TELEGRAM_TOKEN") or "").strip()
PERSONAL_CHAT_ID = (os.getenv("TG_CHAT_ID") or os.getenv("TELEGRAM_CHAT_ID") or "").strip()  # Original 'my alert'
GROUP_CHAT_ID = "-1005626177574"    # DHAVAL SETUP Supergroup ID
TOPIC_LONGTERM = 8                  # LONG TERM PENNY Topic ID

# Per-chat safe pacing (Telegram 2026: ~1 msg/s private, 20 msg/min group)
PERSONAL_MIN_GAP_SEC = 1.1
GROUP_MIN_GAP_SEC = 3.1
LAST_SENT_BY_CHAT = {}

GEMINI_API_KEY = (os.getenv("GEMINI_API_KEY") or "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

LT_POSITIONS_FILE = "longterm_positions.json"
IST = timezone(timedelta(hours=5, minutes=30))

CAPITAL_INR = 100000.0
LT_RISK_PCT = 2.0
MAX_LIVE_UNIVERSE = 2200
MIN_STRONG_SCORE = 90
CHUNK_SIZE = 25
MIN_AVG_VOLUME = 50000

# ULTRA PRO DIAMOND LOSS & PROFIT-LOCK GUARDS
MAX_HARD_SL_PCT = 8.0               # Stops -20% drops like ONEPOINT
BREAKEVEN_TRIGGER_PCT = 15.0        # Move SL to Cost after +15%
TRAIL_TRIGGER_PCT = 25.0            # Start trailing SL from peak after +25%
TRAIL_FROM_PEAK_PCT = 7.0           # Trail SL 7% below peak price

NSE_EQUITY_CSV_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
WEB_HTTP = requests.Session()
WEB_HTTP.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/csv,application/json,*/*",
    "Referer": "https://www.nseindia.com/",
})

PRIORITY_LEADERS = [
    "FORCEMOT.NS", "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "ICICIBANK.NS",
    "SBIN.NS", "LT.NS", "BHARTIARTL.NS", "INFY.NS", "TITAN.NS",
    "TRENT.NS", "HAL.NS", "BEL.NS", "DATAPATTNS.NS", "SUNPHARMA.NS",
    "DRREDDY.NS", "ADANIPORTS.NS", "ADANIENT.NS", "MARUTI.NS", "M&M.NS",
    "BAJFINANCE.NS", "NTPC.NS", "POWERGRID.NS", "COALINDIA.NS", "ONGC.NS",
    "SIEMENS.NS", "ABB.NS", "CGPOWER.NS", "TVSMOTOR.NS", "ZOMATO.NS",
    "IRCTC.NS", "DLF.NS", "HINDALCO.NS", "TATASTEEL.NS", "JSWSTEEL.NS",
    "RPOWER.NS", "HCC.NS", "RENUKA.NS", "BAJAJHIND.NS", "SUBEXLTD.NS",
    "UTKARSHBNK.NS", "IDEA.NS", "YESBANK.NS", "SUZLON.NS", "UCOBANK.NS",
    "NHPC.NS", "SJVN.NS", "IRFC.NS",
]


def get_ist_now():
    return datetime.now(IST)


def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default
    return default


def save_json(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass


def _send_single_chat(url, chat_id, text, reply_id=None, topic_id=None, min_gap=1.1, label="TG"):
    last_ts = LAST_SENT_BY_CHAT.get(chat_id, 0.0)
    elapsed = time.time() - last_ts
    if elapsed < min_gap:
        time.sleep(min_gap - elapsed)

    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if topic_id is not None:
        payload["message_thread_id"] = int(topic_id)
    if reply_id:
        payload["reply_parameters"] = {
            "message_id": int(reply_id),
            "allow_sending_without_reply": True,
        }

    for _ in range(3):
        try:
            r = WEB_HTTP.post(url, json=payload, timeout=15)
            LAST_SENT_BY_CHAT[chat_id] = time.time()
            if r.status_code == 200:
                return r.json().get("result", {}).get("message_id")
            elif r.status_code == 429:
                wait = r.json().get("parameters", {}).get("retry_after", 3)
                print(f"[{label} 429] Waiting {wait}s...", flush=True)
                time.sleep(wait + 1)
            else:
                print(f"[{label} ERROR {r.status_code}] {r.text[:160]}", flush=True)
                return None
        except Exception as e:
            print(f"[{label} EXC] {e}", flush=True)
            time.sleep(1.5)
    return None


def send_telegram(text, reply_to_msg_id=None):
    if not TG_TOKEN:
        print(text, flush=True)
        return {"personal": None, "group": None}

    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    p_reply = reply_to_msg_id.get("personal") if isinstance(reply_to_msg_id, dict) else reply_to_msg_id
    g_reply = reply_to_msg_id.get("group") if isinstance(reply_to_msg_id, dict) else None

    result_ids = {"personal": None, "group": None}

    # 1. ORIGINAL 'my alert' PERSONAL CHAT
    if PERSONAL_CHAT_ID:
        result_ids["personal"] = _send_single_chat(
            url, PERSONAL_CHAT_ID, text,
            reply_id=p_reply, topic_id=None,
            min_gap=PERSONAL_MIN_GAP_SEC, label="LT_PERSONAL",
        )

    # 2. 'DHAVAL SETUP' GROUP -> TOPIC 8 (LONG TERM PENNY)
    if GROUP_CHAT_ID and GROUP_CHAT_ID != PERSONAL_CHAT_ID:
        result_ids["group"] = _send_single_chat(
            url, GROUP_CHAT_ID, text,
            reply_id=g_reply, topic_id=TOPIC_LONGTERM,
            min_gap=GROUP_MIN_GAP_SEC, label="LT_GROUP",
        )

    return result_ids


def fmt_inr(val):
    return f"₹{val:,.2f}"


def fmt_mcap_cr(mcap):
    if not mcap or mcap <= 0:
        return "N/A"
    return f"₹{(mcap / 1e7):,.0f} Cr"


def get_ai_verdict(sym, r):
    if not GEMINI_API_KEY:
        return ""
    f = r["fund"]
    side_txt = "BUY" if r["side"] == "BUY" else "SELL / EXIT"
    prompt = (
        f"You are an Indian equity analyst. In 2 concise lines (simple English), "
        f"give 1 key reason and 1 risk for a long-term {side_txt} on {sym} (NSE). "
        f"Sector: {f['sector']}, MCap: {f['mcap_str']}, PE: {f['pe']}, ROE: {f['roe']}, "
        f"Debt/Eq: {f['de']}, RevGrowth: {f['rev_growth']}, 6M Return: {r['stock_6m_ret']:.1f}% vs Nifty {r['nifty_6m_ret']:.1f}%."
    )
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
        payload = {"contents": [{"parts": [{"text": prompt}]}]}
        res = WEB_HTTP.post(url, json=payload, timeout=12)
        if res.status_code == 200:
            data = res.json()
            txt = data["candidates"][0]["content"]["parts"][0]["text"].strip()
            return html.escape(txt[:260])
    except Exception:
        pass
    return ""


def fetch_live_nse_universe(lt_positions):
    universe = []
    for key, pos in lt_positions.items():
        if isinstance(pos, dict) and pos.get("active", False) and key.startswith("LT:"):
            sym = key.replace("LT:", "")
            universe.append(f"{sym}.NS")

    universe.extend(PRIORITY_LEADERS)

    try:
        r = WEB_HTTP.get(NSE_EQUITY_CSV_URL, timeout=15)
        if r.status_code == 200 and "SYMBOL" in r.text[:200]:
            df_eq = pd.read_csv(io.StringIO(r.text))
            df_eq.columns = [c.strip().upper() for c in df_eq.columns]
            if "SYMBOL" in df_eq.columns and "SERIES" in df_eq.columns:
                eq_only = df_eq[df_eq["SERIES"].astype(str).str.strip() == "EQ"]
                live_syms = [f"{str(s).strip()}.NS" for s in eq_only["SYMBOL"].dropna().tolist() if str(s).strip()]
                print(f"[UNIVERSE] Loaded {len(live_syms)} live EQ stocks from NSE official CSV!", flush=True)
                universe.extend(live_syms)
    except Exception as e:
        print(f"[UNIVERSE WARN] NSE CSV fallback to priority list: {e}", flush=True)

    return list(dict.fromkeys(universe))[:MAX_LIVE_UNIVERSE]


def fetch_fundamentals(ticker, side="BUY"):
    out = {
        "sector": "N/A", "industry": "N/A", "mcap_str": "N/A",
        "pe": None, "pb": None, "roe": None, "de": None,
        "rev_growth": None, "summary": "", "fund_score": 0, "fund_verdict": "NEUTRAL",
    }
    try:
        info = yf.Ticker(ticker).info or {}
        out["sector"] = info.get("sector") or "N/A"
        out["industry"] = info.get("industry") or "N/A"
        out["mcap_str"] = fmt_mcap_cr(info.get("marketCap"))
        out["pe"] = info.get("trailingPE")
        out["pb"] = info.get("priceToBook")
        roe_raw = info.get("returnOnEquity")
        out["roe"] = (roe_raw * 100.0) if roe_raw is not None else None
        de_raw = info.get("debtToEquity")
        out["de"] = (de_raw / 100.0) if de_raw is not None else None
        rg_raw = info.get("revenueGrowth")
        out["rev_growth"] = (rg_raw * 100.0) if rg_raw is not None else None
        desc = (info.get("longBusinessSummary") or "").strip()
        out["summary"] = (desc[:160] + "...") if len(desc) > 160 else desc

        if side == "BUY":
            fscore = 0
            if out["roe"] is not None:
                fscore += 15 if out["roe"] >= 15 else (8 if out["roe"] >= 10 else 0)
            if out["de"] is not None:
                if out["de"] <= 0.5:
                    fscore += 10
                elif out["de"] <= 1.2:
                    fscore += 5
                elif out["de"] > 2.0:
                    fscore -= 10
            if out["rev_growth"] is not None:
                fscore += 10 if out["rev_growth"] >= 12 else (5 if out["rev_growth"] > 0 else 0)
            if out["pe"] is not None and 5 <= out["pe"] <= 55:
                fscore += 5
            out["fund_score"] = max(0, min(40, fscore))
            out["fund_verdict"] = "STRONG" if fscore >= 25 else ("GOOD" if fscore >= 12 else "RISKY / HIGH DEBT")
        else:
            wscore = 0
            if out["roe"] is not None:
                wscore += 15 if out["roe"] < 5 else (8 if out["roe"] < 10 else 0)
            if out["de"] is not None:
                wscore += 15 if out["de"] >= 1.5 else (8 if out["de"] >= 1.0 else 0)
            if out["rev_growth"] is not None:
                wscore += 10 if out["rev_growth"] < 0 else (5 if out["rev_growth"] < 5 else 0)
            out["fund_score"] = max(0, min(40, wscore))
            out["fund_verdict"] = "WEAK / BEARISH" if wscore >= 20 else "TREND BREAK"
    except Exception:
        pass
    return out


def sma(s, n):
    return s.rolling(n).mean()


def rsi(s, n=14):
    d = s.diff()
    g = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    l = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - (100 / (1 + g / l.replace(0, np.nan)))


def atr(df, n=14):
    h, l, c = df["High"], df["Low"], df["Close"]
    tr = pd.concat([h - l, (h - c.shift(1)).abs(), (l - c.shift(1)).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def batch_download_daily(tickers, period="2y"):
    result = {}
    for i in range(0, len(tickers), CHUNK_SIZE):
        chunk = tickers[i:i + CHUNK_SIZE]
        try:
            raw = yf.download(
                tickers=chunk, period=period, interval="1d",
                group_by="ticker", threads=False, progress=False, auto_adjust=True,
            )
            if raw is None or raw.empty:
                time.sleep(1.0)
                continue
            if len(chunk) == 1:
                if isinstance(raw.columns, pd.MultiIndex):
                    df = raw[chunk[0]].dropna() if chunk[0] in raw.columns.get_level_values(0) else raw.droplevel(0, axis=1).dropna()
                else:
                    df = raw.dropna()
                if not df.empty:
                    result[chunk[0]] = df
            else:
                lvl0 = raw.columns.get_level_values(0)
                for t in chunk:
                    if t in lvl0:
                        df = raw[t].dropna()
                        if not df.empty:
                            result[t] = df
        except Exception as e:
            print(f"[LT DOWNLOAD ERROR] {e}", flush=True)
            time.sleep(2.0)
        time.sleep(0.5)
    return result


def get_stock_tier(price):
    if price <= 50.0:
        return "PENNY"
    if price <= 250.0:
        return "SMALLCAP"
    return "LEADER"


def analyze_longterm(sym, ticker, df, nifty_6m_ret=0.0, is_active_pos=False):
    if df is None or len(df) < 225:
        return None
    if isinstance(df.columns, pd.MultiIndex):
        df = df.droplevel(0, axis=1)
    if "Close" not in df.columns:
        return None

    close, vol = df["Close"], df["Volume"]
    s50 = float(sma(close, 50).iloc[-1])
    s150 = float(sma(close, 150).iloc[-1])
    s200_series = sma(close, 200)
    s200 = float(s200_series.iloc[-1])
    s200_prev = float(s200_series.iloc[-22]) if len(s200_series) > 22 else s200

    cur_rsi = float(rsi(close, 14).iloc[-1])
    cur_atr = float(atr(df, 14).iloc[-1])
    price = float(close.iloc[-1])
    high_52w = float(df["High"].iloc[-252:].max()) if len(df) >= 252 else float(df["High"].max())
    low_52w = float(df["Low"].iloc[-252:].min()) if len(df) >= 252 else float(df["Low"].min())
    avg_vol = float(vol.iloc[-21:-1].mean()) if len(vol) > 21 else float(vol.mean())
    rvol = (float(vol.iloc[-1]) / avg_vol) if avg_vol > 0 else 1.0
    tier = get_stock_tier(price)

    if not is_active_pos and avg_vol < MIN_AVG_VOLUME:
        return None

    stock_6m_ret = ((price / float(close.iloc[-126])) - 1.0) * 100.0 if len(close) > 126 else 0.0

    ma_stack_bull = (price > s50 > s150 > s200)
    s200_rising = (s200 > s200_prev)
    above_52w_low = ((price / low_52w) >= 1.30) if low_52w > 0 else False
    near_52w_high = (price >= high_52w * 0.75)
    at_52w_breakout = (price >= high_52w * 0.98)
    outperforms_nifty = (stock_6m_ret > nifty_6m_ret)

    bull_tech = (20 if ma_stack_bull else 0) + (10 if s200_rising else 0) + (10 if above_52w_low else 0) + (10 if near_52w_high else 0) + (10 if outperforms_nifty else 0)

    ma_stack_bear = (price < s50 < s150 < s200)
    s200_falling = (s200 < s200_prev)
    below_52w_high = (price <= high_52w * 0.70) if high_52w > 0 else False
    near_52w_low = (price <= low_52w * 1.25) if low_52w > 0 else False
    at_52w_breakdown = (price <= low_52w * 1.02) if low_52w > 0 else False
    underperforms_nifty = (stock_6m_ret < nifty_6m_ret)

    bear_tech = (20 if ma_stack_bear else 0) + (10 if s200_falling else 0) + (10 if below_52w_high else 0) + (10 if near_52w_low else 0) + (10 if underperforms_nifty else 0)

    best_side = "BUY" if bull_tech >= bear_tech else "SELL"
    best_tech = max(bull_tech, bear_tech)

    if not is_active_pos and best_tech < 50:
        return None

    fund = fetch_fundamentals(ticker, side=best_side) if not is_active_pos else {
        "sector": "N/A", "industry": "N/A", "mcap_str": "N/A",
        "pe": None, "pb": None, "roe": None, "de": None,
        "rev_growth": None, "summary": "", "fund_score": 0, "fund_verdict": "HOLDING",
    }

    total_score = min(100, best_tech + fund["fund_score"])
    dip_bounce = (price >= s200 * 0.97 and 34 <= cur_rsi <= 52)
    rally_reject = (price <= s200 * 1.03 and 48 <= cur_rsi <= 68)

    signal = None
    if not is_active_pos and total_score >= MIN_STRONG_SCORE:
        if best_side == "BUY" and fund["fund_verdict"] == "STRONG" and ((ma_stack_bull and s200_rising) or dip_bounce):
            signal = "LONGTERM BUY"
        elif best_side == "SELL" and ((ma_stack_bear and s200_falling) or rally_reject):
            signal = "LONGTERM SELL"

    tags = []
    if best_side == "BUY":
        if at_52w_breakout:
            tags.append("52W HIGH BREAKOUT")
        if ma_stack_bull and s200_rising:
            tags.append("MINERVINI STAGE-2")
        if dip_bounce:
            tags.append("DIP SUPPORT")
        if outperforms_nifty:
            tags.append("RS > NIFTY")
    else:
        if at_52w_breakdown:
            tags.append("52W LOW BREAKDOWN")
        if ma_stack_bear and s200_falling:
            tags.append("STAGE-4 SELL")
        if rally_reject:
            tags.append("RALLY REJECTION")
        if underperforms_nifty:
            tags.append("RS < NIFTY")
    if rvol >= 1.5:
        tags.append(f"VOL {rvol:.1f}x")
    if not tags:
        tags.append("TREND")

    # HARD MAX STOP-LOSS CAP (-8%) TO PREVENT -20% DRAWDOWNS
    if best_side == "BUY":
        raw_sl = max(s200 * 0.94, price - 2.8 * cur_atr)
        hard_sl = price * (1.0 - MAX_HARD_SL_PCT / 100.0)
        sl = max(raw_sl, hard_sl)
        risk = max(price - sl, price * 0.05)
        t1, t2, t3, t4, t5 = price + 1.0*risk, price + 1.8*risk, price + 2.8*risk, price + 4.0*risk, price + 5.5*risk
    else:
        raw_sl = min(s200 * 1.06, price + 2.8 * cur_atr)
        hard_sl = price * (1.0 + MAX_HARD_SL_PCT / 100.0)
        sl = min(raw_sl, hard_sl)
        risk = max(sl - price, price * 0.05)
        t1, t2, t3, t4, t5 = max(0.05, price - 1.0*risk), max(0.05, price - 1.8*risk), max(0.05, price - 2.8*risk), max(0.05, price - 4.0*risk), max(0.05, price - 5.5*risk)

    safe_qty = max(1, math.floor((CAPITAL_INR * (LT_RISK_PCT / 100.0)) / max(risk, 0.01)))

    return {
        "sym": sym, "ticker": ticker, "price": price, "side": best_side, "score": total_score,
        "signal": signal, "tags": tags, "tier": tier,
        "s50": s50, "s150": s150, "s200": s200, "rsi": cur_rsi, "rvol": rvol,
        "high_52w": high_52w, "low_52w": low_52w,
        "at_52w_breakout": at_52w_breakout, "at_52w_breakdown": at_52w_breakdown,
        "stock_6m_ret": stock_6m_ret, "nifty_6m_ret": nifty_6m_ret,
        "sl": sl, "t1": t1, "t2": t2, "t3": t3, "t4": t4, "t5": t5,
        "safe_qty": safe_qty, "fund": fund,
    }


def build_lt_base_card(r, call_date, ai_note="", rg_note=""):
    f = r["fund"]
    tier = r["tier"]
    if r["side"] == "BUY":
        cat = "💎🪙 PENNY GEM BUY (<₹50)" if tier == "PENNY" else ("🚀📈 SMALLCAP QUALITY BUY (₹50–₹250)" if tier == "SMALLCAP" else "🏛️🚀 LONG-TERM LEADER BUY")
    else:
        cat = "🔻🪙 PENNY SELL (<₹50)" if tier == "PENNY" else ("🔻📉 SMALLCAP SELL (₹50–₹250)" if tier == "SMALLCAP" else "🔻📉 LONG-TERM LEADER SELL")

    setup = " • ".join(r["tags"])
    pe_txt = f"{f['pe']:.1f}" if f["pe"] is not None else "N/A"
    roe_txt = f"{f['roe']:.1f}%" if f["roe"] is not None else "N/A"
    de_txt = f"{f['de']:.2f}" if f["de"] is not None else "N/A"
    rg_txt = f"{f['rev_growth']:+.1f}%" if f["rev_growth"] is not None else "N/A"
    biz_txt = html.escape(f["summary"]) if f["summary"] else f"{html.escape(f['sector'])} — {html.escape(f['industry'])}"
    ai_block = f"\n• 🤖 <b>AI Note ({GEMINI_MODEL}):</b> <i>{ai_note}</i>" if ai_note else ""
    rg_block = f"\n• {rg_note}" if rg_note else ""

    return (
        f"<blockquote>"
        f"{cat} — <b>{r['sym']}</b>\n"
        f"🏆 Score: <b>{r['score']}/100</b> ({f['fund_verdict']}) | Setup: <b>{setup}</b>\n"
        f"📅 Base Call: <b>{call_date}</b> (Max SL Cap: -{MAX_HARD_SL_PCT:.0f}%)\n"
        f"📍 Entry: <b>{fmt_inr(r['price'])}</b> | 🛡️ SL: <b>{fmt_inr(r['sl'])}</b> | Qty: <b>{r['safe_qty']}</b>\n"
        f"🎯 T1: {fmt_inr(r['t1'])} | T2: {fmt_inr(r['t2'])} | T3: {fmt_inr(r['t3'])}\n"
        f"🚀 T4: {fmt_inr(r['t4'])} | 🏆 T5: {fmt_inr(r['t5'])}"
        f"</blockquote>\n"
        f"<blockquote expandable>"
        f"🔬 <b>COMPANY &amp; FUNDAMENTAL RESEARCH (Tap to Expand)</b>\n"
        f"• Sector: <b>{html.escape(f['sector'])}</b> | MCap: <b>{f['mcap_str']}</b>\n"
        f"• P/E: <b>{pe_txt}</b> | ROE: <b>{roe_txt}</b> | Debt/Eq: <b>{de_txt}</b> | Rev Growth: <b>{rg_txt}</b>\n"
        f"• Business: <i>{biz_txt}</i>\n"
        f"• 50/150/200 DMA: {fmt_inr(r['s50'])} / {fmt_inr(r['s150'])} / {fmt_inr(r['s200'])}\n"
        f"• 6M Return: <b>{r['stock_6m_ret']:+.1f}%</b> (Nifty 50: {r['nifty_6m_ret']:+.1f}%)\n"
        f"• 52W High: {fmt_inr(r['high_52w'])} | 52W Low: {fmt_inr(r['low_52w'])} | RVOL: <b>{r['rvol']:.2f}x</b>{ai_block}{rg_block}"
        f"</blockquote>"
    )


def process_longterm_ticker(lt_positions, r, call_date):
    key = f"LT:{r['sym']}"
    pos = lt_positions.get(key)
    price = r["price"]

    if pos and pos.get("active", False):
        side = pos.get("side", "BUY")
        entry = float(pos["entry"])
        peak = float(pos.get("peak", entry))
        pnl = ((price - entry) / entry * 100.0) if side == "BUY" else ((entry - price) / entry * 100.0)
        base_mid = pos.get("entry_msg_id")
        base_date = pos.get("entry_date", "")
        days_held = int((time.time() - pos.get("entry_ts", time.time())) / 86400)
        hdr = f"↩️ <i>Long-Term {side} Base Call: {base_date} ({days_held} Days Held)</i>\n"

        # Dynamic Peak Trailing Profit Lock + Hard -8% Stop
        if side == "BUY":
            peak = max(peak, price)
            if pnl >= BREAKEVEN_TRIGGER_PCT:
                pos["sl"] = max(float(pos["sl"]), entry)
            if pnl >= TRAIL_TRIGGER_PCT:
                pos["sl"] = max(float(pos["sl"]), peak * (1.0 - TRAIL_FROM_PEAK_PCT / 100.0))
            pos["peak"] = peak
            sl_hit = price <= float(pos["sl"])
        else:
            peak = min(peak, price)
            if pnl >= BREAKEVEN_TRIGGER_PCT:
                pos["sl"] = min(float(pos["sl"]), entry)
            if pnl >= TRAIL_TRIGGER_PCT:
                pos["sl"] = min(float(pos["sl"]), peak * (1.0 + TRAIL_FROM_PEAK_PCT / 100.0))
            pos["peak"] = peak
            sl_hit = price >= float(pos["sl"])

        if sl_hit:
            send_telegram(
                f"{hdr}<blockquote>🛑 <b>LONG-TERM EXIT ({side}) — {r['sym']}</b> ({pnl:+.2f}%)\n"
                f"Entry: {fmt_inr(entry)} → Exit: <b>{fmt_inr(price)}</b> (SL: {fmt_inr(pos['sl'])})\n"
                f"Action: <b>Exit / Book Remaining Profit</b></blockquote>",
                reply_to_msg_id=base_mid,
            )
            pos["active"] = False
            return

        if side == "BUY" and r["at_52w_breakout"] and price > pos.get("last_52w_alert_price", 0) * 1.03:
            pos["last_52w_alert_price"] = price
            send_telegram(
                f"{hdr}<blockquote>🌟🚀 <b>NEW 52-WEEK HIGH — {r['sym']}</b> ({pnl:+.2f}%)\n"
                f"Entry: {fmt_inr(entry)} → Now: <b>{fmt_inr(price)}</b> | Hold strong trend!</blockquote>",
                reply_to_msg_id=base_mid,
            )
        elif side == "SELL" and r["at_52w_breakdown"] and (pos.get("last_52w_low_price", 0) == 0 or price < pos.get("last_52w_low_price", 0) * 0.97):
            pos["last_52w_low_price"] = price
            send_telegram(
                f"{hdr}<blockquote>⚠️🔻 <b>NEW 52-WEEK LOW — {r['sym']}</b> ({pnl:+.2f}%)\n"
                f"Entry: {fmt_inr(entry)} → Now: <b>{fmt_inr(price)}</b> | Weak trend continues!</blockquote>",
                reply_to_msg_id=base_mid,
            )

        for i in range(1, 6):
            if pos.get(f"t{i}_hit", False):
                continue
            tv = pos.get(f"t{i}", 0)
            reached = (price >= tv) if side == "BUY" else (price <= tv)
            if reached:
                pos[f"t{i}_hit"] = True
                if i == 1:
                    pos["sl"] = entry
                    action = f"Book 20% | Trail SL → Cost ({fmt_inr(entry)})"
                elif i == 2:
                    pos["sl"] = pos["t1"]
                    action = f"Book 40% | Trail SL → T1 ({fmt_inr(pos['t1'])})"
                elif i == 3:
                    pos["sl"] = pos["t2"]
                    action = f"Book 60% | Trail SL → T2 ({fmt_inr(pos['t2'])})"
                elif i == 4:
                    pos["sl"] = pos["t3"]
                    action = f"Book 80% | Trail SL → T3 ({fmt_inr(pos['t3'])})"
                else:
                    action = "🏆 FULL BOOK (100%) — Move Complete!"
                    pos["active"] = False
                send_telegram(
                    f"{hdr}<blockquote>🎯🔥 <b>LONG-TERM T{i} HIT ({side}) — {r['sym']}</b> ({pnl:+.2f}%)\n"
                    f"Entry: {fmt_inr(entry)} → Now: <b>{fmt_inr(price)}</b>\n"
                    f"Action: <b>{action}</b></blockquote>",
                    reply_to_msg_id=base_mid,
                )
                break
        return

    if r["signal"] in ("LONGTERM BUY", "LONGTERM SELL"):
        ai_note = get_ai_verdict(r["sym"], r)
        rg_note = ""
        if analyze_trade_setup is not None:
            try:
                raw_rg = analyze_trade_setup(
                    symbol=r["sym"], side=r["side"], price=price,
                    score=r["score"], rsi=r["rsi"], rvol=r["rvol"],
                    adx=25.0, htf_trend=r["side"], vol_rank=50.0,
                )
                if raw_rg:
                    rg_note = html.escape(raw_rg.replace("*", "").replace("`", "").strip())
            except Exception:
                pass
        mids = send_telegram(build_lt_base_card(r, call_date, ai_note=ai_note, rg_note=rg_note))
        lt_positions[key] = {
            "active": True, "side": r["side"], "entry": price, "sl": r["sl"], "peak": price,
            "t1": r["t1"], "t2": r["t2"], "t3": r["t3"], "t4": r["t4"], "t5": r["t5"],
            "entry_msg_id": mids, "entry_date": call_date, "entry_ts": time.time(),
        }


def main():
    lt_positions = load_json(LT_POSITIONS_FILE, {})
    call_date = get_ist_now().strftime("%d %b %Y")

    nifty_6m_ret = 0.0
    n_df = batch_download_daily(["^NSEI"], period="1y").get("^NSEI")
    if n_df is not None and isinstance(n_df.columns, pd.MultiIndex):
        n_df = n_df.droplevel(0, axis=1)
    if n_df is not None and "Close" in n_df.columns and len(n_df) > 126:
        nifty_6m_ret = ((float(n_df["Close"].iloc[-1]) / float(n_df["Close"].iloc[-126])) - 1.0) * 100.0

    universe = fetch_live_nse_universe(lt_positions)
    print(f"[LONGTERM] Scanning FULL {len(universe)} LIVE NSE stocks → Personal + Topic {TOPIC_LONGTERM}...", flush=True)
    data = batch_download_daily(universe, period="2y")

    sent_count = 0
    for t in universe:
        sym = t.replace(".NS", "")
        is_active = bool(lt_positions.get(f"LT:{sym}", {}).get("active", False))
        r = analyze_longterm(sym, t, data.get(t), nifty_6m_ret=nifty_6m_ret, is_active_pos=is_active)
        if not r:
            continue
        if is_active:
            process_longterm_ticker(lt_positions, r, call_date)
        elif r["signal"] in ("LONGTERM BUY", "LONGTERM SELL"):
            process_longterm_ticker(lt_positions, r, call_date)
            sent_count += 1

    save_json(LT_POSITIONS_FILE, lt_positions)
    print(f"[LONGTERM] Complete! New >=90 signals sent to Dual-Chat: {sent_count}", flush=True)


if __name__ == "__main__":
    main()
