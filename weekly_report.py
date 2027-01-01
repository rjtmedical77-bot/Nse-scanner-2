import os
import json
import requests
from datetime import datetime, timezone, timedelta

TG_TOKEN = (os.getenv("TG_TOKEN") or os.getenv("TELEGRAM_TOKEN") or "").strip()
CHAT_ID = (os.getenv("FOCUS_CHAT_ID") or os.getenv("TG_CHAT_ID") or "").strip()
IST = timezone(timedelta(hours=5, minutes=30))

FOCUS_STATE_FILE = "focus_desk.json"
OPTIONS_STATE_FILE = "options_king_state.json"
POSITIONS_FILE = "positions.json"


def _load(path):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def main():
    f_state = _load(FOCUS_STATE_FILE)
    o_state = _load(OPTIONS_STATE_FILE)
    pos_state = _load(POSITIONS_FILE)

    stats = f_state.get("stats", {"wins": 0, "losses": 0, "total_exits": 0})
    wins = int(stats.get("wins", 0))
    losses = int(stats.get("losses", 0))
    total = int(stats.get("total_exits", wins + losses))
    win_rate = (wins / total * 100.0) if total > 0 else 0.0

    open_main = sum(1 for k, v in pos_state.items() if not k.startswith("_meta") and isinstance(v, dict) and v.get("side") in ("BUY", "SELL"))
    open_opt = sum(1 for v in o_state.get("positions", {}).values() if isinstance(v, dict) and v.get("status") == "OPEN")
    opt_today = int(o_state.get("daily_count", 0))

    now_str = datetime.now(IST).strftime("%d %b %Y • %I:%M %p IST")
    msg = (
        f"<blockquote>"
        f"📊 <b>WEEKLY PERFORMANCE SUMMARY</b>\n"
        f"🗓️ {now_str}\n\n"
        f"🎯 <b>Focus Desk Stats:</b>\n"
        f"• Total Closed: <b>{total}</b>\n"
        f"• Wins: <b>{wins}</b> | Losses: <b>{losses}</b>\n"
        f"• Win Rate: <b>{win_rate:.1f}%</b>\n\n"
        f"📌 <b>Live Open Positions:</b>\n"
        f"• Main Bot (NSE/BSE/MCX/Global): <b>{open_main}</b>\n"
        f"• Options King: <b>{open_opt}</b> (Signals Today: <b>{opt_today}</b>)\n\n"
        f"<i>Keep risking max 1% per trade (0.5% when VIX ≥ 18).</i>"
        f"</blockquote>"
    )

    if TG_TOKEN and CHAT_ID:
        try:
            requests.post(
                f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                json={"chat_id": CHAT_ID, "text": msg, "parse_mode": "HTML", "disable_web_page_preview": True},
                timeout=15,
            )
        except Exception as e:
            print(f"[WEEKLY REPORT ERR] {e}", flush=True)
    else:
        print(msg, flush=True)


if __name__ == "__main__":
    main()
