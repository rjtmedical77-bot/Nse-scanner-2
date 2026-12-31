import os
import re
import json
import time
from datetime import datetime, timedelta, timezone
import requests
import pandas as pd

IST = timezone(timedelta(hours=5, minutes=30))

# Dual official URLs (ek truncate thay to auto bija par switch thay)
SCRIP_MASTER_URLS = [
    "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json",
    "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json",
]
SCRIP_CACHE_FILE = "scrip_master.json"

_smart_api = None
_login_date = None
_scrip_df = None

MCX_NAME_MAP = {
    "CRUDE": "CRUDEOIL",
    "CRUDEOIL": "CRUDEOIL",
    "NATGAS": "NATURALGAS",
    "NATURALGAS": "NATURALGAS",
    "NATURAL": "NATURALGAS",
    "GOLD": "GOLD",
    "GOLDM": "GOLDM",
    "SILVER": "SILVER",
    "SILVERM": "SILVERM",
    "COPPER": "COPPER",
    "ZINC": "ZINC",
    "LEAD": "LEAD",
    "ALUMINIUM": "ALUMINIUM",
}

INDEX_MAP = {
    "BNF": "BANKNIFTY",
    "BANKNIFTY": "BANKNIFTY",
    "NIFTY": "NIFTY",
    "FINNIFTY": "FINNIFTY",
    "MIDCPNIFTY": "MIDCPNIFTY",
    "SENSEX": "SENSEX",
    "BANKEX": "BANKEX",
}


def _get_client_code() -> str:
    return (os.getenv("ANGEL_CLIENT_CODE") or os.getenv("ANGEL_CLIENT_ID") or "").strip()


def _get_pin() -> str:
    return (os.getenv("ANGEL_PIN") or os.getenv("ANGEL_PASSWORD") or "").strip()


def has_angel_creds() -> bool:
    return bool(
        os.getenv("ANGEL_API_KEY", "").strip()
        and _get_client_code()
        and _get_pin()
        and os.getenv("ANGEL_TOTP_SECRET", "").strip()
    )


def get_client(force_relogin: bool = False):
    global _smart_api, _login_date
    if not has_angel_creds():
        return None

    today = datetime.now(IST).strftime("%Y-%m-%d")
    if not force_relogin and _smart_api is not None and _login_date == today:
        return _smart_api

    try:
        from SmartApi import SmartConnect
        import pyotp

        api_key = os.getenv("ANGEL_API_KEY").strip()
        client_code = _get_client_code()
        pin = _get_pin()
        totp_secret = os.getenv("ANGEL_TOTP_SECRET").strip().replace(" ", "")

        totp = pyotp.TOTP(totp_secret).now()
        obj = SmartConnect(api_key=api_key)
        data = obj.generateSession(client_code, pin, totp)
        if data and data.get("status"):
            _smart_api = obj
            _login_date = today
            print("[ANGEL] Login success", flush=True)
            return _smart_api
        print(f"[ANGEL] Login failed response: {data}", flush=True)
    except Exception as e:
        print(f"[ANGEL] Login error: {e}", flush=True)
    return None


