r"""
自動讀取本機最近 12 份「每週巡查總表\Gemini巡查總表_YYYY-MM-DD_全部彙整.txt」
與各股最新巡查結果檔之所在區間，產出支援「歷史週次切換」的每週巡檢快報頁：
  C:\Users\yomin\stock-reports\weekly-patrol.html
自動濾除內部工作流備註（duet、研究庫、暫停巡查、SEC 403 等），不公開持股股數或金額。
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
OVERVIEWS_DIR = REPO_ROOT / "data" / "overviews"
STOCKS_DIR = REPO_ROOT / "stocks"
US_RESEARCH_ROOT = Path(r"C:\Users\yomin\OneDrive\Desktop\美股個股 基本面研究PDF資料")
TW_RESEARCH_ROOT = Path(r"C:\Users\yomin\OneDrive\Desktop\台灣個股 基本面研究PDF資料")
PATROL_SUMMARY_DIR = US_RESEARCH_ROOT / "每週巡查總表"
TW_PATROL_SUMMARY_DIR = TW_RESEARCH_ROOT / "每週巡查總表"
MAX_WEEKS = 12


def is_tw_ticker(ticker: str) -> bool:
    return bool(re.fullmatch(r"\d{4,6}[A-Za-z]?", (ticker or "").strip()))


def _extract_date_from_name(path: Path) -> str:
    m = re.search(r"(\d{4}-\d{2}-\d{2})", path.name)
    return m.group(1) if m else ""


def _iso_week_key(date_str: str) -> tuple[int, int] | str:
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        iso = dt.isocalendar()
        return (iso.year, iso.week)
    except ValueError:
        return date_str


def find_merged_summaries(limit: int = MAX_WEEKS) -> list[Path]:
    if not PATROL_SUMMARY_DIR.exists():
        return []
    candidates = sorted(
        PATROL_SUMMARY_DIR.glob("Gemini巡查總表_*_全部彙整.txt"),
        key=lambda p: p.name,
        reverse=True,
    )
    return candidates[:limit]


def find_tw_merged_summaries(limit: int = MAX_WEEKS) -> list[Path]:
    if not TW_PATROL_SUMMARY_DIR.exists():
        return []
    candidates = sorted(
        TW_PATROL_SUMMARY_DIR.glob("Gemini台股巡查總表_*_全部彙整.txt"),
        key=lambda p: p.name,
        reverse=True,
    )
    return candidates[:limit]


def find_latest_merged_summary() -> Path | None:
    files = find_merged_summaries(limit=1)
    return files[0] if files else None


def normalize_zone(raw: str) -> tuple[str, str]:
    if "過熱" in raw:
        return ("過熱區", "red")
    if "偏貴" in raw:
        return ("合理偏貴", "amber")
    if "偏便宜" in raw:
        return ("合理偏便宜", "blue")
    if "便宜" in raw:
        return ("便宜區", "green")
    if "合理" in raw:
        return ("合理區", "blue")
    return (raw[:8], "muted")


def extract_zone_from_patrol(ticker: str, target_date: str = "") -> tuple[str, str]:
    """Read Gemini巡查結果_*.txt (matching target_date if available, else latest) to get valuation zone."""
    research_root = TW_RESEARCH_ROOT if is_tw_ticker(ticker) else US_RESEARCH_ROOT
    patrol_dir = research_root / ticker / "每週巡查"
    if patrol_dir.exists():
        files = sorted(patrol_dir.rglob("*Gemini巡查結果*.txt"), key=lambda p: p.name, reverse=True)
        # Prefer file matching or just before target_date when rendering historical weeks
        ordered = files
        if target_date:
            matching = [f for f in files if target_date in f.name or target_date in str(f.parent)]
            if matching:
                ordered = matching + [f for f in files if f not in matching]
        for f in ordered[:2]:
            try:
                head = "\n".join(f.read_text(encoding="utf-8-sig", errors="ignore").splitlines()[:8])
            except OSError:
                continue
            m = re.search(r"所在區[：:]\s*([^\s｜|（(，,。]+)", head)
            if m:
                return normalize_zone(m.group(1).strip())

    ov_path = OVERVIEWS_DIR / f"{ticker}.json"
    if ov_path.exists():
        try:
            ov = json.loads(ov_path.read_text(encoding="utf-8"))
            sb = ov.get("status_badge", "")
            if sb:
                return normalize_zone(sb)
        except Exception:
            pass
    return ("", "muted")


def clean_event_text(text: str) -> tuple[str, bool]:
    """Strip internal item numbers like '改第 7 件（...）' / '新增第 13 件（...）'."""
    is_close = "收掉第" in text or text.startswith("收掉")
    parts = [p.strip() for p in re.split(r"[；;]+", text) if p.strip()]
    cleaned = []
    for p in parts:
        p = re.sub(r"[；;，,、]*\s*等套用新版追蹤清單.*", "", p)
        m_close = re.match(r"^收掉第\s*\d+\s*件[（(](.+)[）)]$", p)
        if m_close:
            cleaned.append("【結案】" + m_close.group(1).strip())
            continue
        sub = re.sub(r"(?:改|新增)第\s*\d+\s*件[（(]([^）)]+)[）)]", r"\1", p)
        sub = re.sub(r"第\s*\d+\s*件[（(]([^）)]+)[）)]", r"\1", sub)
        sub = re.sub(r"^(?:改|新增)第\s*\d+\s*件[：:\s]*", "", sub)
        sub = sub.strip(" 、；;，,")
        if sub:
            cleaned.append(sub)
    return ("；".join(cleaned) if cleaned else text, is_close)


def parse_merged_summary(summary_path: Path) -> dict:
    m_date = re.search(r"(\d{4}-\d{2}-\d{2})", summary_path.name)
    report_date = m_date.group(1) if m_date else summary_path.stem
    existing_pages = {p.stem.upper() for p in STOCKS_DIR.glob("*.html")} if STOCKS_DIR.exists() else set()

    text = summary_path.read_text(encoding="utf-8-sig")
    lines = text.splitlines()

    section = None
    items = []
    high_priority = []
    themes = []

    for raw in lines:
        line = raw.strip()
        if line.startswith("【本週跨股共同事件】"):
            section = "themes"
            continue
        if line.startswith("【建議重算】"):
            section = "recalc"
            continue
        if line.startswith("【基準不完整】"):
            section = "incomplete"
            continue
        if line.startswith("【有通知，不用重算】"):
            section = "notify"
            continue
        if line.startswith("【沒事，不用重算】"):
            section = "ok"
            continue
        if line.startswith("■ 一、高優先建議併回"):
            section = "hp"
            continue
        if line.startswith("■ 二、") or line.startswith("■ 三、") or line.startswith("■ 四、") or line.startswith("備註："):
            section = None
            continue
        if "｜" not in line:
            continue

        parts = [p.strip() for p in line.split("｜")]
        if section in ("recalc", "incomplete", "notify", "ok") and len(parts) >= 4:
            t, st, grp, note = parts[0].upper(), parts[1], parts[2], "｜".join(parts[3:])
            note = re.sub(r"[；;，,]?\s*Finabase無連線", "", note).strip(" ；;，,")
            zone, ztone = extract_zone_from_patrol(t, report_date)
            items.append({
                "ticker": t,
                "status": st,
                "cat": section,
                "group": grp,
                "note": note,
                "zone": zone,
                "ztone": ztone,
                "hasPage": t in existing_pages,
            })
        elif section == "themes" and len(parts) >= 2:
            title = parts[0]
            raw_tickers = re.sub(r"^影響\s*\d+\s*檔[：:]?\s*", "", parts[1])
            t_list = [x.strip().upper() for x in re.split(r"[、,，\s]+", raw_tickers) if x.strip()]
            summary = "｜".join(parts[2:]) if len(parts) >= 3 else ""
            themes.append({
                "title": title,
                "tickers": t_list,
                "summary": summary,
            })
        elif section == "hp" and len(parts) >= 2:
            t, raw_note = parts[0].upper(), "｜".join(parts[1:])
            clean_note, is_close = clean_event_text(raw_note)
            high_priority.append({
                "ticker": t,
                "note": clean_note,
                "isClose": is_close,
                "hasPage": t in existing_pages,
            })

    item_map = {x["ticker"]: x for x in items}
    for hp in high_priority:
        base = item_map.get(hp["ticker"])
        if base:
            hp["isRecalc"] = base["cat"] == "recalc"
            hp["zone"] = base["zone"]
            hp["ztone"] = base["ztone"]
            hp["group"] = base["group"]
        else:
            hp["isRecalc"] = False
            zone, ztone = extract_zone_from_patrol(hp["ticker"], report_date)
            hp["zone"] = zone
            hp["ztone"] = ztone
            hp["group"] = ""
        if hp["isRecalc"]:
            hp["hpKind"] = "recalc"
        elif hp["isClose"]:
            hp["hpKind"] = "close"
        else:
            hp["hpKind"] = "hp"

    return {
        "date": report_date,
        "items": items,
        "hp": high_priority,
        "themes": themes,
        "counts": {
            "total": len(items),
            "recalc": sum(1 for x in items if x["cat"] == "recalc"),
            "hp": len(high_priority),
            "notify": sum(1 for x in items if x["cat"] == "notify"),
            "ok": sum(1 for x in items if x["cat"] == "ok"),
        },
    }


def load_combined_weeks(limit: int = MAX_WEEKS) -> list[dict]:
    """Load US and TW weekly merged summaries and combine same-ISO-week reports."""
    all_files = find_merged_summaries(limit=limit * 2) + find_tw_merged_summaries(limit=limit * 2)
    if not all_files:
        return []

    cat_order = {"recalc": 0, "incomplete": 1, "notify": 2, "ok": 3}
    buckets: dict[tuple[int, int] | str, dict] = {}

    for p in sorted(all_files, key=lambda x: (_extract_date_from_name(x), x.name)):
        parsed = parse_merged_summary(p)
        wk = _iso_week_key(parsed["date"])
        if wk not in buckets:
            buckets[wk] = {
                "date": parsed["date"],
                "items_by_ticker": {},
                "hp_by_ticker": {},
                "themes": [],
            }
        b = buckets[wk]
        if parsed["date"] > b["date"]:
            b["date"] = parsed["date"]
        for it in parsed["items"]:
            b["items_by_ticker"][it["ticker"]] = it
        for hp in parsed["hp"]:
            b["hp_by_ticker"][hp["ticker"]] = hp
        for th in parsed.get("themes", []):
            if th not in b["themes"]:
                b["themes"].append(th)

    weeks = []
    for b in buckets.values():
        items = sorted(
            b["items_by_ticker"].values(),
            key=lambda x: (cat_order.get(x["cat"], 9), x["ticker"]),
        )
        hp_list = list(b["hp_by_ticker"].values())
        weeks.append({
            "date": b["date"],
            "items": items,
            "hp": hp_list,
            "themes": b["themes"],
            "counts": {
                "total": len(items),
                "recalc": sum(1 for x in items if x["cat"] == "recalc"),
                "hp": len(hp_list),
                "notify": sum(1 for x in items if x["cat"] == "notify"),
                "ok": sum(1 for x in items if x["cat"] == "ok"),
            },
        })

    weeks.sort(key=lambda w: w["date"], reverse=True)
    return weeks[:limit]


def get_weekly_patrol_badge() -> str:
    """Return short badge text for portal index tab, e.g. '🔴 3重算 (⚡ 13重點)'."""
    weeks = load_combined_weeks(limit=1)
    if not weeks:
        return ""
    data = weeks[0]
    c_recalc = data["counts"]["recalc"]
    c_hp = data["counts"]["hp"]
    if c_recalc > 0 and c_hp > 0:
        return f"🔴 {c_recalc}重算 (⚡ {c_hp}重點)"
    if c_recalc > 0:
        return f"🔴 {c_recalc}重算"
    if c_hp > 0:
        return f"⚡ {c_hp}重點"
    return "✅ 0重算"


def render_weekly_patrol() -> Path | None:
    weeks = load_combined_weeks(limit=MAX_WEEKS)
    if not weeks:
        print("[weekly-patrol] No merged patrol summary found, skipping.")
        return None

    latest = weeks[0]
    weeks_json = json.dumps(weeks, ensure_ascii=False)

    template = """<!DOCTYPE html>
