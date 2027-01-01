# -*- coding: utf-8 -*-
"""
台股與全球看板 — 靜態快照資料抓取腳本（供 GitHub Actions / 本機執行）

資料來源（皆為免費公開資料）：
  1. 證交所基本市況報導（MIS）：0050 成分股、加權指數
  2. 證交所三大法人買賣金額（BFI82U）
  3. 證交所上市公司基本資料（t187ap03_L）：發行股數（計算市值用）
  4. 證交所暫停交易名單（TWTAWU）：有股票未成交時自動查詢
  5. Yahoo 財經：海外指數、匯率、原物料、三張週 K 線
  6. 美國財政部：美國 2 年期公債利率
  7. 中國稀土行業協會：稀土參考價

產出：
  - data/twboard.json        供 tw-board.html 讀取的完整看板資料
  - data/twboard_cache.json  各來源原始快取（單次抓取失敗時保留上次成功資料）
"""

from __future__ import annotations

import concurrent.futures
import csv
import datetime as dt
import html as html_mod
import http.cookiejar
import io
import json
import math
import os
import re
import ssl
import subprocess
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

VERSION = "2026-12-27 雲端快照版"
APP_MARK = "twboard-0050"
TAIPEI = dt.timezone(dt.timedelta(hours=8))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
ADR_RATIO = 5

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
OUT_JSON = DATA_DIR / "twboard.json"
CACHE_JSON = DATA_DIR / "twboard_cache.json"
DRAM_HIST_JSON = DATA_DIR / "dram_history.json"
SPARK_JSON = DATA_DIR / "sparklines.json"

ETFS = [
    {"code": "0050", "name": "元大台灣50"},
    {"code": "0056", "name": "元大高股息"},
    {"code": "00878", "name": "國泰永續高股息"},
    {"code": "00918", "name": "大華優利高填息30"},
    {"code": "009816", "name": "凱基台灣TOP50"},
]

US_INDICES = [
    {"code": "DJI", "name": "道瓊工業 30", "label": "Dow 30", "url": "https://www.slickcharts.com/dowjones"},
    {"code": "NASDAQ100", "name": "那斯達克 100", "label": "Nasdaq 100", "url": "https://www.slickcharts.com/nasdaq100"},
]

US_SECTOR_MAP = {
    # 半導體
    "NVDA": "半導體", "AVGO": "半導體", "AMD": "半導體", "MU": "半導體", "ASML": "半導體",
    "INTC": "半導體", "TXN": "半導體", "QCOM": "半導體", "AMAT": "半導體", "LRCX": "半導體",
    "KLAC": "半導體", "ADI": "半導體", "ARM": "半導體", "MRVL": "半導體", "SNPS": "半導體",
    "CDNS": "半導體", "MPWR": "半導體", "NXPI": "半導體", "ALAB": "半導體", "TER": "半導體",
    "ON": "半導體", "MCHP": "半導體", "GFS": "半導體",
    # 軟體與雲端
    "MSFT": "軟體與雲端", "PLTR": "軟體與雲端", "CRM": "軟體與雲端", "IBM": "軟體與雲端",
    "PANW": "軟體與雲端", "CRWD": "軟體與雲端", "FTNT": "軟體與雲端", "ADBE": "軟體與雲端",
    "INTU": "軟體與雲端", "SHOP": "軟體與雲端", "DDOG": "軟體與雲端", "ADSK": "軟體與雲端",
    "WDAY": "軟體與雲端", "ADP": "軟體與雲端", "PAYX": "軟體與雲端", "APP": "軟體與雲端",
    "ANT": "軟體與雲端", "NBIS": "軟體與雲端", "MSTR": "軟體與雲端", "ROP": "軟體與雲端",
    "TRI": "軟體與雲端", "TEAM": "軟體與雲端", "ZS": "軟體與雲端", "CTSH": "軟體與雲端",
    "ANSS": "軟體與雲端",
    # 硬體與通訊
    "AAPL": "硬體與通訊", "CSCO": "硬體與通訊", "STX": "硬體與通訊", "WDC": "硬體與通訊",
    "SNDK": "硬體與通訊", "LITE": "硬體與通訊", "TMUS": "硬體與通訊", "CMCSA": "硬體與通訊",
    "VZ": "硬體與通訊",
    # 網路與媒體
    "GOOGL": "網路與媒體", "GOOG": "網路與媒體", "META": "網路與媒體", "NFLX": "網路與媒體",
    "DIS": "網路與媒體", "TTWO": "網路與媒體", "EA": "網路與媒體", "CHTR": "網路與媒體",
    "WBD": "網路與媒體", "TTD": "網路與媒體",
    # 消費與零售
    "AMZN": "消費與零售", "TSLA": "消費與零售", "WMT": "消費與零售", "COST": "消費與零售",
    "HD": "消費與零售", "MCD": "消費與零售", "PG": "消費與零售", "KO": "消費與零售",
    "PEP": "消費與零售", "NKE": "消費與零售", "PDD": "消費與零售", "MELI": "消費與零售",
    "BKNG": "消費與零售", "ABNB": "消費與零售", "SBUX": "消費與零售", "MAR": "消費與零售",
    "HLT": "消費與零售", "DASH": "消費與零售", "ORLY": "消費與零售", "ROST": "消費與零售",
    "GM": "消費與零售", "MNST": "消費與零售", "MDLZ": "消費與零售", "KMB": "消費與零售",
    "CCEP": "消費與零售", "KDP": "消費與零售", "LULU": "消費與零售", "KHC": "消費與零售",
    "DLTR": "消費與零售", "CPRT": "消費與零售",
    # 金融
    "JPM": "金融", "V": "金融", "GS": "金融", "AXP": "金融", "TRV": "金融",
    "PYPL": "金融", "COIN": "金融",
    # 醫療生技
    "UNH": "醫療生技", "JNJ": "醫療生技", "MRK": "醫療生技", "AMGN": "醫療生技",
    "GILD": "醫療生技", "ISRG": "醫療生技", "VRTX": "醫療生技", "REGN": "醫療生技",
    "MRNA": "醫療生技", "IDXX": "醫療生技", "GEHC": "醫療生技", "MDLN": "醫療生技",
    "AZN": "醫療生技", "BIIB": "醫療生技", "DXCM": "醫療生技", "ILMN": "醫療生技",
    # 工業、航太、能源與公用
    "CAT": "工業能源與公用", "HON": "工業能源與公用", "HONA": "工業能源與公用",
    "BA": "工業能源與公用", "MMM": "工業能源與公用", "SHW": "工業能源與公用",
    "CVX": "工業能源與公用", "SPCX": "工業能源與公用", "RKLB": "工業能源與公用",
    "AXON": "工業能源與公用", "LIN": "工業能源與公用", "CSX": "工業能源與公用",
    "CTAS": "工業能源與公用", "FAST": "工業能源與公用", "PCAR": "工業能源與公用",
    "FER": "工業能源與公用", "CEG": "工業能源與公用", "AEP": "工業能源與公用",
    "XEL": "工業能源與公用", "EXC": "工業能源與公用", "FANG": "工業能源與公用",
    "BKR": "工業能源與公用", "ODFL": "工業能源與公用", "GEV": "工業能源與公用",
}

IND_GROUP = {
    "24": "半導體",
    "17": "金融",
    "28": "電子零組件",
    "25": "電腦與週邊",
    "15": "航運",
    "26": "其他電子與電信",
    "27": "其他電子與電信",
    "29": "其他電子與電信",
    "30": "其他電子與電信",
    "31": "其他電子與電信",
}

LIST_DATE = "2026-12-24"
STOCK_LIST = """
2330,台積電,半導體,60.26
2454,聯發科,半導體,6.02
3711,日月光投控,半導體,1.96
2303,聯電,半導體,1.12
3443,創意,半導體,0.64
2408,南亞科,半導體,0.41
2344,華邦電,半導體,0.35
7769,鴻勁,半導體,0.16
2881,富邦金,金融,1.21
2891,中信金,金融,1.16
2882,國泰金,金融,1.06
2887,台新新光金,金融,0.88
2885,元大金,金融,0.78
2884,玉山金,金融,0.68
2886,兆豐金,金融,0.59
2883,凱基金,金融,0.53
2890,永豐金,金融,0.52
2892,第一金,金融,0.42
2880,華南金,金融,0.40
5880,合庫金,金融,0.31
2308,台達電,電子零組件,2.33
2383,台光電,電子零組件,1.10
3037,欣興,電子零組件,0.90
2327,國巨,電子零組件,0.59
3653,健策,電子零組件,0.50
2059,川湖,電子零組件,0.35
2368,金像電,電子零組件,0.25
4958,臻鼎-KY,電子零組件,0.25
8046,南電,電子零組件,0.13
2382,廣達,電腦與週邊,0.97
3017,奇鋐,電腦與週邊,0.87
2357,華碩,電腦與週邊,0.62
6669,緯穎,電腦與週邊,0.60
3231,緯創,電腦與週邊,0.56
2301,光寶科,電腦與週邊,0.49
2395,研華,電腦與週邊,0.43
2317,鴻海,其他電子與電信,3.20
2345,智邦,其他電子與電信,0.93
2412,中華電,其他電子與電信,0.75
3008,大立光,其他電子與電信,0.42
2360,致茂,其他電子與電信,0.38
3665,貿聯-KY,其他電子與電信,0.24
3045,台灣大,其他電子與電信,0.21
4904,遠傳,其他電子與電信,0.21
1303,南亞,傳產與其他,1.05
6446,藥華藥,傳產與其他,0.53
1216,統一,傳產與其他,0.44
2603,長榮,傳產與其他,0.32
1301,台塑,傳產與其他,0.28
6505,台塑化,傳產與其他,0.10
"""


def now_ts() -> float:
    return time.time()


def now_tw() -> dt.datetime:
    return dt.datetime.fromtimestamp(now_ts(), TAIPEI)


def num(v):
    try:
        f = float(str(v).replace(",", "").strip())
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def parse_list(text: str):
    out = []
    for line in text.splitlines():
        p = [x.strip() for x in line.replace("，", ",").split(",")]
        if len(p) >= 3 and p[0][:4].isdigit():
            out.append({
                "code": p[0],
                "name": p[1],
                "group": p[2],
                "weight": (num(p[3]) if len(p) > 3 else None) or 0.3,
            })
    return out


def load_list():
    stocks, date, note = parse_list(STOCK_LIST), LIST_DATE, ""
    custom = DATA_DIR / "0050名單.txt"
    if custom.exists():
        try:
            with custom.open(encoding="utf-8-sig") as f:
                first, rest = f.readline().strip(), f.read()
            dt.date.fromisoformat(first)
            other = parse_list(rest)
            if len(other) < 40:
                note = "0050名單.txt 讀到的股票太少，先用程式裡的名單"
            elif first > date:
                stocks, date = other, first
        except (ValueError, OSError):
            note = "0050名單.txt 格式不對，先用程式裡的名單"
    return stocks, date, note


def next_review(list_date: str) -> dt.date:
    d = dt.date.fromisoformat(list_date)
    y, m = d.year, d.month
    while True:
        if m in (3, 6, 9, 12):
            first = dt.date(y, m, 1)
            third_fri = first + dt.timedelta(days=(4 - first.weekday()) % 7 + 14)
            if third_fri >= d:
                return third_fri
        m += 1
        if m > 12:
            y, m = y + 1, 1


STOCKS, STOCKS_DATE, LIST_NOTE = load_list()
NEXT_REVIEW = next_review(STOCKS_DATE)


# ───────────────────────── HTTP 工具 ─────────────────────────

class FetchError(Exception):
    def __init__(self, msg: str, busy: bool = False):
        super().__init__(msg)
        self.busy = busy


def _ssl_context():
    ctx = ssl.create_default_context()
    strict = getattr(ssl, "VERIFY_X509_STRICT", 0)
    if strict:
        ctx.verify_flags &= ~strict
    return ctx


def make_opener():
    cj = http.cookiejar.CookieJar()
    return urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=_ssl_context()),
        urllib.request.HTTPCookieProcessor(cj),
    ), cj


def _windows_curl(url: str):
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "curl.exe")
    if os.name != "nt" or not os.path.exists(exe):
        return None
    p = subprocess.run(
        [exe, "-sS", "--fail", "--max-time", "25", "-A", UA, url],
        capture_output=True,
        creationflags=0x08000000,
    )
    return p.stdout if p.returncode == 0 else None


def http_get(opener, url: str, timeout: int = 20, headers: dict | None = None) -> bytes:
    req = urllib.request.Request(
        url,
        headers=dict({"User-Agent": UA, "Accept": "*/*"}, **(headers or {})),
    )
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise FetchError("對方說抓太頻繁，稍後再試", busy=True)
        if e.code in (401, 403):
            raise FetchError(f"對方網站拒絕連線（代碼 {e.code}）", busy=True)
        raise FetchError(f"對方網站出錯（代碼 {e.code}）")
    except (urllib.error.URLError, OSError) as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, ssl.SSLCertVerificationError):
            data = _windows_curl(url)
            if data is not None:
                return data
            raise FetchError("網站憑證驗證沒過，為了安全沒有抓")
        if isinstance(reason, TimeoutError) or "timed out" in str(reason):
            raise FetchError("等太久沒回應")
        raise FetchError("連不上，請稍後再試")
    except Exception:
        raise FetchError("連線中斷")


def get_json(opener, url: str, timeout: int = 20, headers: dict | None = None):
    raw = http_get(opener, url, timeout=timeout, headers=headers)
    try:
        return json.loads(raw.decode("utf-8-sig", "replace"))
    except ValueError:
        raise FetchError("回傳的內容看不懂，可能網站改版或暫時擋住")


