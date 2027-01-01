import concurrent.futures
import http.cookiejar
import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
EVENTS_PATH = REPO_ROOT / "data" / "events.json"
RESULTS_PATH = REPO_ROOT / "data" / "event_results.json"
CIK_CACHE_PATH = REPO_ROOT / "data" / "sec_cik_cache.json"

UA_BROWSER = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
# SEC EDGAR 要求連線標頭附聯絡方式。這個儲存庫是公開的，不把真的信箱寫在這裡：
# 想用自己的信箱，到 GitHub Secrets 新增 SEC_USER_AGENT；沒設就用下面的中性格式。
UA_SEC = os.environ.get("SEC_USER_AGENT") or "StockReports/1.0 research-reports@example.com"

# Plain-Chinese translation for common SEC 8-K item codes
ITEM_8K_MAP = {
    "1.01": "簽署重大協議",
    "1.02": "終止重大協議",
    "1.03": "破產或重整程序",
    "1.05": "重大資安事件",
    "2.01": "完成重大併購或資產處分",
    "2.02": "公布營運成果／財報",
    "2.03": "新增重大債務或表外義務",
    "2.04": "觸發債務加速到期或增加",
    "2.05": "重組或裁員相關成本",
    "2.06": "重大資產減損",
    "3.01": "下市通知或不符合掛牌規定",
    "3.02": "未註冊股權發行（含可轉債／私募）",
    "3.03": "股東權益重大變動",
    "4.01": "更換會計師事務所",
    "4.02": "先前財報不可信賴（重編）",
    "5.01": "公司控制權變更",
    "5.02": "董事或高階主管異動（退休／接班）",
    "5.03": "修改公司章程或會計年度",
    "5.07": "股東會投票結果",
    "7.01": "法規公開揭露（Reg FD／法說簡報）",
    "8.01": "其他重大事件公告",
    "9.01": "附件與財務報表",
}

TRACKED_SEC_FORMS = {
    "8-K", "8-K/A", "6-K", "6-K/A",
    "10-Q", "10-K", "20-F",
    "SC 13D", "SC 13D/A", "S-3", "S-4", "424B5", "424B2",
}


def is_tw_ticker(ticker: str) -> bool:
    return bool(re.fullmatch(r"\d{4,6}[A-Za-z]?", str(ticker or "").strip()))


def taipei_today() -> date:
    return datetime.now(timezone(timedelta(hours=8))).date()


def create_yahoo_session():
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    opener.addheaders = [("User-Agent", UA_BROWSER)]
    try:
        opener.open("https://fc.yahoo.com", timeout=10)
    except Exception:
        pass
    crumb = opener.open(
        "https://query2.finance.yahoo.com/v1/test/getcrumb", timeout=10
    ).read().decode("utf-8").strip()
    return opener, crumb


