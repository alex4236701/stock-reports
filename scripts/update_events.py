import calendar
import concurrent.futures
import http.cookiejar
import json
import re
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
OVERVIEWS_DIR = REPO_ROOT / "data" / "overviews"
REGISTRY_PATH = REPO_ROOT / "data" / "registry.json"
EVENTS_PATH = REPO_ROOT / "data" / "events.json"

HOLDINGS_RAW_URL = "https://raw.githubusercontent.com/alex4236701/sec-radar/main/holdings.txt"
HOLDINGS_LOCAL_PATHS = [
    Path(r"C:\Users\yomin\sec-radar\holdings.txt"),
    Path(r"C:\Users\yomin\OneDrive\Desktop\sec-radar-main\holdings.txt"),
]
US_RESEARCH_DIR = Path(r"C:\Users\yomin\OneDrive\Desktop\美股個股 基本面研究PDF資料")
TW_RESEARCH_DIR = Path(r"C:\Users\yomin\OneDrive\Desktop\台灣個股 基本面研究PDF資料")

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"


def is_tw_ticker(ticker: str) -> bool:
    return bool(re.fullmatch(r"\d{4,6}[A-Za-z]?", ticker.strip()))


def parse_holdings_text(text: str) -> list[str]:
    out = []
    seen = set()
    for line in text.splitlines():
        s = line.split("#", 1)[0].strip().upper()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def load_holdings() -> tuple[list[str], str]:
    try:
        req = urllib.request.Request(HOLDINGS_RAW_URL, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=10) as resp:
            txt = resp.read().decode("utf-8", errors="ignore")
        items = parse_holdings_text(txt)
        if items:
            return items, "sec-radar GitHub"
    except Exception as e:
        print(f"[WARN] Could not fetch remote holdings.txt: {e}")

    for p in HOLDINGS_LOCAL_PATHS:
        if p.exists():
            items = parse_holdings_text(p.read_text(encoding="utf-8", errors="ignore"))
            if items:
                return items, f"local ({p.name})"

    if EVENTS_PATH.exists():
        try:
            old = json.loads(EVENTS_PATH.read_text(encoding="utf-8"))
            if old.get("holdings"):
                return old["holdings"], "cached"
        except Exception:
            pass
    return [], "none"