# ───────────────────────── 資料來源狀態 ─────────────────────────

class Source:
    def __init__(self, key: str, name: str, what: str):
        self.key, self.name, self.what = key, name, what
        self.data = None
        self.ok_at = None
        self.err = None

    def load_cache(self, cached: dict | None):
        if not cached:
            return
        self.data = cached.get("data")
        self.ok_at = cached.get("ok_at")
        self.err = cached.get("err")

    def to_cache(self) -> dict:
        return {"data": self.data, "ok_at": self.ok_at, "err": self.err}

    def good(self, data):
        self.data, self.ok_at, self.err = data, now_ts(), None

    def bad(self, err):
        self.err = str(err)

    def info(self) -> dict:
        return {
            "key": self.key,
            "name": self.name,
            "what": self.what,
            "ok_at": self.ok_at,
            "err": self.err,
            "next_at": None,
            "has": self.data is not None,
        }


MIS = Source("mis", "證交所即時行情", "5 檔 ETF 成分股、加權指數與淨值折溢價")
INST = Source("inst", "證交所三大法人", "法人買賣超")
SHARES = Source("shares", "證交所公司基本資料", "上市公司產業別與發行股數")
HOLDINGS = Source("holdings", "ETF 成分股權重", "0050/0056/00878/00918/009816 每日成分股")
YAHOO = Source("yahoo", "Yahoo 財經", "海外指數、匯率、原物料、週 K")
UST = Source("ust", "美國財政部", "美國 2 年期利率")
RARE = Source("rare", "中國稀土行業協會", "稀土參考價")
URANIUM = Source("uranium", "國際鈾價", "TradingEconomics 鈾現貨價與 Cameco 月線／長約價")
DRAM = Source("dram", "DRAMeXchange 記憶體", "DRAM 與 NAND 現貨價（DDR5 / DDR4 / 伺服器 RDIMM / 512Gb TLC 晶圓）")
LME = Source("lme", "倫敦金屬（LME）", "Westmetall 公布的 LME 銅、鋁每日官方結算價與庫存")
HALT = Source("halt", "證交所暫停交易", "停牌名單，有股票沒成交時才查")
US_HOLDINGS = Source("us_holdings", "美股指數成分股", "Dow 30 與 Nasdaq 100 最新成分股與權重（Slickcharts）")
US_QUOTES = Source("us_quotes", "美股即時報價", "Dow 30 與 Nasdaq 100 成分股行情與市值（Yahoo 財經）")
SOURCES = [MIS, INST, SHARES, HOLDINGS, YAHOO, UST, RARE, URANIUM, DRAM, LME, US_HOLDINGS, US_QUOTES]

YQ: dict = {}
YDAILY: dict = {}
YHIST: dict = {}
YHIST_D: dict = {}
LAST_TRADE: dict = {}


# ───────────────────────── 證交所：個股與加權 ─────────────────────────

def first_quote(text):
    for p in str(text or "").split("_"):
        v = num(p)
        if v and v > 0:
            return v
    return None


def parse_mis_item(m: dict) -> dict:
    code = str(m.get("c") or "").strip()
    day = str(m.get("d") or "")
    price, prev = num(m.get("z")), num(m.get("y"))
    o, h, l = num(m.get("o")), num(m.get("h")), num(m.get("l"))
    vol, up, dn = num(m.get("v")), num(m.get("u")), num(m.get("w"))
    t = str(m.get("t") or "")
    if not price:
        price = None
    if not prev:
        prev = None
    status = "trade"
    if price is not None:
        LAST_TRADE[code] = [day, price, t]
    else:
        seen = LAST_TRADE.get(code)
        if seen and seen[0] == day:
            price, t = seen[1], seen[2]
        elif (vol and vol > 0) or (h and l):
            price = first_quote(m.get("b")) or first_quote(m.get("a"))
            if price is not None and h and l:
                price = min(max(price, l), h)
            status = "est" if price is not None else "none"
        else:
            status = "none"
    limit = ""
    if price is not None and status == "trade":
        if up and abs(price - up) < 1e-6:
            limit = "up"
        elif dn and abs(price - dn) < 1e-6:
            limit = "down"
    chg = pct = None
    if price is not None and prev:
        chg = price - prev
        pct = chg / prev * 100
    return {
        "code": code, "date": day, "time": t, "price": price, "prev": prev,
        "chg": chg, "pct": pct, "open": o, "high": h, "low": l,
        "vol": vol, "limit": limit, "status": status,
    }


def fetch_holdings():
    """從 MoneyDJ 抓取 5 檔 ETF 最新成分股與持股權重（失敗時沿用舊快取）。"""
    opener, _ = make_opener()
    prev = dict(HOLDINGS.data or {})
    out = dict(prev)
    ok = 0
    for e in ETFS:
        code = e["code"]
        try:
            url = f"https://www.moneydj.com/ETF/X/Basic/Basic0007B.xdjhtm?etfid={code}.TW"
            html = http_get(opener, url, timeout=20).decode("utf-8", "replace")
            dm = re.search(r"資料日期[：:\s]*(\d{4}/\d{2}/\d{2})", html)
            ldate = dm.group(1).replace("/", "-") if dm else now_tw().date().isoformat()
            items = []
            seen = set()
            for tr in re.findall(r"<tr[^>]*>.*?</tr>", html, re.S):
                m = re.search(r">\s*([^<>()]+?)\((\d{4,6})\.TW\)\s*<", tr)
                if not m:
                    continue
                sc = m.group(2).strip()
                if sc in seen:
                    continue
                tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
                nums = [re.sub(r"<[^>]*>", "", x).strip().replace(",", "") for x in tds]
                w = None
                for x in nums[1:]:
                    v = num(x)
                    if v is not None and 0 < v <= 100:
                        w = v
                        break
                if w is not None:
                    seen.add(sc)
                    items.append({"code": sc, "name": m.group(1).strip(), "weight": w})
            if len(items) >= 15:
                old_rec = prev.get(code) or {}
                old_items = old_rec.get("items") or []
                changes = list(old_rec.get("changes") or [])
                if old_items:
                    old_map = {x["code"]: x["name"] for x in old_items}
                    new_map = {x["code"]: x["name"] for x in items}
                    added = [{"code": c, "name": new_map[c]} for c in sorted(set(new_map) - set(old_map))]
                    removed = [{"code": c, "name": old_map[c]} for c in sorted(set(old_map) - set(new_map))]
                    if added or removed:
                        if changes and changes[0].get("date") == ldate:
                            ex_a = {x["code"]: x["name"] for x in changes[0].get("added") or []}
                            ex_r = {x["code"]: x["name"] for x in changes[0].get("removed") or []}
                            for x in added:
                                ex_a[x["code"]] = x["name"]
                            for x in removed:
                                ex_r[x["code"]] = x["name"]
                            changes[0] = {
                                "date": ldate,
                                "added": [{"code": c, "name": n} for c, n in sorted(ex_a.items())],
                                "removed": [{"code": c, "name": n} for c, n in sorted(ex_r.items())],
                            }
                        else:
                            changes.insert(0, {"date": ldate, "added": added, "removed": removed})
                        changes = changes[:10]
                out[code] = {"date": ldate, "items": items, "changes": changes}
                ok += 1
        except Exception:
            pass
        time.sleep(0.25)
    if not ok and not out:
        raise FetchError("ETF 成分股清單抓不到")
    if ok:
        HOLDINGS.good(out)
    if ok < len(ETFS):
        HOLDINGS.bad(f"有 {len(ETFS) - ok} 檔沿用舊名單")


def all_tracked_codes():
    """彙整 5 檔 ETF 所有去重後的成分股代號。"""
    codes = {s["code"] for s in STOCKS}
    for v in (HOLDINGS.data or {}).values():
        for it in v.get("items") or []:
            codes.add(it["code"])
    return sorted(codes)


def fetch_mis():
    opener, _ = make_opener()
    try:
        http_get(opener, "https://mis.twse.com.tw/stock/index.jsp", timeout=15)
        time.sleep(0.6)
    except FetchError:
        pass
    listed_set = set((SHARES.data or {}).get("listed") or [])
    codes = all_tracked_codes()
    channels = ["tse_t00.tw"] + [
        f"{'tse' if (not listed_set or c in listed_set) else 'otc'}_{c}.tw"
        for c in codes
    ]
    items = {}
    taiex = None
    # 分批查詢，每批 60 檔以內避免證交所請求過長
    for i in range(0, len(channels), 60):
        batch = channels[i:i + 60]
        ch = "|".join(batch)
        url = f"https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch={urllib.parse.quote(ch)}&json=1&delay=0&_={int(time.time() * 1000)}"
        js = get_json(opener, url, timeout=20)
        arr = js.get("msgArray") if isinstance(js, dict) else None
        if not arr:
            continue
        for m in arr:
            it = parse_mis_item(m)
            if it["code"] == "t00":
                taiex = it
            elif it["code"]:
                it["market"] = "TPEX" if str(m.get("ex") or "").lower() == "otc" else "TWSE"
                items[it["code"]] = it
        if i + 60 < len(channels):
            time.sleep(0.5)
    if not items and not taiex:
        raise FetchError("證交所這次沒有給資料")
    dates = [i["date"] for i in items.values() if i["date"]] or ([taiex["date"]] if taiex else [])
    etf_info = dict((MIS.data or {}).get("etf_info") or {})
    want_etfs = {e["code"] for e in ETFS}
    try:
        etf_js = get_json(opener, f"https://mis.twse.com.tw/stock/data/all_etf.txt?_={int(time.time() * 1000)}", timeout=15)
        for grp in etf_js.get("a1") or []:
            for m in grp.get("msgArray") or []:
                ec = str(m.get("a") or "").strip()
                if ec in want_etfs:
                    etf_info[ec] = {
                        "price": num(m.get("e")),
                        "nav": num(m.get("f")),
                        "premium": num(m.get("g")),
                        "prev_nav": num(m.get("h")),
                        "date": str(m.get("i") or ""),
                        "time": str(m.get("j") or ""),
                    }
    except Exception:
        pass
    MIS.good({"items": items, "taiex": taiex, "date": max(dates) if dates else "", "etf_info": etf_info})


# ───────────────────────── 證交所：法人、股數、停牌 ─────────────────────────

def fetch_inst():
    opener, _ = make_opener()
    base = "https://www.twse.com.tw/rwd/zh/fund/BFI82U?type=day&response=json"
    js = get_json(opener, base, timeout=20)
    day = now_tw().date()
    tries = 0
    while js.get("stat") != "OK" and tries < 6:
        time.sleep(1.5)
        js = get_json(opener, base + "&dayDate=" + day.strftime("%Y%m%d"), timeout=20)
        day -= dt.timedelta(days=1)
        tries += 1
    if js.get("stat") != "OK":
        raise FetchError("證交所還沒有法人資料")
    row_map = {}
    for r in js.get("data") or []:
        row_map[str(r[0])] = num(r[-1])

    def pick(*starts):
        v = [x for k, x in row_map.items() if x is not None and k.startswith(starts)]
        return sum(v) if v else None

    out = {
        "date": str(js.get("date") or ""),
        "total": pick("合計"),
        "foreign": pick("外資及陸資"),
        "trust": pick("投信"),
        "dealer": pick("自營商"),
    }
    if out["total"] is None:
        raise FetchError("法人資料的格式和預期不同")
    INST.good(out)


def fetch_shares():
    opener, _ = make_opener()
    js = get_json(opener, "https://openapi.twse.com.tw/v1/opendata/t187ap03_L", timeout=25)
    shares_map = {}
    groups_map = {}
    listed = []
    for r in js if isinstance(js, list) else []:
        c = str(r.get("公司代號") or "").strip()
        if not c:
            continue
        listed.append(c)
        n = num(r.get("已發行普通股數或TDR原股發行股數"))
        if n and n > 1e6:
            shares_map[c] = n
        ind = str(r.get("產業別") or "").strip()
        groups_map[c] = IND_GROUP.get(ind, "傳產與其他")
    if len(listed) < 500:
        raise FetchError("上市公司基本資料格式和預期不同")
    SHARES.good({"shares": shares_map, "groups": groups_map, "listed": listed})


def roc_date(s):
    d = "".join(ch for ch in str(s or "") if ch.isdigit())
    if len(d) == 7:
        d = str(int(d[:3]) + 1911) + d[3:]
    return d if len(d) == 8 else ""


def fetch_halt():
    opener, _ = make_opener()
    js = get_json(opener, "https://openapi.twse.com.tw/v1/exchangeReport/TWTAWU", timeout=20)
    out = {}
    for r in js if isinstance(js, list) else []:
        out[str(r.get("Code") or "").strip()] = [
            roc_date(r.get("TradingHaltDate")),
            roc_date(r.get("TradingResumptionDate")),
        ]
    HALT.good(out)


def is_halted(code: str, day: str) -> bool:
    h = (HALT.data or {}).get(code)
    return bool(h and h[0] and h[0] <= day and (not h[1] or h[1] > day))


# ───────────────────────── Yahoo ─────────────────────────

INDEX_SYMS = ["^TWII", "^IXIC", "^SOX"]
QUOTE_SYMS = [
    "^N225", "^KS11", "NQ=F", "BTC-USD", "TSM", "TWD=X", "CNY=X", "JPY=X", "EURUSD=X",
    "DX-Y.NYB", "^TNX", "^VIX", "CL=F", "BZ=F", "NG=F", "TTF=F", "RB=F",
    "GC=F", "SI=F", "HG=F", "PL=F", "PA=F", "AUP=F", "ZC=F", "ZW=F", "ZS=F", "KC=F", "SB=F",
]


