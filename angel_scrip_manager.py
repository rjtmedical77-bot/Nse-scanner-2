import time
from datetime import datetime
import pandas as pd
import requests

SCRIP_MASTER_URL = "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"

_cached_df = None
_cached_at = 0


def load_scrip_master(force_refresh: bool = False) -> pd.DataFrame:
    global _cached_df, _cached_at
    if _cached_df is not None and (not force_refresh) and (time.time() - _cached_at < 43200):
        return _cached_df

    resp = requests.get(SCRIP_MASTER_URL, timeout=60)
    resp.raise_for_status()
    df = pd.DataFrame(resp.json())
    df["expiry_dt"] = pd.to_datetime(df["expiry"], format="%d%b%Y", errors="coerce")
    _cached_df = df
    _cached_at = time.time()
    return df


def get_active_future_with_expiry(name: str, exchange: str = "NFO") -> dict | None:
    """
    Nearest active future contract auto-fetch karse:
    - NFO: NIFTY, BANKNIFTY, FINNIFTY
    - BFO: SENSEX, BANKEX
    - MCX: NATURALGAS, CRUDEOIL, COPPER, GOLD, SILVER
    """
    df = load_scrip_master()
    today = pd.Timestamp(datetime.now().date())

    fut_types = ["FUTIDX", "FUTSTK", "FUTCOM"]
    sub = df[
        (df["exch_seg"] == exchange)
        & (df["name"] == name.upper())
        & (df["instrumenttype"].isin(fut_types))
        & (df["expiry_dt"] >= today)
    ].sort_values("expiry_dt")

    if sub.empty:
        return None

    row = sub.iloc[0]
    return {
        "exchange": exchange,
        "symbol": row["symbol"],
        "token": str(row["token"]),
        "name": row["name"],
        "lotsize": int(row["lotsize"] or 1),
        "expiry": row["expiry_dt"].strftime("%d %b %Y"),
        "instrumenttype": row["instrumenttype"],
        "label": f"{row['name']} {row['expiry_dt'].strftime('%d%b').upper()} FUT",
    }