def fetch_yahoo_earnings_history(opener, crumb: str, ticker: str) -> list[dict]:
    syms = [f"{ticker}.TW", f"{ticker}.TWO"] if is_tw_ticker(ticker) else [ticker]
    for sym in syms:
        url = (
            f"https://query2.finance.yahoo.com/v10/finance/quoteSummary/"
            f"{urllib.parse.quote(sym)}?modules=earningsHistory&crumb={urllib.parse.quote(crumb)}"
        )
        try:
            with opener.open(url, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            res = (data.get("quoteSummary") or {}).get("result") or []
            if not res:
                continue
            hist = (res[0].get("earningsHistory") or {}).get("history") or []
            out = []
            for h in hist:
                if not isinstance(h, dict):
                    continue
                q_fmt = (h.get("quarter") or {}).get("fmt")
                act = (h.get("epsActual") or {}).get("raw")
                est = (h.get("epsEstimate") or {}).get("raw")
                surp = (h.get("surprisePercent") or {}).get("raw")
                if q_fmt and act is not None:
                    out.append({
                        "quarter": q_fmt,
                        "eps_actual": act,
                        "eps_estimate": est,
                        "surprise_pct": surp,
                    })
            if out:
                return out
        except Exception:
            continue
    return []


def load_or_fetch_sec_cik_map() -> dict[str, str]:
    """Load ticker -> 10-digit CIK map from SEC EDGAR (cached for 14 days)."""
    if CIK_CACHE_PATH.exists():
        try:
            cached = json.loads(CIK_CACHE_PATH.read_text(encoding="utf-8"))
            updated = cached.get("updated_date", "")
            if updated and (taipei_today() - date.fromisoformat(updated)).days <= 14:
                return cached.get("map") or {}
        except Exception:
            pass

    url = "https://www.sec.gov/files/company_tickers.json"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA_SEC})
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        cik_map = {}
        for item in raw.values():
            tk = str(item.get("ticker") or "").upper().strip()
            cik_num = item.get("cik_str")
            if tk and cik_num is not None:
                cik_map[tk] = f"{int(cik_num):010d}"
        CIK_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        CIK_CACHE_PATH.write_text(
            json.dumps(
                {"updated_date": taipei_today().isoformat(), "map": cik_map},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return cik_map
    except Exception as e:
        print(f"[WARN] Could not fetch SEC company_tickers.json: {e}")
        if CIK_CACHE_PATH.exists():
            try:
                return json.loads(CIK_CACHE_PATH.read_text(encoding="utf-8")).get("map") or {}
            except Exception:
                pass
        return {}


def fetch_sec_recent_filings(cik10: str, min_date: str, max_date: str) -> list[dict]:
    """Fetch recent SEC filings for a given 10-digit CIK within [min_date, max_date]."""
    url = f"https://data.sec.gov/submissions/CIK{cik10}.json"
    req = urllib.request.Request(url, headers={"User-Agent": UA_SEC})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return []

    recent = (data.get("filings") or {}).get("recent") or {}
    forms = recent.get("form") or []
    dates = recent.get("filingDate") or []
    accs = recent.get("accessionNumber") or []
    docs = recent.get("primaryDocument") or []
    items_list = recent.get("items") or []
    descs = recent.get("primaryDocDescription") or []

    cik_int = str(int(cik10))
    out = []
    n = min(len(forms), len(dates), len(accs))
    for i in range(n):
        f_date = dates[i]
        if f_date < min_date:
            # Filings are reverse-chronological; stop early once older than min_date
            break
        if f_date > max_date:
            continue
        form = str(forms[i] or "").strip()
        if form not in TRACKED_SEC_FORMS:
            continue

        acc_raw = str(accs[i] or "").strip()
        acc_nodash = acc_raw.replace("-", "")
        pdoc = str(docs[i] or "").strip() if i < len(docs) else ""
        filing_url = (
            f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}/{pdoc}"
            if pdoc
            else f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}/"
        )

        raw_items = items_list[i] if i < len(items_list) else []
        if isinstance(raw_items, str):
            raw_items = [x.strip() for x in raw_items.split(",") if x.strip()]
        # Translate 8-K items (skip 9.01 boilerplate if other items exist)
        meaningful_items = [x for x in raw_items if x != "9.01"] or raw_items
        zh_items = [ITEM_8K_MAP[x] for x in meaningful_items if x in ITEM_8K_MAP]
        desc = str(descs[i] or "").strip() if i < len(descs) else ""

        out.append({
            "form": form,
            "date": f_date,
            "items": meaningful_items,
            "items_zh": zh_items,
            "desc": desc,
            "url": filing_url,
        })
    return out


def describe_filing_zh(f: dict) -> str:
    form = f["form"]
    if f.get("items_zh"):
        return f"{form}（{'、'.join(f['items_zh'][:3])}）"
    form_zh = {
        "10-Q": "10-Q（季報）",
        "10-K": "10-K（年報）",
        "20-F": "20-F（外國企業年報）",
        "6-K": "6-K（外國企業重大公告）",
        "8-K": "8-K（重大事件公告）",
        "8-K/A": "8-K/A（重大事件更正）",
        "SC 13D": "SC 13D（大股東持股申報）",
        "SC 13D/A": "SC 13D/A（大股東持股變動）",
        "S-3": "S-3（增資／發債註冊）",
        "424B5": "424B5（增資／發債定價）",
    }.get(form, form)
    return form_zh