def session_date(ts: float, sym: str, gmtoff: int) -> dt.date:
    shift = 6 if sym.endswith("=F") else 1 if sym.endswith("=X") else 0
    return dt.datetime.fromtimestamp(ts + gmtoff + shift * 3600, dt.timezone.utc).date()


def previous_close(bars, today: dt.date, price: float, own):
    prev = prev_d = None
    bars = list(bars)
    same = lambda x, y: abs(x - y) <= abs(y) * 2e-6
    if len(bars) > 1:
        a, b = bars[-2], bars[-1]
        if same(b["c"], a["c"]) and (same(b["h"], b["l"]) or (same(b["h"], a["h"]) and same(b["l"], a["l"]))):
            bars.pop()
    past = [b for b in bars if b["d"] < today]
    if past and bars[-1]["d"] < today and same(bars[-1]["c"], price):
        past = past[:-1]
    if past and (today - past[-1]["d"]).days <= 14:
        prev, prev_d = past[-1]["c"], past[-1]["d"].isoformat()
    if own is None or own <= -100:
        return prev, prev_d
    if prev is None:
        return price / (1 + own / 100), None
    if abs(own) >= 0.005 and abs((price / prev - 1) * 100 - own) > 0.03:
        return price / (1 + own / 100), None
    return prev, prev_d


def parse_chart(js: dict, sym: str):
    try:
        r = js["chart"]["result"][0]
        meta = r["meta"]
        q = r["indicators"]["quote"][0]
        stamps = r.get("timestamp") or []
    except (KeyError, IndexError, TypeError):
        raise FetchError(f"Yahoo 沒有給 {sym} 的資料")
    off = meta.get("gmtoffset") or 0
    bars = []
    for i, ts in enumerate(stamps):
        try:
            o, h, l, c = (num(q[k][i]) for k in ("open", "high", "low", "close"))
        except (KeyError, IndexError, TypeError):
            continue
        if c is None:
            continue
        o, h, l = o or c, h or c, l or c
        d = session_date(ts, sym, off)
        if bars and bars[-1]["d"] == d:
            b = bars[-1]
            b["h"], b["l"], b["c"] = max(b["h"], h), min(b["l"], l), c
        else:
            bars.append({"d": d, "o": o, "h": h, "l": l, "c": c})
    price, t = num(meta.get("regularMarketPrice")), num(meta.get("regularMarketTime"))
    if price is None or t is None:
        raise FetchError(f"Yahoo 沒有給 {sym} 的價格")
    today = session_date(t, sym, off)
    prev, prev_d = previous_close(bars, today, price, num(meta.get("regularMarketChangePercent")))
    if prev is None:
        prev = num(meta.get("previousClose"))
    if sym == "^TNX" and price > 25:
        price, prev = price / 10, (prev / 10 if prev else None)
    return (
        {
            "price": price, "prev": prev, "prev_date": prev_d, "t": t,
            "pct": (price / prev - 1) * 100 if prev else None, "err": None,
        },
        bars,
    )


def daily_close(bars, digits: int = 4, limit: int = 35):
    """取最近 N 個交易日的每日收盤點 [YYYY-MM-DD, value]，供 1 週／1 個月走勢圖使用。"""
    return [[b["d"].isoformat(), round(b["c"], digits)] for b in bars[-limit:]]


def weekly_close(bars, digits: int = 4):
    """將日線壓縮成最近 52 週的每週收盤點 [YYYY-MM-DD, value]，供滑鼠懸停走勢圖使用。"""
    weeks = []
    for b in bars:
        key = b["d"].isocalendar()[:2]
        pt = [b["d"].isoformat(), round(b["c"], digits)]
        if weeks and weeks[-1][0] == key:
            weeks[-1] = (key, pt)
        else:
            weeks.append((key, pt))
    return [p for _, p in weeks[-52:]]


def fetch_yahoo():
    opener, _ = make_opener()
    jobs = [(s, "1y") for s in QUOTE_SYMS] + [(s, "2y") for s in INDEX_SYMS]
    ok = fails = 0
    first_err = None
    for idx, (sym, rng) in enumerate(jobs):
        try:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym, safe='')}?range={rng}&interval=1d"
            js = get_json(opener, url, timeout=20)
            quote, bars = parse_chart(js, sym)
            if sym == "^TNX":
                for b in bars:
                    if b["c"] > 25:
                        b["c"] = b["c"] / 10
            YQ[sym] = quote
            if bars:
                dgt = 4 if sym.endswith("=X") else 3
                YHIST[sym] = weekly_close(bars, dgt)
                YHIST_D[sym] = daily_close(bars, dgt)
            if rng == "2y":
                YDAILY[sym] = bars
            ok += 1
            fails = 0
        except FetchError as e:
            first_err = first_err or e
            YQ.setdefault(sym, {"price": None, "t": None, "pct": None})["err"] = str(e)
            fails += 1
            if e.busy or fails >= 4:
                for s, _ in jobs[idx:]:
                    YQ.setdefault(s, {"price": None, "t": None, "pct": None})["err"] = str(e)
                raise e
        time.sleep(0.35)
    if not ok:
        raise first_err
    YAHOO.good(True)
    if first_err:
        n = sum(1 for s, _ in jobs if YQ.get(s, {}).get("err"))
        YAHOO.bad(f"有 {n} 項沒抓到")


def weekly(bars):
    weeks = []
    for b in bars:
        key = b["d"].isocalendar()[:2]
        if weeks and weeks[-1]["k"] == key:
            w = weeks[-1]
            w["h"], w["l"], w["c"] = max(w["h"], b["h"]), min(w["l"], b["l"]), b["c"]
            w["to"] = b["d"]
        else:
            weeks.append({
                "k": key, "d": b["d"], "to": b["d"],
                "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"],
            })
    for i, w in enumerate(weeks):
        w["ma"] = sum(x["c"] for x in weeks[i - 19:i + 1]) / 20 if i >= 19 else None
    return [
        {
            "d": w["d"].isoformat(), "to": w["to"].isoformat(),
            "o": w["o"], "h": w["h"], "l": w["l"], "c": w["c"], "ma": w["ma"],
        }
        for w in weeks[-52:]
    ]


# ───────────────────────── 美國財政部 ─────────────────────────

def fetch_ust():
    opener, _ = make_opener()
    rows = []
    y = now_tw().year
    for year in (y, y - 1):
        url = (
            "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
            f"daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve"
            f"&field_tdr_date_value={year}&page&_format=csv"
        )
        raw = http_get(opener, url, timeout=40)
        for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig", "replace"))):
            v = num(r.get("2 Yr"))
            try:
                d = dt.datetime.strptime(r.get("Date") or "", "%m/%d/%Y").date()
            except ValueError:
                continue
            if v is not None:
                rows.append((d, v))
        if len(rows) >= 260:
            break
    if not rows:
        raise FetchError("財政部資料的格式和預期不同")
    rows.sort(reverse=True)
    asc_bars = [{"d": d, "c": v} for d, v in reversed(rows)]
    UST.good({
        "date": rows[0][0].isoformat(),
        "value": rows[0][1],
        "prev": rows[1][1] if len(rows) > 1 else None,
        "hist": weekly_close(asc_bars, 3),
        "hist_d": daily_close(asc_bars, 3),
    })


# ───────────────────────── 稀土 ─────────────────────────

RARE_SITE = "https://www.ac-rei.org.cn"
RARE_ITEMS = {
    "R007": ("氧化镨钕", "氧化鐠釹", "強力磁鐵的主要原料，電動車馬達、風力發電、機器人都會用到。"),
    "R040": ("镨钕混合金属", "鐠釹金屬", "把氧化鐠釹煉成金屬，磁鐵工廠實際買的多半是這個。"),
    "R013": ("氧化镝", "氧化鏑", "加一點到磁鐵裡，高溫下磁力才不會變弱。"),
    "R012": ("氧化铽", "氧化鋱", "用途和鏑類似，效果更好也更貴。"),
}


def plain(v) -> str:
    return re.sub(r"<[^>]*>", "", str(v if v is not None else "")).strip()


def parse_rare(js):
    data = js.get("data") if isinstance(js, dict) else None
    if not isinstance(data, list) or not data:
        return {}
    out = {}
    for r in data:
        code = plain(r.get("code"))
        if code not in RARE_ITEMS or plain(r.get("name")) != RARE_ITEMS[code][0]:
            continue
        ps = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", plain(r.get("price")).replace(",", ""))]
        if len(ps) in (1, 2) and min(ps) > 0:
            out[code] = {
                "lo": min(ps), "hi": max(ps), "mid": sum(ps) / len(ps),
                "pct": num(r.get("updownRate")),
            }
    if not out:
        first = data[0] if isinstance(data[0], dict) else {}
        raise FetchError(
            f"價格表有 {len(data)} 列，但認不出要的項目"
            f"（第一列：{plain(first.get('code'))[:10]} {plain(first.get('name'))[:10]}）"
        )
    return out


def fetch_rare():
    opener, cj = make_opener()

    def step(name, url, **kw):
        try:
            return http_get(opener, url, timeout=25, **kw)
        except FetchError as e:
            raise FetchError(f"{name}：{e}", e.busy)

    home = step("開協會首頁", RARE_SITE + "/").decode("utf-8", "replace")
    m = re.search(r"更新时间[：:\s]*(\d{4}-\d{2}-\d{2})", home)
    ajax = {"Referer": RARE_SITE + "/", "X-Requested-With": "XMLHttpRequest"}

    # 順便抓近一年「中國稀土價格綜合指數」走勢
    idx_points = []
    try:
        time.sleep(0.8)
        idx_raw = step("要走勢圖", RARE_SITE + "/price/priceIndex.json", headers=ajax)
        idx_js = json.loads(idx_raw.decode("utf-8-sig", "replace"))
        for pt in (idx_js.get("data") or {}).get("priceIndex") or []:
            d_str = str(pt.get("baseName") or "").strip()
            v_num = num(pt.get("value"))
            if d_str and v_num is not None:
                idx_points.append({"d": d_str, "v": round(v_num, 2)})
    except Exception:
        # 走勢圖失敗不影響主價格表，沿用舊快取
        idx_points = (RARE.data or {}).get("index") or []

    raw = b""
    for again in (False, True):
        time.sleep(1)
        raw = step("要價格表", RARE_SITE + "/price/loadGridData.json", headers=ajax)
        try:
            js = json.loads(raw.decode("utf-8-sig", "replace"))
        except ValueError:
            raise FetchError(f"價格表看不懂，開頭是「{plain(raw[:300].decode('utf-8', 'replace'))[:40]}」")
        items = parse_rare(js)
        if items:
            RARE.good({
                "date": m.group(1) if m else None,
                "items": items,
                "index": idx_points or ((RARE.data or {}).get("index") or []),
            })
            return
    raise FetchError(
        f"協會網站回了空白的價格表（試了 2 次，記號 {sum('ac-rei' in c.domain for c in cj)} 個）"
    )


# ───────────────────────── 國際鈾價（U3O8） ─────────────────────────

def _parse_te_uranium(html: str):
    """從 TradingEconomics 鈾價頁面解析最新現貨價、漲跌幅與日期。"""
    price = pct = None
    day_iso = None

    m_meta = re.search(r'<meta[^>]+name="description"[^>]+content="([^"]+)"', html, re.I)
    if m_meta:
        desc = m_meta.group(1)
        m_p = re.search(r"to\s+([\d,.]+)\s+USD/Lbs\s+on\s+([A-Za-z]+\s+\d{1,2},\s+\d{4})", desc, re.I)
        if m_p:
            price = num(m_p.group(1))
            try:
                day_iso = dt.datetime.strptime(m_p.group(2), "%B %d, %Y").date().isoformat()
            except ValueError:
                pass
        m_chg = re.search(r"(up|down)\s+([\d.]+)%\s+from\s+the\s+previous\s+day", desc, re.I)
        if m_chg:
            v = num(m_chg.group(2))
            if v is not None:
                pct = -v if m_chg.group(1).lower() == "down" else v

    for tr_inner in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S | re.I):
        if "/commodity/uranium" not in tr_inner.lower():
            continue
        cells = [
            re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", c)).strip()
            for c in re.findall(r"<td[^>]*>(.*?)</td>", tr_inner, re.S | re.I)
        ]
        if len(cells) >= 4 and "uranium" in cells[0].lower():
            p2 = num(cells[1])
            if p2 is not None:
                price = p2
            pct_txt = cells[3].replace("%", "").strip()
            v2 = num(pct_txt)
            if v2 is not None:
                pct = v2
            if not day_iso and len(cells) >= 7:
                m_md = re.match(r"([A-Za-z]{3})/(\d{1,2})", cells[6])
                if m_md:
                    try:
                        today = now_tw().date()
                        d_try = dt.datetime.strptime(f"{m_md.group(1)} {m_md.group(2)} {today.year}", "%b %d %Y").date()
                        if (d_try - today).days > 14:
                            d_try = d_try.replace(year=today.year - 1)
                        day_iso = d_try.isoformat()
                    except ValueError:
                        pass
            break

    if price is None:
        m_js = re.search(r'TEChartsMeta\s*=\s*(\[.*?\]);', html, re.S)
        if m_js:
            try:
                arr = json.loads(m_js.group(1))
                if arr and isinstance(arr[0], dict):
                    price = num(arr[0].get("last") or arr[0].get("value"))
            except Exception:
                pass
    return price, pct, day_iso


