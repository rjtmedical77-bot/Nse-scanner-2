import os
import json
import urllib.parse
import xml.etree.ElementTree as ET
import requests

try:
    from google import genai
    from google.genai import types
except Exception:
    genai = None

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite")

def fetch_free_news_headlines(query: str, max_items: int = 5) -> list[str]:
    """100% Free Google News RSS fetcher (No API key needed)."""
    try:
        clean_q = query.replace("-EQ", "").replace("USDT", "")
        q = urllib.parse.quote(f"{clean_q} stock OR market OR crypto OR RBI OR Fed OR SEBI")
        url = f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"
        r = requests.get(url, timeout=8, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code != 200:
            return []
        root = ET.fromstring(r.content)
        items = root.findall(".//item/title")
        return [el.text.strip() for el in items[:max_items] if el.text]
    except Exception:
        return []

def detect_event_blackout(headlines: list[str]) -> tuple[bool, str]:
    """Hard blackout detector for macro, regulatory, and corporate shocks."""
    risk_words = [
        "fomc", "fed rate", "powell", "rbi policy", "monetary policy",
        "cpi inflation", "nfp", "non-farm", "union budget", "circuit",
        "sebi ban", "f&o ban", "fraud", "cyberattack", "sec lawsuit",
        "trading halt", "emergency", "default", "bankruptcy"
    ]
    joined = " | ".join(headlines).lower()
    for w in risk_words:
        if w in joined:
            return True, f"Event risk detected: '{w.upper()}'"
    return False, "No major event blackout"

def analyze_trade_setup(
    symbol: str,
    side: str,
    price: float,
    score: int = 0,
    rsi: float = 50.0,
    rvol: float = 1.0,
    adx: float = 20.0,
    htf_trend: str = "NEUTRAL",
    vol_rank: float = 50.0,
) -> str:
    """
    Ultra Pro Free AI Risk Guard (google-genai 3.12.0 / v1 default):
    1. Live Google News RSS blackout check
    2. Rule-based Devil's Advocate fallback (never fails even on 429)
    3. Gemini gemini-3.1-flash-lite structured JSON verdict
    """
    headlines = fetch_free_news_headlines(symbol, max_items=5)
    is_blackout, blackout_reason = detect_event_blackout(headlines)

    verdict = "STAY OUT (NEWS RISK)" if is_blackout else ("GO" if score >= 78 else "WAIT")
    fail_reason = blackout_reason if is_blackout else (
        f"Volatility too wild ({vol_rank:.0f}%)" if vol_rank >= 90 else
        f"Weak RVOL ({rvol:.1f}x)" if rvol < 1.0 else
        f"RSI Overheated ({rsi:.0f})" if (side.upper() == "BUY" and rsi > 72) or (side.upper() == "SELL" and rsi < 28) else
        f"HTF mismatch ({htf_trend})" if htf_trend not in ("NEUTRAL", side.upper()) else
        "Normal pullback / stop risk"
    )

    if genai and GEMINI_API_KEY:
        try:
            client = genai.Client(api_key=GEMINI_API_KEY)
            news_txt = "\n".join(f"- {h}" for h in headlines) if headlines else "No recent headlines."
            prompt = (
                f"You are an institutional Indian & Crypto quant risk analyst.\n"
                f"Setup: {symbol} {side} @ {price} | Score: {score}/100 | RSI: {rsi:.1f} | "
                f"RVOL: {rvol:.1f}x | ADX: {adx:.1f} | HTF: {htf_trend} | VolRank: {vol_rank:.0f}%\n"
                f"Headlines:\n{news_txt}\n\n"
                f"Reply strictly in JSON with keys: "
                f"verdict (GO / WAIT / STAY OUT), "
                f"news_tag (HELPS / RISK LATER / NEUTRAL / STAY OUT), "
                f"could_fail_because (max 12 words), "
                f"one_line_edge (max 14 words)."
            )
            resp = client.models.generate_content(
                model=MODEL_NAME,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.15,
                ),
            )
            data = json.loads(resp.text.strip())
            verdict = data.get("verdict", verdict)
            news_tag = data.get("news_tag", "NEUTRAL")
            fail_reason = data.get("could_fail_because", fail_reason)
            edge_line = data.get("one_line_edge", "")
            return (
                f"\n🧠 *AI Risk Guard:* `{verdict}` | News: `{news_tag}`\n"
                f"⚠️ *Could fail:* {fail_reason}\n"
                f"💡 {edge_line}"
            )
        except Exception:
            pass

    return (
        f"\n🧠 *AI Risk Guard:* `{verdict}`\n"
        f"⚠️ *Could fail:* {fail_reason}"
    )
