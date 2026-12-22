import os
import time
import requests
from google import genai

GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
client = genai.Client(api_key=GEMINI_KEY) if GEMINI_KEY else None

# Stateful conversation memory (chat_id -> last interaction_id)
LAST_INTERACTION = {}

# Live NSE F&O Ban List cache (refreshes every 6 hours)
_BAN_CACHE = {"ts": 0.0, "list": []}
NSE_BAN_URL = "https://nsearchives.nseindia.com/content/fo/fo_secban.csv"


def get_nse_fo_ban_list() -> list[str]:
    """Fetch official live NSE F&O Ban List (MWPL > 95%) directly from NSE archives."""
    now = time.time()
    if _BAN_CACHE["list"] and (now - _BAN_CACHE["ts"]) < 21600:
        return _BAN_CACHE["list"]

    banned = []
    try:
        r = requests.get(
            NSE_BAN_URL,
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=6,
        )
        if r.status_code == 200:
            lines = [ln.strip() for ln in r.text.splitlines() if ln.strip()]
            for ln in lines[1:]:
                parts = ln.split(",")
                if len(parts) >= 2:
                    banned.append(parts[1].strip().upper())
            if banned:
                _BAN_CACHE["list"] = banned
                _BAN_CACHE["ts"] = now
    except Exception as e:
        print(f"NSE F&O Ban fetch error: {e}")
    return banned or _BAN_CACHE["list"]


def _choose_model(query: str) -> str:
    """Use gemini-helium for deep/complex queries, gemini-3.5-flash-lite for quick checks."""
    q = query.lower()
    deep_kw = (
        "compare", "portfolio", "fundamental", "long term", "longterm",
        "hold", "result", "news", "why", "kem", "kyun", "analysis",
        "research", "best", "option", "strategy", "future", "forecast"
    )
    if len(query.split()) >= 5 or any(k in q for k in deep_kw):
        return "gemini-helium"
    return "gemini-3.5-flash-lite"


def _build_system_prompt() -> str:
    return (
        "You are an Ultra-Pro Indian Stock Market (NSE/BSE/MCX/F&O) & Global Crypto AI Research Analyst.\n"
        "STRICT RULES:\n"
        "1. Language Match: Reply in the EXACT same language and script as the user "
        "(Gujarati script, Roman Gujarati, Hinglish, Hindi, or English). Never mix scripts.\n"
        "2. Mandatory Risk Checks (verify with Google Search when needed):\n"
        "   - NSE F&O Ban List (use the injected Official Ban List first!)\n"
        "   - SEBI ASM / GSM / T2T (BE series) surveillance status\n"
        "   - Price band / circuit trap warning (if move is extreme)\n"
        "   - Upcoming Quarterly Results, Dividend, Split, Bonus, or major event blackout (within 3 days)\n"
        "3. Combine Live Technical Data (EMA 21/50/200, Supertrend, RSI, Volume Spike, 52W High/Low, SL, T1-T5) "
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
    built-in Google Search grounding, live NSE F&O ban injection, and multi-turn memory.
    """
    if not client:
        return "⚠️ GEMINI_API_KEY Render Environment Variables ma set nathi."

    ban_list = get_nse_fo_ban_list()
    ban_str = ", ".join(ban_list) if ban_list else "Unavailable"

    q_upper = user_query.upper()
    matched_bans = [s for s in ban_list if s in q_upper]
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

    primary_model = _choose_model(user_query)
    fallback_model = "gemini-3.5-flash-lite" if primary_model != "gemini-3.5-flash-lite" else "gemini-helium"
    prev_id = LAST_INTERACTION.get(chat_id) if chat_id else None

    for model_name in (primary_model, fallback_model):
        try:
            kwargs = {
                "model": model_name,
                "system_instruction": _build_system_prompt(),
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

            if interaction and interaction.output_text:
                if chat_id and getattr(interaction, "id", None):
                    LAST_INTERACTION[chat_id] = interaction.id
                return interaction.output_text.strip()
        except Exception as e:
            print(f"AI Brain ({model_name}) error: {e}")
            prev_id = None

    return "⚠️ AI server busy chhe, thodi var pachhi fari try karo."
