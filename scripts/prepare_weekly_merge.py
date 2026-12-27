r"""
每週巡查「獨立收尾排程」固定預掃腳本（Deterministic Pre-Scan）
功能：
1. 動態讀取「Gemini每週巡查說明.txt」第七節最新分組與暫停巡查名單。
2. 掃描「每週巡查總表\」內最近 N 天（預設 4 天）最新一輪各組總表，檢查有無缺漏組別或重複／缺漏代號。
3. 驗證所有現役代號是否都已產出本週「<代號>_Gemini巡查結果_<日期>.txt」。
4. 抽出所有非單字「無」的「建議追蹤清單修改」區塊（區分「實質修改提案」與「無（...）附註」），供代理直接進行防膨脹分類。
5. 掃描研究資料夾，自動列出「已齊合理價＋Gemini壓測但尚未分組（待開新組）」與「已有合理價但缺Gemini壓測」的新股。

用法：
  python -X utf8 C:\Users\yomin\stock-reports\scripts\prepare_weekly_merge.py
  python -X utf8 C:\Users\yomin\stock-reports\scripts\prepare_weekly_merge.py --days 5 --out C:\path\to\report.json
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

RESEARCH_ROOT = Path(r"C:\Users\yomin\OneDrive\Desktop\美股個股 基本面研究PDF資料")
GUIDE_PATH = RESEARCH_ROOT / "Gemini每週巡查說明.txt"
SUMMARY_DIR = RESEARCH_ROOT / "每週巡查總表"
VALID_STATUSES = ("建議重算", "基準不完整", "有通知，不用重算", "沒事，不用重算")
EXCLUDED_DIRS = {"模板", "給Gemini", "每週巡查總表"}


def parse_guide_groups(guide_path: Path) -> tuple[dict[int, list[str]], list[str]]:
    text = guide_path.read_text(encoding="utf-8-sig")
    groups: dict[int, list[str]] = {}
    paused: list[str] = []

    for raw in text.splitlines():
        line = raw.strip()
        m_grp = re.match(r"^第(\d+)組（[^）]*）[：:]\s*(.+)$", line)
        if m_grp:
            gnum = int(m_grp.group(1))
            tickers = [t.strip().upper() for t in re.split(r"[、,，\s]+", m_grp.group(2)) if t.strip()]
            groups[gnum] = tickers
            continue
        m_pause = re.match(r"^暫停巡查（[^）]*）[：:]\s*(.+)$", line)
        if m_pause:
            paused = [t.strip().upper() for t in re.split(r"[、,，\s]+", m_pause.group(1)) if t.strip()]
    return groups, paused


def find_latest_group_summaries(groups: dict[int, list[str]], cutoff_date: str) -> tuple[dict[int, Path], list[int]]:
    found: dict[int, Path] = {}
    missing_groups: list[int] = []
    for gnum in sorted(groups.keys()):
        candidates = []
        for f in SUMMARY_DIR.glob(f"Gemini巡查總表_*_第{gnum}組.txt"):
            m = re.search(r"(\d{4}-\d{2}-\d{2})", f.name)
            if not m:
                continue
            dstr = m.group(1)
            if dstr >= cutoff_date:
                candidates.append((dstr, f.stat().st_mtime, f))
        if candidates:
            candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
            found[gnum] = candidates[0][2]
        else:
            missing_groups.append(gnum)
    return found, missing_groups


def parse_group_summary_rows(found_files: dict[int, Path]) -> list[dict]:
    rows = []
    for gnum, path in sorted(found_files.items()):
        text = path.read_text(encoding="utf-8-sig")
        for raw in text.splitlines():
            line = raw.strip()
            if "｜" not in line:
                continue
            parts = [p.strip() for p in line.split("｜")]
            if len(parts) >= 3 and parts[1] in VALID_STATUSES:
                rows.append({
                    "ticker": parts[0].upper(),
                    "status": parts[1],
                    "group": gnum,
                    "note": "｜".join(parts[2:]),
                    "source_file": path.name,
                })
    return rows


def scan_result_files(groups: dict[int, list[str]], cutoff_date: str) -> tuple[list[dict], list[dict], list[tuple[int, str]]]:
    real_mods = []
    note_only_none = []
    missing_results = []

    for gnum, tickers in sorted(groups.items()):
        for ticker in tickers:
            pdir = RESEARCH_ROOT / ticker / "每週巡查"
            candidates = []
            if pdir.exists():
                for f in pdir.rglob(f"{ticker}_Gemini巡查結果_*.txt"):
                    m = re.search(r"(\d{4}-\d{2}-\d{2})", f.name)
                    if m and m.group(1) >= cutoff_date:
                        candidates.append((m.group(1), f.stat().st_mtime, f))
            if not candidates:
                missing_results.append((gnum, ticker))
                continue
            candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
            latest_date, _, latest_file = candidates[0]
            txt = latest_file.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n")

            m_concl = re.search(r"^結論[：:]\s*(.+)$", txt, re.M)
            concl = m_concl.group(1).strip() if m_concl else "UNKNOWN"
            m_trk = re.search(
                r"^建議追蹤清單修改[：:]\s*(.*?)(?=^還開著的提醒[：:]|^成立的條件[：:]|^沒查到的[：:]|^巡查者[：:]|\Z)",
                txt,
                re.M | re.S,
            )
            trk = m_trk.group(1).strip() if m_trk else ""
            if not trk or trk in ("無", "無。", "沒有", "沒有。"):
                continue

            entry = {
                "group": gnum,
                "ticker": ticker,
                "date": latest_date,
                "conclusion": concl,
                "path": str(latest_file),
                "tracking_mod": trk,
            }
            if re.match(r"^無[（\(，。]", trk):
                note_only_none.append(entry)
            else:
                real_mods.append(entry)

    return real_mods, note_only_none, missing_results


def scan_unassigned_new_stocks(active_tickers: set[str], paused_tickers: set[str]) -> tuple[list[str], list[str]]:
    eligible_both = []
    missing_gemini_stress = []
    for entry in sorted(RESEARCH_ROOT.iterdir()):
        if not entry.is_dir():
            continue
        name = entry.name
        if name.startswith(".") or name in EXCLUDED_DIRS or name.upper() in active_tickers:
            continue
        txts = list(entry.glob("*.txt"))
        has_fv = any(re.search(r"_快速看懂合理價_\d{4}-\d{2}-\d{2}.*\.txt$", f.name) for f in txts)
        has_gs = any(re.search(r"_反方壓力測試_.*gemini.*\.txt$", f.name, re.I) for f in txts)
        if has_fv and has_gs:
            eligible_both.append(name.upper())
        elif has_fv and not has_gs:
            missing_gemini_stress.append(name.upper())
    return eligible_both, missing_gemini_stress


def main():
    parser = argparse.ArgumentParser(description="Pre-scan weekly patrol summaries and result files.")
    parser.add_argument("--days", type=int, default=4, help="Lookback window in days for this week's round (default: 4)")
    parser.add_argument("--out", type=str, default="", help="Optional path to write full JSON output")
    args = parser.parse_args()

    cutoff_dt = datetime.now() - timedelta(days=args.days)
    cutoff_date = cutoff_dt.strftime("%Y-%m-%d")

    groups, paused = parse_guide_groups(GUIDE_PATH)
    active_tickers = {t for ts in groups.values() for t in ts}
    found_summaries, missing_groups = find_latest_group_summaries(groups, cutoff_date)
    summary_rows = parse_group_summary_rows(found_summaries)
    real_mods, note_only_none, missing_results = scan_result_files(groups, cutoff_date)
    eligible_new, missing_stress = scan_unassigned_new_stocks(active_tickers, set(paused))

    counts = {st: sum(1 for r in summary_rows if r["status"] == st) for st in VALID_STATUSES}
    row_tickers = {r["ticker"] for r in summary_rows}
    missing_from_summaries = sorted(active_tickers - row_tickers)

    print(f"=== 每週巡查收尾預掃報告（視窗 >= {cutoff_date}） ===")
    print(f"分組總數：第 1～{max(groups.keys()) if groups else 0} 組｜現役共 {len(active_tickers)} 檔｜暫停巡查 {len(paused)} 檔")
    print(f"本週組別總表：已找到 {len(found_summaries)} 組｜缺漏組別：{missing_groups if missing_groups else '無'}")
    print(f"總表統計：共 {len(summary_rows)} 檔｜建議重算 {counts['建議重算']}｜基準不完整 {counts['基準不完整']}｜有通知 {counts['有通知，不用重算']}｜沒事 {counts['沒事，不用重算']}")
    print(f"現役缺漏於組別總表：{missing_from_summaries if missing_from_summaries else '無'}")
    print(f"現役缺漏詳細結果檔：{missing_results if missing_results else '無'}")
    print(f"待納／待開新組（雙檔齊全未分組）：{eligible_new if eligible_new else '無'}")
    print(f"未納入新股（缺 Gemini 版壓測）：{missing_stress if missing_stress else '無'}")
    print(f"建議追蹤清單修改：實質提案 {len(real_mods)} 檔｜僅寫『無（附註）』{len(note_only_none)} 檔")

    if real_mods:
        print("\n--- 實質「建議追蹤清單修改」清單 ---")
        for item in real_mods:
            print(f"\n[第{item['group']}組] {item['ticker']}（{item['conclusion']}｜{item['date']}）")
            for ln in item["tracking_mod"].splitlines():
                if ln.strip():
                    print("  " + ln.strip())

    if args.out:
        payload = {
            "cutoff_date": cutoff_date,
            "groups": groups,
            "paused": paused,
            "missing_groups": missing_groups,
            "missing_from_summaries": missing_from_summaries,
            "missing_results": missing_results,
            "counts": counts,
            "summary_rows": summary_rows,
            "eligible_new": eligible_new,
            "missing_gemini_stress": missing_stress,
            "real_tracking_mods": real_mods,
            "note_only_none": note_only_none,
        }
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n[OK] Wrote JSON report to {out_p}")


if __name__ == "__main__":
    main()
