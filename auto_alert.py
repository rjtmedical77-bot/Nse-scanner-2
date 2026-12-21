
import os
import xml.etree.ElementTree as ET
from urllib.parse import quote
from datetime import datetime, timezone, timedelta
import requests
import pandas as pd
import numpy as np
import yfinance as yf

IST = timezone(timedelta(hours=5, minutes=30))

TG_TOKEN = os.getenv("TG_TOKEN", "").strip()
TG_CHAT_ID = os.getenv("TG_CHAT_ID", "").strip()

WEB_HTTP = requests.Session()
WEB_HTTP.headers.update({"User-Agent": "Mozilla/5.0"})

MCX_MAP = [
    ("GOLD", "GC=F"),
    ("SILVER", "SI=F"),
    ("CRUDEOIL", "CL=F"),
    ("NATGAS", "NG=F"),
    ("COPPER", "HG=F"),
]

CRYPTO_MAP = [
    ("BTC", "BTC-USD"),
    ("ETH", "ETH-USD"),
    ("BNB", "BNB-USD"),
    ("SOL", "SOL-USD"),
]


def get_macro_data():
    dxy, vix, usdinr, fg = 106.0, 13.5, 92.36, 50
    try:
        df_inr = yf.Ticker("INR=X").history(period="5d", interval="1d")
        if df_inr is not None and not df_inr.empty:
            usdinr = float(df_inr["Close"].dropna().iloc[-1])
    except Exception:
        pass
    try:
        df_vix = yf.Ticker("^INDIAVIX").history(period="5d", interval="1d")
        if df_vix is not None and not df_vix.empty:
            vix = float(df_vix["Close"].dropna().iloc[-1])
    except Exception:
        pass
    try:
        df_dxy = yf.Ticker("DX-Y.NYB").history(period="5d", interval="1d")
        if df_dxy is not None and not df_dxy.empty:
            dxy = float(df_dxy["Close"].dropna().iloc[-1])
    except Exception:
        pass
    return dxy, vix, usdinr, fg


def fmt_inr_only(name, usd_val, usdinr):
    nm = name.upper()
    if "GOLD" in nm:
        inr = (usd_val / 31.1035) * 10 * usdinr * 1.06
        return f"₹{inr:,.0f}"
    if "SILVER" in nm:
        inr = (usd_val / 31.1035) * 1000 * usdinr * 1.06
        return f"₹{inr:,.0f}"
    if "COPPER" in nm:
        inr = (usd_val / 0.453592) * usdinr * 1.02
        return f"₹{inr:,.2f}"
    if "CRUDE" in nm or "NAT" in nm:
        inr = usd_val * usdinr
        return f"₹{inr:,.2f}"
    return f"₹{usd_val * usdinr:,.2f}"


def fmt_global(name, val):
    return f"${val:,.2f}"


def get_pro_tag(side, score):
    if side == "BUY":
        return "🟢🚀 BUY" if score >= 75 else "🟢 BUY"
    if side == "SELL":
        return "🔴📉 SELL" if score >= 75 else "🔴 SELL"
    return "⚪⏸️ WAIT"


def get_latest_news_title(ticker, name):
    try:
        q = quote(f"{name} market news when:2d", safe="")
        url = f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"
        r = WEB_HTTP.get(url, timeout=6)
        if r.status_code == 200:
            root = ET.fromstring(r.content)
            item = root.find(".//item")
            if item is not None:
                title = (item.findtext("title") or "").strip()
                return title.rsplit(" - ", 1)[0].strip()
    except Exception:
        pass
    return ""


def format_news_badge(title):
    if not title:
        return ""
    return f"\n📰 <i>{title}</i>"


