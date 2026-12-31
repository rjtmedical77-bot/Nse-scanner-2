import os
import json
import time
import re
import requests
from datetime import datetime, timedelta

SCRIP_URLS = [
    "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json",
    "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json",
]
CACHE_FILE = "/tmp/angel_scrip_master.json"
CACHE_TTL_SEC = 6 * 3600  # 6 hours cache

MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]

MCX_ALIASES = {
    "GOLD": "GOLD",
    "GOLDM": "GOLDM",
    "SILVER": "SILVER",
    "SILVERM": "SILVERM",
    "COPPER": "COPPER",
    "CRUDE": "CRUDEOIL",
    "CRUDEOIL": "CRUDEOIL",
    "NATGAS": "NATURALGAS",
    "NATURALGAS": "NATURALGAS",
    "ZINC": "ZINC",
    "LEAD": "LEAD",
    "ALUMINIUM": "ALUMINIUM",
}

BFO_INDICES = {"SENSEX", "BANKEX"}


def _parse_expiry(exp_str: str):
    if not exp_str:
        return None
    for fmt in ("%d%b%Y", "%d-%b-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(exp_str.strip().upper(), fmt).date()
        except Exception:
            continue
    return None


def load_scrip_master(force: bool = False):
    if not force and os.path.exists(CACHE_FILE):
        age = time.time() - os.path.getmtime(CACHE_FILE)
        if age < CACHE_TTL_SEC:
            try:
                with open(CACHE_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass

    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept-Encoding": "gzip, deflate",
        "Connection": "keep-alive",
    }
    tmp_file = f"{CACHE_FILE}.tmp"
    for url in SCRIP_URLS:
        for attempt in range(3):
            try:
                with requests.get(url, headers=headers, stream=True, timeout=(10, 60)) as r:
                    r.raise_for_status()
                    chunks = []
                    for chunk in r.iter_content(chunk_size=1024 * 256):
                        if chunk:
                            chunks.append(chunk)
                    raw = b"".join(chunks).decode("utf-8")
                    data = json.loads(raw)
                    if isinstance(data, list) and len(data) > 1000:
                        with open(tmp_file, "w", encoding="utf-8") as f:
                            json.dump(data, f)
                        os.replace(tmp_file, CACHE_FILE)
                        return data
            except Exception:
                if os.path.exists(tmp_file):
                    try:
                        os.remove(tmp_file)
                    except Exception:
                        pass
                time.sleep(1.5 * (attempt + 1))

    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return []


def resolve_mcx_contract(commodity: str, month_hint: str = None, rollover_days: int = 5):
    base = MCX_ALIASES.get(commodity.upper().strip(), commodity.upper().strip())
    rows = load_scrip_master()
    today = datetime.now().date()
    cutoff = today + timedelta(days=rollover_days)

    candidates = []
    for r in rows:
        if r.get("exch_seg") != "MCX":
            continue
        if r.get("name", "").upper() != base:
            continue
        if r.get("instrumenttype", "").upper() not in ("FUTCOM", "FUTIDX", ""):
            continue
        exp_dt = _parse_expiry(r.get("expiry", ""))
        if not exp_dt or exp_dt < today:
            continue
        candidates.append((exp_dt, r))

    candidates.sort(key=lambda x: x[0])
    if not candidates:
        return None

    chosen = None
    if month_hint:
        mh = month_hint.upper()[:3]
        for exp_dt, r in candidates:
            if mh in r.get("expiry", "").upper() or mh in r.get("symbol", "").upper():
                chosen = (exp_dt, r)
                break

    if not chosen:
        for exp_dt, r in candidates:
            if exp_dt > cutoff:
                chosen = (exp_dt, r)
                break
        if not chosen:
            chosen = candidates[-1]

    exp_dt, r = chosen
    exp_tag = exp_dt.strftime("%d%b").upper()
    return {
        "exchange": "MCX",
        "symbol": r["symbol"],
        "token": str(r["token"]),
        "expiry": r.get("expiry", ""),
        "lotsize": r.get("lotsize", "1"),
        "label": f"{base} {exp_tag} FUT",
    }


def resolve_nfo_future(symbol_name: str, month_hint: str = None, rollover_days: int = 4):
    base = symbol_name.upper().strip()
    target_exch = "BFO" if base in BFO_INDICES else "NFO"
    rows = load_scrip_master()
    today = datetime.now().date()
    cutoff = today + timedelta(days=rollover_days)

    candidates = []
    for r in rows:
        if r.get("exch_seg") != target_exch:
            continue
        if r.get("name", "").upper() != base:
            continue
        if r.get("instrumenttype", "").upper() not in ("FUTIDX", "FUTSTK"):
            continue
        exp_dt = _parse_expiry(r.get("expiry", ""))
        if not exp_dt or exp_dt < today:
            continue
        candidates.append((exp_dt, r))

    candidates.sort(key=lambda x: x[0])
    if not candidates:
        return None

    chosen = None
    if month_hint:
        mh = month_hint.upper()[:3]
        for exp_dt, r in candidates:
            if mh in r.get("expiry", "").upper() or mh in r.get("symbol", "").upper():
                chosen = (exp_dt, r)
                break

    if not chosen:
        for exp_dt, r in candidates:
            if exp_dt > cutoff:
                chosen = (exp_dt, r)
                break
        if not chosen:
            chosen = candidates[-1]

    exp_dt, r = chosen
    mon_tag = exp_dt.strftime("%b").upper()
    return {
        "exchange": target_exch,
        "symbol": r["symbol"],
        "token": str(r["token"]),
        "expiry": r.get("expiry", ""),
        "lotsize": r.get("lotsize", "1"),
        "label": f"{base} {mon_tag} FUT",
    }


def resolve_equity(symbol_name: str, prefer_bse: bool = False):
    base = symbol_name.upper().strip().replace("-EQ", "")
    rows = load_scrip_master()
    target_exch = "BSE" if prefer_bse else "NSE"

    for r in rows:
        if r.get("exch_seg") == target_exch:
            sym = r.get("symbol", "").upper()
            if sym == f"{base}-EQ" or (target_exch == "BSE" and r.get("name", "").upper() == base):
                return {
                    "exchange": target_exch,
                    "symbol": r["symbol"],
                    "token": str(r["token"]),
                    "label": f"[{target_exch}] {base}",
                }
    return None


def smart_resolve_query(user_text: str):
    txt = user_text.upper()
    month_hint = None
    for m in MONTHS:
        if re.search(rf"\b{m}\b", txt):
            month_hint = m
            break

    for alias, base in MCX_ALIASES.items():
        if re.search(rf"\b{alias}\b", txt):
            res = resolve_mcx_contract(base, month_hint=month_hint)
            if res:
                return res

    is_fut = bool(re.search(r"\b(FUT|FUTURE|FUTURES)\b", txt)) or (month_hint is not None)
    words = re.findall(r"[A-Z0-9&]{2,15}", txt)
    ignore = {
        "BUY", "SELL", "HOLD", "KRU", "KARU", "KE", "CLOSE", "EXIT",
        "SL", "TARGET", "FUT", "FUTURE", "FUTURES", "NSE", "BSE",
        "MCX", "INTRADAY", "LONGTERM",
    } | set(MONTHS)

    for w in words:
        if w in ignore:
            continue
        if is_fut:
            nfo = resolve_nfo_future(w, month_hint=month_hint)
            if nfo:
                return nfo
        eq = resolve_equity(w, prefer_bse=("BSE" in words))
        if eq:
            return eq
    return None