def _parse_cameco_uranium(html: str):
    """從 Cameco 官網解析歷史月度 U3O8 現貨價與最新核電廠長約價。"""
    by_date = {}
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S | re.I):
        cells = [
            re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", c)).strip()
            for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S | re.I)
        ]
        if len(cells) >= 2 and re.match(r"^\d{4}/\d{2}/\d{2}$", cells[0]):
            d_iso = cells[0].replace("/", "-")
            spot = num(cells[1])
            lt = num(cells[2]) if len(cells) >= 3 else None
            if spot is not None:
                by_date[d_iso] = (spot, lt)
    ordered = sorted(by_date.items())
    hist = [[d, round(spot, 2)] for d, (spot, _) in ordered[-13:]]
    lt_price = lt_date = None
    for d, (_, lt) in reversed(ordered):
        if lt is not None:
            lt_price, lt_date = round(lt, 2), d
            break
    last_spot = ordered[-1][1][0] if ordered else None
    last_date = ordered[-1][0] if ordered else None
    return hist, lt_price, lt_date, last_spot, last_date


def fetch_uranium():
    opener, _ = make_opener()
    price = pct = day_iso = None
    hist, lt_price, lt_date, cam_spot, cam_date = [], None, None, None, None
    errs = []

    try:
        te_html = http_get(opener, "https://tradingeconomics.com/commodity/uranium", timeout=20).decode("utf-8", "ignore")
        price, pct, day_iso = _parse_te_uranium(te_html)
    except FetchError as e:
        errs.append(f"TradingEconomics：{e}")

    try:
        cam_html = http_get(opener, "https://www.cameco.com/invest/markets/uranium-price", timeout=20).decode("utf-8", "ignore")
        hist, lt_price, lt_date, cam_spot, cam_date = _parse_cameco_uranium(cam_html)
    except FetchError as e:
        errs.append(f"Cameco：{e}")

    if price is None and cam_spot is not None:
        price, day_iso = cam_spot, cam_date
        if len(hist) >= 2 and hist[-2][1]:
            pct = (hist[-1][1] / hist[-2][1] - 1) * 100

    if price is None:
        raise FetchError("；".join(errs) or "抓不到國際鈾價")

    if hist and day_iso and day_iso > hist[-1][0]:
        hist.append([day_iso, round(price, 2)])
    elif not hist and URANIUM.data and URANIUM.data.get("hist"):
        hist = list(URANIUM.data["hist"])
        if day_iso and hist and day_iso > hist[-1][0]:
            hist.append([day_iso, round(price, 2)])
    if lt_price is None and URANIUM.data:
        lt_price = URANIUM.data.get("lt_price")
        lt_date = URANIUM.data.get("lt_date")

    daily_map = {}
    if URANIUM.data and isinstance(URANIUM.data.get("hist_d"), list):
        for item in URANIUM.data["hist_d"]:
            if isinstance(item, list) and len(item) == 2 and isinstance(item[0], str) and item[1] is not None:
                daily_map[item[0]] = round(float(item[1]), 2)
    rec_day = day_iso or now_tw().date().isoformat()
    daily_map[rec_day] = round(price, 2)
    hist_d = [[d, daily_map[d]] for d in sorted(daily_map)[-45:]]

    URANIUM.good({
        "price": round(price, 2),
        "pct": round(pct, 2) if pct is not None else None,
        "date": day_iso,
        "hist": hist,
        "hist_d": hist_d,
        "lt_price": lt_price,
        "lt_date": lt_date,
    })


# ───────────────────────── 倫敦金屬交易所（Westmetall LME） ─────────────────────────

LME_URLS = {
    "cu": "https://www.westmetall.com/en/markdaten.php?action=table&field=LME_Cu_cash",
    "al": "https://www.westmetall.com/en/markdaten.php?action=table&field=LME_Al_cash",
}


def _parse_westmetall_table(html: str):
    """解析 Westmetall LME 每日官方表格，回傳按日期升冪排列的紀錄 dict。"""
    by_date = {}
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S | re.I):
        cells = [
            re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", c)).strip()
            for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)
        ]
        if len(cells) < 4:
            continue
        try:
            d_iso = dt.datetime.strptime(cells[0], "%d. %B %Y").date().isoformat()
        except ValueError:
            continue
        cash = num(cells[1])
        m3 = num(cells[2])
        stock = num(cells[3])
        price = m3 if m3 is not None else cash
        if price is None:
            continue
        by_date[d_iso] = {
            "price": round(price, 2),
            "cash": round(cash, 2) if cash is not None else None,
            "m3": round(m3, 2) if m3 is not None else None,
            "stock": int(round(stock)) if stock is not None else None,
        }
    return by_date


def fetch_lme():
    opener, _ = make_opener()
    prev_all = LME.data if isinstance(LME.data, dict) else {}
    out = {}
    errs = []

    for key, url in LME_URLS.items():
        try:
            html = http_get(opener, url, timeout=20).decode("utf-8", "ignore")
            parsed = _parse_westmetall_table(html)
            if not parsed:
                raise FetchError("表格解析不到有效報價")
        except FetchError as e:
            errs.append(f"LME {key.upper()}：{e}")
            if key in prev_all:
                out[key] = prev_all[key]
            continue

        # 合併舊快取歷史，避免 1 月初換年時當年度表格只有幾筆資料
        merged = {}
        old_item = prev_all.get(key) or {}
        for item in old_item.get("all_hist") or []:
            if isinstance(item, list) and len(item) == 2 and isinstance(item[0], str) and item[1] is not None:
                merged[item[0]] = round(float(item[1]), 2)
        for d_iso, rec in parsed.items():
            merged[d_iso] = rec["price"]

        ordered_dates = sorted(merged.keys())[-260:]
        all_hist = [[d, merged[d]] for d in ordered_dates]
        hist_d = all_hist[-45:]

        # 近一年每週取該週最後一個交易日作為週線走勢
        wk_map = {}
        for d, v in all_hist:
            iso_yr, iso_wk, _ = dt.date.fromisoformat(d).isocalendar()
            wk_map[(iso_yr, iso_wk)] = [d, v]
        hist = [wk_map[k] for k in sorted(wk_map.keys())[-53:]]

        latest_d = sorted(parsed.keys())[-1]
        latest = parsed[latest_d]
        pct = None
        if len(all_hist) >= 2 and all_hist[-1][0] == latest_d and all_hist[-2][1]:
            pct = round((all_hist[-1][1] / all_hist[-2][1] - 1) * 100, 2)

        out[key] = {
            "price": latest["price"],
            "cash": latest["cash"],
            "m3": latest["m3"],
            "stock": latest["stock"],
            "pct": pct,
            "date": latest_d,
            "hist": hist,
            "hist_d": hist_d,
            "all_hist": all_hist,
        }

    if not out:
        raise FetchError("；".join(errs) or "抓不到 LME 金屬報價")
    LME.good(out)


# ───────────────────────── 記憶體現貨價（DRAMeXchange） ─────────────────────────

DRAM_ITEMS = (
    (
        "ddr5_16g",
        "DDR5 16Gb",
        "美元/顆",
        2,
        "DDR5 16Gb (2Gx8) 4800/5600",
        "DRAM Spot Price",
        "新世代主力 DRAM 顆粒現貨價（2Gx8 4800/5600）。對 MU（美光）、SK 海力士最敏感的傳統 DRAM 景氣風向球，通常領先合約價 1～2 個月反映供需鬆緊。",
    ),
    (
        "ddr5_rdimm_32g",
        "DDR5 RDIMM 32GB",
        "美元/條",
        0,
        "DDR5 RDIMM 32GB",
        "Module Spot Price",
        "伺服器用 DDR5 記憶體模組現貨價（每週更新）。最貼近 AI 與資料中心伺服器拉貨溫度，直接關聯 MU（美光）與 SK 海力士的伺服器業務。",
    ),
    (
        "ddr4_16g",
        "DDR4 16Gb",
        "美元/顆",
        2,
        "DDR4 16Gb (2Gx8) 3200",
        "DRAM Spot Price",
        "成熟世代 DRAM 顆粒現貨價（2Gx8 3200）。用來觀察舊世代庫存有沒有在殺價拖累大盤，或跟著景氣同步走強（也影響南亞科等台廠）。",
    ),
    (
        "nand_512g_tlc",
        "NAND 512Gb TLC",
        "美元/晶圓",
        2,
        "512Gb TLC",
        "Wafer Spot Price",
        "現代高容量 SSD 核心原料（3D TLC NAND 晶圓現貨價）。最直接反映 SNDK（SanDisk）以及 MU、SK 海力士的快閃記憶體景氣，比舊款 SLC/MLC 顆粒更有參考價值。",
    ),
)

_DRAM_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def _parse_dram_update(text: str):
    m = re.search(
        r"Last\s+Update:\s*([A-Za-z]{3})\.?\s*(\d{1,2})\s+(\d{4})(?:\s+(\d{1,2}:\d{2}))?",
        text,
        re.I,
    )
    if not m:
        return None, ""
    mon = _DRAM_MONTHS.get(m.group(1).lower())
    if not mon:
        return None, ""
    try:
        day_iso = dt.date(int(m.group(3)), mon, int(m.group(2))).isoformat()
    except ValueError:
        return None, ""
    hm = (m.group(4) or "")
    return day_iso, (hm + ":00" if hm else "")


def _parse_dram_homepage(html: str):
    sec_dates = {}
    for sec in ("DRAM Spot Price", "Module Spot Price", "Wafer Spot Price", "Flash Spot Price"):
        for m in re.finditer(re.escape(sec), html):
            d_iso, hhmmss = _parse_dram_update(html[m.start():m.start() + 500])
            if d_iso:
                sec_dates[sec] = (d_iso, hhmmss)
                break

    items = {}
    for key, _name, _sub, _digits, kw, sec, _tip in DRAM_ITEMS:
        idx = html.find(kw)
        if idx == -1:
            continue
        tr_end = html.find("</tr>", idx)
        if tr_end == -1:
            tr_end = idx + 1200
        seg = html[idx:tr_end]
        cells = [
            re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c)).strip()
            for c in re.findall(r"<td[^>]*>([\s\S]*?)</td>", seg)
        ]
        if len(cells) < 5:
            continue
        avg = num(cells[4])
        if avg is None or avg <= 0:
            continue
        hi = num(cells[0])
        lo = num(cells[1])
        pct = num((cells[5] if len(cells) >= 6 else "").replace("%", ""))
        d_iso, hhmmss = sec_dates.get(sec) or (now_tw().date().isoformat(), "")
        items[key] = {
            "price": round(avg, 3),
            "high": round(hi, 3) if hi is not None else None,
            "low": round(lo, 3) if lo is not None else None,
            "pct": round(pct, 2) if pct is not None else None,
            "date": d_iso,
            "time": hhmmss,
        }
    return items


def _build_dram_series(day_map: dict):
    ordered = sorted(
        (d, round(float(v), 3))
        for d, v in day_map.items()
        if isinstance(d, str) and v is not None
    )
    if not ordered:
        return [], []
    # 近一年週線（每 ISO 週取該週最後一筆，並確保最新一天在結尾）
    wk_map = {}
    for d, v in ordered:
        try:
            iso_wk = dt.date.fromisoformat(d).isocalendar()[:2]
            wk_map[iso_wk] = [d, v]
        except ValueError:
            pass
    hist = [wk_map[k] for k in sorted(wk_map)[-53:]]
    if hist and ordered[-1][0] > hist[-1][0]:
        hist.append([ordered[-1][0], ordered[-1][1]])
    cutoff_d = (now_tw().date() - dt.timedelta(days=45)).isoformat()
    hist_d = [[d, v] for d, v in ordered if d >= cutoff_d]
    return hist, hist_d


def fetch_dram():
    opener, _ = make_opener()
    seed_hist = {}
    if DRAM_HIST_JSON.exists():
        try:
            seed_hist = json.loads(DRAM_HIST_JSON.read_text(encoding="utf-8")) or {}
        except Exception:
            seed_hist = {}

    prev_data = DRAM.data or {}
    prev_hist = prev_data.get("history") or {}
    merged_hist = {}
    for key, *_ in DRAM_ITEMS:
        dm = {}
        for src_map in (seed_hist.get(key) or {}, prev_hist.get(key) or {}):
            if isinstance(src_map, dict):
                for d, v in src_map.items():
                    if isinstance(d, str) and v is not None:
                        dm[d] = round(float(v), 3)
        merged_hist[key] = dm

    raw = http_get(opener, "https://www.dramexchange.com/", timeout=20).decode("utf-8", "ignore")
    items = _parse_dram_homepage(raw)
    if not items:
        raise FetchError("DRAMeXchange 頁面裡找不到記憶體現貨報價表")

    cutoff = (now_tw().date() - dt.timedelta(days=420)).isoformat()
    for key, q in items.items():
        dm = merged_hist.setdefault(key, {})
        if q.get("date") and q.get("price") is not None:
            dm[q["date"]] = q["price"]
        # 只保留近 420 天
        merged_hist[key] = {d: v for d, v in sorted(dm.items()) if d >= cutoff}
        hist, hist_d = _build_dram_series(merged_hist[key])
        q["hist"] = hist
        q["hist_d"] = hist_d

    DRAM.good({
        "items": items,
        "history": merged_hist,
    })


# ───────────────────────── 組裝看板 JSON ─────────────────────────

def _parse_slickcharts(html: str) -> list[dict]:
    m = re.search(r"<table[^>]*>(.*?)</table>", html, re.S)
    if not m:
        return []
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", m.group(1), re.S)
    out = []
    seen = set()
    for r in rows[1:]:
        cells = [
            re.sub(r"\s+", " ", html_mod.unescape(re.sub(r"<[^>]+>", "", c))).strip()
            for c in re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)
        ]
        if len(cells) < 4:
            continue
        sym = cells[2].strip().upper()
        if not sym or sym in seen:
            continue
        wt = num(cells[3].replace("%", "").strip())
        seen.add(sym)
        out.append({
            "code": sym,
            "name": cells[1].strip() or sym,
            "weight": round(wt, 2) if wt is not None else 0.0,
        })
    return out