def analyze_df(name, ticker, df, min_score=65, atr_mult=2.0):
    if df is None or len(df) < 35:
        return None
    df = df.dropna().copy()
    h = df["High"].astype(float)
    l = df["Low"].astype(float)
    c = df["Close"].astype(float)
    price = float(c.iloc[-1])

    ema9 = float(c.ewm(span=9, adjust=False).mean().iloc[-1])
    ema21 = float(c.ewm(span=21, adjust=False).mean().iloc[-1])
    ema50 = float(c.ewm(span=50, adjust=False).mean().iloc[-1]) if len(c) >= 50 else ema21

    delta = c.diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = (-delta.clip(upper=0)).rolling(14).mean().replace(0, np.nan)
    rs = gain / loss
    rsi = float((100 - (100 / (1 + rs))).iloc[-1])
    if np.isnan(rsi):
        rsi = 50.0

    prev_c = c.shift(1)
    tr = pd.concat([(h - l), (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1)
    atr = float(tr.rolling(14).mean().iloc[-1])
    if np.isnan(atr) or atr <= 0:
        atr = price * 0.01

    plus_dm = (h.diff()).clip(lower=0)
    minus_dm = (-l.diff()).clip(lower=0)
    plus_di = 100 * (plus_dm.rolling(14).mean() / tr.rolling(14).mean().replace(0, np.nan))
    minus_di = 100 * (minus_dm.rolling(14).mean() / tr.rolling(14).mean().replace(0, np.nan))
    dx = (100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan))
    adx = float(dx.rolling(14).mean().iloc[-1])
    if np.isnan(adx):
        adx = 18.0

    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    sig = macd.ewm(span=9, adjust=False).mean()
    macd_bull = float(macd.iloc[-1]) > float(sig.iloc[-1])

    bb_mid = c.rolling(20).mean()
    bb_std = c.rolling(20).std()
    bb_width = float(((bb_std * 4) / bb_mid).iloc[-1])
    tags = []
    if not np.isnan(bb_width) and bb_width < 0.04:
        tags.append("SQZ")

    bull_score = 0
    bear_score = 0

    if ema9 > ema21:
        bull_score += 25
    else:
        bear_score += 25

    if price > ema50:
        bull_score += 20
    else:
        bear_score += 20

    if macd_bull:
        bull_score += 20
    else:
        bear_score += 20

    if rsi >= 52 and rsi < 75:
        bull_score += 15
    elif rsi <= 48 and rsi > 25:
        bear_score += 15

    if adx >= 20:
        if bull_score > bear_score:
            bull_score += 20
        else:
            bear_score += 20

    if bull_score >= bear_score and bull_score >= min_score:
        side = "BUY"
        score = min(100, bull_score)
        sl = price - atr * atr_mult
        t1 = price + atr * 1.0
        t2 = price + atr * 2.0
        t3 = price + atr * 3.0
        t4 = price + atr * 4.0
        t5 = price + atr * 5.0
    elif bear_score > bull_score and bear_score >= min_score:
        side = "SELL"
        score = min(100, bear_score)
        sl = price + atr * atr_mult
        t1 = price - atr * 1.0
        t2 = price - atr * 2.0
        t3 = price - atr * 3.0
        t4 = price - atr * 4.0
        t5 = price - atr * 5.0
    else:
        side = "AVOID"
        score = max(bull_score, bear_score)
        sl = t1 = t2 = t3 = t4 = t5 = price

    return {
        "name": name,
        "ticker": ticker,
        "side": side,
        "score": int(score),
        "price": price,
        "rsi": rsi,
        "adx": adx,
        "atr": atr,
        "sl": sl,
        "t1": t1,
        "t2": t2,
        "t3": t3,
        "t4": t4,
        "t5": t5,
        "tags": tags,
    }


def _send_tg(text):
    if not TG_TOKEN or not TG_CHAT_ID:
        print(text)
        return
    try:
        url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
        WEB_HTTP.post(url, json={
            "chat_id": TG_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True
        }, timeout=15)
    except Exception as e:
        print(f"Telegram send error: {e}")


def main():
    now_str = datetime.now(IST).strftime("%I:%M %p IST")
    dxy, vix, usdinr, _ = get_macro_data()

    lines = [
        f"🇮🇳 <b>MARKET • {now_str}</b>",
        f"📊 VIX: <b>{vix:.1f}</b> | 💵 USD/INR: <b>₹{usdinr:.2f}</b> | DXY: <b>{dxy:.2f}</b>",
        "",
        "<b>MCX LIVE (₹)</b>"
    ]

    for name, ticker in MCX_MAP:
        try:
            df = yf.Ticker(ticker).history(period="10d", interval="15m", auto_adjust=True)
            r = analyze_df(name, ticker, df, min_score=65, atr_mult=2.0)
            if not r:
                continue
            p_str = fmt_inr_only(name, r["price"], usdinr)
            if r["side"] in ("BUY", "SELL"):
                icon = "🟢 BUY" if r["side"] == "BUY" else "🔴 SELL"
                sl_str = fmt_inr_only(name, r["sl"], usdinr)
                t1_str = fmt_inr_only(name, r["t1"], usdinr)
                lines.append(f"{icon} • <b>{name}</b> {p_str} ({r['score']}/100)\n   SL: {sl_str} | T1: {t1_str}")
            else:
                lines.append(f"⏸️ AVOID • <b>{name}</b> {p_str} ({r['score']}/100)")
        except Exception as e:
            print(f"MCX err {name}: {e}")

    lines.append("")
    lines.append("<b>CRYPTO LIVE ($)</b>")
    for name, ticker in CRYPTO_MAP:
        try:
            df = yf.Ticker(ticker).history(period="10d", interval="15m", auto_adjust=True)
            r = analyze_df(name, ticker, df, min_score=65, atr_mult=2.0)
            if not r:
                continue
            p_str = fmt_global(name, r["price"])
            if r["side"] in ("BUY", "SELL"):
                icon = "🟢 BUY" if r["side"] == "BUY" else "🔴 SELL"
                sl_str = fmt_global(name, r["sl"])
                t1_str = fmt_global(name, r["t1"])
                lines.append(f"{icon} • <b>{name}</b> {p_str} ({r['score']}/100)\n   SL: {sl_str} | T1: {t1_str}")
            else:
                lines.append(f"⏸️ AVOID • <b>{name}</b> {p_str} ({r['score']}/100)")
        except Exception as e:
            print(f"Crypto err {name}: {e}")

    _send_tg("\n".join(lines))


if __name__ == "__main__":
    main()
