import os
import json
from datetime import datetime, timedelta, timezone
import requests
import pandas as pd

IST = timezone(timedelta(hours=5, minutes=30))
SCRIP_MASTER_URL = "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"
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
    "SILVER": "SILVER",
    "COPPER": "COPPER",
    "ZINC": "ZINC",
    "LEAD": "LEAD",
    "ALUMINIUM": "ALUMINIUM",
}


def has_angel_creds():
    return all(os.getenv(k, "").strip() for k in (
        "ANGEL_API_KEY", "ANGEL_CLIENT_CODE", "ANGEL_PIN", "ANGEL_TOTP_SECRET"
    ))


def get_client():
    global _smart_api, _login_date
    if not has_angel_creds():
        return None

    today = datetime.now(IST).strftime("%Y-%m-%d")
    if _smart_api is not None and _login_date == today:
        return _smart_api

    try:
        from SmartApi import SmartConnect
        import pyotp

        api_key = os.getenv("ANGEL_API_KEY").strip()
        client_code = os.getenv("ANGEL_CLIENT_CODE").strip()
        pin = os.getenv("ANGEL_PIN").strip()
        totp_secret = os.getenv("ANGEL_TOTP_SECRET").strip().replace(" ", "")

        totp = pyotp.TOTP(totp_secret).now()
        obj = SmartConnect(api_key=api_key)
        data = obj.generateSession(client_code, pin, totp)
        if data and data.get("status"):
            _smart_api = obj
            _login_date = today
            return _smart_api
    except Exception as e:
        print(f"Angel One login failed: {e}")
    return None


def load_scrip_master():
    global _scrip_df
    if _scrip_df is not None and not _scrip_df.empty:
        return _scrip_df

    need_dl = True
    if os.path.exists(SCRIP_CACHE_FILE):
        mtime = datetime.fromtimestamp(os.path.getmtime(SCRIP_CACHE_FILE), tz=IST)
        if mtime.strftime("%Y-%m-%d") == datetime.now(IST).strftime("%Y-%m-%d"):
            need_dl = False

    if need_dl:
        try:
            r = requests.get(SCRIP_MASTER_URL, timeout=60)
            if r.status_code == 200:
                with open(SCRIP_CACHE_FILE, "wb") as f:
                    f.write(r.content)
        except Exception as e:
            print(f"Scrip master download error: {e}")

    if os.path.exists(SCRIP_CACHE_FILE):
        try:
            with open(SCRIP_CACHE_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
            _scrip_df = pd.DataFrame(raw)
            return _scrip_df
        except Exception as e:
            print(f"Scrip master parse error: {e}")
    return pd.DataFrame()


def find_contract(query_text):
    df = load_scrip_master()
    if df.empty:
        return None

    parts = query_text.upper().replace("-", " ").split()
    if not parts:
        return None

    opt_type = "CE" if "CE" in parts else ("PE" if "PE" in parts else None)
    nums = [p for p in parts if p.replace(".", "").isdigit()]
    strike = nums[0] if nums else None

    # 1) OPTIONS: NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY, STOCK OPTIONS, MCX OPTIONS
    if opt_type and strike:
        base = parts[0]
        if base == "BANK" and len(parts) > 1 and parts[1] == "NIFTY":
            base = "BANKNIFTY"
        base = MCX_NAME_MAP.get(base, base)
        sub = df[
            (df["exch_seg"].isin(["NFO", "MCX", "BFO"])) &
            (df["name"] == base) &
            (df["symbol"].str.endswith(opt_type, na=False)) &
            (df["symbol"].str.contains(strike, na=False))
        ].copy()
        if not sub.empty:
            sub["exp_dt"] = pd.to_datetime(sub["expiry"], format="%d%b%Y", errors="coerce")
            sub = sub[sub["exp_dt"] >= pd.Timestamp.now().normalize()].sort_values("exp_dt")
            if not sub.empty:
                row = sub.iloc[0]
                return {
                    "symbol": row["symbol"],
                    "token": str(row["token"]),
                    "exch_seg": row["exch_seg"],
                    "name": f"{row['exch_seg']} {row['symbol']}"
                }

    # 2) MCX COMMODITY FUTURES
    if "MCX" in parts or any(p in MCX_NAME_MAP for p in parts):
        base = next((MCX_NAME_MAP[p] for p in parts if p in MCX_NAME_MAP), None)
        if base:
            sub = df[
                (df["exch_seg"] == "MCX") &
                (df["name"] == base) &
                (df["instrumenttype"] == "FUTCOM")
            ].copy()
            if not sub.empty:
                sub["exp_dt"] = pd.to_datetime(sub["expiry"], format="%d%b%Y", errors="coerce")
                sub = sub[sub["exp_dt"] >= pd.Timestamp.now().normalize()].sort_values("exp_dt")
                if not sub.empty:
                    row = sub.iloc[0]
                    return {
                        "symbol": row["symbol"],
                        "token": str(row["token"]),
                        "exch_seg": "MCX",
                        "name": f"MCX {row['symbol']}"
                    }

    # 3) INDEX / STOCK FUTURES ("nifty fut", "reliance fut")
    if "FUT" in parts or "FUTURE" in parts or "FUTURES" in parts:
        base = next((p for p in parts if p not in ("FUT", "FUTURE", "FUTURES", "NSE", "NFO")), parts[0])
        sub = df[
            (df["exch_seg"] == "NFO") &
            (df["name"] == base) &
            (df["instrumenttype"].isin(["FUTIDX", "FUTSTK"]))
        ].copy()
        if not sub.empty:
            sub["exp_dt"] = pd.to_datetime(sub["expiry"], format="%d%b%Y", errors="coerce")
            sub = sub[sub["exp_dt"] >= pd.Timestamp.now().normalize()].sort_values("exp_dt")
            if not sub.empty:
                row = sub.iloc[0]
                return {
                    "symbol": row["symbol"],
                    "token": str(row["token"]),
                    "exch_seg": "NFO",
                    "name": f"FUT {row['symbol']}"
                }

    # 4) NSE CASH EQUITY
    sym = parts[0]
    eq = df[(df["exch_seg"] == "NSE") & (df["symbol"] == f"{sym}-EQ")]
    if not eq.empty:
        row = eq.iloc[0]
        return {
            "symbol": row["symbol"],
            "token": str(row["token"]),
            "exch_seg": "NSE",
            "name": f"NSE {row['symbol']}"
        }
    return None


def get_candles(exch_seg, token, interval="FIFTEEN_MINUTE", days=15):
    api = get_client()
    if api is None:
        return None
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
        if not res or not res.get("status") or not res.get("data"):
            return None
        df = pd.DataFrame(res["data"], columns=["DateTime", "Open", "High", "Low", "Close", "Volume"])
        df["DateTime"] = pd.to_datetime(df["DateTime"])
        df.set_index("DateTime", inplace=True)
        for col in ("Open", "High", "Low", "Close", "Volume"):
            df[col] = pd.to_numeric(df[col], errors="coerce")
        return df.dropna()
    except Exception as e:
        print(f"Angel getCandleData error: {e}")
        return None