def fetch_us_holdings():
    opener, _ = make_opener()
    prev_all = dict(US_HOLDINGS.data or {})
    res = dict(prev_all)
    today_s = now_tw().strftime("%Y-%m-%d")
    ok = 0
    first_err = None
    for idx in US_INDICES:
        code = idx["code"]
        try:
            raw = http_get(opener, idx["url"], timeout=20).decode("utf-8", "ignore")
            items = _parse_slickcharts(raw)
            if len(items) < 20:
                raise FetchError(f"{code} 成分股筆數異常（{len(items)}）")
            old_rec = prev_all.get(code) or {}
            changes = list(old_rec.get("changes") or [])
            old_items = old_rec.get("items") or []
            if old_items:
                old_map = {x["code"]: x["name"] for x in old_items}
                new_map = {x["code"]: x["name"] for x in items}
                added = [{"code": c, "name": new_map[c]} for c in sorted(new_map.keys() - old_map.keys())]
                removed = [{"code": c, "name": old_map[c]} for c in sorted(old_map.keys() - new_map.keys())]
                if added or removed:
                    changes = [c for c in changes if c.get("date") != today_s]
                    changes.append({"date": today_s, "added": added, "removed": removed})
                    changes = changes[-10:]
            res[code] = {"date": today_s, "items": items, "changes": changes}
            ok += 1
        except FetchError as e:
            first_err = first_err or e
        except Exception as e:
            first_err = first_err or FetchError(f"{code} 解析失敗：{e}")
    if not ok:
        raise first_err or FetchError("抓不到美股成分股")
    US_HOLDINGS.good(res)
    if first_err:
        US_HOLDINGS.bad(f"部分指數沿用舊清單（{first_err}）")


def _us_exchange_prefix(exch: str) -> str:
    e = (exch or "").upper()
    if any(k in e for k in ("NMS", "NGM", "NCM", "NAS", "NDQ")):
        return "NASDAQ"
    if any(k in e for k in ("NYQ", "NYSE", "PCX", "ASE", "BTS")):
        return "NYSE"
    return "NASDAQ"


def fetch_us_quotes():
    hd = US_HOLDINGS.data or {}
    syms = sorted({
        it["code"]
        for rec in hd.values()
        for it in (rec.get("items") or [])
        if it.get("code")
    })
    if not syms:
        raise FetchError("尚無美股成分股清單")

    opener, _ = make_opener()
    prev_items = dict((US_QUOTES.data or {}).get("items") or {})
    items = dict(prev_items)
    ok = 0

    # 優先使用 Yahoo Finance v7/finance/quote（帶 crumb，一次批次抓完）
    try:
        try:
            opener.open(urllib.request.Request("https://fc.yahoo.com", headers={"User-Agent": UA}), timeout=10)
        except Exception:
            pass
        crumb = http_get(opener, "https://query2.finance.yahoo.com/v1/test/getcrumb", timeout=10).decode("utf-8", "ignore").strip()
        if not crumb or "<" in crumb:
            raise FetchError("Yahoo crumb 取得失敗")
        # 每批最多 60 檔，避免 URL 過長
        for i in range(0, len(syms), 60):
            batch = syms[i:i + 60]
            q_syms = ",".join(urllib.parse.quote(s.replace(".", "-"), safe="") for s in batch)
            url = f"https://query2.finance.yahoo.com/v7/finance/quote?symbols={q_syms}&crumb={urllib.parse.quote(crumb, safe='')}"
            js = get_json(opener, url, timeout=20)
            results = (js.get("quoteResponse") or {}).get("result") or []
            for r in results:
                sym = (r.get("symbol") or "").upper().replace("-", ".")
                if sym not in syms and (r.get("symbol") or "").upper() in syms:
                    sym = (r.get("symbol") or "").upper()
                price = num(r.get("regularMarketPrice"))
                prev = num(r.get("regularMarketPreviousClose"))
                chg = num(r.get("regularMarketChange"))
                pct = num(r.get("regularMarketChangePercent"))
                if price is not None and prev and chg is None:
                    chg = price - prev
                if chg is not None and prev and pct is None:
                    pct = chg / prev * 100.0
                mt = r.get("regularMarketTime")
                t_str = ""
                d_str = ""
                if mt:
                    dt_tw = dt.datetime.fromtimestamp(mt, TAIPEI)
                    d_str = dt_tw.strftime("%Y%m%d")
                    t_str = dt_tw.strftime("%H:%M")
                items[sym] = {
                    "price": price,
                    "prev": prev,
                    "chg": chg,
                    "pct": pct,
                    "high": num(r.get("regularMarketDayHigh")),
                    "low": num(r.get("regularMarketDayLow")),
                    "vol": num(r.get("regularMarketVolume")),
                    "cap": num(r.get("marketCap")),
                    "t": mt,
                    "date": d_str,
                    "time": t_str,
                    "state": r.get("marketState") or "",
                    "market": _us_exchange_prefix(r.get("exchange") or r.get("fullExchangeName") or ""),
                    "status": "trade" if price is not None else "missing",
                    "limit": "",
                }
                if price is not None:
                    ok += 1
    except Exception as e:
        if not ok:
            raise FetchError(f"Yahoo 美股批次報價失敗：{e}")

    if not ok:
        raise FetchError("Yahoo 沒有回傳美股報價")
    US_QUOTES.good({"items": items, "updated_at": now_ts()})


def load_registry_map() -> dict:
    reg_path = DATA_DIR / "registry.json"
    if not reg_path.exists():
        return {}
    try:
        arr = json.loads(reg_path.read_text(encoding="utf-8"))
        out = {}
        for x in arr:
            tk = str(x.get("ticker") or "").upper()
            if tk:
                out[tk] = {
                    "url": f"stocks/{tk}.html",
                    "badge": x.get("status_badge") or "",
                    "tone": x.get("status_tone") or "blue",
                    "mid": x.get("mid"),
                    "cheap": x.get("cheap"),
                    "hot": x.get("hot"),
                }
        return out
    except Exception:
        return {}


def us_market_phase(items: dict):
    states = [v.get("state") for v in items.values() if v.get("state")]
    if not states:
        return ("資料中斷" if US_QUOTES.err else "尚無資料"), False
    if "REGULAR" in states:
        return "美股盤中快照", True
    if "PRE" in states or "PREPRE" in states:
        return "美股盤前", False
    if "POST" in states or "POSTPOST" in states:
        return "美股盤後", False
    return "美股已收盤", False


def build_us_heat_for(idx_code: str, idx_name: str, reg_map: dict):
    h_rec = (US_HOLDINGS.data or {}).get(idx_code) or {}
    members = h_rec.get("items") or []
    ldate = h_rec.get("date") or ""
    q_items = (US_QUOTES.data or {}).get("items") or {}
    phase, live = us_market_phase(q_items)

    tiles = []
    latest_t = 0
    for s in members:
        code = s["code"]
        it = q_items.get(code)
        t = {
            "code": code,
            "name": code,
            "full_name": s.get("name") or code,
            "weight": s.get("weight"),
            "group": US_SECTOR_MAP.get(code) or "其他",
            "us": True,
        }
        if it is None:
            t.update({"status": "missing", "pct": None, "price": None, "limit": "", "market": "NASDAQ"})
        else:
            t.update(it)
            if (it.get("t") or 0) > latest_t:
                latest_t = it["t"]
        # 美股方塊大小以市值為主（與 Finviz 一致）；沒抓到市值時退回權重
        cap = t.get("cap")
        t["size"] = (cap / 1e9) if cap and cap > 0 else max(t.get("weight") or 0.5, 0.5)
        if code in reg_map:
            t["report"] = reg_map[code]
        tiles.append(t)

    # 拉抬／拖累計算依指數權重（與台股 ETF 一致）
    have = [t for t in tiles if t.get("pct") is not None]
    w_tot = sum((t.get("weight") or 0) for t in tiles) or 1.0
    for t in have:
        t["contrib"] = (t.get("weight") or 0) / w_tot * t["pct"]
    rank = sorted(have, key=lambda t: t["contrib"], reverse=True)
    mini = lambda t: {"code": t["code"], "name": t["code"], "contrib": t["contrib"], "pct": t["pct"]}

    recent_changes = []
    today_d = now_tw().date()
    for ch in h_rec.get("changes") or []:
        try:
            cd = dt.date.fromisoformat(ch["date"])
            if (today_d - cd).days <= 14:
                recent_changes.append(ch)
        except Exception:
            pass

    d_str = ""
    t_str = ""
    if latest_t:
        dt_tw = dt.datetime.fromtimestamp(latest_t, TAIPEI)
        d_str = dt_tw.strftime("%Y%m%d")
        t_str = dt_tw.strftime("%H:%M")

    return {
        "code": idx_code,
        "etf_name": idx_name,
        "us": True,
        "tiles": tiles,
        "date": d_str,
        "cap_mode": True,
        "time": t_str,
        "up": sum(1 for t in have if (t.get("chg") or 0) > 1e-9),
        "down": sum(1 for t in have if (t.get("chg") or 0) < -1e-9),
        "flat": sum(1 for t in have if abs(t.get("chg") or 0) <= 1e-9),
        "none": len(tiles) - len(have),
        "limit_up": 0,
        "limit_down": 0,
        "total": sum(t["contrib"] for t in have) if have else None,
        "pull": [mini(t) for t in rank[:3] if t["contrib"] > 0],
        "drag": [mini(t) for t in rank[::-1][:3] if t["contrib"] < 0],
        "phase": phase,
        "live": live,
        "err": US_QUOTES.err or US_HOLDINGS.err,
        "ok_at": US_QUOTES.ok_at,
        "list_date": ldate,
        "next_review": "",
        "list_old": False,
        "list_note": "",
        "etf_info": None,
        "recent_changes": recent_changes,
    }


def market_phase():
    n = now_tw()
    hm, today = n.hour * 100 + n.minute, n.strftime("%Y%m%d")
    d = (MIS.data or {}).get("date", "")
    if not d:
        return ("資料中斷" if MIS.err else "尚無資料"), False
    if d == today:
        if hm < 900:
            return "開盤前", False
        if hm < 1331:
            return "盤中快照", True
        return "已收盤", False
    if n.weekday() >= 5:
        return "週末休市", False
    if hm < 905:
        return "還沒開盤", False
    if MIS.err or not MIS.ok_at or now_ts() - MIS.ok_at > 3600 * 6:
        return "資料中斷", False
    return "今天休市", False


def build_heat_for(etf_code: str, etf_name: str, reg_map: dict | None = None):
    data = MIS.data or {"items": {}, "date": ""}
    sh_data = SHARES.data if isinstance(SHARES.data, dict) else {}
    shares = sh_data.get("shares") if "shares" in sh_data else sh_data
    groups_map = sh_data.get("groups") or {}
    fallback_grp = {s["code"]: s["group"] for s in STOCKS}

    h_rec = (HOLDINGS.data or {}).get(etf_code)
    if h_rec and h_rec.get("items"):
        members = [
            {
                "code": it["code"],
                "name": it["name"],
                "weight": it["weight"],
                "group": groups_map.get(it["code"]) or fallback_grp.get(it["code"]) or "傳產與其他",
            }
            for it in h_rec["items"]
        ]
        ldate = h_rec.get("date") or STOCKS_DATE
    elif etf_code == "0050":
        members = STOCKS
        ldate = STOCKS_DATE
    else:
        members = []
        ldate = STOCKS_DATE

    tiles = []
    phase, live = market_phase()
    for s in members:
        it = data["items"].get(s["code"])
        t = dict(s)
        if it is None:
            t.update({"status": "missing", "pct": None, "price": None, "limit": "", "market": "TWSE"})
        else:
            t.update(it)
            if it["status"] == "none":
                if is_halted(s["code"], it["date"]):
                    t["status"] = "halt"
                elif phase == "開盤前":
                    t["status"] = "pre"
                elif not live:
                    t["status"] = "notrade"
        base = (it or {}).get("prev") or (it or {}).get("price")
        t["cap"] = base * shares[s["code"]] if shares and base and s["code"] in shares else None
        t["size"] = t["weight"] or 0.1
        if reg_map and s["code"] in reg_map:
            t["report"] = reg_map[s["code"]]
        tiles.append(t)

    tot = sum(t["size"] for t in tiles) or 1.0
    have = [t for t in tiles if t.get("pct") is not None]
    for t in have:
        t["contrib"] = t["size"] / tot * t["pct"]
    rank = sorted(have, key=lambda t: t["contrib"], reverse=True)
    mini = lambda t: {"code": t["code"], "name": t["name"], "contrib": t["contrib"], "pct": t["pct"]}
    etf_info_map = data.get("etf_info") or {}
    recent_changes = []
    today_d = now_tw().date()
    for ch in (h_rec or {}).get("changes") or []:
        try:
            cd = dt.date.fromisoformat(ch["date"])
            if (today_d - cd).days <= 14:
                recent_changes.append(ch)
        except Exception:
            pass
    return {
        "code": etf_code,
        "etf_name": etf_name,
        "tiles": tiles,
        "date": data["date"],
        "cap_mode": False,
        "time": max([t["time"] for t in tiles if t.get("time") and t.get("date") == data["date"]] or [""]),
        "up": sum(1 for t in have if t["chg"] > 1e-9),
        "down": sum(1 for t in have if t["chg"] < -1e-9),
        "flat": sum(1 for t in have if abs(t["chg"]) <= 1e-9),
        "none": len(tiles) - len(have),
        "limit_up": sum(1 for t in have if t["limit"] == "up"),
        "limit_down": sum(1 for t in have if t["limit"] == "down"),
        "total": sum(t["contrib"] for t in have) if have else None,
        "pull": [mini(t) for t in rank[:3] if t["contrib"] > 0],
        "drag": [mini(t) for t in rank[::-1][:3] if t["contrib"] < 0],
        "phase": phase,
        "live": live,
        "err": MIS.err,
        "ok_at": MIS.ok_at,
        "list_date": ldate,
        "next_review": NEXT_REVIEW.isoformat(),
        "list_old": False,
        "list_note": "",
        "etf_info": etf_info_map.get(etf_code),
        "recent_changes": recent_changes,
    }


