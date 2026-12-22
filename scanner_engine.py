import time
from datetime import datetime, timedelta, timezone
import pandas as pd
from contract_resolver import smart_resolve_query

IST = timezone(timedelta(hours=5, minutes=30))

def fetch_candles_for_query(smart, user_query: str, interval: str = "FIFTEEN_MINUTE", days: int = 7):
    """
    Resolves exact contract (MCX DEC/JAN/FEB/MAR, NFO FUT, or NSE/BSE EQ)
    and fetches live candles from Angel One SmartAPI with AB1021 retry safety.
    Returns (contract_dict, dataframe)
    """
    contract = smart_resolve_query(user_query)
    if not contract or not smart:
        return contract, None

    now_ist = datetime.now(IST).replace(tzinfo=None)
    from_dt = (now_ist - timedelta(days=days)).strftime("%Y-%m-%d %H:%M")
    to_dt = now_ist.strftime("%Y-%m-%d %H:%M")

    params = {
        "exchange": contract["exchange"],
        "symboltoken": contract["token"],
        "interval": interval,
        "fromdate": from_dt,
        "todate": to_dt,
    }
    for attempt in range(3):
        try:
            time.sleep(0.5)
            res = smart.getCandleData(params)
            if isinstance(res, dict) and not res.get("status"):
                msg = str(res.get("message", "")).lower()
                if "rate" in msg or "many" in msg or "ab1021" in msg:
                    time.sleep(1.5 * (attempt + 1))
                    continue
            rows = res.get("data") if isinstance(res, dict) else None
            if not rows:
                return contract, None
            df = pd.DataFrame(rows, columns=["DateTime", "Open", "High", "Low", "Close", "Volume"])
            for col in ["Open", "High", "Low", "Close", "Volume"]:
                df[col] = pd.to_numeric(df[col], errors="coerce")
            return contract, df.dropna()
        except Exception as e:
            print(f"[QUERY CANDLE RETRY {attempt + 1}] {contract.get('label')}: {e}", flush=True)
            time.sleep(1.5 * (attempt + 1))
    return contract, None
