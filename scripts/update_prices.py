import json
import re
import urllib.request
from pathlib import Path
from datetime import datetime, timezone, timedelta

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = REPO_ROOT / "data" / "registry.json"
PRICES_PATH = REPO_ROOT / "data" / "prices.json"

def is_tw_ticker(ticker: str) -> bool:
    return bool(re.fullmatch(r"\d{4,6}[A-Za-z]?", ticker.strip()))

def fetch_yahoo_chart(yahoo_symbol: str, is_tw: bool = False) -> dict | None:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_symbol}?range=5d&interval=1d"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        res = data["chart"]["result"][0]
        meta = res["meta"]
        timestamps = res.get("timestamp", [])
        closes = res["indicators"]["quote"][0].get("close", [])
        # Filter valid close pairs
        valid = [(ts, c) for ts, c in zip(timestamps, closes) if c is not None]
        if not valid:
            return None
        last_ts, last_close = valid[-1]
        prev_close = valid[-2][1] if len(valid) >= 2 else meta.get("chartPreviousClose")
        change_pct = round((last_close / prev_close - 1) * 100, 2) if prev_close else 0.0
        # Trading date: Taiwan (UTC+8) for TW tickers, US Eastern (UTC-5) for US tickers
        tz = timezone(timedelta(hours=8)) if is_tw else timezone(timedelta(hours=-5))
        dt_local = datetime.fromtimestamp(last_ts, tz=tz)
        return {
            "price": round(float(last_close), 2),
            "date": dt_local.strftime("%Y-%m-%d"),
            "change_pct": change_pct,
        }
    except Exception as e:
        print(f"[WARN] Failed to fetch {yahoo_symbol}: {e}")
        return None

def fetch_ticker_price(ticker: str) -> dict | None:
    if is_tw_ticker(ticker):
        for suffix in (".TW", ".TWO"):
            info = fetch_yahoo_chart(f"{ticker}{suffix}", is_tw=True)
            if info:
                return info
        return None
    yahoo_ticker = ticker.replace(".", "-")
    return fetch_yahoo_chart(yahoo_ticker, is_tw=False)

def main():
    if not REGISTRY_PATH.exists():
        print("No registry.json found.")
        return
    registry = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    tickers = [r["ticker"] for r in registry if r.get("ticker")]

    existing = {}
    if PRICES_PATH.exists():
        try:
            existing = json.loads(PRICES_PATH.read_text(encoding="utf-8")).get("prices", {})
        except Exception:
            existing = {}

    prices = dict(existing)
    for t in tickers:
        info = fetch_ticker_price(t)
        if info:
            prices[t] = info
            sym = "NT$" if is_tw_ticker(t) else "$"
            print(f"[OK] {t}: {sym}{info['price']} ({info['change_pct']:+.2f}%) on {info['date']}")
        else:
            print(f"[SKIP] {t}: keeping previous value if any")

    tw_now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    out = {
        "updated_at": tw_now,
        "prices": prices,
    }
    PRICES_PATH.parent.mkdir(parents=True, exist_ok=True)
    PRICES_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {PRICES_PATH}")

if __name__ == "__main__":
    main()