def load_scrip_master() -> pd.DataFrame:
    global _scrip_df
    if _scrip_df is not None and not _scrip_df.empty:
        return _scrip_df

    need_dl = True
    if os.path.exists(SCRIP_CACHE_FILE):
        mtime = datetime.fromtimestamp(os.path.getmtime(SCRIP_CACHE_FILE), tz=IST)
        if mtime.strftime("%Y-%m-%d") == datetime.now(IST).strftime("%Y-%m-%d"):
            need_dl = False

    if need_dl:
        tmp_file = f"{SCRIP_CACHE_FILE}.tmp"
        headers = {"User-Agent": "Mozilla/5.0"}
        for url in SCRIP_MASTER_URLS:
            try:
                print(f"[ANGEL] Downloading scrip master from {url}", flush=True)
                with requests.get(url, headers=headers, stream=True, timeout=90) as r:
                    if r.status_code == 200:
                        with open(tmp_file, "wb") as f:
                            for chunk in r.iter_content(chunk_size=1024 * 256):
                                if chunk:
                                    f.write(chunk)
                        with open(tmp_file, "r", encoding="utf-8") as f:
                            raw = json.load(f)
                        os.replace(tmp_file, SCRIP_CACHE_FILE)
                        _scrip_df = pd.DataFrame(raw)
                        print(f"[ANGEL] Scrip master loaded ({len(_scrip_df)} rows)", flush=True)
                        return _scrip_df
            except Exception as e:
                print(f"[ANGEL] Scrip master error ({url}): {e}", flush=True)
                if os.path.exists(tmp_file):
                    os.remove(tmp_file)

    if os.path.exists(SCRIP_CACHE_FILE):
        try:
            with open(SCRIP_CACHE_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
            _scrip_df = pd.DataFrame(raw)
            return _scrip_df
        except Exception as e:
            print(f"[ANGEL] Scrip master parse error: {e}", flush=True)
    return pd.DataFrame()


def _clean_tokens(query_text: str) -> list[str]:
    cleaned = re.sub(r"[^A-Za-z0-9. ]+", " ", query_text.upper())
    return [p for p in cleaned.split() if p]


def _pick_nearest_expiry(sub: pd.DataFrame) -> pd.Series | None:
    if sub.empty:
        return None
    sub = sub.copy()
    sub["exp_dt"] = pd.to_datetime(sub["expiry"], format="%d%b%Y", errors="coerce")
    today_norm = pd.Timestamp.now(tz=IST).tz_localize(None).normalize()
    sub = sub[sub["exp_dt"] >= today_norm].sort_values("exp_dt")
    return sub.iloc[0] if not sub.empty else None


def find_contract(query_text: str):
    df = load_scrip_master()
    if df.empty:
        return None

    parts = _clean_tokens(query_text)
    if not parts:
        return None

    opt_type = "CE" if "CE" in parts else ("PE" if "PE" in parts else None)
    nums = [p for p in parts if p.replace(".", "").isdigit()]
    strike = nums[0] if nums else None

    # 1) OPTIONS: NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY, SENSEX, STOCK OPTIONS, MCX OPTIONS
    if opt_type and strike:
        base = parts[0]
        if base == "BANK" and len(parts) > 1 and parts[1] == "NIFTY":
            base = "BANKNIFTY"
        base = INDEX_MAP.get(base, MCX_NAME_MAP.get(base, base))
        strike_pat = rf"{re.escape(strike)}{opt_type}$"
        sub = df[
            (df["exch_seg"].isin(["NFO", "MCX", "BFO"]))
            & (df["name"] == base)
            & (df["symbol"].str.contains(strike_pat, regex=True, na=False))
        ]
        row = _pick_nearest_expiry(sub)
        if row is not None:
            return {
                "symbol": row["symbol"],
                "token": str(row["token"]),
                "exch_seg": row["exch_seg"],
                "name": f"{row['exch_seg']} {row['symbol']}",
            }

    # 2) MCX COMMODITY FUTURES
    if "MCX" in parts or any(p in MCX_NAME_MAP for p in parts):
        base = next((MCX_NAME_MAP[p] for p in parts if p in MCX_NAME_MAP), None)
        if base:
            sub = df[
                (df["exch_seg"] == "MCX")
                & (df["name"] == base)
                & (df["instrumenttype"] == "FUTCOM")
            ]
            row = _pick_nearest_expiry(sub)
            if row is not None:
                return {
                    "symbol": row["symbol"],
                    "token": str(row["token"]),
                    "exch_seg": "MCX",
                    "name": f"MCX {row['symbol']}",
                }

    # 3) INDEX / STOCK FUTURES ("nifty fut", "sensex fut", "reliance fut")
    if any(k in parts for k in ("FUT", "FUTURE", "FUTURES")):
        skip = {
            "FUT", "FUTURE", "FUTURES", "NSE", "NFO", "BFO",
            "JAN", "FEB", "MAR", "APR", "MAY", "JUN",
            "JUL", "AUG", "SEP", "OCT", "NOV", "DEC",
            "HOLD", "CLOSE", "KE", "KRU",
        }
        base = next((p for p in parts if p not in skip), parts[0])
        base = INDEX_MAP.get(base, base)
        target_exch = "BFO" if base in ("SENSEX", "BANKEX") else "NFO"
        sub = df[
            (df["exch_seg"] == target_exch)
            & (df["name"] == base)
            & (df["instrumenttype"].isin(["FUTIDX", "FUTSTK"]))
        ]
        row = _pick_nearest_expiry(sub)
        if row is not None:
            return {
                "symbol": row["symbol"],
                "token": str(row["token"]),
                "exch_seg": target_exch,
                "name": f"FUT {row['symbol']}",
            }

    # 4) NSE CASH EQUITY
    sym = INDEX_MAP.get(parts[0], parts[0])
    eq = df[(df["exch_seg"] == "NSE") & (df["symbol"] == f"{sym}-EQ")]
    if not eq.empty:
        row = eq.iloc[0]
        return {
            "symbol": row["symbol"],
            "token": str(row["token"]),
            "exch_seg": "NSE",
            "name": f"NSE {row['symbol']}",
        }
    return None


def get_ltp(exch_seg: str, symbol: str, token: str) -> float | None:
    """Live LTP helper via Angel One ltpData."""
    api = get_client()
    if api is None:
        return None
    try:
        res = api.ltpData(exch_seg, symbol, str(token))
        if res and res.get("status") and res.get("data"):
            return float(res["data"]["ltp"])
    except Exception as e:
        print(f"[ANGEL] LTP error: {e}", flush=True)
    return None


def get_candles(exch_seg: str, token: str, interval: str = "FIFTEEN_MINUTE", days: int = 15):
    api = get_client()
    if api is None:
        return None
    for attempt in range(3):
        try:
            now = datetime.now(IST)
            frm = now - timedelta(days=days)
            params = {
                "exchange": exch_seg,
                "symboltoken": str(token),
                "interval": interval,
                "fromdate": frm.strftime("%Y-%m-%d %H:%M"),
                "todate": now.strftime("%Y-%m-%d %H:%M"),
            }
            res = api.getCandleData(params)
            if isinstance(res, dict) and not res.get("status"):
                msg = str(res.get("message", "")).lower()
                if any(k in msg for k in ("rate", "many", "ab1021", "access denied")):
                    time.sleep(2.5 * (attempt + 1))
                    continue
                if attempt == 0:
                    api = get_client(force_relogin=True)
                    if api is None:
                        return None
                    continue
                return None
            if not res or not res.get("data"):
                return None
            df = pd.DataFrame(res["data"], columns=["DateTime", "Open", "High", "Low", "Close", "Volume"])
            df["DateTime"] = pd.to_datetime(df["DateTime"])
            df.set_index("DateTime", inplace=True)
            for col in ("Open", "High", "Low", "Close", "Volume"):
                df[col] = pd.to_numeric(df[col], errors="coerce")
            return df.dropna()
        except Exception as e:
            print(f"[ANGEL] getCandleData error (try {attempt + 1}): {e}", flush=True)
            if attempt == 0:
                api = get_client(force_relogin=True)
                if api is None:
                    return None
            else:
                time.sleep(1.5 * (attempt + 1))
    return None