def build_heats():
    reg_map = load_registry_map()
    out = {e["code"]: build_heat_for(e["code"], e["name"], reg_map) for e in ETFS}
    for u in US_INDICES:
        out[u["code"]] = build_us_heat_for(u["code"], u["name"], reg_map)
    return out


def ts_of(day: str, hhmmss: str = ""):
    try:
        t = dt.datetime.strptime(day.replace("-", "") + (hhmmss or "00:00:00"), "%Y%m%d%H:%M:%S")
        return t.replace(tzinfo=TAIPEI).timestamp()
    except ValueError:
        return None


def yq(sym: str):
    return YQ.get(sym) or {"price": None, "t": None, "pct": None, "err": YAHOO.err}


def row(key, name, tv, tip, value=None, digits=2, unit="", pct=None, t=None, err=None, kind="pct", day_only=False, hist=None, hist_d=None):
    out = {
        "key": key, "name": name, "tv": tv, "tip": tip, "value": value,
        "digits": digits, "unit": unit, "pct": pct, "t": t, "err": err,
        "kind": kind, "day_only": day_only,
    }
    if hist and len(hist) > 1:
        out["hist"] = hist
    if hist_d and len(hist_d) > 1:
        out["hist_d"] = hist_d
    return out


def yrow(sym, name, tv, tip, digits=2, unit="", kind="pct", sub=""):
    q = yq(sym)
    v = q["pct"]
    if kind == "diff":
        v = q["price"] - q["prev"] if q.get("prev") and q["price"] is not None else None
    if q.get("prev_date") and q["price"] is not None:
        tip += f"\n漲跌是和 {q['prev_date'][5:].replace('-', '/')} 的收盤比。"
    return dict(row(sym, name, tv, tip, q["price"], digits, unit, v, q["t"], q.get("err"), kind, hist=YHIST.get(sym), hist_d=YHIST_D.get(sym)), sub=sub)


def cross(sym, name, tv, tip, digits):
    a, b = yq("TWD=X"), yq(sym)
    ha = dict(YHIST.get("TWD=X") or [])
    hb = YHIST.get(sym) or []
    hist = [[d, round(ha[d] / v, digits)] for d, v in hb if d in ha and v]
    da = dict(YHIST_D.get("TWD=X") or [])
    db = YHIST_D.get(sym) or []
    hist_d = [[d, round(da[d] / v, digits)] for d, v in db if d in da and v]
    if a["price"] and b["price"]:
        v = a["price"] / b["price"]
        pct = None
        if a.get("prev") and b.get("prev"):
            pct = (v / (a["prev"] / b["prev"]) - 1) * 100
        return row(sym, name, tv, tip, v, digits, "", pct, min(a["t"], b["t"]), a.get("err") or b.get("err"), hist=hist, hist_d=hist_d)
    return row(sym, name, tv, tip, err=a.get("err") or b.get("err"), hist=hist, hist_d=hist_d)


