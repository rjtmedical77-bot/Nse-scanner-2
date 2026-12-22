import os
import time
import requests
from google import genai

GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
client = genai.Client(api_key=GEMINI_KEY) if GEMINI_KEY else None

# Stateful conversation memory (chat_id -> last interaction_id)
LAST_INTERACTION = {}

# Official Live NSE F&O Ban List cache (refreshes every 6 hours)
_BAN_CACHE = {"ts": 0.0, "list": []}
NSE_BAN_URL = "https://nsearchives.nseindia.com/content/fo/fo_secban.csv"

# 2026 Free-Tier fallback chain (ek par 429 aave to auto next model try thay)
DEEP_MODELS = [
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-helium",
]

FAST_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
]


def get_nse_fo_ban_list() -> list[str]:
    """Fetch official live NSE F&O Ban List (MWPL > 95%) directly from NSE archives."""
    now = time.time()
    if _BAN_CACHE["list"] and (now - _BAN_CACHE["ts"]) < 21600:
        return _BAN_CACHE["list"]

    banned = []
    try:
        r = requests.get(
            NSE_BAN_URL,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                "Accept": "text/csv,application/xhtml+xml",
            },
            timeout=8,
        )
        if r.status_code == 200:
            lines = [ln.strip() for ln in r.text.splitlines() if ln.strip()]
            for ln in lines[1:]:
                parts = ln.split(",")
                if len(parts) >= 2:
                    sym = parts[1].strip().upper()
                    if sym and sym.isalpha():
                        banned.append(sym)
            if banned:
                _BAN_CACHE["list"] = banned
                _BAN_CACHE["ts"] = now
    except Exception as e:
        print(f"[BAN FETCH ERROR] {e}", flush=True)
    return banned or _BAN_CACHE["list"]


def _is_deep_query(query: str) -> bool:
    q = query.lower()
    deep_kw = (
        "compare", "portfolio", "fundamental", "long term", "longterm",
        "hold", "result", "news", "why", "kem", "kyun", "analysis",
        "research", "best", "option", "strategy", "future", "forecast",
    )
    return len(query.split()) >= 5 or any(k in q for k in deep_kw)


def _build_system_prompt() -> str:
    return (
        "You are an Ultra-Pro Indian Stock Market (NSE/BSE/MCX/F&O) & Global Crypto AI Research Analyst.\n"
        "STRICT RULES:\n"
        "1. Language Match: Reply in the EXACT same language and script as the user "
        "(Gujarati script, Roman Gujarati, Hinglish, Hindi, or English). Never mix scripts.\n"
        "2. Mandatory Risk Checks:\n"
        "   - NSE F&O Ban List (use the injected Official Ban List first!)\n"
        "   - SEBI ASM / GSM / T2T (BE series) surveillance status\n"
        "   - Price band / circuit trap warning (if move is extreme)\n"
        "   - Upcoming Quarterly Results, Dividend, Split, Bonus, or major event risk\n"
        "3. Combine Live Technical Data (EMA 21/50/200, HMA55, Supertrend, RSI, Volume Spike, 52W High/Low, SL, T1-T5) "
        "with live news sentiment.\n"
        "4. Output Format (clean, punchy, Telegram-ready — no fluff):\n"
        "   • Verdict: BUY / SELL / HOLD / WAIT / AVOID\n"
        "   • Risk Flags: F&O Ban / ASM-GSM / Event Risk (say 'Clear' if none)\n"
        "   • Key Levels: Entry | SL | T1–T3 (and T4–T5 if swing)\n"
        "   • 1-Line Reason: Technical + News summary"
    )


def ask_ai_research(
    user_query: str,
    tech_data: str = "No live data provided",
    chat_id: str | None = None,
) -> str:
    """
    Ultra-smart AI research engine using Gemini Interactions API,
    safe Google Search grounding fallback, live NSE F&O ban injection, and multi-turn memory.
    """
    if not client:
        return "⚠️ GEMINI_API_KEY Render Environment Variables ma set nathi."

    ban_list = get_nse_fo_ban_list()
    ban_str = ", ".join(ban_list) if ban_list else "Unavailable"

    q_upper = user_query.upper()
    matched_bans = [s for s in ban_list if f" {s} " in f" {q_upper} " or s == q_upper.strip()]
    ban_alert = (
        f"🚨 ALERT: {', '.join(matched_bans)} IS IN OFFICIAL NSE F&O BAN TODAY!"
        if matched_bans
        else "No matched F&O Ban symbol in query."
    )

    full_input = (
        f"User Question: {user_query}\n\n"
        f"Official NSE F&O Ban List Check: {ban_alert}\n"
        f"(Full Ban List: {ban_str})\n\n"
        f"Live Technical Data:\n{tech_data}"
    )

    models_to_try = DEEP_MODELS if _is_deep_query(user_query) else FAST_MODELS
    prev_id = LAST_INTERACTION.get(chat_id) if chat_id else None
    sys_prompt = _build_system_prompt()

    for model_name in models_to_try:
        # 1st attempt: WITH live Google Search grounding (if tier allows)
        try:
            print(f"[AI TRY WEB] {model_name}", flush=True)
            kwargs = {
                "model": model_name,
                "system_instruction": sys_prompt,
                "input": full_input,
                "tools": [{"type": "google_search"}],
                "generation_config": {
                    "temperature": 0.2,
                    "max_output_tokens": 1200,
                },
            }
            if prev_id:
                kwargs["previous_interaction_id"] = prev_id

            interaction = client.interactions.create(**kwargs)
            text = (getattr(interaction, "output_text", None) or "").strip()
            if text:
                if chat_id and getattr(interaction, "id", None):
                    LAST_INTERACTION[chat_id] = interaction.id
                return text
        except Exception as e:
            print(f"[AI WEB FAIL] {model_name}: {str(e)[:160]}", flush=True)
            prev_id = None

        # 2nd attempt: WITHOUT Search tool (works on Free Tier without Search quota error)
        try:
            print(f"[AI TRY FAST] {model_name}", flush=True)
            interaction = client.interactions.create(
                model=model_name,
                system_instruction=sys_prompt,
                input=full_input,
                generation_config={
                    "temperature": 0.2,
                    "max_output_tokens": 1000,
                },
            )
            text = (getattr(interaction, "output_text", None) or "").strip()
            if text:
                if chat_id and getattr(interaction, "id", None):
                    LAST_INTERACTION[chat_id] = interaction.id
                return text
        except Exception as e2:
            print(f"[AI FAST FAIL] {model_name}: {str(e2)[:160]}", flush=True)
            continue

    # Last-resort fallback: Khali error na badle live F&O ban + technical snapshot mokle
    return f"📊 Live Technical Snapshot (AI quota haal full che):\n\n{ban_alert}\n\n{tech_data}"
