import json
import math
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = REPO_ROOT / "data" / "registry.json"
WATCHLIST_PATH = REPO_ROOT / "data" / "watchlist.json"
SIGNALS_PATH = REPO_ROOT / "data" / "signals.json"


def is_tw_ticker(ticker: str) -> bool:
    return bool(re.fullmatch(r"\d{4,6}[A-Za-z]?", (ticker or "").strip()))


def fetch_yahoo_ohlcv(yahoo_symbol: str, is_tw: bool = False) -> dict | None:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_symbol}?range=1y&interval=1d"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        results = data.get("chart", {}).get("result")
        if not results:
            return None
        res = results[0]
        meta = res.get("meta", {})
        timestamps = res.get("timestamp") or []
        quote = (res.get("indicators", {}).get("quote") or [{}])[0]
        opens = quote.get("open") or []
        highs = quote.get("high") or []
        lows = quote.get("low") or []
        closes = quote.get("close") or []
        volumes = quote.get("volume") or []

        bars = []
        tz = timezone(timedelta(hours=8)) if is_tw else timezone(timedelta(hours=-5))
        for i in range(min(len(timestamps), len(closes))):
            c = closes[i]
            if c is None:
                continue
            h = highs[i] if i < len(highs) and highs[i] is not None else c
            l = lows[i] if i < len(lows) and lows[i] is not None else c
            o = opens[i] if i < len(opens) and opens[i] is not None else c
            v = volumes[i] if i < len(volumes) and volumes[i] is not None else 0
            dt_local = datetime.fromtimestamp(timestamps[i], tz=tz)
            bars.append(
                {
                    "date": dt_local.strftime("%Y-%m-%d"),
                    "open": float(o),
                    "high": float(h),
                    "low": float(l),
                    "close": float(c),
                    "volume": int(v),
                }
            )
        if len(bars) < 35:
            return None
        return {
            "symbol": yahoo_symbol,
            "exchange": meta.get("exchangeName", ""),
            "long_name": meta.get("shortName") or meta.get("longName") or "",
            "bars": bars,
        }
    except Exception as e:
        print(f"[WARN] Failed to fetch {yahoo_symbol}: {e}")
        return None


def fetch_ticker_ohlcv(ticker: str) -> dict | None:
    if is_tw_ticker(ticker):
        for suffix in (".TW", ".TWO"):
            info = fetch_yahoo_ohlcv(f"{ticker}{suffix}", is_tw=True)
            if info:
                info["tv_symbol"] = f"{'TWSE' if suffix == '.TW' else 'TPEX'}:{ticker}"
                return info
        return None
    info = fetch_yahoo_ohlcv(ticker, is_tw=False)
    if info:
        info["tv_symbol"] = ticker
    return info


def calc_sma(values: list[float], period: int) -> list[float | None]:
    out = [None] * len(values)
    if len(values) < period:
        return out
    running = sum(values[:period])
    out[period - 1] = running / period
    for i in range(period, len(values)):
        running += values[i] - values[i - period]
        out[i] = running / period
    return out


def calc_ema(values: list[float], period: int) -> list[float | None]:
    out = [None] * len(values)
    if len(values) < period:
        return out
    k = 2.0 / (period + 1)
    ema = sum(values[:period]) / period
    out[period - 1] = ema
    for i in range(period, len(values)):
        ema = values[i] * k + ema * (1.0 - k)
        out[i] = ema
    return out


def calc_rsi(closes: list[float], period: int = 14) -> list[float | None]:
    """Wilder's RSI(14), matches TradingView's default RSI calculation."""
    n = len(closes)
    out = [None] * n
    if n <= period:
        return out
    gains = []
    losses = []
    for i in range(1, period + 1):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    out[period] = 100.0 if avg_loss == 0 else 100.0 - (100.0 / (1.0 + avg_gain / avg_loss))
    for i in range(period + 1, n):
        diff = closes[i] - closes[i - 1]
        g = max(diff, 0.0)
        l = max(-diff, 0.0)
        avg_gain = (avg_gain * (period - 1) + g) / period
        avg_loss = (avg_loss * (period - 1) + l) / period
        out[i] = 100.0 if avg_loss == 0 else 100.0 - (100.0 / (1.0 + avg_gain / avg_loss))
    return out