def build_global():
    tsm, fx = yq("TSM"), yq("TWD=X")
    tw = ((MIS.data or {}).get("items") or {}).get("2330") or {}
    twp = tw.get("price") or tw.get("prev")
    tip = "同一家台積電，在美國買比在台灣貴多少。正的代表美國那邊價格比較高。"
    if tsm["price"] and fx["price"] and twp:
        eq = tsm["price"] * fx["price"] / ADR_RATIO
        adr = row(
            "adr", "台積電 ADR 溢價", "NYSE:TSM",
            tip + f"\n算法：美國 {tsm['price']:.2f} 美元 × 匯率 {fx['price']:.3f} ÷ 5 = {eq:,.0f} 元，和台灣 {twp:,.0f} 元比。\n兩邊開盤時間不同，差距會包含時間差。",
            (eq / twp - 1) * 100, 2, "%", None, tsm["t"],
            tsm.get("err") or fx.get("err") or MIS.err, "signed",
        )
    else:
        adr = row("adr", "台積電 ADR 溢價", "NYSE:TSM", tip, err=tsm.get("err") or fx.get("err") or MIS.err)

    ins = INST.data or {}
    it = ts_of(ins["date"]) if ins.get("date") else None

    def irow(k, name, tip_s):
        v = ins.get(k)
        return row(k, name, "", tip_s, v / 1e8 if v is not None else None, 1, " 億", None, it, INST.err, "signed", True)

    u = UST.data or {}
    us2 = row(
        "us2y", "美國 2 年期利率", "TVC:US02Y",
        "美國政府借 2 年要付的利息。市場覺得要升息時會上升。\n財政部每個交易日收盤後公布一次，不是即時。",
        u.get("value"), 2, "%",
        (u["value"] - u["prev"]) if u.get("prev") is not None else None,
        ts_of(u["date"]) if u else None, UST.err, "diff", True,
        hist=u.get("hist"), hist_d=u.get("hist_d"),
    )

    ra = RARE.data or {}
    rt = ts_of(ra["date"]) if ra.get("date") else None
    cny = yq("CNY=X")

    def rrow(code):
        _, name, tip_s = RARE_ITEMS[code]
        q = (ra.get("items") or {}).get(code)
        if not q:
            return row(code, name, "", tip_s, err=RARE.err or ("協會的表裡找不到這一項" if ra else None))
        tip_s += f"\n協會公布的參考價是 {q['lo']:,.1f}～{q['hi']:,.1f} 人民幣/公斤，這裡顯示中間值。"
        sub_txt = "人民幣/公斤"
        if cny.get("price"):
            fx_cny = cny["price"]
            u_mid, u_lo, u_hi = q["mid"] / fx_cny, q["lo"] / fx_cny, q["hi"] / fx_cny
            sub_txt = f"≈{u_mid:,.1f}美元/kg"
            tip_s += f"\n換算約 {u_mid:,.1f} 美元/公斤（區間 {u_lo:,.1f}～{u_hi:,.1f}，依匯率 1 美元＝{fx_cny:.3f} 人民幣）。"
            if code in ("R007", "R040"):
                tip_s += "\n對照參考：美國國防部給 MP Materials 的鐠釹保底價為 110 美元/公斤。"
        tip_s += "\n漲跌是協會自己算的，和前一次公布比。"
        if not rt:
            tip_s += "\n這次沒抓到公布日期。"
        return dict(row(code, name, "", tip_s, q["mid"], 1, "", q["pct"], rt, RARE.err, "pct", True), sub=sub_txt)

    ur = URANIUM.data or {}
    ur_tip = (
        "八氧化三鈾（U₃O₈），核能發電燃料的國際計價基準。\n"
        "最新現貨價來自 TradingEconomics，近一年月線與長約價來自全球最大上市鈾礦商 Cameco（卡梅科）。"
    )
    if ur.get("lt_price") is not None:
        lt_ym = (ur.get("lt_date") or "")[:7].replace("-", "/")
        ur_tip += f"\n最新核電廠長約價：{ur['lt_price']:,.2f} 美元/磅" + (f"（{lt_ym}）" if lt_ym else "") + "。"
    ur_sub = f"現貨｜長約{ur['lt_price']:,.1f}" if ur.get("lt_price") is not None else "美元/磅"
    ur_row = dict(
        row(
            "uranium", "鈾（U₃O₈）", "https://tradingeconomics.com/commodity/uranium", ur_tip,
            ur.get("price"), 2, "", ur.get("pct"),
            ts_of(ur["date"]) if ur.get("date") else None,
            URANIUM.err, "pct", True, hist=ur.get("hist"), hist_d=ur.get("hist_d"),
        ),
        sub=ur_sub,
        hist_label="近一年走勢（月線＋最新價）",
    )

    lme_all = LME.data if isinstance(LME.data, dict) else {}

    def _lme_row(key, row_id, name, base_tip, comex_sym, comex_to_ton=1.0, digits=0):
        q = lme_all.get(key) or {}
        tip_s = base_tip
        if q.get("cash") is not None:
            tip_s += f"\nLME 現貨結算價：{q['cash']:,.2f} 美元/公噸（主價顯示國際最常看的 3 個月期貨價）。"
        if q.get("stock") is not None:
            tip_s += f"\nLME 交易所庫存：{q['stock']:,} 公噸。"
        if comex_sym:
            cq = yq(comex_sym)
            if q.get("price") and cq.get("price"):
                us_ton = cq["price"] * comex_to_ton
                spread_pct = (us_ton / q["price"] - 1) * 100
                sign = "+" if spread_pct >= 0 else ""
                tip_s += (
                    f"\n紐約最新 vs 倫敦官方價差：紐約期貨換算約 {us_ton:,.0f} 美元/公噸，"
                    f"相對倫敦{('溢價' if spread_pct >= 0 else '折價')} {sign}{spread_pct:.1f}%（含盤中時間差）。"
                )
        tip_s += "\n資料來自德國金屬貿易商 Westmetall（每個倫敦交易日更新官方收盤價，非盤中即時）。"
        return dict(
            row(
                row_id, name, LME_URLS[key], tip_s,
                q.get("price"), digits, "", q.get("pct"),
                ts_of(q["date"]) if q.get("date") else None,
                LME.err, "pct", True, hist=q.get("hist"), hist_d=q.get("hist_d"),
            ),
            sub="$/公噸",
            hist_label="近一年走勢（週線）",
        )

    lme_cu_row = _lme_row(
        "cu", "lme_cu", "銅（倫敦 LME）",
        "倫敦金屬交易所（LME）3 個月銅期貨，代表美國以外的國際主要基準銅價，最能反映全球真實供需。",
        "HG=F", comex_to_ton=2204.62262, digits=0,
    )
    lme_al_row = _lme_row(
        "al", "lme_al", "鋁（倫敦 LME）",
        "倫敦金屬交易所（LME）3 個月鋁期貨，代表美國以外的國際主要基準鋁價，最能反映全球真實供需。",
        None, digits=0,
    )

    # 銅（紐約 COMEX）由美元/磅自動換算成美元/公噸，方便直接與倫敦 LME 比較
    LB_PER_TON = 2204.62262
    hg_q = yq("HG=F")
    hg_tip = "美國市場的銅期貨，工業用量大、常拿來看景氣。遇到美國關稅預期或搶運囤貨時，會比倫敦銅明顯貴出一截。"
    if hg_q.get("price") is not None:
        hg_val = hg_q["price"] * LB_PER_TON
        hg_tip += f"\n原報價 {hg_q['price']:.3f} 美元/磅，已自動乘上 2,204.62 換算成美元/公噸，方便與下方倫敦 LME 銅直接比較。"
    else:
        hg_val = None
    if hg_q.get("prev_date") and hg_q.get("price") is not None:
        hg_tip += f"\n漲跌是和 {hg_q['prev_date'][5:].replace('-', '/')} 的收盤比。"
    hg_hist = [[d, round(v * LB_PER_TON, 0)] for d, v in (YHIST.get("HG=F") or []) if v is not None]
    hg_hist_d = [[d, round(v * LB_PER_TON, 0)] for d, v in (YHIST_D.get("HG=F") or []) if v is not None]
    comex_cu_row = dict(
        row("HG=F", "銅（紐約 COMEX）", "COMEX:HG1!", hg_tip, hg_val, 0, "", hg_q.get("pct"), hg_q.get("t"), hg_q.get("err"), hist=hg_hist, hist_d=hg_hist_d),
        sub="$/公噸",
    )

    # 美倫銅價差（嚴格對齊同一交易日收盤：紐約 COMEX 日收盤 − 倫敦 LME 日收盤，避免盤中時間差誤判）
    lme_cu_q = lme_all.get("cu") or {}
    lme_cu_hd = dict(lme_cu_q.get("hist_d") or [])
    hg_hd_map = dict(hg_hist_d)
    common_cu_days = sorted(set(lme_cu_hd.keys()) & set(hg_hd_map.keys()))
    cu_spread_hd = [[d, round(hg_hd_map[d] - lme_cu_hd[d], 1)] for d in common_cu_days]
    # 週線取每週最後一個共同交易日
    cu_spread_wk_map = {}
    for d, v in cu_spread_hd:
        iso = dt.date.fromisoformat(d).isocalendar()
        cu_spread_wk_map[(iso[0], iso[1])] = [d, v]
    cu_spread_h = [cu_spread_wk_map[k] for k in sorted(cu_spread_wk_map.keys())]
    if common_cu_days:
        last_d = common_cu_days[-1]
        c_close = hg_hd_map[last_d]
        l_close = lme_cu_hd[last_d]
        sp_ton = c_close - l_close
        sp_lb = sp_ton / LB_PER_TON
        sp_pct = (c_close / l_close - 1) * 100 if l_close else 0.0
        sp_sign = "+" if sp_ton >= 0 else ""
        sp_tip = (
            f"嚴格對齊同一交易日（{last_d}）收盤計算：紐約 COMEX 收盤 − 倫敦 LME 官方收盤，消除盤中時間差。\n"
            f"・{last_d} 紐約 COMEX：{c_close:,.0f} 美元/公噸（{c_close / LB_PER_TON:.3f} 美元/磅）\n"
            f"・{last_d} 倫敦 LME：{l_close:,.1f} 美元/公噸（{l_close / LB_PER_TON:.3f} 美元/磅）\n"
            f"・同日價差：{sp_sign}{sp_ton:,.0f} 美元/公噸（約 {sp_sign}{sp_lb:.2f} 美元/磅，{sp_sign}{sp_pct:.2f}%）\n"
            "關稅觀察線：連續守在 +770 美元/公噸（+0.35 美元/磅）以上代表美國關稅溢價具實質支撐；點開可看近一年走勢。"
        )
        cu_spread_row = dict(
            row(
                "cu_spread", "　美倫銅價差", "", sp_tip,
                sp_ton, 0, "", None, ts_of(last_d), None,
                "signed", True, hist=cu_spread_h, hist_d=cu_spread_hd,
            ),
            sub="同日 $/公噸",
            hist_label="近一年同日收盤價差（美元/公噸）",
        )
    else:
        cu_spread_row = dict(
            row("cu_spread", "　美倫銅價差", "", "紐約 COMEX 與倫敦 LME 同日收盤價差（資料不足時暫停顯示）。", err=LME.err or hg_q.get("err"), kind="signed", day_only=True),
            sub="同日 $/公噸",
        )

    # 美國本土鋁價（同日對齊：倫敦 LME 官方收盤 ＋ 美國中西部鋁溢價 COMEX AUP=F）與美倫鋁價差
    aup_q = yq("AUP=F")
    aup_hist_d = [[d, round(v * LB_PER_TON, 1)] for d, v in (YHIST_D.get("AUP=F") or []) if v is not None]
    aup_hist = [[d, round(v * LB_PER_TON, 1)] for d, v in (YHIST.get("AUP=F") or []) if v is not None]
    lme_al_q = lme_all.get("al") or {}
    lme_al_hd = dict(lme_al_q.get("hist_d") or [])
    aup_hd_map = dict(aup_hist_d)
    common_al_days = sorted(set(lme_al_hd.keys()) & set(aup_hd_map.keys()))
    us_al_hd = [[d, round(lme_al_hd[d] + aup_hd_map[d], 1)] for d in common_al_days]
    us_al_wk_map = {}
    for d, v in us_al_hd:
        iso = dt.date.fromisoformat(d).isocalendar()
        us_al_wk_map[(iso[0], iso[1])] = [d, v]
    us_al_h = [us_al_wk_map[k] for k in sorted(us_al_wk_map.keys())]
    if common_al_days:
        al_last_d = common_al_days[-1]
        al_lme_c = lme_al_hd[al_last_d]
        al_prem_c = aup_hd_map[al_last_d]
        al_us_c = al_lme_c + al_prem_c
        al_us_pct = ((us_al_hd[-1][1] / us_al_hd[-2][1] - 1) * 100) if len(us_al_hd) >= 2 and us_al_hd[-2][1] else None
        al_prem_pct = (al_prem_c / al_lme_c * 100) if al_lme_c else 0.0
        al_us_tip = (
            f"美國本土實際到廠鋁價（All-in）推算，嚴格對齊同一交易日（{al_last_d}）收盤計算：\n"
            f"・{al_last_d} 倫敦 LME 基準：{al_lme_c:,.0f} 美元/公噸\n"
            f"・{al_last_d} 美國中西部溢價：+{al_prem_c:,.0f} 美元/公噸（約 {al_prem_c / LB_PER_TON:.3f} 美元/磅）\n"
            f"・合計美國本土鋁價：{al_us_c:,.0f} 美元/公噸（相對倫敦溢價 +{al_prem_pct:.1f}%）\n"
            "說明：此口徑與美國鋁業（Alcoa）、世紀鋁業（Century Aluminum）等美國本土鋁廠實際售價基準一致，能真實反映美國鋁關稅與本土供需。"
        )
        us_al_row = dict(
            row(
                "us_al", "鋁（美國本土推算）", "", al_us_tip,
                al_us_c, 0, "", al_us_pct, ts_of(al_last_d), None,
                "pct", True, hist=us_al_h, hist_d=us_al_hd,
            ),
            sub="$/公噸",
            hist_label="近一年美國本土推算鋁價（美元/公噸）",
        )
    else:
        us_al_row = dict(
            row("us_al", "鋁（美國本土推算）", "", "倫敦 LME 鋁價加上美國中西部鋁溢價（資料不足時暫停顯示）。", err=LME.err or aup_q.get("err"), kind="pct", day_only=True),
            sub="$/公噸",
        )

    aup_val = aup_q["price"] * LB_PER_TON if aup_q.get("price") is not None else None
    aup_tip = (
        "美國中西部鋁交易溢價期貨（COMEX AUP），代表將鋁交貨至美國中西部並完稅後的加價幅度，即美國本土鋁價高於倫敦 LME 基礎鋁價的真實價差。"
    )
    if aup_q.get("price") is not None:
        aup_tip += f"\n原報價 {aup_q['price']:.3f} 美元/磅，已自動乘上 2,204.62 換算成美元/公噸。"
    if common_al_days and lme_al_hd[common_al_days[-1]]:
        _d = common_al_days[-1]
        _p = aup_hd_map[_d] / lme_al_hd[_d] * 100
        aup_tip += f"\n最近同日（{_d}）相對倫敦 LME 官方鋁價溢價約 +{_p:.1f}%。"
    if aup_q.get("prev_date") and aup_q.get("price") is not None:
        aup_tip += f"\n漲跌是和 {aup_q['prev_date'][5:].replace('-', '/')} 的收盤比。"
    aup_tip += "\n註：傳統紐約 COMEX 鋁期貨（ALI）為未完稅保稅倉交割、價格幾乎等同倫敦 LME，故本看板改以中西部溢價追蹤美國關稅價差。"
    al_spread_row = dict(
        row(
            "al_spread", "　美倫鋁價差", "COMEX:AUP1!", aup_tip,
            aup_val, 0, "", aup_q.get("pct"), aup_q.get("t"), aup_q.get("err"),
            "signed", False, hist=aup_hist, hist_d=aup_hist_d,
        ),
        sub="中西部 $/公噸",
        hist_label="近一年美國中西部鋁溢價（美元/公噸）",
    )

    # 天然氣（歐洲 TTF）由歐元/MWh 自動換算成美元/MMBtu，方便直接與美國 HH 比較
    MMBTU_PER_MWH = 3.412141633
    ttf_q = yq("TTF=F")
    eur_q = yq("EURUSD=X")
    ng_q = yq("NG=F")
    ttf_tip = "荷蘭 TTF 歐洲天然氣基準期貨。天然氣跨洲運輸成本高，歐洲與亞洲氣價常和美國脫鉤，更能反映歐洲能源壓力與全球 LNG 搶氣狀況。"
    if ttf_q.get("price") is not None and eur_q.get("price"):
        fx_eur = eur_q["price"]
        ttf_val = ttf_q["price"] * fx_eur / MMBTU_PER_MWH
        ttf_sub = f"$/MMBtu · {ttf_q['price']:.1f}€"
        ttf_tip += f"\n原報價 {ttf_q['price']:.2f} 歐元/MWh，依匯率 1 歐元＝{fx_eur:.4f} 美元與 1 MWh＝3.412 MMBtu 自動換算成美元/MMBtu。"
        if ng_q.get("price"):
            ratio = ttf_val / ng_q["price"]
            ttf_tip += f"\n目前約為美國天然氣（{ng_q['price']:.3f} $/MMBtu）的 {ratio:.1f} 倍。"
        eur_h = dict(YHIST.get("EURUSD=X") or [])
        eur_hd = dict(YHIST_D.get("EURUSD=X") or [])
        ttf_hist = [[d, round(v * eur_h.get(d, fx_eur) / MMBTU_PER_MWH, 2)] for d, v in (YHIST.get("TTF=F") or []) if v is not None]
        ttf_hist_d = [[d, round(v * eur_hd.get(d, fx_eur) / MMBTU_PER_MWH, 2)] for d, v in (YHIST_D.get("TTF=F") or []) if v is not None]
    else:
        ttf_val = ttf_q.get("price")
        ttf_sub = "歐元/MWh"
        ttf_hist = YHIST.get("TTF=F")
        ttf_hist_d = YHIST_D.get("TTF=F")
    if ttf_q.get("prev_date") and ttf_q.get("price") is not None:
        ttf_tip += f"\n漲跌依原歐元報價計算，和 {ttf_q['prev_date'][5:].replace('-', '/')} 的收盤比。"
    ttf_row = dict(
        row("TTF=F", "歐天然氣 TTF", "ICEENDEX:TTF1!", ttf_tip, ttf_val, 2, "", ttf_q.get("pct"), ttf_q.get("t"), ttf_q.get("err"), hist=ttf_hist, hist_d=ttf_hist_d),
        sub=ttf_sub,
    )

    dram_all = DRAM.data or {}
    dram_items_data = dram_all.get("items") or {}

    def drow(spec):
        key, name, sub_u, digits, _kw, _sec, tip_s = spec
        q = dram_items_data.get(key)
        if not q:
            return dict(row(key, name, "https://www.dramexchange.com/", tip_s, digits=digits, err=DRAM.err, day_only=True), sub=sub_u)
        full_tip = tip_s
        if q.get("low") is not None and q.get("high") is not None:
            full_tip += f"\n最新現貨區間：{q['low']:,.2f}～{q['high']:,.2f} 美元（均價 {q['price']:,.3f}）。"
        full_tip += "\n註：現貨價偏向通路成交，通常領先合約價 1～2 個月；不含 HBM 長約。"
        dt_ts = ts_of(q["date"], q.get("time") or "") if q.get("date") else None
        return dict(
            row(
                key, name, "https://www.dramexchange.com/", full_tip,
                q.get("price"), digits, "", q.get("pct"), dt_ts, DRAM.err, "pct", True,
                hist=q.get("hist"), hist_d=q.get("hist_d"),
            ),
            sub=sub_u,
            hist_label="近一年現貨走勢（DRAMeXchange）",
        )

    taiex = (MIS.data or {}).get("taiex")
    if taiex and taiex.get("price") is not None:
        twii_tip = "台灣證券交易所加權股價指數（大盤），台積電權重最大。\n最新報價來自證交所即時行情，走勢線來自 Yahoo 財經。"
        if taiex.get("chg") is not None:
            twii_tip += f"\n今日漲跌點數：{taiex['chg']:+,.2f} 點。"
        twii_row = row(
            "^TWII", "台股加權指數", "TWSE:TAIEX", twii_tip,
            taiex["price"], 2, "", taiex.get("pct"),
            ts_of(taiex["date"], taiex.get("time") or "") if taiex.get("date") else None,
            MIS.err, "pct", False,
            hist=YHIST.get("^TWII"), hist_d=YHIST_D.get("^TWII"),
        )
    else:
        twii_row = yrow("^TWII", "台股加權指數", "TWSE:TAIEX", "台灣證券交易所加權股價指數（大盤），台積電權重最大。")

    y_info = {"src": "Yahoo", "note": "可能延遲 10～20 分鐘"}
    return [
        dict(y_info, title="亞股、期貨、比特幣", rows=[
            twii_row,
            yrow("^N225", "日經 225", "TVC:NI225", "日本最有代表性的 225 檔股票。"),
            yrow("^KS11", "韓國 KOSPI", "KRX:KOSPI", "韓國大盤，三星和 SK 海力士占很大。"),
            yrow("NQ=F", "小那斯達克期貨", "CME_MINI:NQ1!", "美國科技股的期貨，幾乎整天交易，可以先看出美股開盤前的方向。"),
            yrow("BTC-USD", "比特幣（美元）", "COINBASE:BTCUSD", "24 小時交易，常被當成市場敢不敢冒險的溫度計。", 0),
        ]),
        {"title": "台股資金", "src": "證交所", "note": "法人每天收盤後公布", "rows": [
            adr,
            irow("total", "三大法人合計", "外資、投信、自營商當天買進減賣出的總額。正的是買超。"),
            irow("foreign", "　外資", "國外的基金和機構，對大型股影響最大。"),
            irow("trust", "　投信", "台灣的基金公司。"),
            irow("dealer", "　自營商", "券商拿自己的錢買賣。"),
        ]},
        dict(y_info, title="匯率", rows=[
            yrow("TWD=X", "美元兌台幣", "FX_IDC:USDTWD", "1 美元換多少台幣。數字變大代表台幣貶值。", 3),
            cross("CNY=X", "人民幣兌台幣", "FX_IDC:CNYTWD", "1 人民幣換多少台幣，由兩個美元匯率換算。", 3),
            cross("JPY=X", "日圓兌台幣", "FX_IDC:JPYTWD", "1 日圓換多少台幣，由兩個美元匯率換算。", 4),
            yrow("DX-Y.NYB", "美元指數", "TVC:DXY", "美元對六種主要貨幣的強弱。變大代表美元變強。"),
        ]),
        dict(y_info, title="利率與市場緊張程度", rows=[
            yrow("^TNX", "美國 10 年期利率", "TVC:US10Y", "美國政府借 10 年要付的利息。上升時，股票（尤其科技股）通常比較有壓力。\n右邊是和前一天差幾個百分點。", 2, "%", "diff"),
            us2,
            yrow("^VIX", "VIX 恐慌指數", "TVC:VIX", "市場預期美股未來一個月的震盪程度。20 以下算平靜，30 以上代表很緊張。"),
        ]),
        dict(y_info, title="能源", rows=[
            yrow("CL=F", "WTI 原油", "NYMEX:CL1!", "美國的原油期貨。", 2, sub="美元/桶"),
            yrow("BZ=F", "布蘭特原油", "NYMEX:BZ1!", "歐洲和亞洲多半看這個油價。", 2, sub="美元/桶"),
            yrow("NG=F", "美天然氣 HH", "NYMEX:NG1!", "美國亨利港（Henry Hub）天然氣期貨，反映美國本土供需與氣候。MMBtu 為百萬英熱單位；月底換月時報價可能跳空。", 3, sub="$/MMBtu"),
            ttf_row,
            yrow("RB=F", "汽油 RBOB", "NYMEX:RB1!", "美國的汽油期貨。", 3, sub="美元/加侖"),
            ur_row,
        ]),
        dict(y_info, title="金屬", rows=[
            yrow("GC=F", "黃金", "COMEX:GC1!", "大家不安時常買的避險商品。", 1, sub="美元/盎司"),
            yrow("SI=F", "白銀", "COMEX:SI1!", "一半像黃金，一半是工業用料。", 2, sub="美元/盎司"),
            yrow("PL=F", "白金", "NYMEX:PL1!", "汽車觸媒和首飾會用到。", 1, sub="美元/盎司"),
            yrow("PA=F", "鈀金", "NYMEX:PA1!", "主要用在汽油車排氣觸媒轉化器，也用在電子元件和化工觸媒。", 1, sub="美元/盎司"),
            comex_cu_row,
            lme_cu_row,
            cu_spread_row,
            us_al_row,
            lme_al_row,
            al_spread_row,
        ]),
        {"title": "稀土", "src": "中國稀土協會", "note": "人民幣/公斤・每個工作日", "retry": None,
         "rows": [rrow(c) for c in RARE_ITEMS],
         "spark": {"title": "中國稀土價格綜合指數（近一年）", "points": ra.get("index") or []}},
        {"title": "記憶體現貨", "src": "DRAMeXchange", "note": "美元・MU / SNDK / SKHY 景氣指標",
         "rows": [drow(spec) for spec in DRAM_ITEMS]},
        dict(y_info, title="農產品", rows=[
            yrow("ZC=F", "玉米", "CBOT:ZC1!", "飼料的主要原料。1 蒲式耳玉米大約 25 公斤。", 2, sub="美分/蒲式耳"),
            yrow("ZW=F", "小麥", "CBOT:ZW1!", "麵粉的原料。1 蒲式耳小麥大約 27 公斤。", 2, sub="美分/蒲式耳"),
            yrow("ZS=F", "黃豆", "CBOT:ZS1!", "沙拉油和飼料的原料。1 蒲式耳黃豆大約 27 公斤。", 2, sub="美分/蒲式耳"),
            yrow("KC=F", "咖啡", "ICEUS:KC1!", "阿拉比卡咖啡豆。", 2, sub="美分/磅"),
            yrow("SB=F", "糖", "ICEUS:SB1!", "國際粗糖。", 2, sub="美分/磅"),
        ]),
    ]