def last_day_of_month(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def safe_date(y: int, m: int, d: int) -> str:
    m = max(1, min(12, m))
    d = max(1, min(last_day_of_month(y, m), d))
    return date(y, m, d).isoformat()


def parse_timeline_date(raw: str) -> dict:
    """
    Parse both exact (YYYY-MM-DD, optionally with 估/前/前後) and fuzzy dates
    (e.g. '2027-01 上旬', '2027-01 初–02 初', '2027-02 中', '2027-03', '2027 Q1').
    Returns dict with:
      date_kind: 'exact' | 'fuzzy'
      sort_date: 'YYYY-MM-DD'
      window_start: 'YYYY-MM-DD'
      window_end: 'YYYY-MM-DD'
      is_est: bool
      date_note: str
    """
    s = str(raw or "").strip()
    is_est = any(k in s for k in ("估", "前後", "左右", "約", "暫定", "預計"))

    # 1. Exact YYYY-MM-DD (possibly with prefix/suffix like 前, 前後, (估))
    m_exact = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m_exact:
        y, mo, d = int(m_exact.group(1)), int(m_exact.group(2)), int(m_exact.group(3))
        iso = safe_date(y, mo, d)
        note = ""
        if "前" in s and "前後" not in s:
            note = "截止前"
        elif "前後" in s:
            note = "前後"
        elif is_est:
            note = "預估"
        # Check if there's a second date range like 2027-01-10–2027-01-15
        rest = s[m_exact.end():]
        m_end = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", rest)
        end_iso = iso
        if m_end:
            end_iso = safe_date(int(m_end.group(1)), int(m_end.group(2)), int(m_end.group(3)))
        return {
            "date_kind": "exact",
            "sort_date": iso,
            "window_start": iso,
            "window_end": end_iso,
            "is_est": is_est,
            "date_note": note,
        }

    # 2. Cross-month range like '2027-01 初–02 初' or '2027-01–03' or '2027-04 / 07（估）'
    m_ym = re.search(r"(\d{4})[-/](\d{1,2})", s)
    if m_ym:
        y = int(m_ym.group(1))
        mo = int(m_ym.group(2))
        rest = s[m_ym.end():]

        # Range to another month: e.g. –02 初 or -03 or ~02
        m_range = re.search(r"[–\-~至到]\s*(\d{1,2})(?:\s*(初|上旬|中旬|中|下旬|底))?", rest)
        if m_range:
            mo2 = int(m_range.group(1))
            y2 = y if mo2 >= mo else y + 1
            sub2 = m_range.group(2) or ""
            start_d = 1
            if "中" in rest[:m_range.start()]:
                start_d = 11
            elif "下" in rest[:m_range.start()] or "底" in rest[:m_range.start()]:
                start_d = 21
            if sub2 in ("初", "上旬"):
                end_d = 10
            elif sub2 in ("中", "中旬"):
                end_d = 20
            else:
                end_d = last_day_of_month(y2, mo2)
            ws = safe_date(y, mo, start_d)
            we = safe_date(y2, mo2, end_d)
            return {
                "date_kind": "fuzzy",
                "sort_date": ws,
                "window_start": ws,
                "window_end": we,
                "is_est": True,
                "date_note": "區間",
            }

        # Single month with part of month
        if "上中旬" in rest:
            ws, we = safe_date(y, mo, 1), safe_date(y, mo, 20)
        elif "中下旬" in rest:
            ws, we = safe_date(y, mo, 11), safe_date(y, mo, last_day_of_month(y, mo))
        elif "上旬" in rest or "初" in rest:
            ws, we = safe_date(y, mo, 1), safe_date(y, mo, 10)
        elif "中旬" in rest or "中" in rest:
            ws, we = safe_date(y, mo, 11), safe_date(y, mo, 20)
        elif "下旬" in rest or "底" in rest:
            ws, we = safe_date(y, mo, 21), safe_date(y, mo, last_day_of_month(y, mo))
        else:
            ws, we = safe_date(y, mo, 1), safe_date(y, mo, last_day_of_month(y, mo))

        return {
            "date_kind": "fuzzy",
            "sort_date": ws,
            "window_start": ws,
            "window_end": we,
            "is_est": True,
            "date_note": "區間",
        }

    # 3. Quarter like 2027 Q1 / 2027-Q2 / 2027 H1
    m_q = re.search(r"(\d{4})\s*[-/]?\s*Q([1-4])", s, re.I)
    if m_q:
        y, q = int(m_q.group(1)), int(m_q.group(2))
        m1 = (q - 1) * 3 + 1
        m2 = m1 + 2
        ws = safe_date(y, m1, 1)
        we = safe_date(y, m2, last_day_of_month(y, m2))
        return {
            "date_kind": "fuzzy",
            "sort_date": ws,
            "window_start": ws,
            "window_end": we,
            "is_est": True,
            "date_note": "季度",
        }

    m_h = re.search(r"(\d{4})\s*[-/]?\s*H([12])", s, re.I)
    if m_h:
        y, h = int(m_h.group(1)), int(m_h.group(2))
        m1, m2 = (1, 6) if h == 1 else (7, 12)
        ws = safe_date(y, m1, 1)
        we = safe_date(y, m2, last_day_of_month(y, m2))
        return {
            "date_kind": "fuzzy",
            "sort_date": ws,
            "window_start": ws,
            "window_end": we,
            "is_est": True,
            "date_note": "半年",
        }

    m_y = re.search(r"(20\d{2})", s)
    if m_y:
        y = int(m_y.group(1))
        return {
            "date_kind": "fuzzy",
            "sort_date": f"{y}-01-01",
            "window_start": f"{y}-01-01",
            "window_end": f"{y}-12-31",
            "is_est": True,
            "date_note": "年度",
        }

    return {
        "date_kind": "fuzzy",
        "sort_date": "2099-12-31",
        "window_start": "2099-12-31",
        "window_end": "2099-12-31",
        "is_est": True,
        "date_note": "待定",
    }


def classify_event(text: str) -> str:
    s = str(text or "")
    # Order matters: earnings & policy are highest signal
    if any(k in s for k in (
        "財報", "法說", "業績", "財測", "季報", "年報", "10-K", "10-Q",
        "Earnings", "earnings", "會計季度結束"
    )):
        return "earnings"
    if any(k in s for k in (
        "301", "關稅", "商務部", "出口管制", "管制", "最高法院", "ITC", "法院",
        "訴訟", "裁決", "聽證會", "意見截止", "國會", "參議院", "法案", "反壟斷",
        "監管", "FDA", "SEC", "抵稅", "投資抵減", "審查", "司法部", "DOJ", "FTC",
        "判決", "專利案", "政府", "歐盟", "USTR",
        "被告", "原告", "控告", "和解", "仲裁", "侵權", "開庭", "辯論", "上訴"
    )):
        return "policy"
    if any(k in s for k in ("除息", "股利", "配息", "月營收", "營收公告", "配股")):
        return "dividend"
    return "milestone"


def create_yahoo_session():
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    opener.addheaders = [("User-Agent", UA)]
    try:
        opener.open("https://fc.yahoo.com", timeout=10)
    except Exception:
        pass
    crumb = opener.open(
        "https://query2.finance.yahoo.com/v1/test/getcrumb", timeout=10
    ).read().decode("utf-8").strip()
    return opener, crumb


def fetch_yahoo_calendar_one(opener, crumb: str, ticker: str) -> dict:
    syms = [f"{ticker}.TW", f"{ticker}.TWO"] if is_tw_ticker(ticker) else [ticker]
    for sym in syms:
        url = (
            f"https://query2.finance.yahoo.com/v10/finance/quoteSummary/"
            f"{urllib.parse.quote(sym)}?modules=calendarEvents&crumb={urllib.parse.quote(crumb)}"
        )
        try:
            with opener.open(url, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            res = (data.get("quoteSummary") or {}).get("result") or []
            if not res:
                continue
            ce = res[0].get("calendarEvents") or {}
            earn_list = (ce.get("earnings") or {}).get("earningsDate") or []
            earn_dates = [e.get("fmt") for e in earn_list if isinstance(e, dict) and e.get("fmt")]
            ex_div = (ce.get("exDividendDate") or {}).get("fmt")
            div_date = (ce.get("dividendDate") or {}).get("fmt")
            if earn_dates or ex_div or div_date:
                return {
                    "earnings": earn_dates,
                    "ex_dividend": ex_div,
                    "dividend_pay": div_date,
                }
        except Exception:
            continue
    return {}


def fetch_all_yahoo_calendars(tickers: list[str]) -> dict:
    try:
        opener, crumb = create_yahoo_session()
    except Exception as e:
        print(f"[WARN] Yahoo session init failed: {e}")
        return {}

    results = {}

    def _worker(t):
        return t, fetch_yahoo_calendar_one(opener, crumb, t)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for t, cal in ex.map(_worker, tickers):
            if cal:
                results[t] = cal
    return results


def load_cached_yahoo() -> dict:
    if not EVENTS_PATH.exists():
        return {}
    try:
        old = json.loads(EVENTS_PATH.read_text(encoding="utf-8"))
        return old.get("yahoo_cache") or {}
    except Exception:
        return {}


def load_cached_tracking() -> dict:
    if not EVENTS_PATH.exists():
        return {}
    try:
        old = json.loads(EVENTS_PATH.read_text(encoding="utf-8"))
        return old.get("tracking_cache") or {}
    except Exception:
        return {}


def parse_tracking_txt(txt: str) -> list[dict]:
    items = []
    blocks = re.split(r"\n(?=\d+\.\s+)", txt)
    for b in blocks:
        m = re.match(r"^(\d+)\.\s+(.+)", b.strip())
        if not m:
            continue
        title = m.group(2).strip()

        def grab(lbl: str) -> str:
            mm = re.search(rf"(?:^|\n)[\s　]*{lbl}[：:]\s*(.+)", b)
            return mm.group(1).strip() if mm else ""

        cur = grab("現況") or grab("目前現況")
        nxt = grab("下次看")
        inv = grab("牽涉") or grab("涉及的資產或業務") or grab("涉及")
        imp = grab("影響") or grab("影響哪幾步")
        if cur or nxt or inv or imp:
            items.append({
                "title": title,
                "status": cur,
                "next": nxt,
                "involves": inv,
                "impact": imp,
            })
    if items:
        return items

    for line in txt.splitlines():
        if "｜" in line and re.match(r"^\s*\d+\s*｜", line):
            parts = [p.strip() for p in line.split("｜")]
            if len(parts) >= 4:
                items.append({
                    "title": parts[1],
                    "status": parts[2] if len(parts) > 2 else "",
                    "next": "",
                    "involves": parts[3] if len(parts) > 3 else "",
                    "impact": parts[4] if len(parts) > 4 else "",
                })
    return items


def load_all_tracking_items(tickers: list[str]) -> dict:
    cached = load_cached_tracking()
    result = dict(cached)
    local_hits = 0
    for t in tickers:
        base = TW_RESEARCH_DIR if is_tw_ticker(t) else US_RESEARCH_DIR
        tdir = base / t
        if not tdir.is_dir():
            continue
        cands = sorted(tdir.glob("*追蹤清單*.txt"))
        if not cands:
            continue
        try:
            txt = cands[-1].read_text(encoding="utf-8", errors="ignore")
            parsed = parse_tracking_txt(txt)
            if parsed:
                result[t] = parsed
                local_hits += 1
        except Exception:
            continue
    if local_hits:
        print(f"[events] loaded tracking details from local research folders: {local_hits} / {len(tickers)} tickers")
    elif result:
        print(f"[events] reusing cached tracking details: {len(result)} tickers")
    return result


def _match_tokens(s: str) -> set[str]:
    s = str(s or "").lower()
    en = set(re.findall(r"[a-z0-9]{2,}", s))
    zh = "".join(re.findall(r"[\u4e00-\u9fff]+", s))
    bi = {zh[i : i + 2] for i in range(len(zh) - 1)}
    return en | bi


def match_tracking_detail(ev_text: str, sort_date: str, date_raw: str, candidates: list[dict]) -> dict | None:
    if not candidates:
        return None
    et = _match_tokens(ev_text)
    best_sc = 0
    best_it = None
    ym = date_raw[:7] if len(date_raw) >= 7 else ""
    for it in candidates:
        hay = f"{it.get('title', '')} {it.get('status', '')} {it.get('next', '')} {it.get('involves', '')}"
        sc = len(et & _match_tokens(hay))
        if sort_date and sort_date in hay:
            sc += 8
        elif ym and ym in hay:
            sc += 3
        if sc > best_sc:
            best_sc = sc
            best_it = it
    if best_sc >= 3 and best_it:
        return {
            "title": best_it.get("title", ""),
            "status": best_it.get("status", ""),
            "involves": best_it.get("involves", ""),
            "impact": best_it.get("impact", ""),
        }
    return None


def main():
    local_only = "--local-only" in sys.argv

    if not OVERVIEWS_DIR.exists():
        print("No overviews directory found.")
        return

    ov_files = sorted(OVERVIEWS_DIR.glob("*.json"))
    overviews = {}
    for p in ov_files:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            t = str(d.get("ticker") or p.stem).upper()
            overviews[t] = d
        except Exception as e:
            print(f"[WARN] Failed reading {p.name}: {e}")

    tickers = sorted(overviews.keys())
    holdings_list, holdings_src = load_holdings()
    holdings_set = set(holdings_list)
    tracking_map = load_all_tracking_items(tickers)

    if local_only:
        yahoo_map = load_cached_yahoo()
        print(f"[events] local-only mode: reusing {len(yahoo_map)} cached Yahoo calendars")
    else:
        yahoo_map = fetch_all_yahoo_calendars(tickers)
        if not yahoo_map:
            yahoo_map = load_cached_yahoo()
        print(f"[events] fetched Yahoo calendars for {len(yahoo_map)} / {len(tickers)} tickers")

    tw_today = datetime.now(timezone(timedelta(hours=8))).date()
    yahoo_cutoff = (tw_today - timedelta(days=7)).isoformat()

    events = []
    # Track report events per ticker so Yahoo dates can enrich or fill gaps without duplicating
    ticker_report_events: dict[str, list[dict]] = {}

    for t in tickers:
        ov = overviews[t]
        cname = ov.get("company_name") or t
        csub = ov.get("subtitle") or ""
        is_hold = t in holdings_set
        tl = ov.get("timeline") or []
        t_cands = tracking_map.get(t, [])
        t_evs = []
        for idx, item in enumerate(tl):
            raw_date = str(item.get("date") or "").strip()
            ev_text = str(item.get("event") or "").strip()
            if not raw_date and not ev_text:
                continue
            parsed = parse_timeline_date(raw_date)
            cat = classify_event(ev_text)
            detail = match_tracking_detail(ev_text, parsed["sort_date"], raw_date, t_cands)
            ev_obj = {
                "id": f"rpt-{t}-{idx}",
                "ticker": t,
                "company_name": cname,
                "company_subtitle": csub,
                "date_raw": raw_date,
                "date_kind": parsed["date_kind"],
                "sort_date": parsed["sort_date"],
                "window_start": parsed["window_start"],
                "window_end": parsed["window_end"],
                "is_est": parsed["is_est"],
                "date_note": parsed["date_note"],
                "category": cat,
                "event": ev_text,
                "detail": detail,
                "source": "report",
                "is_holding": is_hold,
                "yahoo_date": None,
            }
            t_evs.append(ev_obj)
            events.append(ev_obj)
        ticker_report_events[t] = t_evs

    def days_diff(d1: str, d2: str) -> int:
        try:
            return abs((date.fromisoformat(d1) - date.fromisoformat(d2)).days)
        except Exception:
            return 9999

    yahoo_added = 0
    yahoo_linked = 0
    tracking_added = 0

    # Auto-add future exact dates written in tracking list's "下次看：" if not already in report timeline
    for t in tickers:
        ov = overviews[t]
        cname = ov.get("company_name") or t
        csub = ov.get("subtitle") or ""
        is_hold = t in holdings_set
        rep_evs = ticker_report_events.get(t, [])
        t_cands = tracking_map.get(t, [])
        seen_trk_keys = set()
        for it in t_cands:
            nxt = str(it.get("next") or "").strip()
            if not nxt:
                continue
            for m_dt in re.finditer(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", nxt):
                y, mo, d = int(m_dt.group(1)), int(m_dt.group(2)), int(m_dt.group(3))
                iso = safe_date(y, mo, d)
                if iso < yahoo_cutoff:
                    continue
                key = (iso, it.get("title", ""))
                if key in seen_trk_keys:
                    continue
                # Skip if report timeline already covers this date (or same tracking topic within 14 days)
                already = False
                for rev in rep_evs:
                    if rev["date_kind"] == "exact" and days_diff(rev["sort_date"], iso) <= 2:
                        # Same day or adjacent: check if same topic or already matched this tracking item
                        if (rev.get("detail") or {}).get("title") == it.get("title"):
                            already = True
                            break
                        if len(_match_tokens(rev["event"]) & _match_tokens(f"{it.get('title', '')} {nxt}")) >= 2:
                            already = True
                            break
                    elif (rev.get("detail") or {}).get("title") == it.get("title") and rev["date_kind"] == "exact" and days_diff(rev["sort_date"], iso) <= 14:
                        already = True
                        break
                if already:
                    continue
                seen_trk_keys.add(key)
                ev_text = f"{it.get('title', '')}：{nxt}" if it.get("title") else nxt
                cat = classify_event(ev_text)
                ev_obj = {
                    "id": f"trk-{t}-{iso}-{len(seen_trk_keys)}",
                    "ticker": t,
                    "company_name": cname,
                    "company_subtitle": csub,
                    "date_raw": iso,
                    "date_kind": "exact",
                    "sort_date": iso,
                    "window_start": iso,
                    "window_end": iso,
                    "is_est": any(k in nxt for k in ("估", "前後", "約", "暫定")),
                    "date_note": "追蹤清單",
                    "category": cat,
                    "event": ev_text,
                    "detail": {
                        "title": it.get("title", ""),
                        "status": it.get("status", ""),
                        "involves": it.get("involves", ""),
                        "impact": it.get("impact", ""),
                    },
                    "source": "tracking",
                    "is_holding": is_hold,
                    "yahoo_date": None,
                }
                rep_evs.append(ev_obj)
                events.append(ev_obj)
                tracking_added += 1

    for t, cal in yahoo_map.items():
        if t not in overviews:
            continue
        cname = overviews[t].get("company_name") or t
        csub = overviews[t].get("subtitle") or ""
        is_hold = t in holdings_set
        rep_evs = ticker_report_events.get(t, [])

        # 1. Yahoo Earnings Date
        earn_dates = cal.get("earnings") or []
        if earn_dates:
            ed = earn_dates[0]
            ed_end = earn_dates[-1] if len(earn_dates) > 1 else ed
            if ed >= yahoo_cutoff:
                matched = None
                for rev in rep_evs:
                    if rev["category"] != "earnings":
                        continue
                    # Match if exact date within 18 days, or falls inside/near fuzzy window
                    if rev["date_kind"] == "exact" and days_diff(rev["sort_date"], ed) <= 18:
                        matched = rev
                        break
                    if rev["date_kind"] == "fuzzy":
                        if rev["window_start"] <= ed <= rev["window_end"] or days_diff(rev["window_start"], ed) <= 10:
                            matched = rev
                            break
                if matched:
                    matched["yahoo_date"] = ed if ed == ed_end else f"{ed}～{ed_end}"
                    yahoo_linked += 1
                else:
                    disp = ed if ed == ed_end else f"{ed}～{ed_end}"
                    events.append({
                        "id": f"yf-earn-{t}-{ed}",
                        "ticker": t,
                        "company_name": cname,
                        "company_subtitle": csub,
                        "date_raw": disp,
                        "date_kind": "exact",
                        "sort_date": ed,
                        "window_start": ed,
                        "window_end": ed_end,
                        "is_est": ed != ed_end,
                        "date_note": "官方排程" if ed == ed_end else "排程區間",
                        "category": "earnings",
                        "event": f"Yahoo Finance 官方排程：預計公布下一季財報（{disp}）",
                        "detail": None,
                        "source": "yahoo",
                        "is_holding": is_hold,
                        "yahoo_date": disp,
                    })
                    yahoo_added += 1

        # 2. Yahoo Ex-Dividend Date
        ex_div = cal.get("ex_dividend")
        if ex_div and ex_div >= yahoo_cutoff:
            matched = None
            for rev in rep_evs:
                if rev["category"] == "dividend" and "除息" in rev["event"]:
                    if days_diff(rev["sort_date"], ex_div) <= 10:
                        matched = rev
                        break
            if matched:
                if matched["sort_date"] != ex_div:
                    matched["yahoo_date"] = ex_div
                yahoo_linked += 1
            else:
                events.append({
                    "id": f"yf-div-{t}-{ex_div}",
                    "ticker": t,
                    "company_name": cname,
                    "company_subtitle": csub,
                    "date_raw": ex_div,
                    "date_kind": "exact",
                    "sort_date": ex_div,
                    "window_start": ex_div,
                    "window_end": ex_div,
                    "is_est": False,
                    "date_note": "除息日",
                    "category": "dividend",
                    "event": f"Yahoo Finance 官方排程：除息日（{ex_div}）",
                    "detail": None,
                    "source": "yahoo",
                    "is_holding": is_hold,
                    "yahoo_date": ex_div,
                })
                yahoo_added += 1

    events.sort(key=lambda x: (x["sort_date"], 0 if x["date_kind"] == "exact" else 1, 0 if x["is_holding"] else 1, x["ticker"]))

    tw_now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    out = {
        "updated_at": tw_now,
        "holdings_source": holdings_src,
        "holdings": holdings_list,
        "stats": {
            "total": len(events),
            "report_events": sum(1 for e in events if e["source"] == "report"),
            "tracking_added": tracking_added,
            "yahoo_added": yahoo_added,
            "yahoo_linked": yahoo_linked,
            "tickers_covered": len(tickers),
        },
        "yahoo_cache": yahoo_map,
        "tracking_cache": tracking_map,
        "events": events,
    }
    EVENTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    EVENTS_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"[OK] Saved {EVENTS_PATH}: {len(events)} total "
        f"(report={out['stats']['report_events']}, tracking_added={tracking_added}, yahoo_added={yahoo_added}, yahoo_linked={yahoo_linked}, "
        f"holdings={len(holdings_list)} via {holdings_src})"
    )


if __name__ == "__main__":
    main()