def calc_macd(closes: list[float], fast: int = 12, slow: int = 26, signal: int = 9):
    """Standard MACD(12, 26, 9), matches TradingView's default MACD."""
    n = len(closes)
    ema_fast = calc_ema(closes, fast)
    ema_slow = calc_ema(closes, slow)
    dif = [None] * n
    for i in range(n):
        if ema_fast[i] is not None and ema_slow[i] is not None:
            dif[i] = ema_fast[i] - ema_slow[i]

    valid_idx = [i for i, v in enumerate(dif) if v is not None]
    sig = [None] * n
    hist = [None] * n
    if len(valid_idx) >= signal:
        dif_vals = [dif[i] for i in valid_idx]
        sig_vals = calc_ema(dif_vals, signal)
        for j, orig_i in enumerate(valid_idx):
            if sig_vals[j] is not None:
                sig[orig_i] = sig_vals[j]
                hist[orig_i] = dif[orig_i] - sig_vals[j]
    return dif, sig, hist


def calc_atr(bars: list[dict], period: int = 14) -> list[float | None]:
    """Wilder's ATR(14)."""
    n = len(bars)
    out = [None] * n
    if n <= period:
        return out
    trs = [bars[0]["high"] - bars[0]["low"]]
    for i in range(1, n):
        h = bars[i]["high"]
        l = bars[i]["low"]
        pc = bars[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    atr = sum(trs[1 : period + 1]) / period
    out[period] = atr
    for i in range(period + 1, n):
        atr = (atr * (period - 1) + trs[i]) / period
        out[i] = atr
    return out


def classify_day_signal(
    idx: int,
    closes: list[float],
    ma20: list[float | None],
    ma60: list[float | None],
    rsi: list[float | None],
    hist: list[float | None],
) -> str:
    """
    Transparent daily signal rule combining MA20/MA60, RSI(14), and MACD(12,26,9):
    - BUY: Close > MA20 AND MACD Hist > 0 AND RSI >= 50 AND (Close > MA60 or MA20 rising)
    - SELL: Close < MA20 AND (MA60 is None or Close < MA60) AND MACD Hist < 0 AND RSI < 48
    - WAIT: Otherwise (consolidation, pullback test, mixed signals)
    """
    c = closes[idx]
    m20 = ma20[idx]
    m60 = ma60[idx]
    r = rsi[idx]
    h = hist[idx]
    if m20 is None or r is None or h is None:
        return "WAIT"

    m20_prev = ma20[idx - 1] if idx >= 1 and ma20[idx - 1] is not None else m20
    m20_rising = m20 >= m20_prev

    above_m20 = c > m20
    above_m60 = (c > m60) if m60 is not None else True

    if above_m20 and h > 0 and r >= 50.0 and (above_m60 or m20_rising):
        return "BUY"

    if (not above_m20) and (not above_m60) and h < 0 and r < 48.0:
        return "SELL"

    return "WAIT"


def analyze_bars(ticker: str, bars: list[dict], tv_symbol: str, meta_info: dict) -> dict | None:
    if len(bars) < 35:
        return None

    closes = [b["close"] for b in bars]
    ma20 = calc_sma(closes, 20)
    ma60 = calc_sma(closes, 60)
    rsi = calc_rsi(closes, 14)
    dif, sig, hist = calc_macd(closes, 12, 26, 9)
    atr = calc_atr(bars, 14)

    n = len(bars)
    states = [classify_day_signal(i, closes, ma20, ma60, rsi, hist) for i in range(n)]

    i = n - 1
    cur_state = states[i]
    prev_state = states[i - 1] if i >= 1 else cur_state

    # Streak count
    streak = 1
    j = i - 1
    while j >= 0 and states[j] == cur_state:
        streak += 1
        j -= 1

    # State transition label
    state_zh = {"BUY": "買進", "WAIT": "觀望", "SELL": "轉弱"}
    rank = {"SELL": 0, "WAIT": 1, "BUY": 2}
    if cur_state != prev_state:
        if rank[cur_state] > rank[prev_state]:
            change_dir = "UP"
            change_text = f"↑ 昨天是{state_zh[prev_state]}"
        else:
            change_dir = "DOWN"
            change_text = f"↓ 昨天是{state_zh[prev_state]}"
    else:
        change_dir = "NONE"
        change_text = f"維持{state_zh[cur_state]}第 {streak} 天"

    last_close = closes[i]
    prev_close = closes[i - 1] if i >= 1 else last_close
    day_chg_pct = round((last_close / prev_close - 1.0) * 100.0, 2) if prev_close else 0.0

    # 3-month return (~63 trading days)
    idx_3m = max(0, i - 63)
    base_3m = closes[idx_3m]
    ret_3m_pct = round((last_close / base_3m - 1.0) * 100.0, 1) if base_3m else 0.0

    # Dynamic ATR trailing stop (Chandelier-style)
    cur_atr = atr[i] if atr[i] is not None else last_close * 0.035
    recent_high = max(b["high"] for b in bars[max(0, i - 9) : i + 1])
    stop_from_high = recent_high - 2.2 * cur_atr
    stop_from_close = last_close - 2.0 * cur_atr
    raw_stop = min(max(stop_from_high, stop_from_close), last_close * 0.965)
    # Clamp stop distance to reasonable [-15%, -3.5%]
    stop_price = max(raw_stop, last_close * 0.85)
    stop_price = min(stop_price, last_close * 0.965)
    stop_price = round(stop_price, 2)
    stop_pct = round((stop_price / last_close - 1.0) * 100.0, 1)

    # Indicator readable summaries
    m20_val = round(ma20[i], 2) if ma20[i] is not None else None
    m60_val = round(ma60[i], 2) if ma60[i] is not None else None
    rsi_val = round(rsi[i], 1) if rsi[i] is not None else None
    hist_val = round(hist[i], 3) if hist[i] is not None else None
    hist_prev = hist[i - 1] if i >= 1 and hist[i - 1] is not None else 0.0

    # MA label
    if m20_val is not None and m60_val is not None:
        if last_close > m20_val and m20_val > m60_val:
            ma_label = "多頭排列"
            ma_tone = "green"
        elif last_close > m20_val and last_close <= m60_val:
            ma_label = "站上月線・季線下"
            ma_tone = "blue"
        elif last_close > m20_val:
            ma_label = "站上月季線"
            ma_tone = "green"
        elif last_close < m20_val and last_close > m60_val:
            ma_label = "跌破月線・守季線"
            ma_tone = "amber"
        else:
            ma_label = "月季線下偏空"
            ma_tone = "red"
    elif m20_val is not None:
        ma_label = "站上月線" if last_close > m20_val else "跌破月線"
        ma_tone = "green" if last_close > m20_val else "red"
    else:
        ma_label = "資料不足"
        ma_tone = "muted"

    # RSI label
    if rsi_val is None:
        rsi_label = "—"
        rsi_tone = "muted"
    elif rsi_val >= 75:
        rsi_label = f"{rsi_val:.0f} 過熱"
        rsi_tone = "amber"
    elif rsi_val >= 55:
        rsi_label = f"{rsi_val:.0f} 偏強"
        rsi_tone = "green"
    elif rsi_val >= 45:
        rsi_label = f"{rsi_val:.0f} 中性"
        rsi_tone = "blue"
    elif rsi_val >= 30:
        rsi_label = f"{rsi_val:.0f} 偏弱"
        rsi_tone = "amber"
    else:
        rsi_label = f"{rsi_val:.0f} 超賣"
        rsi_tone = "red"

    # MACD label
    if hist_val is None:
        macd_label = "—"
        macd_tone = "muted"
    elif hist_val > 0 and hist_prev <= 0:
        macd_label = "剛黃金交叉"
        macd_tone = "green"
    elif hist_val < 0 and hist_prev >= 0:
        macd_label = "剛死亡交叉"
        macd_tone = "red"
    elif hist_val > 0 and hist_val >= hist_prev:
        macd_label = "多頭擴大"
        macd_tone = "green"
    elif hist_val > 0:
        macd_label = "多頭收斂"
        macd_tone = "blue"
    elif hist_val < 0 and hist_val > hist_prev:
        macd_label = "空頭收斂"
        macd_tone = "amber"
    else:
        macd_label = "空頭擴大"
        macd_tone = "red"

    # Plain-Chinese summary comment
    if cur_state == "BUY":
        if change_dir == "UP":
            summary = "剛轉強站回多頭節奏，可觀察進場；跌破停損價離場。"
        elif rsi_val is not None and rsi_val >= 75:
            summary = "多頭強勢但 RSI 短線過熱，不宜追高，守停損續抱。"
        else:
            summary = "均線與 MACD 維持多頭格局，沿移動停損價操作。"
    elif cur_state == "SELL":
        if change_dir == "DOWN":
            summary = "剛跌破月季線且動能轉空，先避開或嚴守停損。"
        elif rsi_val is not None and rsi_val <= 30:
            summary = "弱勢格局但 RSI 進入超賣區，留意反彈但勿急著摸底。"
        else:
            summary = "均線下彎且動能偏空，等重新站回月線再看。"
    else:
        if change_dir == "DOWN":
            summary = "剛從多頭轉為觀望，留意是否守住月線／停損價。"
        elif change_dir == "UP":
            summary = "止跌回穩轉為觀望，等待站上月線與 MACD 翻正。"
        else:
            summary = "方向尚不明朗，均線與動能未同步，先觀望等待表態。"

    return {
        "ticker": ticker,
        "name": meta_info.get("name") or "",
        "sector": meta_info.get("sector") or "",
        "has_report": bool(meta_info.get("has_report", False)),
        "is_tw": is_tw_ticker(ticker),
        "tv_symbol": tv_symbol,
        "date": bars[i]["date"],
        "close": round(last_close, 2),
        "change_pct": day_chg_pct,
        "ret_3m_pct": ret_3m_pct,
        "signal": cur_state,
        "signal_label": state_zh[cur_state],
        "prev_signal": prev_state,
        "change_dir": change_dir,
        "change_text": change_text,
        "streak": streak,
        "stop_price": stop_price,
        "stop_pct": stop_pct,
        "ma20": m20_val,
        "ma60": m60_val,
        "ma_label": ma_label,
        "ma_tone": ma_tone,
        "rsi": rsi_val,
        "rsi_label": rsi_label,
        "rsi_tone": rsi_tone,
        "macd_hist": hist_val,
        "macd_label": macd_label,
        "macd_tone": macd_tone,
        "summary": summary,
    }


def load_universe() -> list[dict]:
    items = {}
    if REGISTRY_PATH.exists():
        reg = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        for r in reg:
            tk = (r.get("ticker") or "").strip().upper()
            if not tk:
                continue
            items[tk] = {
                "ticker": tk,
                "name": r.get("company_name") or "",
                "sector": r.get("sector") or "",
                "has_report": True,
            }

    if WATCHLIST_PATH.exists():
        wl = json.loads(WATCHLIST_PATH.read_text(encoding="utf-8"))
        for entry in wl.get("tickers", []):
            if isinstance(entry, str):
                tk = entry.strip().upper()
                name, sector = "", "自選觀察"
            else:
                tk = (entry.get("ticker") or "").strip().upper()
                name = entry.get("name") or ""
                sector = entry.get("sector") or "自選觀察"
            if not tk:
                continue
            if tk not in items:
                items[tk] = {
                    "ticker": tk,
                    "name": name,
                    "sector": sector,
                    "has_report": False,
                }
    return list(items.values())


def main():
    universe = load_universe()
    if not universe:
        print("No tickers found in registry.json or watchlist.json.")
        return

    existing_map = {}
    if SIGNALS_PATH.exists():
        try:
            existing_map = json.loads(SIGNALS_PATH.read_text(encoding="utf-8")).get("signals", {})
        except Exception:
            existing_map = {}

    signals = dict(existing_map)
    ok_cnt = 0
    for idx, meta in enumerate(universe):
        tk = meta["ticker"]
        raw = fetch_ticker_ohlcv(tk)
        if raw:
            if not meta["name"] and raw.get("long_name"):
                meta["name"] = raw["long_name"]
            res = analyze_bars(tk, raw["bars"], raw["tv_symbol"], meta)
            if res:
                signals[tk] = res
                ok_cnt += 1
                mark = f" [{res['change_text']}]" if res["change_dir"] != "NONE" else ""
                print(
                    f"[OK] {tk:6s} {res['signal_label']} close={res['close']} stop={res['stop_price']} ({res['stop_pct']}%) RSI={res['rsi']} MACD={res['macd_label']}{mark}"
                )
            else:
                print(f"[SKIP] {tk}: insufficient bars")
        else:
            print(f"[SKIP] {tk}: fetch failed, keeping previous if any")
        if (idx + 1) % 10 == 0:
            time.sleep(0.3)

    # Prune tickers no longer in registry or watchlist
    valid_tks = {m["ticker"] for m in universe}
    signals = {k: v for k, v in signals.items() if k in valid_tks}

    tw_now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    counts = {"BUY": 0, "WAIT": 0, "SELL": 0, "CHANGED_UP": 0, "CHANGED_DOWN": 0}
    for s in signals.values():
        counts[s["signal"]] = counts.get(s["signal"], 0) + 1
        if s["change_dir"] == "UP":
            counts["CHANGED_UP"] += 1
        elif s["change_dir"] == "DOWN":
            counts["CHANGED_DOWN"] += 1

    out = {
        "updated_at": tw_now,
        "counts": counts,
        "rule_note": "買進＝站上 20MA ＋ MACD 多頭(柱>0) ＋ RSI≥50；轉弱＝跌破 20/60MA ＋ MACD 空頭 ＋ RSI<48；停損價採 ATR(14) 移動停損。",
        "signals": signals,
    }
    SIGNALS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SIGNALS_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {SIGNALS_PATH} ({ok_cnt}/{len(universe)} updated). Counts: {counts}")


if __name__ == "__main__":
    main()