def main():
    if not EVENTS_PATH.exists():
        print(f"[ERR] {EVENTS_PATH} not found.")
        return

    ev_data = json.loads(EVENTS_PATH.read_text(encoding="utf-8"))
    events = ev_data.get("events") or []

    today = taipei_today()
    today_iso = today.isoformat()
    lookback_iso = (today - timedelta(days=14)).isoformat()
    keep_cutoff_iso = (today - timedelta(days=60)).isoformat()

    # Load existing results to preserve historical outcomes
    existing_results = {}
    if RESULTS_PATH.exists():
        try:
            old = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))
            for eid, rec in (old.get("results") or {}).items():
                if (rec.get("event_date") or "") >= keep_cutoff_iso:
                    existing_results[eid] = rec
        except Exception:
            pass

    # Filter target events: exact date within [today - 14d, today]
    target_events = [
        e for e in events
        if e.get("date_kind") == "exact"
        and lookback_iso <= (e.get("sort_date") or "") <= today_iso
    ]

    print(f"[INFO] Checking {len(target_events)} recent/today exact events ({lookback_iso} ~ {today_iso})")

    # Identify tickers that need Yahoo earnings history or SEC filings
    earnings_tickers = sorted({
        e["ticker"] for e in target_events
        if e.get("category") == "earnings"
    })
    sec_tickers = sorted({
        e["ticker"] for e in target_events
        if not is_tw_ticker(e["ticker"])
        and e.get("category") in ("earnings", "policy", "milestone")
    })

    # 1. Fetch Yahoo Finance earnings history for earnings events
    yahoo_earn_map: dict[str, list[dict]] = {}
    if earnings_tickers:
        try:
            opener, crumb = create_yahoo_session()
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                futs = {ex.submit(fetch_yahoo_earnings_history, opener, crumb, tk): tk for tk in earnings_tickers}
                for fut in concurrent.futures.as_completed(futs):
                    tk = futs[fut]
                    try:
                        hist = fut.result()
                        if hist:
                            yahoo_earn_map[tk] = hist
                    except Exception:
                        pass
        except Exception as e:
            print(f"[WARN] Yahoo session failed: {e}")

    # 2. Fetch SEC EDGAR filings (sequential with tiny polite delay to stay well under SEC 10 req/s limit)
    sec_filings_map: dict[str, list[dict]] = {}
    if sec_tickers:
        cik_map = load_or_fetch_sec_cik_map()
        sec_min_date = (today - timedelta(days=17)).isoformat()
        for tk in sec_tickers:
            cik10 = cik_map.get(tk.upper()) or cik_map.get(tk.upper().replace(".", "-"))
            if not cik10:
                continue
            filings = fetch_sec_recent_filings(cik10, sec_min_date, today_iso)
            if filings:
                sec_filings_map[tk] = filings
            time.sleep(0.12)

    # 3. Evaluate each target event
    tw_now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    results = dict(existing_results)

    stats = {"dividend": 0, "earnings_beat": 0, "earnings_miss": 0, "sec_found": 0, "pending": 0}

    for ev in target_events:
        eid = ev["id"]
        tk = ev["ticker"]
        ev_date = ev["sort_date"]
        cat = ev.get("category") or "milestone"
        ev_text = ev.get("event") or ""

        # Filter SEC filings relevant to this event window: [ev_date - 2d, min(ev_date + 10d, today)]
        ev_dt = date.fromisoformat(ev_date)
        win_min = (ev_dt - timedelta(days=2)).isoformat()
        win_max = min(today, ev_dt + timedelta(days=10)).isoformat()
        matched_filings = [
            f for f in sec_filings_map.get(tk, [])
            if win_min <= f["date"] <= win_max
        ]
        # Prefer 8-K / 6-K / 10-Q / 10-K first
        matched_filings.sort(key=lambda x: (x["date"], x["form"] in ("8-K", "10-Q", "10-K", "6-K")), reverse=True)
        top_filings = matched_filings[:2]

        # Case A: Dividend / Ex-dividend
        if cat == "dividend" and ("除息" in ev_text or ev.get("date_note") == "除息日"):
            if ev_date < today_iso:
                rec = {
                    "event_date": ev_date,
                    "ticker": tk,
                    "status": "done",
                    "tone": "green",
                    "badge": "✅ 已除息",
                    "summary": f"已過除息基準日（{ev_date}），配息除息作業完成。",
                    "source": "系統日期核對",
                    "checked_at": tw_now,
                    "links": [],
                }
            else:
                rec = {
                    "event_date": ev_date,
                    "ticker": tk,
                    "status": "today",
                    "tone": "blue",
                    "badge": "📅 今日除息",
                    "summary": f"今日（{ev_date}）為除息日，開盤參考價將扣除本次股利。",
                    "source": "系統日期核對",
                    "checked_at": tw_now,
                    "links": [],
                }
            results[eid] = rec
            stats["dividend"] += 1
            continue

        # Case B0: Fiscal quarter end (not earnings release)
        if cat == "earnings" and any(k in ev_text for k in ("會計季度結束", "財季結束", "季度結束", "季底結帳")):
            is_today = ev_date == today_iso
            results[eid] = {
                "event_date": ev_date,
                "ticker": tk,
                "status": "done" if not is_today else "today",
                "tone": "blue",
                "badge": "📅 會計季度結束" if not is_today else "📅 今日會計季底",
                "summary": f"會計季度已於 {ev_date} 結束（此日為結帳日，正式財報通常於 3～6 週後公布）。",
                "source": "系統日期核對",
                "checked_at": tw_now,
                "links": [
                    {"label": f"{f['date']} {describe_filing_zh(f)}", "url": f["url"]}
                    for f in top_filings
                ],
            }
            stats["dividend"] += 1
            continue

        # Case B: Company's own earnings release (exclude peer/customer read-through events)
        is_peer_earnings = (
            ev.get("source") != "yahoo"
            and any(k in ev_text for k in ("美光", "Micron", "台積電", "TSMC", "輝達", "Nvidia", "NVIDIA", "微軟", "Google", "Meta", "Amazon", "蘋果", "Apple", "同業", "對手", "客戶", "上游", "下游"))
            and tk.upper() not in ("MU", "TSM", "2330", "NVDA", "MSFT", "GOOGL", "GOOG", "META", "AMZN", "AAPL")
        )
        if cat == "earnings" and not is_peer_earnings:
            hist = yahoo_earn_map.get(tk) or []
            # Confirm an earnings-related SEC filing occurred within [ev_date - 5d, ev_date + 5d] for US stocks
            has_earn_filing = any(
                abs((date.fromisoformat(f["date"]) - ev_dt).days) <= 5
                and (
                    f["form"] in ("10-Q", "10-K", "20-F", "6-K")
                    or (f["form"] in ("8-K", "8-K/A") and "2.02" in (f.get("items") or []))
                )
                for f in matched_filings
            )
            # Find an earnings history entry whose quarter ended 10~65 days before ev_date
            best_eps = None
            for h in reversed(hist):
                try:
                    q_dt = date.fromisoformat(h["quarter"])
                    diff_days = (ev_dt - q_dt).days
                    if 10 <= diff_days <= 65:
                        best_eps = h
                        break
                except Exception:
                    continue

            links = [
                {"label": f"{f['date']} {describe_filing_zh(f)}", "url": f["url"]}
                for f in top_filings
            ]

            # Guard: only attach Yahoo EPS if we have an earnings filing confirmation (or TW/Yahoo official past date)
            can_trust_eps = best_eps is not None and (
                has_earn_filing or is_tw_ticker(tk) or (ev.get("source") == "yahoo" and ev_date < today_iso)
            )

            if can_trust_eps and best_eps.get("eps_actual") is not None:
                act = best_eps["eps_actual"]
                est = best_eps.get("eps_estimate")
                surp = best_eps.get("surprise_pct")
                if est is not None:
                    pct_val = surp * 100 if surp is not None else ((act - est) / abs(est) * 100 if est != 0 else 0.0)
                    if pct_val >= 1.0:
                        tone, badge, verdict = "green", "🟢 財報優於預期", "優於市場共識"
                        stats["earnings_beat"] += 1
                    elif pct_val <= -1.0:
                        tone, badge, verdict = "red", "🔴 財報低於預期", "低於市場共識"
                        stats["earnings_miss"] += 1
                    else:
                        tone, badge, verdict = "blue", "🔵 財報符合預期", "大致符合共識"
                        stats["earnings_beat"] += 1
                    summary = (
                        f"已揭露最新一季（季末 {best_eps['quarter']}）實際 EPS ${act:.2f} "
                        f"vs 市場預期 ${est:.2f}（{pct_val:+.1f}%，{verdict}）。"
                    )
                else:
                    tone, badge = "blue", "📘 已揭露財報 EPS"
                    summary = f"已揭露最新一季（季末 {best_eps['quarter']}）實際 EPS ${act:.2f}。"
                    stats["earnings_beat"] += 1
                if top_filings:
                    summary += f" 另於 {top_filings[0]['date']} 申報 {describe_filing_zh(top_filings[0])}。"
                results[eid] = {
                    "event_date": ev_date,
                    "ticker": tk,
                    "status": "done",
                    "tone": tone,
                    "badge": badge,
                    "summary": summary,
                    "source": "Yahoo Finance ＋ SEC EDGAR" if top_filings else "Yahoo Finance",
                    "checked_at": tw_now,
                    "links": links,
                }
                continue
            elif top_filings:
                f0 = top_filings[0]
                results[eid] = {
                    "event_date": ev_date,
                    "ticker": tk,
                    "status": "sec_filing",
                    "tone": "blue",
                    "badge": f"📄 SEC 已申報 {f0['form']}",
                    "summary": f"公司於 {f0['date']} 提交 {describe_filing_zh(f0)}（Yahoo EPS 數據尚未同步，可直接點擊下方原文查閱）。",
                    "source": "SEC EDGAR 官方公告",
                    "checked_at": tw_now,
                    "links": links,
                }
                stats["sec_found"] += 1
                continue

        # Case C: Policy / Milestone (or Earnings still pending)
        if top_filings:
            f0 = top_filings[0]
            links = [
                {"label": f"{f['date']} {describe_filing_zh(f)}", "url": f["url"]}
                for f in top_filings
            ]
            more_note = f"（期間共 {len(matched_filings)} 筆公告）" if len(matched_filings) > 1 else ""
            results[eid] = {
                "event_date": ev_date,
                "ticker": tk,
                "status": "sec_filing",
                "tone": "blue",
                "badge": f"📄 SEC 新公告（{f0['form']}）",
                "summary": f"事件期間公司於 {f0['date']} 向美國證管會提交 {describe_filing_zh(f0)}{more_note}，請點下方連結確認是否與本事件直接相關。",
                "source": "SEC EDGAR 官方公告",
                "checked_at": tw_now,
                "links": links,
            }
            stats["sec_found"] += 1
        else:
            is_today = ev_date == today_iso
            if is_tw_ticker(tk):
                note = "台股非財報／除息事件需至公開資訊觀測站確認公告。"
                src = "系統日期核對"
            elif is_today:
                note = "今日為事件／到期日，美國證管會（SEC）目前尚無新公告（多數公司會在收盤後或 1～4 個交易日內揭露）。"
                src = "SEC EDGAR 即時查核"
            else:
                note = "事件日已過，期間美國證管會（SEC）尚無 8-K／季報等新公告；部分合約、法案或轉換條款可能於下季財報附註揭露。"
                src = "SEC EDGAR 自動查核"
            results[eid] = {
                "event_date": ev_date,
                "ticker": tk,
                "status": "pending",
                "tone": "amber" if is_today else "muted",
                "badge": "⏳ 今日到期・待公告" if is_today else "⏳ 尚無 SEC 新公告",
                "summary": note,
                "source": src,
                "checked_at": tw_now,
                "links": [],
            }
            stats["pending"] += 1

    out = {
        "updated_at": tw_now,
        "window": f"{lookback_iso} ~ {today_iso}",
        "stats": {
            "checked_in_window": len(target_events),
            "total_stored": len(results),
            **stats,
        },
        "results": results,
    }
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"[OK] Saved {RESULTS_PATH}: checked={len(target_events)}, stored={len(results)} "
        f"(dividend={stats['dividend']}, earn_beat={stats['earnings_beat']}, earn_miss={stats['earnings_miss']}, "
        f"sec_found={stats['sec_found']}, pending={stats['pending']})"
    )


if __name__ == "__main__":
    main()