<html lang="zh-Hant" data-theme="dark">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<meta name="color-scheme" content="dark light" />
<meta name="darkreader-lock" />
<title>每週巡檢快報｜__LATEST_DATE__｜美股快速看懂</title>
<style>
  :root, [data-theme="dark"] {
    --bg: #0b0f17; --bg-elev: #111827; --card: #151d2e; --card-2: #1b2538;
    --border: rgba(148,163,184,0.14); --border-strong: rgba(148,163,184,0.28);
    --text: #e2e8f0; --text-bright: #f8fafc; --text-muted: #94a3b8;
    --accent: #38bdf8; --accent-bg: rgba(56,189,248,0.12);
    --green: #10b981; --green-bg: rgba(16,185,129,0.12);
    --red: #f43f5e; --red-bg: rgba(244,63,94,0.12);
    --amber: #f59e0b; --amber-bg: rgba(245,158,11,0.12);
    --shadow: 0 8px 24px rgba(0,0,0,0.28);
  }
  [data-theme="light"] {
    --bg: #f3f5f8; --bg-elev: #ffffff; --card: #ffffff; --card-2: #f8fafc;
    --border: #e2e8f0; --border-strong: #cbd5e1;
    --text: #1e293b; --text-bright: #0f172a; --text-muted: #64748b;
    --accent: #0284c7; --accent-bg: #f0f9ff;
    --green: #059669; --green-bg: #ecfdf5;
    --red: #e11d48; --red-bg: #fff1f2;
    --amber: #d97706; --amber-bg: #fffbeb;
    --shadow: 0 4px 16px rgba(15,23,42,0.06);
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft JhengHei", "PingFang TC", sans-serif;
    background: var(--bg); color: var(--text); line-height: 1.58;
  }
  .mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
  .topbar {
    background: var(--bg-elev); border-bottom: 1px solid var(--border);
    padding: 16px 24px; position: sticky; top: 0; z-index: 20;
  }
  .topbar-inner {
    max-width: 1160px; margin: 0 auto;
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px;
  }
  .brand h1 { margin: 0; font-size: 1.22rem; color: var(--text-bright); }
  .brand p { margin: 3px 0 0; font-size: 0.84rem; color: var(--text-muted); }
  .actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .ctrl-btn, .week-sel {
    padding: 7px 13px; border-radius: 8px; border: 1px solid var(--border-strong);
    background: var(--card); color: var(--text); cursor: pointer; text-decoration: none;
    font-size: 0.84rem; font-weight: 600; font-family: inherit;
  }
  .ctrl-btn:hover, .week-sel:hover { border-color: var(--accent); color: var(--accent); }
  .week-sel { padding-right: 10px; }
  .wrap { max-width: 1160px; margin: 0 auto; padding: 20px 24px 64px; }
  .kpis {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
    gap: 12px; margin-bottom: 20px;
  }
  .kpi {
    background: var(--card); border: 1px solid var(--border); border-radius: 12px;
    padding: 14px 16px; box-shadow: var(--shadow); cursor: pointer; transition: border-color 0.15s;
  }
  .kpi:hover { border-color: var(--border-strong); }
  .kpi .label { font-size: 0.8rem; color: var(--text-muted); font-weight: 600; }
  .kpi .val { font-size: 1.65rem; font-weight: 800; color: var(--text-bright); margin-top: 2px; }
  .kpi.red .val { color: var(--red); }
  .kpi.amber .val { color: var(--amber); }
  .kpi.blue .val { color: var(--accent); }
  .kpi.green .val { color: var(--green); }
  .controls {
    display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between;
    margin-bottom: 12px;
  }
  .tabs, .zone-filters { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  .zone-bar {
    display: flex; flex-wrap: wrap; gap: 8px; align-items: center; justify-content: space-between;
    margin-bottom: 16px; font-size: 0.82rem; color: var(--text-muted);
  }
  .tab, .zbtn {
    padding: 6px 13px; border-radius: 999px; border: 1px solid var(--border);
    background: var(--card); color: var(--text-muted); cursor: pointer;
    font-size: 0.83rem; font-family: inherit; font-weight: 600;
  }
  .tab.active { background: var(--accent-bg); border-color: var(--accent); color: var(--accent); }
  .tab.tab-recalc {
    background: var(--red-bg); border-color: rgba(244,63,94,0.55); color: var(--red);
    font-weight: 800; box-shadow: 0 0 0 1px rgba(244,63,94,0.22);
  }
  .tab.tab-recalc:hover { border-color: var(--red); filter: brightness(1.08); }
  .tab.tab-recalc.active {
    background: var(--red); border-color: var(--red); color: #ffffff;
    box-shadow: 0 0 14px rgba(244,63,94,0.45);
  }
  .tab.tab-hp {
    background: var(--amber-bg); border-color: rgba(245,158,11,0.58); color: var(--amber);
    font-weight: 800; box-shadow: 0 0 0 1px rgba(245,158,11,0.22);
  }
  .tab.tab-hp:hover { border-color: var(--amber); filter: brightness(1.08); }
  .tab.tab-hp.active {
    background: var(--amber); border-color: var(--amber); color: #111827;
    box-shadow: 0 0 14px rgba(245,158,11,0.45);
  }
  .zbtn { padding: 4px 11px; font-size: 0.78rem; }
  .zbtn.active { background: var(--card-2); border-color: var(--border-strong); color: var(--text-bright); }
  .search {
    padding: 8px 13px; border-radius: 10px; border: 1px solid var(--border-strong);
    background: var(--card); color: var(--text); min-width: 220px; font-size: 0.86rem; font-family: inherit;
  }
  .list { display: grid; gap: 8px; }
  .row {
    display: grid; grid-template-columns: 96px 110px 92px 1fr; gap: 10px; align-items: center;
    padding: 12px 15px; background: var(--card); border: 1px solid var(--border);
    border-radius: 11px; transition: border-color 0.15s, background 0.15s;
  }
  .row:hover { border-color: var(--border-strong); background: var(--card-2); }
  .row.is-recalc { border-left: 3px solid var(--red); }
  .ticker {
    font-weight: 800; font-size: 0.98rem; color: var(--accent); text-decoration: none;
    letter-spacing: 0.02em;
  }
  .ticker:hover { text-decoration: underline; }
  .ticker.plain { color: var(--text-bright); }
  .badge, .zbadge {
    display: inline-flex; align-items: center; justify-content: center;
    padding: 3px 9px; border-radius: 999px; font-size: 0.75rem;
    font-weight: 700; white-space: nowrap;
  }
  .badge.recalc { background: var(--red-bg); color: var(--red); border: 1px solid rgba(244,63,94,0.32); }
  .badge.hp { background: var(--amber-bg); color: var(--amber); border: 1px solid rgba(245,158,11,0.32); }
  .badge.close { background: var(--green-bg); color: var(--green); border: 1px solid rgba(16,185,129,0.32); }
  .badge.notify { background: var(--accent-bg); color: var(--accent); border: 1px solid rgba(56,189,248,0.28); }
  .badge.ok { background: var(--green-bg); color: var(--green); border: 1px solid rgba(16,185,129,0.28); }
  .badge.incomplete { background: rgba(148,163,184,0.14); color: var(--text-muted); }
  .zbadge.tone-green { background: var(--green-bg); color: var(--green); }
  .zbadge.tone-blue { background: var(--accent-bg); color: var(--accent); }
  .zbadge.tone-amber { background: var(--amber-bg); color: var(--amber); }
  .zbadge.tone-red { background: var(--red-bg); color: var(--red); }
  .zbadge.tone-muted { background: var(--card-2); color: var(--text-muted); }
  .note { font-size: 0.9rem; color: var(--text); }
  .count-hint { font-size: 0.8rem; color: var(--text-muted); }
  .themes-box {
    background: var(--card); border: 1px solid var(--border);
    border-left: 3px solid var(--accent); border-radius: 12px;
    padding: 13px 16px; margin-bottom: 16px;
  }
  .themes-head {
    display: flex; justify-content: space-between; align-items: center;
    gap: 8px; margin-bottom: 10px;
  }
  .themes-title { font-size: 0.9rem; font-weight: 800; color: var(--text-bright); }
  .themes-grid { display: flex; flex-direction: column; gap: 9px; }
  .theme-card {
    background: var(--card-2); border: 1px solid var(--border);
    border-radius: 10px; padding: 10px 13px;
    display: flex; flex-direction: column; gap: 6px;
  }
  .theme-card.active { border-color: var(--accent); box-shadow: 0 0 0 1px rgba(56,189,248,0.28); }
  .theme-top { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
  .theme-name { font-size: 0.92rem; font-weight: 700; color: var(--text-bright); }
  .theme-filter-btn {
    border: 1px solid var(--border); background: var(--card); color: var(--accent);
    border-radius: 999px; padding: 3px 10px; font-size: 0.76rem; font-weight: 700; cursor: pointer;
  }
  .theme-filter-btn.active { background: var(--accent-bg); border-color: var(--accent); }
  .theme-summary { font-size: 0.84rem; color: var(--text-muted); }
  .theme-tickers { display: flex; flex-wrap: wrap; gap: 5px; }
  .theme-tk {
    font-size: 0.76rem; font-weight: 700; padding: 2px 7px; border-radius: 6px;
    background: var(--card); border: 1px solid var(--border); color: var(--text);
    text-decoration: none;
  }
  a.theme-tk { color: var(--accent); }
  a.theme-tk:hover { border-color: var(--accent); }
  @media (max-width: 740px) {
    .wrap { padding: 14px 12px 48px; }
    .topbar { padding: 12px 14px; }
    .row { grid-template-columns: auto auto auto; grid-template-rows: auto auto; gap: 6px 8px; }
    .note { grid-column: 1 / -1; }
  }
</style>
</head>
<body>
<header class="topbar">
  <div class="topbar-inner">
    <div class="brand">
      <h1 id="pageTitle">🗓️ 每週巡檢快報｜__LATEST_DATE__</h1>
      <p id="pageSub">涵蓋全組共 __TOTAL__ 檔・點擊藍色代號直接開啟個股深度報告</p>
    </div>
    <div class="actions">
      <select class="week-sel mono" id="weekSel" title="切換歷史週次巡檢快報"></select>
      <a class="ctrl-btn" href="index.html">← 總覽大廳</a>
      <button class="ctrl-btn" id="themeBtn" onclick="toggleTheme()">☀️ 淺色</button>
    </div>
  </div>
</header>

<main class="wrap">
  <div class="kpis">
    <div class="kpi red" onclick="setTab('recalc')"><div class="label">建議重算</div><div class="val mono" id="kpiRecalc">0</div></div>
    <div class="kpi amber" onclick="setTab('hp')"><div class="label">高優先重點事件</div><div class="val mono" id="kpiHp">0</div></div>
    <div class="kpi blue" onclick="setTab('notify')"><div class="label">有通知，不用重算</div><div class="val mono" id="kpiNotify">0</div></div>
    <div class="kpi green" onclick="setTab('ok')"><div class="label">沒事，不用重算</div><div class="val mono" id="kpiOk">0</div></div>
    <div class="kpi" onclick="setTab('all')"><div class="label">巡檢總檔數</div><div class="val mono" id="kpiTotal">0</div></div>
  </div>

  <div class="themes-box" id="themesBox" style="display:none"></div>

  <div class="controls">
    <div class="tabs" id="tabs">
      <button class="tab" data-filter="all" id="tabAll">全部 (0)</button>
      <button class="tab tab-recalc" data-filter="recalc" id="tabRecalc">🔴 建議重算 (0)</button>
      <button class="tab tab-hp" data-filter="hp" id="tabHp">⚡ 高優先重點 (0)</button>
      <button class="tab" data-filter="notify" id="tabNotify">有通知 (0)</button>
      <button class="tab" data-filter="ok" id="tabOk">沒事 (0)</button>
    </div>
    <input class="search" id="search" type="search" placeholder="搜尋代號、區間或事件關鍵字…" />
  </div>

  <div class="zone-bar">
    <div class="zone-filters" id="zoneFilters">
      <span>估值區間：</span>
      <button class="zbtn active" data-zone="all">全部</button>
      <button class="zbtn" data-zone="cheap">便宜／偏便宜</button>
      <button class="zbtn" data-zone="expensive">偏貴</button>
      <button class="zbtn" data-zone="hot">過熱區</button>
    </div>
    <span class="count-hint" id="countHint"></span>
  </div>

  <div class="list" id="list"></div>
</main>

<script>
const WEEKS = __WEEKS__;
let weekIdx = 0;
let currentTab = 'recalc';
let currentZone = 'all';
let activeThemeIdx = -1;

const badgeLabel = {
  recalc: '🔴 建議重算',
  hp: '⚡ 重點事件',
  close: '✅ 結案收尾',
  notify: '有通知',
  ok: '沒事',
  incomplete: '待補基準'
};

function esc(s) {
  return String(s || '').replace(/[&<>"']/g, function(c) {
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];
  });
}

function matchZone(zone, filter) {
  if (filter === 'all') return true;
  if (filter === 'cheap') return zone.indexOf('便宜') >= 0;
  if (filter === 'expensive') return zone.indexOf('偏貴') >= 0;
  if (filter === 'hot') return zone.indexOf('過熱') >= 0;
  return true;
}

function initWeekSelector() {
  const sel = document.getElementById('weekSel');
  sel.innerHTML = WEEKS.map(function(w, i) {
    const tag = i === 0 ? '（最新）' : '';
    return '<option value="' + i + '">📅 ' + esc(w.date) + tag + '</option>';
  }).join('');
  sel.addEventListener('change', function() {
    weekIdx = parseInt(sel.value, 10) || 0;
    activeThemeIdx = -1;
    syncWeekHeader();
    renderThemes();
    render();
  });
}

function toggleThemeFilter(idx) {
  if (activeThemeIdx === idx) {
    activeThemeIdx = -1;
  } else {
    activeThemeIdx = idx;
    if (currentTab !== 'all') {
      currentTab = 'all';
      document.querySelectorAll('.tab').forEach(function(b) {
        b.classList.toggle('active', b.dataset.filter === 'all');
      });
    }
  }
  renderThemes();
  render();
}

function renderThemes() {
  const w = WEEKS[weekIdx];
  const box = document.getElementById('themesBox');
  const themes = w.themes || [];
  if (!themes.length) {
    box.style.display = 'none';
    box.innerHTML = '';
    return;
  }
  const pageMap = {};
  (w.items || []).forEach(function(it) { pageMap[it.ticker] = !!it.hasPage; });
  box.style.display = '';
  box.innerHTML = '<div class="themes-head">'
    + '<div class="themes-title">📌 本週跨股共同大事（' + themes.length + ' 項）</div>'
    + (activeThemeIdx >= 0 ? '<button class="theme-filter-btn active" onclick="toggleThemeFilter(' + activeThemeIdx + ')">✕ 清除主題篩選</button>' : '')
    + '</div>'
    + '<div class="themes-grid">' + themes.map(function(th, i) {
      const isAct = activeThemeIdx === i;
      const pills = (th.tickers || []).map(function(tk) {
        return pageMap[tk]
          ? '<a class="theme-tk mono" href="stocks/' + encodeURIComponent(tk) + '.html">' + esc(tk) + '</a>'
          : '<span class="theme-tk mono">' + esc(tk) + '</span>';
      }).join('');
      return '<div class="theme-card' + (isAct ? ' active' : '') + '">'
        + '<div class="theme-top">'
        + '<div class="theme-name">' + esc(th.title) + '</div>'
        + '<button class="theme-filter-btn' + (isAct ? ' active' : '') + '" onclick="toggleThemeFilter(' + i + ')">'
        + (isAct ? '✓ 已篩選 ' : '篩選 ') + (th.tickers || []).length + ' 檔</button>'
        + '</div>'
        + (th.summary ? '<div class="theme-summary">' + esc(th.summary) + '</div>' : '')
        + '<div class="theme-tickers">' + pills + '</div>'
        + '</div>';
    }).join('') + '</div>';
}

function syncWeekHeader() {
  const w = WEEKS[weekIdx];
  const c = w.counts;
  document.title = '每週巡檢快報｜' + w.date + '｜美股快速看懂';
  document.getElementById('pageTitle').textContent = '🗓️ 每週巡檢快報｜' + w.date;
  document.getElementById('pageSub').textContent = '涵蓋全組共 ' + c.total + ' 檔（收錄最近 ' + WEEKS.length + ' 週紀錄）・點擊藍色代號直接開啟個股深度報告';
  document.getElementById('kpiRecalc').textContent = c.recalc;
  document.getElementById('kpiHp').textContent = c.hp;
  document.getElementById('kpiNotify').textContent = c.notify;
  document.getElementById('kpiOk').textContent = c.ok;
  document.getElementById('kpiTotal').textContent = c.total;
  document.getElementById('tabRecalc').textContent = '🔴 建議重算 (' + c.recalc + ')';
  document.getElementById('tabHp').textContent = '⚡ 高優先重點 (' + c.hp + ')';
  document.getElementById('tabNotify').textContent = '有通知 (' + c.notify + ')';
  document.getElementById('tabOk').textContent = '沒事 (' + c.ok + ')';
  document.getElementById('tabAll').textContent = '全部 (' + c.total + ')';
}

function setTab(tab) {
  currentTab = tab;
  activeThemeIdx = -1;
  document.querySelectorAll('.tab').forEach(function(b) {
    b.classList.toggle('active', b.dataset.filter === tab);
  });
  renderThemes();
  render();
}

function render() {
  const w = WEEKS[weekIdx];
  const q = document.getElementById('search').value.trim().toLowerCase();
  const list = document.getElementById('list');

  let rows = currentTab === 'hp'
    ? w.hp.map(function(x) { return Object.assign({}, x, { tagKind: x.hpKind }); })
    : w.items
        .filter(function(x) { return currentTab === 'all' ? true : x.cat === currentTab; })
        .map(function(x) { return Object.assign({}, x, { tagKind: x.cat, isRecalc: x.cat === 'recalc' }); });

  rows = rows.filter(function(x) { return matchZone(x.zone || '', currentZone); });

  if (activeThemeIdx >= 0 && w.themes && w.themes[activeThemeIdx]) {
    const allowed = new Set(w.themes[activeThemeIdx].tickers || []);
    rows = rows.filter(function(x) { return allowed.has(x.ticker); });
  }

  if (q) {
    rows = rows.filter(function(x) {
      return (x.ticker + ' ' + (x.zone || '') + ' ' + x.note).toLowerCase().indexOf(q) >= 0;
    });
  }

  document.getElementById('countHint').textContent = '顯示 ' + rows.length + ' 檔';

  list.innerHTML = rows.map(function(x) {
    const tk = x.hasPage
      ? '<a class="ticker mono" href="stocks/' + encodeURIComponent(x.ticker) + '.html">' + esc(x.ticker) + ' ↗</a>'
      : '<span class="ticker plain mono">' + esc(x.ticker) + '</span>';
    const zHtml = x.zone
      ? '<span class="zbadge tone-' + esc(x.ztone || 'muted') + '">' + esc(x.zone) + '</span>'
      : '<span class="zbadge tone-muted">—</span>';
    const cls = x.isRecalc ? 'row is-recalc' : 'row';
    return '<div class="' + cls + '">'
      + '<div>' + tk + '</div>'
      + '<div><span class="badge ' + esc(x.tagKind) + '">' + badgeLabel[x.tagKind] + '</span></div>'
      + '<div>' + zHtml + '</div>'
      + '<div class="note">' + esc(x.note) + '</div>'
      + '</div>';
  }).join('') || '<div class="row"><div class="note" style="grid-column:1/-1;color:var(--text-muted)">沒有符合條件的股票。</div></div>';
}

document.querySelectorAll('.tab').forEach(function(btn) {
  btn.addEventListener('click', function() { setTab(btn.dataset.filter); });
});
document.querySelectorAll('.zbtn').forEach(function(btn) {
  btn.addEventListener('click', function() {
    document.querySelectorAll('.zbtn').forEach(function(b) { b.classList.remove('active'); });
    btn.classList.add('active');
    currentZone = btn.dataset.zone;
    render();
  });
});
document.getElementById('search').addEventListener('input', render);

function initTheme() {
  const saved = localStorage.getItem('sr_theme') || 'dark';
  document.documentElement.setAttribute('data-theme', saved);
  document.getElementById('themeBtn').textContent = saved === 'dark' ? '☀️ 淺色' : '🌙 深色';
}
function toggleTheme() {
  const cur = document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
  const next = cur === 'dark' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', next);
  localStorage.setItem('sr_theme', next);
  document.getElementById('themeBtn').textContent = next === 'dark' ? '☀️ 淺色' : '🌙 深色';
}

initTheme();
initWeekSelector();
syncWeekHeader();
(function() {
  const c0 = (WEEKS[0] && WEEKS[0].counts) || {};
  const initTab = c0.recalc > 0 ? 'recalc' : (c0.hp > 0 ? 'hp' : 'all');
  setTab(initTab);
})();
</script>
</body>
</html>
"""

    page = (
        template
        .replace("__LATEST_DATE__", latest["date"])
        .replace("__TOTAL__", str(latest["counts"]["total"]))
        .replace("__WEEKS__", weeks_json)
    )

    out_path = REPO_ROOT / "weekly-patrol.html"
    out_path.write_text(page, encoding="utf-8-sig")
    print(f"Rendered weekly patrol: {out_path} ({len(weeks)} week(s), latest={latest['date']}, {latest['counts']['total']} tickers)")
    return out_path


if __name__ == "__main__":
    render_weekly_patrol()