def build_charts():
    out = []
    taiex = (MIS.data or {}).get("taiex")
    for sym, name, tv in (
        ("^TWII", "加權指數", "TWSE:TAIEX"),
        ("^IXIC", "那斯達克", "NASDAQ:IXIC"),
        ("^SOX", "費城半導體", "NASDAQ:SOX"),
    ):
        q, bars = yq(sym), [dict(b) for b in YDAILY.get(sym) or []]
        c = {
            "name": name, "tv": tv, "src": "Yahoo",
            "price": q["price"], "chg": None, "pct": q["pct"],
            "t": q["t"], "err": q.get("err"), "bar_err": None if bars else q.get("err"),
        }
        if q["price"] is not None and q.get("prev"):
            c["chg"] = q["price"] - q["prev"]
        if sym == "^TWII":
            if taiex and taiex["price"] is not None:
                c.update({
                    "src": "證交所",
                    "price": taiex["price"], "chg": taiex["chg"], "pct": taiex["pct"],
                    "t": ts_of(taiex["date"], taiex["time"]), "err": MIS.err,
                })
                d = ts_of(taiex["date"])
                if bars and d and taiex["high"] and taiex["low"]:
                    day = dt.datetime.fromtimestamp(d, TAIPEI).date()
                    b = {
                        "d": day, "o": taiex["open"] or taiex["price"],
                        "h": taiex["high"], "l": taiex["low"], "c": taiex["price"],
                    }
                    if bars[-1]["d"] == day:
                        bars[-1] = b
                    elif bars[-1]["d"] < day:
                        bars.append(b)
        c["weeks"] = weekly(bars) if bars else []
        c["bars_to"] = bars[-1]["d"].isoformat() if bars else None
        out.append(c)
    return out


# ───────────────────────── 快取讀寫 ─────────────────────────

def load_cache():
    if not CACHE_JSON.exists():
        return
    try:
        raw = json.loads(CACHE_JSON.read_text(encoding="utf-8"))
    except Exception:
        return
    for s in SOURCES + [HALT]:
        s.load_cache(raw.get("sources", {}).get(s.key))
    YQ.update(raw.get("yq") or {})
    YHIST.update(raw.get("yhist") or {})
    YHIST_D.update(raw.get("yhist_d") or {})
    LAST_TRADE.update(raw.get("last_trade") or {})
    for sym, bars in (raw.get("ydaily") or {}).items():
        parsed = []
        for b in bars:
            try:
                parsed.append({
                    "d": dt.date.fromisoformat(b["d"]),
                    "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"],
                })
            except Exception:
                pass
        if parsed:
            YDAILY[sym] = parsed


def save_cache():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ydaily_ser = {
        sym: [
            {"d": b["d"].isoformat(), "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"]}
            for b in bars
        ]
        for sym, bars in YDAILY.items()
    }
    payload = {
        "sources": {s.key: s.to_cache() for s in SOURCES + [HALT]},
        "yq": YQ,
        "yhist": YHIST,
        "yhist_d": YHIST_D,
        "ydaily": ydaily_ser,
        "last_trade": LAST_TRADE,
    }
    CACHE_JSON.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def run_source(src: Source, fn):
    try:
        fn()
        print(f"[twboard] {src.key}: OK")
    except FetchError as e:
        src.bad(e)
        print(f"[twboard] {src.key}: FAIL ({e})")
    except Exception as e:
        src.bad("程式處理這份資料時出錯")
        print(f"[twboard] {src.key}: ERROR ({e})")
        traceback.print_exc()


def _norm_ymd(s: str | None) -> str:
    if not s:
        return ""
    s = str(s).strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return s[:10]


def update_sparklines(heats: dict):
    """抓熱力圖所有不重複台美股近 1 年日收盤價，寫入 data/sparklines.json。
    平日盤中不重抓（僅於新交易日或有新換入個股時補抓），節省雲端請求與執行時間。"""
    t0 = time.time()
    # 收集所有不重複個股代碼與對應 Yahoo 代號
    sym_map: dict[str, tuple[str, bool]] = {}  # code -> (yahoo_sym, is_us)
    tw_cur_date = ""
    us_cur_date = ""
    for h in (heats or {}).values():
        is_us = bool(h.get("us"))
        hd = _norm_ymd(h.get("date"))
        if is_us and hd > us_cur_date:
            us_cur_date = hd
        elif not is_us and hd > tw_cur_date:
            tw_cur_date = hd
        for tile in (h.get("tiles") or []):
            code = tile.get("code")
            if not code:
                continue
            if is_us:
                ysym = code.replace(".", "-")
            else:
                suffix = ".TWO" if tile.get("market") == "TPEX" else ".TW"
                ysym = f"{code}{suffix}"
            sym_map[code] = (ysym, is_us)

    if not sym_map:
        return

    # 讀入既有 sparklines.json（若存在）
    existing: dict[str, list[tuple[str, float]]] = {}
    prev_tw_date = ""
    prev_us_date = ""
    if SPARK_JSON.exists():
        try:
            raw = json.loads(SPARK_JSON.read_text(encoding="utf-8"))
            dates = raw.get("dates") or []
            prev_tw_date = raw.get("tw_date") or ""
            prev_us_date = raw.get("us_date") or ""
            for code, rec in (raw.get("series") or {}).items():
                idxs = rec.get("i") or []
                closes = rec.get("c") or []
                pts = []
                for idx, val in zip(idxs, closes):
                    if 0 <= idx < len(dates) and val is not None:
                        pts.append((dates[idx], float(val)))
                if pts:
                    existing[code] = pts
        except Exception:
            pass

    force = os.environ.get("FORCE_SPARKLINES") == "1"
    need_tw = force or not prev_tw_date or (tw_cur_date and tw_cur_date > prev_tw_date)
    need_us = force or not prev_us_date or (us_cur_date and us_cur_date > prev_us_date)

    to_fetch: list[tuple[str, str, bool]] = []
    for code, (ysym, is_us) in sorted(sym_map.items()):
        if code not in existing or (is_us and need_us) or (not is_us and need_tw):
            to_fetch.append((code, ysym, is_us))

    if not to_fetch and SPARK_JSON.exists():
        print(f"[twboard] sparklines: up-to-date ({len(existing)} stocks, 0 requests)")
        return

    opener, _ = make_opener()
    us_tz = dt.timezone(dt.timedelta(hours=-5))
    ysym_to_meta = {ysym: (code, is_us) for code, ysym, is_us in to_fetch}
    ysyms = [ysym for _, ysym, _ in to_fetch]
    fetched_ok = 0

    for i in range(0, len(ysyms), 20):
        batch = ysyms[i:i + 20]
        q = ",".join(urllib.parse.quote(s, safe="") for s in batch)
        url = f"https://query1.finance.yahoo.com/v8/finance/spark?symbols={q}&range=1y&interval=1d"
        try:
            js = get_json(opener, url, timeout=20)
        except Exception as e:
            print(f"[twboard] sparklines batch {i//20 + 1} FAIL: {e}")
            continue
        if not isinstance(js, dict):
            continue
        for ysym, rec in js.items():
            meta = ysym_to_meta.get(ysym)
            if not meta or not isinstance(rec, dict):
                continue
            code, is_us = meta
            ts_list = rec.get("timestamp") or []
            cl_list = rec.get("close") or []
            tz = us_tz if is_us else TAIPEI
            by_day: dict[str, float] = {}
            for ts, cl in zip(ts_list, cl_list):
                if ts is None or cl is None:
                    continue
                try:
                    val = round(float(cl), 2)
                    if math.isnan(val) or math.isinf(val) or val <= 0:
                        continue
                    d_str = dt.datetime.fromtimestamp(int(ts), tz).strftime("%Y-%m-%d")
                    by_day[d_str] = val
                except Exception:
                    continue
            if len(by_day) >= 2:
                existing[code] = sorted(by_day.items())
                fetched_ok += 1

    # 只保留目前熱力圖成分股，並壓縮成共用 dates 索引表
    active_series = {c: existing[c] for c in sym_map if c in existing}
    all_dates = sorted({d for pts in active_series.values() for d, _ in pts})
    date_idx = {d: idx for idx, d in enumerate(all_dates)}
    packed = {
        code: {
            "i": [date_idx[d] for d, _ in pts],
            "c": [v for _, v in pts],
        }
        for code, pts in sorted(active_series.items())
    }
    payload = {
        "updated_at": now_tw().strftime("%Y-%m-%d %H:%M"),
        "tw_date": tw_cur_date or prev_tw_date,
        "us_date": us_cur_date or prev_us_date,
        "dates": all_dates,
        "series": packed,
    }
    SPARK_JSON.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    print(f"[twboard] sparklines: fetched {fetched_ok}/{len(to_fetch)}, total {len(packed)} stocks in {time.time() - t0:.1f}s")


def main():
    t0 = time.time()
    load_cache()

    # 先並行抓公司基本資料、台股 5 檔 ETF 成分股與美股指數成分股，再抓台股 MIS 與美股批次行情
    with concurrent.futures.ThreadPoolExecutor(max_workers=9) as pool:
        f_sh = pool.submit(run_source, SHARES, fetch_shares)
        f_hd = pool.submit(run_source, HOLDINGS, fetch_holdings)
        f_uhd = pool.submit(run_source, US_HOLDINGS, fetch_us_holdings)
        f_rest = [
            pool.submit(run_source, src, fn)
            for src, fn in (
                (INST, fetch_inst),
                (YAHOO, fetch_yahoo),
                (UST, fetch_ust),
                (RARE, fetch_rare),
                (URANIUM, fetch_uranium),
                (DRAM, fetch_dram),
                (LME, fetch_lme),
            )
        ]
        concurrent.futures.wait([f_sh, f_hd])
        f_mis = pool.submit(run_source, MIS, fetch_mis)
        concurrent.futures.wait([f_uhd])
        f_usq = pool.submit(run_source, US_QUOTES, fetch_us_quotes)
        concurrent.futures.wait(f_rest + [f_mis, f_usq])

    # 若有股票未成交，補查停牌名單
    if MIS.data and any(i["status"] == "none" for i in MIS.data["items"].values()):
        run_source(HALT, fetch_halt)

    save_cache()

    heats = build_heats()
    try:
        update_sparklines(heats)
    except Exception as e:
        print(f"[twboard] sparklines: ERROR ({e})")
        traceback.print_exc()
    snap = {
        "app": APP_MARK,
        "version": VERSION,
        "now": now_ts(),
        "updated_at": now_tw().strftime("%Y-%m-%d %H:%M"),
        "test": False,
        "etfs": ETFS,
        "us_indices": [{"code": u["code"], "name": u["name"], "label": u["label"]} for u in US_INDICES],
        "heat": heats["0050"],
        "heats": heats,
        "groups": build_global(),
        "charts": build_charts(),
        "sources": [s.info() for s in SOURCES],
    }
    OUT_JSON.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
    print(f"[twboard] wrote {OUT_JSON} in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
