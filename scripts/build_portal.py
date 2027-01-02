import sys
import re
import html
import json
from pathlib import Path
from datetime import datetime

REPO_ROOT = Path(r"C:\Users\yomin\stock-reports")
SOURCE_ROOT = Path(r"C:\Users\yomin\OneDrive\Desktop\美股個股 基本面研究PDF資料")
TW_SOURCE_ROOT = Path(r"C:\Users\yomin\OneDrive\Desktop\台灣個股 基本面研究PDF資料")
OVERVIEWS_DIR = REPO_ROOT / "data" / "overviews"
REGISTRY_PATH = REPO_ROOT / "data" / "registry.json"
STOCKS_OUT_DIR = REPO_ROOT / "stocks"
LIVE_QUOTE_API = "https://stock-quotes.yomin701.workers.dev/"
RADAR_FEED_BASE = "https://raw.githubusercontent.com/alex4236701/sec-radar/main"
US_DIGEST_API = "https://script.google.com/macros/s/AKfycbzzgBPQc2mFm-1DyJt9gwaYuhTIvbktXbBHyUJxoC-Xe6HXoJQIEwWAMDsQo_AdkfvOHw/exec"

def is_tw_ticker(ticker: str) -> bool:
    return bool(re.fullmatch(r"\d{4,6}[A-Za-z]?", (ticker or "").strip()))

def get_source_dir(ticker: str) -> Path:
    base = TW_SOURCE_ROOT if is_tw_ticker(ticker) else SOURCE_ROOT
    return base / ticker

def fmt_price(val: float, ticker: str = "", compact: bool = False) -> str:
    if is_tw_ticker(ticker):
        if compact or float(val).is_integer():
            return f"NT${val:,.0f}"
        return f"NT${val:,.2f}".rstrip("0").rstrip(".")
    return f"${val:g}" if compact else f"${val:.2f}"

def fmt_range(low: float, high: float, ticker: str = "") -> str:
    if is_tw_ticker(ticker):
        lo_s = f"{low:,.0f}" if float(low).is_integer() else f"{low:,.2f}".rstrip("0").rstrip(".")
        hi_s = f"{high:,.0f}" if float(high).is_integer() else f"{high:,.2f}".rstrip("0").rstrip(".")
        return f"NT${lo_s}–{hi_s}"
    return f"${low:g}–{high:g}"

def find_latest_file(folder: Path, patterns: list[str]) -> Path | None:
    if not folder.exists():
        return None
    candidates = []
    for f in folder.glob("*.txt"):
        name = f.name
        for pat in patterns:
            if re.search(pat, name):
                m = re.search(r"(\d{4}-\d{2}-\d{2})", name)
                date_key = m.group(1) if m else "0000-00-00"
                candidates.append((date_key, f.stat().st_mtime, f))
                break
    if not candidates:
        return None
    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return candidates[0][2]

def read_text(p: Path) -> str:
    return p.read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip()

def parse_stage(text: str):
    lines = text.split("\n")
    title = lines[0].strip() if lines else ""
    meta_lines = []
    idx = 1
    while idx < len(lines):
        s = lines[idx].strip()
        if not s:
            idx += 1
            continue
        if s.startswith(("（", "(", "補充：", "查詢日", "財年對照：")):
            meta_lines.append(s)
            idx += 1
        else:
            break

    sections = []
    current = {"heading": None, "type": "normal", "lines": []}

    heading_patterns = [
        r"^重點卡$",
        r"^寫完後的大事.*$",
        r"^[0-9０-９]+、.+$",
        r"^【.+】$",
    ]

    def is_heading(raw_line: str, line_str: str, prev_blank: bool, next_blank: bool) -> bool:
        if not line_str or raw_line.startswith(("　", " ", "\t")):
            return False
        for hp in heading_patterns:
            if re.match(hp, line_str):
                return True
        if (
            prev_blank
            and next_blank
            and len(line_str) <= 28
            and not line_str.startswith(("・", "－", "-", "　", "（", "(", "這代表", "這一題", "這對你代表", "重點：", "結論", "小結", "補充", "以上是"))
            and "。" not in line_str
            and "：" not in line_str
        ):
            return True
        return False

    body_lines = lines[idx:]
    for i, raw in enumerate(body_lines):
        s = raw.strip()
        if re.match(r"^(出處|附錄|檔案紀錄)(\s|（|\(|：|:|$)", s):
            break
        prev_blank = (i == 0) or (body_lines[i - 1].strip() == "")
        next_blank = (i == len(body_lines) - 1) or (body_lines[i + 1].strip() == "")
        if is_heading(raw, s, prev_blank, next_blank):
            if current["heading"] or any(l.strip() for l in current["lines"]):
                sections.append(current)
            sec_type = "normal"
            if s == "重點卡":
                sec_type = "summary"
            elif s.startswith("寫完後的大事"):
                sec_type = "updates"
            elif s == "三家各像什麼":
                sec_type = "competitors"
            current = {"heading": s, "type": sec_type, "lines": []}
        else:
            current["lines"].append(raw)

    if current["heading"] or any(l.strip() for l in current["lines"]):
        sections.append(current)

    return {"title": title, "meta": meta_lines, "sections": sections}

def parse_tracking(text: str):
    lines = text.split("\n")
    title = lines[0].strip()
    meta = []
    items = []
    groups = []
    closed = []
    cur_group = None
    cur = None
    headers = None
    in_closed = False

    def flush_cur():
        nonlocal cur
        if cur is not None:
            items.append(cur)
            if cur_group is not None:
                cur_group["items"].append(cur)
            cur = None

    for line in lines[1:]:
        s = line.strip()
        if not s:
            continue
        if s in ("已結束", "【已結束】"):
            flush_cur()
            in_closed = True
            continue
        if in_closed:
            parts = [p.strip() for p in s.split("｜")]
            if len(parts) >= 2:
                m_c = re.match(r"^(\d+)[\.、]\s*(.+)$", parts[0])
                closed.append({
                    "num": m_c.group(1) if m_c else "",
                    "title": m_c.group(2) if m_c else parts[0],
                    "result": parts[1],
                    "date": parts[2] if len(parts) >= 3 else "",
                    "raw": s,
                })
            else:
                closed.append({"num": "", "title": s, "result": "", "date": "", "raw": s})
            continue
        m_tier = re.match(r"^【(甲|乙|丙)】\s*(.*)$", s)
        if m_tier:
            flush_cur()
            cur_group = {
                "tier": m_tier.group(1),
                "desc": m_tier.group(2).strip(),
                "items": [],
            }
            groups.append(cur_group)
            continue
        if "｜" in s:
            cols = [c.strip() for c in s.split("｜")]
            if cols and cols[0] == "編號":
                headers = cols
                continue
            if cols and re.match(r"^\d+$", cols[0]):
                flush_cur()
                item_fields = []
                for idx_c in range(2, len(cols)):
                    label = headers[idx_c] if headers and idx_c < len(headers) else ""
                    item_fields.append((label, cols[idx_c]))
                item_obj = {
                    "num": cols[0],
                    "title": cols[1] if len(cols) > 1 else "",
                    "fields": item_fields,
                }
                items.append(item_obj)
                if cur_group is not None:
                    cur_group["items"].append(item_obj)
                continue
        m = re.match(r"^(\d+)[\.、]\s*(.+)$", s)
        if m:
            flush_cur()
            cur = {"num": m.group(1), "title": m.group(2), "fields": []}
        elif cur is not None:
            if "：" in s:
                k, v = s.split("：", 1)
                cur["fields"].append((k.strip(), v.strip()))
            else:
                cur["fields"].append(("", s))
        else:
            meta.append(s)
    flush_cur()
    return {"title": title, "meta": meta, "items": items, "groups": groups, "closed": closed}

def parse_questions(text: str):
    lines = text.split("\n")
    title = lines[0].strip()
    meta = []
    groups = []
    cur_group = None
    cur_item = None

    for line in lines[1:]:
        s = line.strip()
        if not s:
            continue
        if s.startswith("【") and s.endswith("】"):
            if cur_item and cur_group:
                cur_group["items"].append(cur_item)
                cur_item = None
            if cur_group:
                groups.append(cur_group)
            cur_group = {"name": s.strip("【】"), "items": []}
        elif re.match(r"^\d+[、\.]", s):
            if cur_group is None:
                cur_group = {"name": "待查項目", "items": []}
            if cur_item:
                cur_group["items"].append(cur_item)
            cur_item = {"main": s, "notes": []}
        elif cur_item is not None:
            cur_item["notes"].append(s)
        else:
            meta.append(s)

    if cur_item and cur_group:
        cur_group["items"].append(cur_item)
    if cur_group:
        groups.append(cur_group)
    return {"title": title, "meta": meta, "groups": groups}

def parse_stress_test(text: str):
    lines = text.split("\n")
    sep_re = re.compile(r"^[=\-═─━]{5,}$")
    verify_prefixes = ("驗算聲明：", "驗算宣告：", "驗算註記：", "驗算紀錄：")

    def extract_verify_note(line: str) -> str:
        s = line.strip()
        stripped = s.lstrip("（(").rstrip("）)")
        if stripped.startswith(verify_prefixes):
            return stripped
        return ""

    idx = 0
    meta_lines = []
    # 支援開頭以 === / ═══ 包覆單行標題（例如 KEYS、UCTT）或多行標題+執行資訊（例如 FORM），或首行即標題（例如 COHR、CSCO）
    if lines and sep_re.match(lines[0].strip()):
        end_idx = None
        for k in range(1, min(len(lines), 12)):
            if sep_re.match(lines[k].strip()):
                end_idx = k
                break
        if end_idx is not None:
            header_block = [l.strip() for l in lines[1:end_idx] if l.strip()]
            title = header_block[0] if header_block else "反方壓力測試"
            meta_lines.extend(header_block[1:])
            idx = end_idx + 1
        else:
            title = lines[1].strip() if len(lines) > 1 else "反方壓力測試"
            idx = 2
    else:
        title = lines[0].strip() if lines else "反方壓力測試"
        idx = 1

    verify_note = ""
    while idx < len(lines):
        s = lines[idx].strip()
        if not s:
            idx += 1
            continue
        if sep_re.match(s) or s.strip("【】") == "開頭總評":
            break
        meta_lines.append(s)
        idx += 1

    sections = []
    current = {"heading": None, "type": "normal", "lines": []}
    i = idx
    while i < len(lines):
        s = lines[i].strip()
        vn = extract_verify_note(s)
        if vn:
            verify_note = vn
            i += 1
            continue
        # 支援獨立無底線的 【開頭總評】 標題行（例如 FORM）
        if s.strip("【】") == "開頭總評" and not (i + 1 < len(lines) and sep_re.match(lines[i + 1].strip())):
            if current["heading"] or any(l.strip() for l in current["lines"]):
                sections.append(current)
            current = {"heading": "開頭總評", "type": "summary", "lines": []}
            i += 1
            continue
        if sep_re.match(s):
            # 檢查是否為 === 標題 === / --- 標題 --- / ═══ 標題 ═══ / ─── 標題 ─── 區段標題
            if i + 2 < len(lines) and sep_re.match(lines[i + 2].strip()) and lines[i + 1].strip():
                heading = lines[i + 1].strip()
                clean_heading = heading.strip("【】")
                if (
                    clean_heading.startswith("附錄：給 Claude")
                    or "附錄：給 Claude" in clean_heading
                    or "Gemini 壓測審稿回饋" in clean_heading
                ):
                    for rem in lines[i + 3:]:
                        rem_vn = extract_verify_note(rem)
                        if rem_vn:
                            verify_note = rem_vn
                    break
                if clean_heading in ("驗算聲明", "驗算宣告", "驗算註記", "驗算紀錄"):
                    i += 3
                    while i < len(lines) and not lines[i].strip():
                        i += 1
                    if i < len(lines) and not sep_re.match(lines[i].strip()):
                        verify_note = "驗算聲明：" + lines[i].strip()
                        i += 1
                    continue
                if current["heading"] or any(l.strip() for l in current["lines"]):
                    sections.append(current)
                sec_type = "summary" if "開頭總評" in heading else "normal"
                current = {"heading": clean_heading if sec_type == "summary" else heading, "type": sec_type, "lines": []}
                i += 3
                continue
            # 檢查是否為分隔線後緊接 【附錄：給 Claude...】 或 【Gemini 壓測審稿回饋...】 或 【驗算聲明】（無下底線）
            if i + 1 < len(lines):
                nxt = lines[i + 1].strip()
                if "附錄：給 Claude" in nxt or "Gemini 壓測審稿回饋" in nxt:
                    for rem in lines[i + 2:]:
                        rem_vn = extract_verify_note(rem)
                        if rem_vn:
                            verify_note = rem_vn
                    break
                if nxt in ("【驗算聲明】", "【驗算宣告】", "【驗算註記】", "【驗算紀錄】"):
                    i += 2
                    while i < len(lines) and not lines[i].strip():
                        i += 1
                    if i < len(lines) and not sep_re.match(lines[i].strip()):
                        verify_note = "驗算聲明：" + lines[i].strip()
                        i += 1
                    continue
            i += 1
            continue
        if "附錄：給 Claude" in s or "Gemini 壓測審稿回饋" in s:
            for rem in lines[i + 1:]:
                rem_vn = extract_verify_note(rem)
                if rem_vn:
                    verify_note = rem_vn
            break
        current["lines"].append(lines[i])
        i += 1

    if current["heading"] or any(l.strip() for l in current["lines"]):
        sections.append(current)

    return {"title": title, "meta": meta_lines, "verify_note": verify_note, "sections": sections}

NUM_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])("
    r"[+\-－]?\$\d[\d,\.]*(?:\s*[億萬])?"
    r"|[+\-－]?\d[\d,\.]*\s*(?:億美元|億人民幣|百萬美元|萬美元|美元|元人民幣|億|%|個百分點|倍|萬股|天)"
    r")"
)

def highlight_numbers(escaped_text: str) -> str:
    return NUM_PATTERN.sub(r"<span class='num'>\1</span>", escaped_text)

def bold_numbers_clean(escaped_text: str) -> str:
    """Clean high-contrast numeric emphasis for overview prose (no blue pill clutter)."""
    return NUM_PATTERN.sub(r"<strong class='num-clean'>\1</strong>", escaped_text)

def format_ov_bullet_clean(text: str, badge_html: str = "") -> str:
    esc = html.escape(text)
    if "：" in esc:
        left, right = esc.split("：", 1)
        if 1 <= len(left) <= 38 and "。" not in left:
            return (
                f"<div class='bb-item-head'>{badge_html}<strong class='bb-lead'>{bold_numbers_clean(left)}</strong></div>"
                f"<div class='bb-item-body'>{bold_numbers_clean(right)}</div>"
            )
    return f"<div class='bb-item-body'>{badge_html}{bold_numbers_clean(esc)}</div>"

def merge_bear_and_red_flags(bear_points: list[str], red_flags: list[str]) -> list[tuple[str, str]]:
    """Merge bear_points and stress_test red_flags without duplication.
    Returns list of (text, badge_label) where badge_label is '' or '🛡️ 壓測紅線' / '🛡️ 壓測暗坑'.
    """
    if not red_flags:
        return [(b, "") for b in bear_points]

    def extract_tokens(s: str) -> set[str]:
        nums = set(re.findall(r"\d+(?:\.\d+)?%?", s))
        en = set(w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9]{2,}", s))
        zh = re.sub(r"[^\u4e00-\u9fff]", "", s)
        zh_grams = {zh[i:i+3] for i in range(max(0, len(zh) - 2))}
        return nums | en | zh_grams

    rf_tokens = [extract_tokens(r) for r in red_flags]
    matched_rfs: set[int] = set()
    merged: list[tuple[str, str]] = []

    for b in bear_points:
        bt = extract_tokens(b)
        is_rf = False
        for idx, rft in enumerate(rf_tokens):
            overlap = bt & rft
            if len(overlap) >= 2:
                is_rf = True
                matched_rfs.add(idx)
        merged.append((b, "🛡️ 壓測紅線" if is_rf else ""))

    for idx, rf in enumerate(red_flags):
        if idx not in matched_rfs:
            merged.append((rf, "🛡️ 壓測暗坑"))
    return merged

def smart_break_stage_summary(lines: list[str]) -> str:
    """Break dense stage summary paragraphs into scannable semantic lines WITHOUT altering original text."""
    raw_paras = [l.strip() for l in lines if l.strip()]
    if not raw_paras:
        return ""
    rows = []
    for p_idx, para in enumerate(raw_paras):
        clean_p = para.lstrip("・").strip()
        parts = [s for s in re.split(r"(?<=。)\s*", clean_p) if s]
        for s_idx, sent in enumerate(parts):
            tone = "neutral"
            tag = ""
            if any(sent.startswith(k) for k in ("好的一面", "好事", "好消息", "利多", "優點")):
                tone, tag = "pos", "利多"
            elif any(sent.startswith(k) for k in ("壞的一面", "另一個壞的一面", "壞事", "相對的壞事", "壞消息", "風險", "警訊")) or "偏壞" in sent[:10]:
                tone, tag = "neg", "風險"
            elif "中性" in sent[:10] or "偏中性" in sent[:10]:
                tone, tag = "mid", "中性"
            elif any(sent.startswith(k) for k in ("所以", "這些會讓", "前提：", "這代表", "結論", "因此")):
                tone, tag = "concl", "結論"
            elif p_idx == 0 and s_idx == 0:
                tone = "lead"
            esc = bold_numbers_clean(html.escape(sent))
            if tone == "lead":
                rows.append(f"<p class='st-lead-line'>{esc}</p>")
            elif tone == "concl":
                rows.append(f"<div class='st-concl-line'><span class='st-dot dot-blue'></span><span>{esc}</span></div>")
            else:
                dot_cls = "dot-green" if tone == "pos" else ("dot-red" if tone == "neg" else "dot-amber")
                tag_html = f"<span class='st-mini-tag tag-{tone}'>{tag}</span>" if tag else ""
                rows.append(f"<div class='st-point-line'><span class='st-dot {dot_cls}'></span><div>{tag_html}{esc}</div></div>")
    return "\n".join(rows)

def format_rich_html(text: str) -> str:
    esc = html.escape(text)
    if "：" in esc:
        left, right = esc.split("：", 1)
        if 1 <= len(left) <= 40 and "。" not in left:
            return f"<strong class='leadin'>{highlight_numbers(left)}：</strong>{highlight_numbers(right)}"
    return highlight_numbers(esc)

def format_table_cell_html(text: str) -> str:
    """Clean table cell formatting: escape HTML without blue .num pill overload."""
    s = html.escape(str(text))
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = s.replace("\n", "<br>")
    return s

def render_markdown_table(table_lines: list[str]) -> str:
    """Render standard Markdown pipe table (| a | b |) into responsive financial table."""
    def split_row(line: str) -> list[str]:
        s = line.strip()
        if s.startswith("|"):
            s = s[1:]
        if s.endswith("|"):
            s = s[:-1]
        return [c.strip() for c in s.split("|")]

    if len(table_lines) < 2:
        return ""
    headers = split_row(table_lines[0])
    # Detect optional separator row (|---|---|)
    start_row = 1
    aligns = [""] * len(headers)
    sep_cells = split_row(table_lines[1])
    if all(re.match(r"^:?-{2,}:?$", c.replace(" ", "")) for c in sep_cells if c):
        start_row = 2
        for idx, c in enumerate(sep_cells[:len(headers)]):
            c_clean = c.replace(" ", "")
            if c_clean.startswith(":") and c_clean.endswith(":"):
                aligns[idx] = "center"
            elif c_clean.endswith(":"):
                aligns[idx] = "right"
            else:
                aligns[idx] = "left"

    th_html = "".join(
        f'<th{f" class=\"col-{aligns[i]}\"" if aligns[i] else ""}>{format_table_cell_html(h)}</th>'
        for i, h in enumerate(headers)
    )
    body_rows = []
    for raw_r in table_lines[start_row:]:
        cells = split_row(raw_r)
        if not any(cells):
            continue
        tds = []
        for i in range(len(headers)):
            val = cells[i] if i < len(cells) else ""
            cls = f' class="col-{aligns[i]}"' if aligns[i] else ""
            tds.append(f"<td{cls}>{format_table_cell_html(val)}</td>")
        body_rows.append(f"<tr>{''.join(tds)}</tr>")

    return f"""
    <div class="fin-table-hint">← 左右滑動查看完整表格 →</div>
    <div class="fin-table-wrap">
      <table class="fin-table">
        <thead><tr>{th_html}</tr></thead>
        <tbody>{''.join(body_rows)}</tbody>
      </table>
    </div>
    """

def render_stage_table_card(sec_id: str, tbl: dict) -> str:
    """Render an overview-JSON-driven structured quick-reference table inside a stage tab."""
    if not tbl or not tbl.get("headers") or not tbl.get("rows"):
        return ""
    label = tbl.get("label") or "KEY METRICS TABLE｜本階段關鍵對照表"
    title = tbl.get("title") or "關鍵數字速覽表"
    note = tbl.get("note") or ""
    headers = tbl["headers"]
    aligns = tbl.get("aligns") or [""] * len(headers)
    col_widths = tbl.get("widths") or []

    colgroup_html = ""
    if col_widths:
        cols = "".join(
            f'<col style="width:{html.escape(str(w))}">' if w else "<col>"
            for w in col_widths[:len(headers)]
        )
        colgroup_html = f"<colgroup>{cols}</colgroup>"

    th_html = "".join(
        f'<th{f" class=\"col-{aligns[i]}\"" if i < len(aligns) and aligns[i] else ""}>{html.escape(str(h))}</th>'
        for i, h in enumerate(headers)
    )
    body_rows = []
    for row in tbl["rows"]:
        # row can be list of strings/dicts or {"cells": [...], "highlight": True}
        is_hl = False
        if isinstance(row, dict):
            cells = row.get("cells", [])
            is_hl = bool(row.get("highlight"))
        else:
            cells = row
        tds = []
        for i, cell in enumerate(cells):
            cls_list = []
            if i < len(aligns) and aligns[i]:
                cls_list.append(f"col-{aligns[i]}")
            if i == 0:
                cls_list.append("col-key")
            if isinstance(cell, dict):
                txt = str(cell.get("text", ""))
                tone = cell.get("tone", "")
                if tone:
                    cls_list.append(f"cell-{tone}")
                cell_html = format_table_cell_html(txt)
            else:
                cell_html = format_table_cell_html(str(cell))
            cls_attr = f' class="{" ".join(cls_list)}"' if cls_list else ""
            tds.append(f"<td{cls_attr}>{cell_html}</td>")
        tr_cls = ' class="row-hl"' if is_hl else ""
        body_rows.append(f"<tr{tr_cls}>{''.join(tds)}</tr>")

    note_html = f'<div class="fin-table-note">{format_table_cell_html(note)}</div>' if note else ""
    return f"""
    <article id="{sec_id}" class="panel-card table-panel">
      <div class="section-label accent">{html.escape(label)}</div>
      <h2 class="table-panel-title">{html.escape(title)}</h2>
      <div class="fin-table-hint">← 左右滑動查看完整表格 →</div>
      <div class="fin-table-wrap">
        <table class="fin-table">
          {colgroup_html}
          <thead><tr>{th_html}</tr></thead>
          <tbody>{''.join(body_rows)}</tbody>
        </table>
      </div>
      {note_html}
    </article>
    """

def render_lines_html(lines: list[str], mark_lead_para: bool = False) -> str:
    out = []
    in_ul = False
    in_sub_ul = False
    first_para_done = False

    def close_lists():
        nonlocal in_ul, in_sub_ul
        if in_sub_ul:
            out.append("</ul>")
            in_sub_ul = False
        if in_ul:
            out.append("</ul>")
            in_ul = False

    i = 0
    n = len(lines)
    while i < n:
        raw = lines[i]
        s = raw.strip()
        if not s:
            i += 1
            continue
        # Detect Markdown pipe table block (at least 2 consecutive lines starting with |)
        if s.startswith("|") and s.endswith("|") and i + 1 < n and lines[i + 1].strip().startswith("|"):
            close_lists()
            tbl_lines = []
            while i < n and lines[i].strip().startswith("|") and lines[i].strip().endswith("|"):
                tbl_lines.append(lines[i].strip())
                i += 1
            out.append(render_markdown_table(tbl_lines))
            continue
        i += 1
        if s.startswith("・"):
            content = s[1:].strip()
            if content.startswith(("這代表：", "這一題的結論：", "這對你代表：", "重點：")):
                close_lists()
                out.append(f"<div class='takeaway'><span class='tk-icon'>◆</span><div>{format_rich_html(content)}</div></div>")
                continue
            if in_sub_ul:
                out.append("</ul>")
                in_sub_ul = False
            if not in_ul:
                out.append("<ul class='main-list detail-block'>")
                in_ul = True
            out.append(f"<li>{format_rich_html(content)}</li>")
        elif raw.startswith(("　－", "  －", "　-", "  -", "\t-")) or s.startswith("－"):
            content = s.lstrip("－-").strip()
            if not in_ul:
                out.append("<ul class='main-list detail-block'>")
                in_ul = True
            if not in_sub_ul:
                out.append("<ul class='sub-list'>")
                in_sub_ul = True
            out.append(f"<li>{format_rich_html(content)}</li>")
        elif re.match(r"^[0-9０-９]+[\.．]\s+.+$", s) and (raw.startswith(("　", " ", "\t")) or "。" in s):
            if not in_ul:
                out.append("<ul class='main-list detail-block'>")
                in_ul = True
            if not in_sub_ul:
                out.append("<ul class='sub-list'>")
                in_sub_ul = True
            out.append(f"<li>{format_rich_html(s)}</li>")
        else:
            close_lists()
            if s.startswith(("這一題的結論：", "這代表：", "這對你代表：", "重點：", "小結：")):
                out.append(f"<div class='takeaway'><span class='tk-icon'>◆</span><div>{format_rich_html(s)}</div></div>")
            elif mark_lead_para and not first_para_done and not in_ul:
                first_para_done = True
                out.append(f"<p class='lead-para'>{format_rich_html(s)}</p>")
            else:
                out.append(f"<p class='body-para'>{format_rich_html(s)}</p>")

    close_lists()
    return "\n".join(out)

def render_competitors_section(lines: list[str]) -> str:
    card_objs = []
    footer = []
    for raw in lines:
        s = raw.strip()
        if not s:
            continue
        is_sub = bool(card_objs) and (raw.startswith(("　", " ", "\t")) or s.startswith(("－", "-", "—", "–")))
        if s.startswith("・") and not raw.startswith(("　", " ", "\t")):
            content = s[1:].strip()
            head, body = content.split("：", 1) if "：" in content else (content, "")
            card_objs.append({"head": head, "body": body, "subs": []})
        elif is_sub:
            sub_txt = re.sub(r"^[－\-—–・]\s*", "", s)
            card_objs[-1]["subs"].append(sub_txt)
        else:
            footer.append(f"<div class='takeaway'><span class='tk-icon'>◆</span><div>{format_rich_html(s)}</div></div>")

    cards_html = []
    for c in card_objs:
        subs_html = ""
        if c["subs"]:
            li_items = []
            for st in c["subs"]:
                cls = "comp-sub-win" if st.startswith("贏") else ("comp-sub-lose" if st.startswith("輸") else "")
                li_items.append(f"<li class='{cls}'>{format_rich_html(st)}</li>")
            subs_html = f"<ul class='comp-subs'>{''.join(li_items)}</ul>"
        cards_html.append(f"""
            <div class="comp-card">
              <div class="comp-head">{highlight_numbers(html.escape(c['head']))}</div>
              <div class="comp-body">{highlight_numbers(html.escape(c['body']))}</div>
              {subs_html}
            </div>
        """)
    return f"<div class='comp-grid'>{''.join(cards_html)}</div>{''.join(footer)}"

def render_stress_lines_html(lines: list[str]) -> str:
    out = []
    in_ul = False
    in_sub_ul = False

    def close_lists():
        nonlocal in_ul, in_sub_ul
        if in_sub_ul:
            out.append("</ul>")
            in_sub_ul = False
        if in_ul:
            out.append("</ul>")
            in_ul = False

    def style_tags(text: str) -> str:
        s = format_rich_html(text)
        s = s.replace("【未爆新地雷】", "<span class='badge tone-red'>未爆新地雷</span> ")
        s = s.replace("【已知硬傷／已部分反映】", "<span class='badge tone-amber'>已知硬傷／已部分反映</span> ")
        s = re.sub(r"【(反向平衡[^】]*)】", r"<span class='badge tone-green'>\1</span>", s)
        return s

    for raw in lines:
        s = raw.strip()
        if not s:
            continue
        if re.match(r"^[0-9]+[、\.].+", s) and not raw.startswith(("　", "  ")):
            close_lists()
            out.append(f"<h3 class='st-subhead'>{style_tags(s)}</h3>")
        elif s.startswith("【") and s.endswith("】"):
            close_lists()
            out.append(f"<h3 class='st-subhead'>{style_tags(s)}</h3>")
        elif s.startswith("白話結論：") or s.startswith("・白話結論："):
            close_lists()
            clean = s.lstrip("・").strip()
            out.append(f"<div class='takeaway'><span class='tk-icon'>◆</span><div>{style_tags(clean)}</div></div>")
        elif s.startswith("・出處：") or s.startswith("出處："):
            close_lists()
            clean = s.lstrip("・").strip()
            out.append(f"<div class='st-source'>{html.escape(clean)}</div>")
        elif s.startswith("・"):
            content = s[1:].strip()
            if in_sub_ul:
                out.append("</ul>")
                in_sub_ul = False
            if not in_ul:
                out.append("<ul class='main-list detail-block'>")
                in_ul = True
            out.append(f"<li>{style_tags(content)}</li>")
        elif raw.startswith(("　－", "  －", "　-", "  -", "\t-", "　1.", "　2.", "　3.", "　4.", "　5.")) or s.startswith("－"):
            content = s.lstrip("－-").strip()
            if not in_ul:
                out.append("<ul class='main-list detail-block'>")
                in_ul = True
            if not in_sub_ul:
                out.append("<ul class='sub-list'>")
                in_sub_ul = True
            out.append(f"<li>{style_tags(content)}</li>")
        else:
            close_lists()
            out.append(f"<p class='lead-para'>{style_tags(s)}</p>")

    close_lists()
    return "\n".join(out)

def render_staggered_ticks(ticks: list, min_gap: float = 13.5):
    """Arrange ruler ticks into up to 3 vertical rows so nearby labels never collide.
    Each tick: {'pos': float, 'cls': str, 'text': str, 'prefer_low': bool}
    Returns (ticks_html, max_row_index) where max_row_index is 0, 1, or 2.
    """
    ordered = sorted(ticks, key=lambda t: (t["pos"], 1 if t.get("prefer_low") else 0))
    rows = [[], [], []]

    def can_fit(row_idx, pos):
        return all(abs(pos - placed["pos"]) >= min_gap for placed in rows[row_idx])

    for t in ordered:
        placed = False
        if not can_fit(0, t["pos"]) and not t.get("prefer_low"):
            colliding = [p for p in rows[0] if abs(t["pos"] - p["pos"]) < min_gap]
            if len(colliding) == 1 and colliding[0].get("prefer_low") and can_fit(1, colliding[0]["pos"]):
                moved = colliding[0]
                rows[0].remove(moved)
                rows[1].append(moved)
                rows[0].append(t)
                placed = True
        if not placed:
            for r_idx in range(3):
                if can_fit(r_idx, t["pos"]):
                    rows[r_idx].append(t)
                    placed = True
                    break
        if not placed:
            rows[2].append(t)

    max_row = 2 if rows[2] else (1 if rows[1] else 0)
    parts = []
    for r_idx, row_ticks in enumerate(rows):
        row_cls = "" if r_idx == 0 else f" tick-row{r_idx + 1}"
        for t in row_ticks:
            pos = max(3.5, min(96.5, t["pos"]))
            cls = f"ruler-tick {t['cls']}{row_cls}".strip()
            parts.append(f'<div class="{cls}" style="left:{pos:.1f}%">{t["text"]}</div>')
    return "\n        ".join(parts), max_row


def build_valuation_html(vz: dict, ticker: str = "") -> str:
    if not vz:
        return ""
    low_bound = round(vz["cheap"] * 0.82, 1)
    high_bound = round(vz["hot"] * 1.18, 1)
    span = high_bound - low_bound if high_bound > low_bound else 1
    def pct(val):
        return max(2, min(98, (val - low_bound) / span * 100))

    p_cheap = pct(vz["cheap"])
    p_mid = pct(vz["mid"])
    p_hot = pct(vz["hot"])
    p_cur = pct(vz["current"])

    scenarios_html = ""
    if vz.get("scenarios"):
        sc_items = []
        for sc in vz["scenarios"]:
            tone = sc.get("tone", "blue")
            sc_items.append(f"""
            <div class="sc-item tone-{tone}">
              <div class="sc-name">{html.escape(sc['name'])}</div>
              <div class="sc-price">{html.escape(sc['price'])}</div>
              <div class="sc-diff">{html.escape(sc['diff'])}</div>
            </div>
            """)
        scenarios_html = f"<div class='sc-grid'>{''.join(sc_items)}</div>"

    note_html = f"<div class='val-note'>{html.escape(vz['note'])}</div>" if vz.get("note") else ""

    val_ticks_html, val_max_row = render_staggered_ticks([
        {"pos": p_cheap, "cls": "", "text": fmt_price(vz['cheap'], ticker), "prefer_low": False},
        {"pos": p_mid,   "cls": "mid-tick", "text": f"▲ 中樞 {fmt_price(vz['mid'], ticker)}", "prefer_low": True},
        {"pos": p_hot,   "cls": "", "text": fmt_price(vz['hot'], ticker), "prefer_low": False},
    ])
    val_wrap_cls = "ruler-wrap" + (f" has-row{val_max_row + 1}" if val_max_row > 0 else "")

    return f"""
    <section class="panel-card val-panel">
      <div class="section-label">VALUATION RULER｜合理價三區與情境對照</div>
      <div class="val-top">
        <div>
          <div class="val-main-price">
            <span class="val-cur-num" id="valCurPrice">{fmt_price(vz['current'], ticker)}</span>
            <span class="badge tone-amber" id="valZoneBadge">{html.escape(vz.get('label',''))}</span>
            <span class="live-chg mono" id="valChgBadge"></span>
          </div>
          <div class="source-chip" id="valDateNote" style="margin-top:4px">報告基準價 {fmt_price(vz['current'], ticker)}</div>
        </div>
        <div class="val-thresholds">
          <div><span class="dot green"></span>便宜線 <strong>&lt; {fmt_price(vz['cheap'], ticker)}</strong></div>
          <div><span class="dot blue"></span>合理中樞 <strong>{fmt_price(vz['mid'], ticker)}</strong></div>
          <div><span class="dot red"></span>過熱線 <strong>&ge; {fmt_price(vz['hot'], ticker)}</strong></div>
        </div>
      </div>
      <div class="{val_wrap_cls}">
        <div class="ruler-pin cur-pin" id="valCurPin" style="left:{p_cur:.1f}%">
          <div class="pin-tag" id="valCurPinTag">現價 {fmt_price(vz['current'], ticker)}</div>
          <div class="pin-line"></div>
        </div>
        <div class="ruler-bar">
          <div class="r-zone r-cheap" style="width:{p_cheap:.1f}%"><span>便宜區</span></div>
          <div class="r-zone r-fair" style="width:{p_hot - p_cheap:.1f}%"><span>合理區</span></div>
          <div class="r-zone r-hot" style="width:{100 - p_hot:.1f}%"><span>過熱區</span></div>
        </div>
        {val_ticks_html}
      </div>
      {note_html}
      {scenarios_html}
    </section>
    """

def build_stress_ruler_html(rl: dict, ticker: str = "") -> str:
    if not rl or not all(k in rl for k in ("current", "panic_low", "panic_high", "entry_low", "entry_high", "mid", "sell_low", "sell_high")):
        return ""
    low_b = min(rl["panic_low"] * 0.88, rl["current"] * 0.90)
    high_b = max(rl["sell_high"] * 1.06, rl["current"] * 1.08)
    span = high_b - low_b if high_b > low_b else 1

    def pct(val):
        return max(0.0, min(100.0, (val - low_b) / span * 100.0))

    p_pl = pct(rl["panic_low"])
    p_ph = pct(rl["panic_high"])
    p_el = pct(rl["entry_low"])
    p_eh = pct(rl["entry_high"])
    p_mid = pct(rl["mid"])
    p_sl = pct(rl["sell_low"])
    p_cur = pct(rl["current"])

    has_right = (
        rl.get("right_low") is not None
        and rl.get("right_high") is not None
        and rl["right_low"] < rl["right_high"]
        and rl["right_low"] >= rl["entry_high"]
        and rl["right_high"] <= rl["sell_low"]
    )
    right_label = rl.get("right_label") or "右側1/5"

    w_tail = p_pl
    w_panic = max(0, p_ph - p_pl)
    w_gap = max(0, p_el - p_ph)
    w_entry = max(0, p_eh - p_el)
    w_sell = max(0, 100.0 - p_sl)

    c_panic = p_pl + w_panic / 2
    c_entry = p_el + w_entry / 2

    tick_items = [
        {"pos": c_panic, "cls": "purple-tick", "text": fmt_range(rl['panic_low'], rl['panic_high'], ticker), "prefer_low": False},
        {"pos": c_entry, "cls": "green-tick",  "text": fmt_range(rl['entry_low'], rl['entry_high'], ticker), "prefer_low": False},
        {"pos": p_mid,   "cls": "mid-tick",    "text": f"▲ 中樞 {fmt_price(rl['mid'], ticker)}", "prefer_low": True},
    ]

    if has_right:
        p_rl = pct(rl["right_low"])
        p_rh = pct(rl["right_high"])
        w_wait1 = max(0, p_rl - p_eh)
        w_right = max(0, p_rh - p_rl)
        w_wait2 = max(0, p_sl - p_rh)
        c_right = p_rl + w_right / 2
        tick_items.append({"pos": c_right, "cls": "amber-tick", "text": fmt_range(rl['right_low'], rl['right_high'], ticker), "prefer_low": False})
        right_legend_html = f'<div><span class="dot amber"></span>{html.escape(right_label)} <strong>{fmt_range(rl["right_low"], rl["right_high"], ticker)}</strong></div>'
        right_short = "折現" if "折現" in right_label else "右側"
        wait_zones_html = (
            f'<div class="r-zone r-fair" style="width:{w_wait1:.1f}%"></div>'
            f'<div class="r-zone r-right" style="width:{w_right:.1f}%"><span>{right_short}</span></div>'
            f'<div class="r-zone r-fair" style="width:{w_wait2:.1f}%"><span>觀望區</span></div>'
        )
    else:
        w_wait = max(0, p_sl - p_eh)
        right_legend_html = ""
        wait_zones_html = f'<div class="r-zone r-fair" style="width:{w_wait:.1f}%"><span>觀望區</span></div>'

    tick_items.append({"pos": p_sl, "cls": "red-tick", "text": f"{fmt_price(rl['sell_low'], ticker, compact=True)}+", "prefer_low": False})
    st_ticks_html, st_max_row = render_staggered_ticks(tick_items)
    st_wrap_cls = "ruler-wrap st-ruler-wrap" + (f" has-row{st_max_row + 1}" if st_max_row > 0 else "")

    return f"""
      <div class="st-ruler-legend">
        <div><span class="dot purple"></span>極端加碼 <strong>{fmt_range(rl['panic_low'], rl['panic_high'], ticker)}</strong></div>
        <div><span class="dot green"></span>正常試單 <strong>{fmt_range(rl['entry_low'], rl['entry_high'], ticker)}</strong></div>
        <div><span class="dot blue"></span>校準中樞 <strong>{fmt_price(rl['mid'], ticker)}</strong></div>
        {right_legend_html}
        <div><span class="dot red"></span>過熱賣出 <strong>{fmt_range(rl['sell_low'], rl['sell_high'], ticker)}+</strong></div>
      </div>
      <div class="{st_wrap_cls}">
        <div class="ruler-pin cur-pin" id="stCurPin" style="left:{p_cur:.1f}%">
          <div class="pin-tag" id="stCurPinTag">現價 {fmt_price(rl['current'], ticker)}</div>
          <div class="pin-line"></div>
        </div>
        <div class="ruler-bar">
          <div class="r-zone r-tail" style="width:{w_tail:.1f}%"></div>
          <div class="r-zone r-panic" style="width:{w_panic:.1f}%"><span>加碼</span></div>
          <div class="r-zone r-gap" style="width:{w_gap:.1f}%"></div>
          <div class="r-zone r-cheap" style="width:{w_entry:.1f}%"><span>試單</span></div>
          {wait_zones_html}
          <div class="r-zone r-hot" style="width:{w_sell:.1f}%"><span>過熱賣出區</span></div>
        </div>
        {st_ticks_html}
      </div>
    """

def build_valuation_drawer_inner(vz: dict, ticker: str = "") -> str:
    if not vz:
        return ""
    low_bound = round(vz["cheap"] * 0.82, 1)
    high_bound = round(vz["hot"] * 1.18, 1)
    span = high_bound - low_bound if high_bound > low_bound else 1
    def pct(val):
        return max(2, min(98, (val - low_bound) / span * 100))

    p_cheap = pct(vz["cheap"])
    p_mid = pct(vz["mid"])
    p_hot = pct(vz["hot"])
    p_cur = pct(vz["current"])

    scenarios_html = ""
    if vz.get("scenarios"):
        sc_items = []
        for sc in vz["scenarios"]:
            tone = sc.get("tone", "blue")
            sc_items.append(f"""
            <div class="sc-item tone-{tone}">
              <div class="sc-name">{html.escape(sc['name'])}</div>
              <div class="sc-price">{html.escape(sc['price'])}</div>
              <div class="sc-diff">{html.escape(sc['diff'])}</div>
            </div>
            """)
        scenarios_html = f"<div class='sc-grid'>{''.join(sc_items)}</div>"

    note_html = f"<div class='val-note'>{html.escape(vz['note'])}</div>" if vz.get("note") else ""
    val_ticks_html, val_max_row = render_staggered_ticks([
        {"pos": p_cheap, "cls": "", "text": fmt_price(vz['cheap'], ticker), "prefer_low": False},
        {"pos": p_mid,   "cls": "mid-tick", "text": f"▲ 中樞 {fmt_price(vz['mid'], ticker)}", "prefer_low": True},
        {"pos": p_hot,   "cls": "", "text": fmt_price(vz['hot'], ticker), "prefer_low": False},
    ])
    val_wrap_cls = "ruler-wrap" + (f" has-row{val_max_row + 1}" if val_max_row > 0 else "")

    return f"""
      <div class="orig-val-body">
        <div class="val-thresholds" style="margin-bottom:26px">
          <div><span class="dot green"></span>便宜線 <strong>&lt; {fmt_price(vz['cheap'], ticker)}</strong></div>
          <div><span class="dot blue"></span>合理中樞 <strong>{fmt_price(vz['mid'], ticker)}</strong></div>
          <div><span class="dot red"></span>過熱線 <strong>&ge; {fmt_price(vz['hot'], ticker)}</strong></div>
          <div style="margin-left:auto;font-size:0.78rem" id="valDateNote">報告基準價 {fmt_price(vz['current'], ticker)}</div>
        </div>
        <div class="{val_wrap_cls}">
          <div class="ruler-pin cur-pin" id="valCurPin" style="left:{p_cur:.1f}%">
            <div class="pin-tag" id="valCurPinTag">現價 {fmt_price(vz['current'], ticker)}</div>
            <div class="pin-line"></div>
          </div>
          <div class="ruler-bar">
            <div class="r-zone r-cheap" style="width:{p_cheap:.1f}%"><span>便宜區</span></div>
            <div class="r-zone r-fair" style="width:{p_hot - p_cheap:.1f}%"><span>合理區</span></div>
            <div class="r-zone r-hot" style="width:{100 - p_hot:.1f}%"><span>過熱區</span></div>
          </div>
          {val_ticks_html}
        </div>
        {note_html}
        {scenarios_html}
      </div>
    """

def build_stress_overview_card(st_ov: dict, ticker: str = "", vz: dict | None = None, as_hero: bool = False) -> str:
    if not st_ov:
        return ""
    ruler_html = build_stress_ruler_html(st_ov.get("ruler"), ticker)
    zones_html = ""
    for z in st_ov.get("action_zones", []):
        tone = z.get("tone", "blue")
        zones_html += f"""
        <div class="az-item tone-{tone}">
          <div class="az-label">{html.escape(z['label'])}</div>
          <div class="az-price mono">{html.escape(z['price'])}</div>
          <div class="az-sub">{html.escape(z['sub'])}</div>
        </div>
        """
    crash_html = ""
    for c in st_ov.get("crash_layers", []):
        crash_html += f"""
        <div class="crash-pill">
          <span class="crash-name">{html.escape(c['name'])}</span>
          <strong class="mono">{html.escape(c['price'])}</strong>
          <span class="crash-diff">{html.escape(c['diff'])}</span>
        </div>
        """
    if as_hero:
        cur_p_val = (st_ov.get("ruler") or {}).get("current") or (vz or {}).get("current")
        cur_p_str = fmt_price(cur_p_val, ticker) if cur_p_val is not None else "-"
        drawer_html = ""
        if vz:
            drawer_html = f"""
      <details class="orig-val-drawer">
        <summary>
          <span>📐 對照：原第 4 階段合理價估算與最傷／最好情境（點此展開原版三區尺）</span>
          <span class="orig-val-summary-nums mono">便宜 &lt; {fmt_price(vz['cheap'], ticker)} ｜ 中樞 {fmt_price(vz['mid'], ticker)} ｜ 過熱 &ge; {fmt_price(vz['hot'], ticker)} ▾</span>
        </summary>
        {build_valuation_drawer_inner(vz, ticker)}
      </details>
            """
        return f"""
    <section class="panel-card hero-action-panel">
      <div class="hero-top">
        <div>
          <div class="section-label accent" style="margin-bottom:4px">PRIMARY ACTION RULER｜反方壓測校準・實戰價位尺</div>
          <div class="hero-price-row">
            <span class="hero-price mono" id="heroCurPrice">{cur_p_str}</span>
            <span class="live-chg mono" id="heroChgBadge"></span>
            <span class="badge tone-{st_ov.get('verdict_tone','blue')}" id="heroActionPosBadge">計算落點中…</span>
          </div>
          <div class="source-chip" id="heroPriceMeta">{html.escape(st_ov.get('base_price_note',''))}</div>
        </div>
        <div class="hero-verdict-box">
          <div class="hero-action-pill">
            <span class="badge tone-{st_ov.get('verdict_tone','amber')}">操作態度</span>
            <span>{html.escape(st_ov.get('verdict',''))}</span>
          </div>
          <button class="ctrl-btn active-mode" onclick="switchTab('stress')" style="font-size:12.5px">查看完整反方壓測與先跑紅線 →</button>
        </div>
      </div>
      {ruler_html}
      <div class="az-grid">{zones_html}</div>
      <div class="crash-strip">{crash_html}</div>
      {drawer_html}
    </section>
        """

    return f"""
    <section class="panel-card stress-ov-panel">
      <div class="st-ov-top">
        <div>
          <div class="section-label red">STRESS TEST ACTION CARD｜反方壓力測試・下單前風控行動卡</div>
          <div class="st-verdict-row">
            <span class="badge tone-{st_ov.get('verdict_tone','amber')}">操作態度</span>
            <strong class="st-verdict-text">{html.escape(st_ov.get('verdict',''))}</strong>
          </div>
          <div class="source-chip" style="margin-top:4px">{html.escape(st_ov.get('base_price_note',''))}</div>
        </div>
        <button class="ctrl-btn active-mode" onclick="switchTab('stress')">查看完整壓測與先跑紅線 →</button>
      </div>
      {ruler_html}
      <div class="az-grid">{zones_html}</div>
      <div class="crash-strip">{crash_html}</div>
    </section>
    """

def build_stage_tab(key: str, st: dict, filename: str, stage_table: dict | None = None) -> str:
    meta_html = ""
    if st["meta"]:
        meta_items = "".join(f"<li>{html.escape(m)}</li>" for m in st["meta"])
        meta_html = f"""
        <details class="meta-drawer">
          <summary>查詢日期與版本修訂紀錄（{len(st['meta'])} 條）</summary>
          <ul>{meta_items}</ul>
        </details>
        """
    toc_links = []
    sec_blocks = []
    table_inserted = False

    def maybe_insert_table():
        nonlocal table_inserted
        if stage_table and not table_inserted:
            tbl_id = f"{key}-quick-table"
            tbl_title = stage_table.get("toc_title") or stage_table.get("title") or "關鍵對照表"
            short_t = tbl_title if len(tbl_title) <= 20 else tbl_title[:20] + "…"
            toc_links.append(f'<a class="toc-link" href="#{tbl_id}" data-target="{tbl_id}">📊 {html.escape(short_t)}</a>')
            sec_blocks.append(render_stage_table_card(tbl_id, stage_table))
            table_inserted = True

    for i, sec in enumerate(st["sections"]):
        sec_id = f"{key}-sec-{i}"
        heading = sec["heading"]
        if heading:
            short_h = heading if len(heading) <= 20 else heading[:20] + "…"
            toc_links.append(f'<a class="toc-link" href="#{sec_id}" data-target="{sec_id}">{html.escape(short_h)}</a>')
        if sec["type"] == "summary":
            body = render_lines_html(sec["lines"])
            sec_blocks.append(f"""
            <article id="{sec_id}" class="panel-card summary-panel">
              <div class="section-label accent">EXECUTIVE SUMMARY｜重點卡</div>
              {body}
            </article>
            """)
            maybe_insert_table()
        elif sec["type"] == "updates":
            body = render_lines_html(sec["lines"])
            sec_blocks.append(f"""
            <article id="{sec_id}" class="panel-card update-panel">
              <div class="section-label amber">LATEST UPDATES｜{html.escape(heading)}</div>
              {body}
            </article>
            """)
        elif sec["type"] == "competitors":
            body = render_competitors_section(sec["lines"])
            sec_blocks.append(f"""
            <article id="{sec_id}" class="panel-card content-panel">
              <h2>{html.escape(heading)}</h2>
              {body}
            </article>
            """)
        else:
            body = render_lines_html(sec["lines"], mark_lead_para=True)
            h_html = f"<h2>{html.escape(heading)}</h2>" if heading else ""
            sec_blocks.append(f"""
            <article id="{sec_id}" class="panel-card content-panel">
              {h_html}
              {body}
            </article>
            """)
    maybe_insert_table()
    return f"""
    <div class="stage-layout">
      <aside class="toc-sidebar">
        <button type="button" class="toc-title" onclick="this.closest('.toc-sidebar').classList.toggle('toc-open')">
          <span>本章目錄（{len(toc_links)} 節）</span>
          <span class="toc-chevron" aria-hidden="true">▾</span>
        </button>
        <nav class="toc-nav">{''.join(toc_links)}</nav>
      </aside>
      <div class="stage-main">
        <div class="stage-title-bar">
          <h1>{html.escape(st['title'])}</h1>
          <div class="source-chip">來源：{html.escape(filename)}（已自動濾除研究員出處附錄）</div>
        </div>
        {meta_html}
        {''.join(sec_blocks)}
      </div>
    </div>
    """

def build_stress_tab(st: dict, filename: str) -> str:
    meta_html = ""
    if st["meta"]:
        meta_items = "".join(f"<li>{html.escape(m)}</li>" for m in st["meta"])
        meta_html = f"""
        <details class="meta-drawer">
          <summary>壓測執行資訊與股價對照（{len(st['meta'])} 條）</summary>
          <ul>{meta_items}</ul>
        </details>
        """
    toc_links = []
    sec_blocks = []
    for i, sec in enumerate(st["sections"]):
        sec_id = f"stress-sec-{i}"
        heading = sec["heading"] or f"段落 {i+1}"
        short_h = heading if len(heading) <= 20 else heading[:20] + "…"
        toc_links.append(f'<a class="toc-link" href="#{sec_id}" data-target="{sec_id}">{html.escape(short_h)}</a>')
        body = render_stress_lines_html(sec["lines"])
        if sec["type"] == "summary":
            sec_blocks.append(f"""
            <article id="{sec_id}" class="panel-card stress-summary-panel">
              <div class="section-label red">STRESS TEST VERDICT｜{html.escape(heading)}</div>
              {body}
            </article>
            """)
        else:
            sec_blocks.append(f"""
            <article id="{sec_id}" class="panel-card content-panel">
              <h2>{html.escape(heading)}</h2>
              {body}
            </article>
            """)
    verify_chip = f"｜{html.escape(st['verify_note'])}" if st.get("verify_note") else ""
    return f"""
    <div class="stage-layout">
      <aside class="toc-sidebar">
        <button type="button" class="toc-title" onclick="this.closest('.toc-sidebar').classList.toggle('toc-open')">
          <span>壓測章節目錄（{len(toc_links)} 節）</span>
          <span class="toc-chevron" aria-hidden="true">▾</span>
        </button>
        <nav class="toc-nav">{''.join(toc_links)}</nav>
      </aside>
      <div class="stage-main">
        <div class="stage-title-bar">
          <h1>🛡️ {html.escape(st['title'])}</h1>
          <div class="source-chip">來源：{html.escape(filename)}（已自動濾除給 Claude 的審稿回饋附錄）{verify_chip}</div>
        </div>
        {meta_html}
        {''.join(sec_blocks)}
      </div>
    </div>
    """

def render_stock_page(ticker: str, all_tickers: list[dict]):
    ticker = ticker.upper()
    ticker_dir = get_source_dir(ticker)
    ov_path = OVERVIEWS_DIR / f"{ticker}.json"
    if not ov_path.exists():
        raise FileNotFoundError(f"Missing overview JSON: {ov_path}")
    ov = json.loads(ov_path.read_text(encoding="utf-8"))

    ov_sources = ov.get("source_files") or {}
    def pick_file(key: str, patterns: list[str]) -> Path | None:
        if key in ov_sources and ov_sources[key]:
            candidate = ticker_dir / ov_sources[key]
            if candidate.exists():
                return candidate
        return find_latest_file(ticker_dir, patterns)

    files = {
        "s1": pick_file("s1", [r"第[1一]階段"]),
        "s2": pick_file("s2", [r"第[2二]階段"]),
        "s3": pick_file("s3", [r"第[3三]階段"]),
        "s4": pick_file("s4", [r"第[4四]階段", r"重算合理價"]),
        "track": find_latest_file(ticker_dir, [r"追蹤清單"]) or pick_file("track", [r"追蹤清單"]),
        "qa": pick_file("qa", [r"疑問"]),
        "stress": pick_file("stress", [r"壓力測試"]),
    }

    stages = {}
    for k in ["s1", "s2", "s3", "s4"]:
        if files[k]:
            stages[k] = parse_stage(read_text(files[k]))

    track_data = parse_tracking(read_text(files["track"])) if files["track"] else {"title": "追蹤清單", "meta": [], "items": [], "groups": [], "closed": []}
    qa_data = parse_questions(read_text(files["qa"])) if files["qa"] else {"title": "待查疑問", "meta": [], "groups": []}
    stress_data = parse_stress_test(read_text(files["stress"])) if files["stress"] else None

    total_track = len(track_data["items"])
    total_qa = sum(len(g["items"]) for g in qa_data["groups"])

    # Stock Switcher Options
    switcher_opts = "".join(
        f'<option value="{t["ticker"]}.html" {"selected" if t["ticker"] == ticker else ""}>{t["ticker"]} — {html.escape(t["company_name"])}</option>'
        for t in all_tickers
    )

    kpi_html = ""
    live_kpi_bound = False
    for kpi in ov.get("kpis", []):
        tone = kpi.get("tone", "blue")
        is_price_kpi = (not live_kpi_bound) and bool(re.search(r"股價|收盤價|現價", kpi.get("label", "")))
        if is_price_kpi:
            live_kpi_bound = True
            kpi_html += f"""
        <div class="kpi-card tone-{tone}" id="kpiLivePriceCard">
          <div class="kpi-label" id="kpiLivePriceLabel">{html.escape(kpi['label'])}</div>
          <div class="kpi-val" id="kpiLivePriceVal">{html.escape(kpi['value'])}</div>
          <div class="kpi-sub" id="kpiLivePriceSub">{html.escape(kpi['sub'])}</div>
        </div>
        """
        else:
            kpi_html += f"""
        <div class="kpi-card tone-{tone}">
          <div class="kpi-label">{html.escape(kpi['label'])}</div>
          <div class="kpi-val">{html.escape(kpi['value'])}</div>
          <div class="kpi-sub">{html.escape(kpi['sub'])}</div>
        </div>
        """

    bull_li = "".join(f"<li class='bb-clean-item'>{format_ov_bullet_clean(x)}</li>" for x in ov.get("bull_points", []))
    st_ov_data = ov.get("stress_test") if (stress_data and ov.get("stress_test")) else None
    merged_bears = merge_bear_and_red_flags(
        ov.get("bear_points", []),
        (st_ov_data or {}).get("red_flags", []),
    )
    bear_li = "".join(
        f"<li class='bb-clean-item'>{format_ov_bullet_clean(txt, f'<span class=\"rf-mini-badge\">{html.escape(b_lbl)}</span>' if b_lbl else '')}</li>"
        for txt, b_lbl in merged_bears
    )

    tl_cards = []
    for t in ov.get("timeline", []):
        d = t.get("date", "")
        ev = t.get("event", "")
        if "：" in ev:
            ev_head, ev_body = ev.split("：", 1)
            ev_html = f"<div class='tl2-title'>{html.escape(ev_head)}</div><div class='tl2-desc'>{bold_numbers_clean(html.escape(ev_body))}</div>"
        else:
            ev_html = f"<div class='tl2-desc'>{bold_numbers_clean(html.escape(ev))}</div>"
        tl_cards.append(f"""
        <div class="tl2-card" data-date="{html.escape(d)}">
          <div class="tl2-top">
            <span class="tl2-date mono">{html.escape(d)}</span>
            <span class="tl2-countdown"></span>
          </div>
          {ev_html}
        </div>
        """)
    tl_items = "".join(tl_cards)

    s4_upd = next((s for s in stages["s4"]["sections"] if s["type"] == "updates"), None) if "s4" in stages else None
    ov_upd_html = ""
    if s4_upd:
        ov_upd_html = f"""
        <section class="panel-card update-panel">
          <div class="section-label amber">LATEST UPDATES｜{html.escape(s4_upd['heading'])}（摘自第 4 階段）</div>
          {render_lines_html(s4_upd['lines'])}
        </section>
        """

    stage_hints = {
        "s1": "商業模式、營收結構與核心護城河",
        "s2": "主要競爭對手橫向指標與優劣勢",
        "s3": "最新一季財報實績與法說會重點",
        "s4": "估值邏輯、合理區間與情境推算",
    }
    st_cards = ""
    for k, code, label in [("s1", "STAGE 01", "基本面 5 大問題"), ("s2", "STAGE 02", "對手比較"), ("s3", "STAGE 03", "最新財報與法說"), ("s4", "STAGE 04", "合理價格推算")]:
        if k not in stages:
            continue
        sum_sec = next((s for s in stages[k]["sections"] if s["type"] == "summary"), None)
        body = smart_break_stage_summary(sum_sec["lines"]) if sum_sec else ""
        st_cards += f"""
        <div class="stage-ov-card v2-stage-card" onclick="switchTab('{k}')">
          <div class="stage-ov-top">
            <span class="stage-code">{code}</span>
            <span class="stage-name">{label}</span>
            <span class="stage-go">進入全文 →</span>
          </div>
          <div class="stage-compact-hint">{stage_hints[k]}</div>
          <div class="stage-ov-body v2-stage-body">{body}</div>
        </div>
        """

    has_hero_stress = bool(
        st_ov_data
        and st_ov_data.get("ruler")
        and all(k in st_ov_data["ruler"] for k in ("current", "panic_low", "panic_high", "entry_low", "entry_high", "mid", "sell_low", "sell_high"))
    )
    if has_hero_stress:
        primary_val_html = build_stress_overview_card(st_ov_data, ticker, vz=ov.get("valuation"), as_hero=True)
    else:
        primary_val_html = build_valuation_html(ov.get("valuation"), ticker) + (
            build_stress_overview_card(st_ov_data, ticker, as_hero=False) if st_ov_data else ""
        )

    tl_section = ""
    if tl_items:
        tl_section = f"""
      <div class="layer-head">
        <div class="layer-title"><span class="layer-num">3</span>何時回來檢驗｜CATALYST TIMELINE</div>
      </div>
      <section class="panel-card">
        <div class="tl2-grid">{tl_items}</div>
      </section>
        """

    stage_layer_num = "4" if tl_items else "3"
    stage_section = ""
    if st_cards:
        stage_section = f"""
      <div class="layer-head">
        <div class="layer-title"><span class="layer-num">{stage_layer_num}</span>深入閱讀各階段｜STAGE BRIEFING</div>
        <div class="mode-switch" role="group" aria-label="切換重點卡顯示模式">
          <button type="button" class="ms-btn active" id="btnStageExpanded" onclick="setStageMode('expanded')">展開清爽斷句版</button>
          <button type="button" class="ms-btn" id="btnStageCompact" onclick="setStageMode('compact')">精簡 4 格入口</button>
        </div>
      </div>
      <div class="stage-ov-grid" id="stageOvGrid">{st_cards}</div>
        """

    bear_sec_title = "BEAR CASE｜核心風險與壓測挖出的暗坑" if st_ov_data else "BEAR CASE｜主要風險與財務警訊"
    layer2_title = "核心多空與壓測紅線｜BULL VS BEAR（已去重）" if st_ov_data else "核心多空論點｜BULL VS BEAR"

    overview_html = f"""
    <div class="ov-container">
      <div class="layer-head" style="margin-top:0">
        <div class="layer-title"><span class="layer-num">1</span>現況與下單決策｜ACTION &amp; VALUATION</div>
      </div>
      <div class="kpi-grid">{kpi_html}</div>
      {primary_val_html}
      <section class="panel-card tech-panel v2-compact" id="techSignalPanel" style="display:none"></section>
      <div class="layer-head">
        <div class="layer-title"><span class="layer-num">2</span>{layer2_title}</div>
      </div>
      <div class="bb-grid">
        <section class="panel-card bull-panel">
          <div class="section-label green">BULL CASE｜多頭支撐</div>
          <ul class="bb-clean-list">{bull_li}</ul>
        </section>
        <section class="panel-card bear-panel">
          <div class="section-label red">{bear_sec_title}</div>
          <ul class="bb-clean-list">{bear_li}</ul>
        </section>
      </div>
      {tl_section}
      {ov_upd_html}
      {stage_section}
    </div>
    """

    tags_map = ov.get("tracking_tags", {})

    def render_track_card(it, tier_tone: str = "") -> str:
        tag_info = tags_map.get(str(it["num"]), {"label": "追蹤事件", "tone": "blue"})
        rows = ""
        upd_badge = ""
        for fk, fv in it["fields"]:
            if fk == "更新":
                upd_badge = f"<span class='upd-chip'>更新：{html.escape(fv)}</span>"
            elif fk:
                rows += f"<div class='tr-row'><span class='tr-key'>{html.escape(fk)}</span><div class='tr-val'>{highlight_numbers(html.escape(fv))}</div></div>"
            else:
                rows += f"<p>{highlight_numbers(html.escape(fv))}</p>"
        tier_cls = f" tier-card-{tier_tone}" if tier_tone else ""
        return f"""
        <article class="panel-card track-card{tier_cls}">
          <div class="track-head">
            <div class="track-title-wrap">
              <span class="badge tone-{tag_info['tone']}">{html.escape(tag_info['label'])}</span>
              <h2>{html.escape(it['num'])}. {html.escape(it['title'])}</h2>
            </div>
            {upd_badge}
          </div>
          <div class="tr-body">{rows}</div>
        </article>
        """

    tier_style_map = {
        "甲": ("red", "高影響"),
        "乙": ("amber", "財務／倍數"),
        "丙": ("blue", "先觀察"),
    }
    track_filter_bar = ""
    track_body_html = ""
    if track_data.get("groups"):
        track_pills = [f'<button class="filter-pill active" onclick="filterTrack(\'ALL\', this)">全部 ({total_track})</button>']
        for gi, g in enumerate(track_data["groups"]):
            g_id = f"trkg-{gi}"
            tier = g["tier"]
            t_tone, t_short = tier_style_map.get(tier, ("blue", ""))
            g_count = len(g["items"])
            track_pills.append(
                f'<button class="filter-pill pill-{t_tone}" onclick="filterTrack(\'{g_id}\', this)">【{html.escape(tier)}】{t_short} ({g_count})</button>'
            )
            cards_in_group = "".join(render_track_card(it, t_tone) for it in g["items"])
            if not cards_in_group:
                cards_in_group = '<div class="panel-card track-empty">目前無此級別事件。</div>'
            track_body_html += f"""
            <section class="track-tier-section" data-tgroup="{g_id}">
              <div class="track-tier-head tier-{t_tone}">
                <div class="track-tier-left">
                  <span class="badge tone-{t_tone} track-tier-badge">【{html.escape(tier)}】</span>
                  <span class="track-tier-desc">{html.escape(g['desc'])}</span>
                </div>
                <span class="count-chip">{g_count} 件</span>
              </div>
              {cards_in_group}
            </section>
            """
        if track_data.get("closed"):
            track_pills.append(
                f'<button class="filter-pill" onclick="filterTrack(\'trkg-closed\', this)">已結束 ({len(track_data["closed"])})</button>'
            )
        track_filter_bar = f'<div class="filter-bar">{"".join(track_pills)}</div>'
    else:
        track_body_html = "".join(render_track_card(it) for it in track_data["items"])

    closed_html = ""
    if track_data.get("closed"):
        closed_rows = ""
        for c in track_data["closed"]:
            prefix = f"{html.escape(c['num'])}. " if c["num"] else ""
            res_part = f"<span class='track-closed-res'>{highlight_numbers(html.escape(c['result']))}</span>" if c["result"] else ""
            date_part = f"<span class='upd-chip'>{html.escape(c['date'])}</span>" if c["date"] else ""
            closed_rows += f"""
            <li class="track-closed-row">
              <div class="track-closed-main">
                <strong>{prefix}{html.escape(c['title'])}</strong>
                {res_part}
              </div>
              {date_part}
            </li>
            """
        closed_html = f"""
        <section class="track-tier-section" data-tgroup="trkg-closed">
          <div class="panel-card track-closed-box">
            <h2>已結束 <span class="count-chip">{len(track_data['closed'])} 件</span></h2>
            <ul class="track-closed-list">{closed_rows}</ul>
          </div>
        </section>
        """

    track_html = f"""
    <div class="single-col">
      <div class="stage-title-bar">
        <h1>{html.escape(track_data['title'])}（共 {total_track} 項）</h1>
        <div class="source-chip">來源：{html.escape(files['track'].name if files['track'] else '無')}</div>
      </div>
      {track_filter_bar}
      {track_body_html if track_body_html else '<div class="panel-card">目前尚無追蹤清單項目。</div>'}
      {closed_html}
    </div>
    """

    qa_filter_pills = [f'<button class="filter-pill active" onclick="filterQA(\'ALL\', this)">全部 ({total_qa})</button>']
    qa_groups_html = ""
    q_idx = 0
    for gi, g in enumerate(qa_data["groups"]):
        g_id = f"qag-{gi}"
        qa_filter_pills.append(f'<button class="filter-pill" onclick="filterQA(\'{g_id}\', this)">{html.escape(g["name"])} ({len(g["items"])})</button>')
        items_li = ""
        for it in g["items"]:
            q_idx += 1
            qid = f"q-{q_idx}"
            notes_html = "".join(f"<div class='qa-note'>{highlight_numbers(html.escape(n))}</div>" for n in it["notes"])
            items_li += f"""
            <li class="qa-row" data-qid="{qid}">
              <label class="qa-check-wrap">
                <input type="checkbox" class="qa-cb" data-qid="{qid}" onchange="toggleQA('{qid}', this.checked)" />
                <span class="qa-text">{format_rich_html(it['main'])}{notes_html}</span>
              </label>
            </li>
            """
        qa_groups_html += f"""
        <article class="panel-card qa-group" data-group="{g_id}">
          <h2>【{html.escape(g['name'])}】 <span class="count-chip">{len(g['items'])} 題</span></h2>
          <ul class="qa-list">{items_li}</ul>
        </article>
        """
    qa_html = f"""
    <div class="single-col">
      <div class="stage-title-bar">
        <h1>{html.escape(qa_data['title'])}（共 {total_qa} 題）</h1>
        <div class="source-chip">來源：{html.escape(files['qa'].name if files['qa'] else '無')}｜勾選進度自動保存在瀏覽器</div>
      </div>
      <div class="qa-toolbar">
        <div class="qa-progress-wrap">
          <span id="qaProgressText">已查核 0 / {total_qa} 題</span>
          <div class="qa-progress-bar"><div id="qaProgressFill" style="width:0%"></div></div>
        </div>
        <button class="ctrl-btn" onclick="resetQA()">重設勾選</button>
      </div>
      <div id="alertBanner" class="alert-banner"></div>

  <div class="filter-bar">{''.join(qa_filter_pills)}</div>
      {qa_groups_html if qa_groups_html else '<div class="panel-card">目前尚無待查疑問。</div>'}
    </div>
    """

    tab_btns = ['<button class="tab-btn active" data-tab="ov" onclick="switchTab(\'ov\')">總覽儀表板</button>']
    tab_panels = [f'<div id="panel-ov" class="tab-panel active">{overview_html}</div>']
    stage_tables = ov.get("stage_tables") or {}
    for k, label in [("s1", "第 1 階段｜基本面"), ("s2", "第 2 階段｜對手比較"), ("s3", "第 3 階段｜最新財報"), ("s4", "第 4 階段｜合理價")]:
        if k in stages:
            tab_btns.append(f'<button class="tab-btn" data-tab="{k}" onclick="switchTab(\'{k}\')">{label}</button>')
            tab_panels.append(f'<div id="panel-{k}" class="tab-panel">{build_stage_tab(k, stages[k], files[k].name, stage_tables.get(k))}</div>')
    tab_btns.append(f'<button class="tab-btn" data-tab="track" onclick="switchTab(\'track\')">追蹤清單 ({total_track})</button>')
    tab_panels.append(f'<div id="panel-track" class="tab-panel">{track_html}</div>')
    tab_btns.append(f'<button class="tab-btn" data-tab="qa" onclick="switchTab(\'qa\')">待查疑問 ({total_qa})</button>')
    tab_panels.append(f'<div id="panel-qa" class="tab-panel">{qa_html}</div>')
    if stress_data:
        tab_btns.append('<button class="tab-btn" data-tab="stress" onclick="switchTab(\'stress\')">🛡️ 反方壓測</button>')
        tab_panels.append(f'<div id="panel-stress" class="tab-panel">{build_stress_tab(stress_data, files["stress"].name)}</div>')
    if not is_tw_ticker(ticker):
        radar_panel_html = f"""
    <div class="single-col">
      <div class="stage-title-bar">
        <h1>📡 {html.escape(ticker)} 近期新聞與 SEC 雷達動態</h1>
        <div class="source-chip">自動同步自 GitHub sec-radar（保留最近 30 天推播紀錄）</div>
      </div>
      <div class="radar-toolbar">
        <div class="filter-bar" style="margin:0">
          <button class="pill active" onclick="setRadarFilter('ALL', this)">全部</button>
          <button class="pill" onclick="setRadarFilter('news', this)">📰 重要新聞</button>
          <button class="pill" onclick="setRadarFilter('sec_alert', this)">📄 SEC 重要</button>
          <button class="pill" onclick="setRadarFilter('sec_digest', this)">📋 SEC 例行</button>
        </div>
        <button class="ctrl-btn" id="radarRefreshBtn" onclick="loadStockRadar(true)">🔄 更新雷達</button>
      </div>
      <div id="stockRadarMeta" class="radar-meta">正在載入雷達動態…</div>
      <div id="stockRadarList" class="radar-list"></div>
    </div>
        """
        tab_btns.append('<button class="tab-btn" id="radarTabBtn" data-tab="radar" onclick="switchTab(\'radar\')">📡 雷達動態</button>')
        tab_panels.append(f'<div id="panel-radar" class="tab-panel">{radar_panel_html}</div>')

    full_html = f"""<!DOCTYPE html>
<html lang="zh-Hant" data-theme="dark">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<meta name="color-scheme" content="dark light" />
<meta name="darkreader-lock" />
<title>{html.escape(ticker)} 投資研究閱讀儀表板｜{html.escape(ov.get('company_name',''))}</title>
<style>
  :root, [data-theme="dark"] {{
    --bg: #0b0f17;
    --bg-elev: #111827;
    --card: #151d2e;
    --card-2: #1b2538;
    --border: rgba(148, 163, 184, 0.14);
    --border-strong: rgba(148, 163, 184, 0.28);
    --text: #e2e8f0;
    --text-bright: #f8fafc;
    --text-muted: #94a3b8;
    --accent: #38bdf8;
    --accent-bg: rgba(56, 189, 248, 0.10);
    --green: #10b981;
    --green-bg: rgba(16, 185, 129, 0.10);
    --red: #f43f5e;
    --red-bg: rgba(244, 63, 94, 0.10);
    --amber: #f59e0b;
    --amber-bg: rgba(245, 158, 11, 0.10);
    --purple: #a78bfa;
    --purple-bg: rgba(167, 139, 250, 0.12);
    --num-bg: rgba(56, 189, 248, 0.10);
    --num-text: #7dd3fc;
    --shadow: 0 8px 24px rgba(0, 0, 0, 0.28);
  }}
  [data-theme="light"] {{
    --bg: #f3f5f8;
    --bg-elev: #ffffff;
    --card: #ffffff;
    --card-2: #f8fafc;
    --border: #e2e8f0;
    --border-strong: #cbd5e1;
    --text: #1e293b;
    --text-bright: #0f172a;
    --text-muted: #64748b;
    --accent: #0284c7;
    --accent-bg: #f0f9ff;
    --green: #059669;
    --green-bg: #ecfdf5;
    --red: #e11d48;
    --red-bg: #fff1f2;
    --amber: #d97706;
    --amber-bg: #fffbeb;
    --purple: #7c3aed;
    --purple-bg: #f5f3ff;
    --num-bg: #e0f2fe;
    --num-text: #0369a1;
    --shadow: 0 2px 10px rgba(15, 23, 42, 0.06);
  }}

  * {{ box-sizing: border-box; }}
  html {{ scroll-behavior: smooth; font-size: 16px; -webkit-text-size-adjust: 100%; text-size-adjust: 100%; }}
  body {{
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: "Microsoft JhengHei", "PingFang TC", "Noto Sans TC", system-ui, -apple-system, sans-serif;
    line-height: 1.85;
    -webkit-font-smoothing: antialiased;
  }}
  .mono, .num, .kpi-val, .val-cur-num, .sc-price, .tl-date {{
    font-family: "JetBrains Mono", "Cascadia Code", "Consolas", "Microsoft JhengHei", monospace;
    font-variant-numeric: tabular-nums;
  }}
  .num {{
    background: var(--num-bg);
    color: var(--num-text);
    padding: 0 5px;
    border-radius: 4px;
    font-weight: 600;
    font-size: 0.94em;
  }}

  .topbar {{
    position: sticky;
    top: 0;
    z-index: 60;
    background: var(--bg-elev);
    border-bottom: 1px solid var(--border);
  }}
  .topbar-inner {{
    max-width: 1260px;
    margin: 0 auto;
    padding: 12px 24px 0 24px;
  }}
  .header-row {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
    margin-bottom: 10px;
  }}
  .identity {{
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
  }}
  .back-btn {{
    text-decoration: none;
    background: var(--card-2);
    border: 1px solid var(--border);
    color: var(--text-muted);
    padding: 5px 10px;
    border-radius: 7px;
    font-size: 13px;
    font-weight: 600;
    transition: all 0.15s;
  }}
  .back-btn:hover {{ border-color: var(--accent); color: var(--accent); }}
  .stock-switcher {{
    background: var(--card-2);
    border: 1px solid var(--border-strong);
    color: var(--text-bright);
    padding: 5px 10px;
    border-radius: 7px;
    font-size: 13px;
    font-weight: 600;
    font-family: inherit;
    cursor: pointer;
  }}
  .ticker-pill {{
    background: linear-gradient(135deg, #0ea5e9, #2563eb);
    color: #fff;
    font-weight: 800;
    letter-spacing: 1px;
    padding: 4px 12px;
    border-radius: 7px;
    font-size: 15px;
  }}
  .co-name {{ font-size: 18px; font-weight: 700; color: var(--text-bright); }}
  .co-sub {{ font-size: 13px; color: var(--text-muted); }}
  .controls {{ display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }}
  .search-box {{
    background: var(--card-2);
    border: 1px solid var(--border-strong);
    color: var(--text);
    padding: 6px 12px;
    border-radius: 8px;
    font-size: 13.5px;
    width: 180px;
    outline: none;
  }}
  .search-box:focus {{ border-color: var(--accent); }}
  .ctrl-btn {{
    background: var(--card-2);
    border: 1px solid var(--border);
    color: var(--text);
    padding: 6px 11px;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    font-family: inherit;
    transition: all 0.15s;
  }}
  .ctrl-btn:hover {{ border-color: var(--accent); color: var(--accent); }}
  .ctrl-btn.active-mode {{ background: var(--accent-bg); border-color: var(--accent); color: var(--accent); }}

  .tab-nav-wrap {{ position: relative; }}
  .tab-nav {{ display: flex; gap: 4px; overflow-x: auto; scrollbar-width: none; -webkit-overflow-scrolling: touch; }}
  .tab-nav::-webkit-scrollbar {{ display: none; }}
  .tab-nav-wrap::after {{
    content: "";
    position: absolute;
    top: 0;
    right: 0;
    bottom: 0;
    width: 32px;
    pointer-events: none;
    background: linear-gradient(90deg, transparent, var(--bg-elev));
    opacity: 0;
    transition: opacity 0.2s;
  }}
  .mobile-tools-btn {{ display: none; }}
  .toc-title {{ width: 100%; display: flex; align-items: center; justify-content: space-between; background: transparent; border: none; border-bottom: 1px solid var(--border); padding: 0 0 8px 0; text-align: left; font-family: inherit; cursor: default; font-size: 0.72rem; font-weight: 800; letter-spacing: 0.8px; color: var(--text-muted); margin-bottom: 10px; }}
  .toc-chevron {{ display: none; font-size: 0.9rem; transition: transform 0.18s ease; }}
  .fin-table-hint {{ display: none; font-size: 0.75rem; color: var(--text-muted); margin-bottom: 6px; letter-spacing: 0.3px; }}
  .tab-btn {{
    border: none;
    background: transparent;
    color: var(--text-muted);
    padding: 10px 14px;
    font-size: 14px;
    font-weight: 600;
    cursor: pointer;
    border-bottom: 2px solid transparent;
    white-space: nowrap;
    font-family: inherit;
  }}
  .tab-btn:hover {{ color: var(--text-bright); }}
  .tab-btn.active {{ color: var(--accent); border-bottom-color: var(--accent); }}

  .main-wrap {{ max-width: 1260px; margin: 22px auto 72px auto; padding: 0 24px; }}
  .tab-panel {{ display: none; }}
  .tab-panel.active {{ display: block; }}

  .search-banner {{
    display: none;
    margin-bottom: 16px;
    padding: 10px 16px;
    border-radius: 10px;
    background: var(--accent-bg);
    border: 1px solid var(--accent);
    color: var(--accent);
    font-size: 14px;
    font-weight: 600;
  }}

  .badge {{ display: inline-flex; align-items: center; padding: 2px 10px; border-radius: 999px; font-size: 12.5px; font-weight: 700; }}
  .badge.tone-amber {{ background: var(--amber-bg); color: var(--amber); border: 1px solid rgba(245,158,11,0.35); }}
  .badge.tone-green {{ background: var(--green-bg); color: var(--green); border: 1px solid rgba(16,185,129,0.35); }}
  .badge.tone-red {{ background: var(--red-bg); color: var(--red); border: 1px solid rgba(244,63,94,0.35); }}
  .badge.tone-blue {{ background: var(--accent-bg); color: var(--accent); border: 1px solid rgba(56,189,248,0.35); }}
  .badge.tone-purple {{ background: rgba(167,139,250,0.14); color: #a78bfa; border: 1px solid rgba(167,139,250,0.38); }}
  .badge.tone-muted {{ background: var(--card-2); color: var(--text-muted); border: 1px solid var(--border-strong); }}
  .badge.tone-purple {{ background: var(--purple-bg); color: var(--purple); border: 1px solid rgba(167,139,250,0.35); }}

  .panel-card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 22px 26px;
    margin-bottom: 18px;
    box-shadow: var(--shadow);
  }}
  .section-label {{ font-size: 0.72rem; font-weight: 800; letter-spacing: 0.9px; text-transform: uppercase; color: var(--text-muted); margin-bottom: 12px; }}
  .section-label.accent {{ color: var(--accent); }}
  .section-label.green {{ color: var(--green); }}
  .section-label.red {{ color: var(--red); }}
  .section-label.amber {{ color: var(--amber); }}

  /* Symmetrical 3x2 KPI Grid on desktop */
  .kpi-grid {{
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 14px;
    margin-bottom: 18px;
  }}
  @media (max-width: 960px) {{ .kpi-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} }}
  @media (max-width: 600px) {{ .kpi-grid {{ grid-template-columns: 1fr; }} }}

  .kpi-card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-top: 3px solid var(--accent);
    border-radius: 12px;
    padding: 16px 20px;
    box-shadow: var(--shadow);
  }}
  .kpi-card.tone-green {{ border-top-color: var(--green); }}
  .kpi-card.tone-red {{ border-top-color: var(--red); }}
  .kpi-card.tone-amber {{ border-top-color: var(--amber); }}
  .kpi-label {{ font-size: 0.8125rem; color: var(--text-muted); font-weight: 600; }}
  .kpi-val {{ font-size: 1.625rem; font-weight: 800; color: var(--text-bright); margin: 4px 0; }}
  .kpi-card.tone-red .kpi-val {{ color: var(--red); }}
  .kpi-card.tone-green .kpi-val {{ color: var(--green); }}
  .kpi-sub {{ font-size: 0.78rem; color: var(--text-muted); line-height: 1.5; }}

  .val-top {{ display: flex; justify-content: space-between; align-items: flex-end; flex-wrap: wrap; gap: 12px; margin-bottom: 34px; }}
  .val-main-price {{ display: flex; align-items: center; gap: 10px; }}
  .val-cur-num {{ font-size: 1.875rem; font-weight: 800; color: var(--text-bright); }}
  .val-thresholds {{ display: flex; gap: 18px; flex-wrap: wrap; font-size: 0.84rem; color: var(--text-muted); }}
  .val-thresholds strong {{ color: var(--text-bright); }}
  .dot {{ display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 5px; }}
  .dot.green {{ background: var(--green); }}
  .dot.amber {{ background: var(--amber); }}
  .dot.blue {{ background: #3b82f6; }}
  .dot.red {{ background: var(--red); }}
  .dot.purple {{ background: var(--purple); }}

  .st-ruler-legend {{ display: flex; gap: 16px; flex-wrap: wrap; font-size: 0.8125rem; color: var(--text-muted); margin-bottom: 32px; }}
  .st-ruler-legend strong {{ color: var(--text-bright); }}
  .st-ruler-wrap {{ margin: 12px 0 40px 0; }}
  .r-tail {{ background: rgba(124, 58, 237, 0.28); }}
  .r-panic {{ background: linear-gradient(90deg, #7c3aed, #8b5cf6); }}
  .r-right {{ background: linear-gradient(90deg, #d97706, #f59e0b); color: #fff; }}
  .r-gap {{ background: rgba(148, 163, 184, 0.22); }}
  .purple-tick {{ color: var(--purple); font-weight: 700; }}
  .green-tick {{ color: var(--green); font-weight: 700; }}
  .amber-tick {{ color: var(--amber); font-weight: 700; }}
  .red-tick {{ color: var(--red); font-weight: 700; }}
  .live-chg {{ font-size: 13px; font-weight: 700; margin-left: 4px; }}
  .live-chg.up {{ color: var(--green); }}
  .live-chg.down {{ color: var(--red); }}

  .ruler-wrap {{ position: relative; margin: 16px 0 38px 0; }}
  .ruler-wrap.has-row2, .st-ruler-wrap.has-row2 {{ margin-bottom: 62px; }}
  .ruler-wrap.has-row3, .st-ruler-wrap.has-row3 {{ margin-bottom: 84px; }}
  .ruler-bar {{ display: flex; height: 32px; border-radius: 8px; overflow: hidden; font-size: 12px; font-weight: 700; color: #fff; }}
  .r-zone {{ display: flex; align-items: center; justify-content: center; }}
  .r-cheap {{ background: linear-gradient(90deg, #059669, #10b981); }}
  .r-fair {{ background: linear-gradient(90deg, #2563eb, #3b82f6); }}
  .r-hot {{ background: linear-gradient(90deg, #e11d48, #f43f5e); }}
  .ruler-pin {{ position: absolute; top: -34px; transform: translateX(-50%); display: flex; flex-direction: column; align-items: center; z-index: 5; }}
  .pin-tag {{ background: #ffffff; color: #0f172a; font-size: 12.5px; font-weight: 800; padding: 3px 10px; border-radius: 6px; white-space: nowrap; box-shadow: 0 2px 10px rgba(0,0,0,0.45), 0 0 10px rgba(255,255,255,0.28); }}
  .pin-line {{ width: 2.5px; height: 44px; background: #ffffff; box-shadow: 0 0 6px rgba(255,255,255,0.55); }}
  .ruler-tick {{ position: absolute; bottom: -24px; transform: translateX(-50%); font-size: 12px; color: var(--text-muted); white-space: nowrap; line-height: 1.2; }}
  .ruler-tick.tick-row2 {{ bottom: -46px; }}
  .ruler-tick.tick-row2::before {{ content: ''; position: absolute; left: 50%; top: -22px; width: 1px; height: 20px; border-left: 1px dashed currentColor; opacity: 0.45; }}
  .ruler-tick.tick-row3 {{ bottom: -68px; }}
  .ruler-tick.tick-row3::before {{ content: ''; position: absolute; left: 50%; top: -44px; width: 1px; height: 42px; border-left: 1px dashed currentColor; opacity: 0.4; }}
  .mid-tick {{ color: var(--accent); font-weight: 700; }}
  .val-note {{ font-size: 0.84rem; color: var(--text-muted); margin-bottom: 16px; padding: 10px 14px; background: var(--card-2); border-radius: 8px; }}
  .sc-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 10px; }}
  .sc-item {{ background: var(--card-2); border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; }}
  .sc-name {{ font-size: 0.75rem; color: var(--text-muted); }}
  .sc-price {{ font-size: 1.125rem; font-weight: 800; color: var(--text-bright); margin: 2px 0; }}
  .sc-diff {{ font-size: 0.78rem; font-weight: 700; }}
  .sc-item.tone-red .sc-diff {{ color: var(--red); }}
  .sc-item.tone-green .sc-diff {{ color: var(--green); }}
  .sc-item.tone-blue .sc-diff {{ color: var(--accent); }}

  .stress-ov-panel {{ border-color: rgba(244, 63, 94, 0.35); background: linear-gradient(180deg, rgba(244, 63, 94, 0.06), var(--card)); }}
  .stress-summary-panel {{ border-color: rgba(244, 63, 94, 0.38); background: linear-gradient(180deg, var(--red-bg), var(--card)); }}
  .st-ov-top {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; margin-bottom: 16px; }}
  .st-verdict-row {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }}
  .st-verdict-text {{ font-size: 1.0625rem; color: var(--text-bright); }}
  .az-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px; margin-bottom: 14px; }}
  .az-item {{ background: var(--card-2); border: 1px solid var(--border); border-top: 3px solid var(--accent); border-radius: 10px; padding: 13px 15px; }}
  .az-item.tone-green {{ border-top-color: var(--green); }}
  .az-item.tone-red {{ border-top-color: var(--red); }}
  .az-item.tone-purple {{ border-top-color: var(--purple); }}
  .az-label {{ font-size: 0.78rem; color: var(--text-muted); font-weight: 600; }}
  .az-price {{ font-size: 1.3125rem; font-weight: 800; color: var(--text-bright); margin: 3px 0; }}
  .az-item.tone-green .az-price {{ color: var(--green); }}
  .az-item.tone-red .az-price {{ color: var(--red); }}
  .az-sub {{ font-size: 0.75rem; color: var(--text-muted); line-height: 1.45; }}
  .crash-strip {{ display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 14px; }}
  .crash-pill {{ flex: 1 1 220px; display: flex; align-items: center; justify-content: space-between; gap: 8px; background: var(--red-bg); border: 1px solid rgba(244, 63, 94, 0.25); border-radius: 8px; padding: 8px 12px; font-size: 0.8125rem; }}
  .crash-name {{ color: var(--text); font-weight: 600; }}
  .crash-pill strong {{ color: var(--red); font-size: 0.91rem; }}
  .crash-diff {{ font-size: 0.75rem; color: var(--text-muted); }}
  .st-rf-box {{ background: var(--card-2); border: 1px solid var(--border); border-radius: 10px; padding: 12px 16px; }}
  .st-rf-title {{ font-size: 0.8125rem; font-weight: 700; color: var(--amber); margin-bottom: 8px; }}
  .st-subhead {{ font-size: 1.03rem; color: var(--text-bright); margin: 18px 0 8px 0; line-height: 1.45; }}
  .st-source {{ font-size: 0.75rem; color: var(--text-muted); margin: 4px 0 12px 0; padding-left: 10px; border-left: 2px solid var(--border-strong); }}

  .bb-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(380px, 1fr)); gap: 16px; }}
  .bull-panel {{ border-left: 4px solid var(--green); }}
  .bear-panel {{ border-left: 4px solid var(--red); }}
  .bb-list {{ margin: 0; padding-left: 18px; }}
  .bb-list li {{ margin-bottom: 10px; font-size: 0.94rem; }}

  .tl-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(185px, 1fr)); gap: 10px; }}
  .tl-item {{ background: var(--card-2); border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; }}
  .tl-date {{ font-size: 0.78rem; font-weight: 800; color: var(--accent); margin-bottom: 4px; }}
  .tl-event {{ font-size: 0.84rem; color: var(--text); line-height: 1.5; }}

  .section-divider {{ font-size: 0.8125rem; font-weight: 700; color: var(--text-muted); margin: 22px 0 12px 0; letter-spacing: 0.5px; }}
  .stage-ov-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(440px, 1fr)); gap: 16px; }}
  .stage-ov-card {{ background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 20px 24px; cursor: pointer; transition: border-color 0.15s, transform 0.15s; box-shadow: var(--shadow); }}
  .stage-ov-card:hover {{ border-color: var(--accent); transform: translateY(-2px); }}
  .stage-ov-top {{ display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }}
  .stage-code {{ font-size: 0.69rem; font-weight: 800; padding: 2px 7px; border-radius: 5px; background: var(--accent-bg); color: var(--accent); }}
  .stage-name {{ font-weight: 700; font-size: 0.97rem; color: var(--text-bright); }}
  .stage-go {{ margin-left: auto; font-size: 0.78rem; color: var(--accent); font-weight: 600; }}
  .stage-ov-body p {{ margin: 0; font-size: 0.91rem; color: var(--text); }}

  .stage-layout {{ display: grid; grid-template-columns: 235px minmax(0, 1fr); gap: 24px; align-items: start; }}
  .toc-sidebar {{ position: sticky; top: 118px; background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px; max-height: calc(100vh - 140px); overflow-y: auto; }}
  .toc-nav {{ display: flex; flex-direction: column; gap: 4px; }}
  .toc-link {{ text-decoration: none; font-size: 0.8125rem; color: var(--text-muted); padding: 6px 10px; border-radius: 7px; line-height: 1.45; border-left: 2px solid transparent; transition: all 0.15s; }}
  .toc-link:hover {{ color: var(--text-bright); background: var(--card-2); }}
  .toc-link.active {{ color: var(--accent); background: var(--accent-bg); border-left-color: var(--accent); font-weight: 700; }}

  .stage-main {{ min-width: 0; }}
  .stage-title-bar {{ margin-bottom: 16px; }}
  .stage-title-bar h1 {{ margin: 0 0 6px 0; font-size: 1.5rem; color: var(--text-bright); line-height: 1.35; }}
  .source-chip {{ font-size: 0.78rem; color: var(--text-muted); }}
  .meta-drawer {{ background: var(--card-2); border: 1px solid var(--border); border-radius: 10px; padding: 10px 16px; margin-bottom: 16px; font-size: 0.8125rem; color: var(--text-muted); }}
  .meta-drawer summary {{ cursor: pointer; font-weight: 600; }}
  .meta-drawer ul {{ margin: 8px 0 0 0; padding-left: 18px; }}

  .summary-panel {{ background: linear-gradient(180deg, var(--accent-bg), var(--card)); border-color: rgba(56, 189, 248, 0.35); }}
  .update-panel {{ background: linear-gradient(180deg, var(--amber-bg), var(--card)); border-color: rgba(245, 158, 11, 0.35); }}
  .content-panel h2 {{ margin: 0 0 14px 0; font-size: 1.19rem; color: var(--text-bright); padding-bottom: 10px; border-bottom: 1px solid var(--border); }}
  .lead-para {{ font-size: 1rem; font-weight: 600; color: var(--text-bright); margin: 0 0 14px 0; }}
  .body-para {{ font-size: 1rem; margin: 0 0 12px 0; }}
  .main-list {{ margin: 0; padding-left: 20px; font-size: 1rem; }}
  .main-list > li {{ margin-bottom: 12px; }}
  .sub-list {{ margin: 8px 0 12px 0; padding-left: 20px; }}
  .sub-list > li {{ margin-bottom: 6px; }}
  .leadin {{ color: var(--text-bright); }}
  .takeaway {{ display: flex; gap: 10px; align-items: flex-start; margin: 14px 0 4px 0; padding: 13px 16px; background: var(--accent-bg); border-left: 3px solid var(--accent); border-radius: 8px; font-size: 0.94rem; }}
  .tk-icon {{ color: var(--accent); font-size: 0.75rem; margin-top: 4px; }}
  body.speed-mode .content-panel .detail-block, body.speed-mode .content-panel .body-para {{ display: none; }}

  .comp-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px; margin-bottom: 12px; }}
  .comp-card {{ background: var(--card-2); border: 1px solid var(--border); border-radius: 10px; padding: 15px 16px; display: flex; flex-direction: column; }}
  .comp-head {{ font-weight: 700; color: var(--text-bright); font-size: 0.91rem; margin-bottom: 6px; }}
  .comp-body {{ font-size: 0.875rem; color: var(--text); line-height: 1.65; }}
  .comp-subs {{ list-style: none; margin: 10px 0 0 0; padding: 10px 0 0 0; border-top: 1px dashed var(--border); display: flex; flex-direction: column; gap: 7px; font-size: 0.84rem; line-height: 1.6; color: var(--text); }}
  .comp-subs li {{ position: relative; padding-left: 12px; }}
  .comp-subs li::before {{ content: "•"; position: absolute; left: 0; top: 0; color: var(--muted); font-weight: 700; }}
  .comp-subs li.comp-sub-win::before {{ content: "▲"; font-size: 0.65rem; top: 3px; color: var(--green); }}
  .comp-subs li.comp-sub-lose::before {{ content: "▼"; font-size: 0.65rem; top: 3px; color: var(--red); }}

  .table-panel {{ border-color: rgba(56, 189, 248, 0.28); }}
  .table-panel-title {{ margin: 0 0 12px 0; font-size: 1.12rem; color: var(--text-bright); }}
  .fin-table-wrap {{ width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch; border: 1px solid var(--border); border-radius: 10px; background: var(--card-2); margin: 4px 0 8px 0; }}
  .fin-table {{ width: 100%; border-collapse: collapse; font-size: 0.89rem; line-height: 1.55; font-variant-numeric: tabular-nums; }}
  .fin-table thead th {{ background: rgba(56, 189, 248, 0.08); color: var(--text-bright); font-weight: 700; font-size: 0.82rem; letter-spacing: 0.3px; text-align: left; padding: 10px 12px; border-bottom: 1px solid var(--border-strong); white-space: nowrap; }}
  [data-theme="light"] .fin-table thead th {{ background: rgba(2, 132, 199, 0.08); }}
  .fin-table tbody td {{ padding: 10px 12px; border-bottom: 1px solid var(--border); color: var(--text); vertical-align: top; word-break: break-word; }}
  .fin-table tbody tr:last-child td {{ border-bottom: none; }}
  .fin-table tbody tr:hover td {{ background: rgba(148, 163, 184, 0.06); }}
  .fin-table tbody tr.row-hl td {{ background: rgba(56, 189, 248, 0.07); }}
  [data-theme="light"] .fin-table tbody tr.row-hl td {{ background: rgba(2, 132, 199, 0.06); }}
  .fin-table td.col-key {{ font-weight: 700; color: var(--text-bright); }}
  .fin-table th.col-right, .fin-table td.col-right {{ text-align: right; white-space: nowrap; }}
  .fin-table th.col-center, .fin-table td.col-center {{ text-align: center; }}
  .fin-table td.cell-green {{ color: var(--green); font-weight: 700; }}
  .fin-table td.cell-red {{ color: var(--red); font-weight: 700; }}
  .fin-table td.cell-amber {{ color: var(--amber); font-weight: 700; }}
  .fin-table td.cell-blue {{ color: var(--accent); font-weight: 700; }}
  .fin-table-note {{ font-size: 0.81rem; color: var(--text-muted); margin-top: 8px; line-height: 1.6; }}
  @media (max-width: 640px) {{ .fin-table {{ min-width: 520px; font-size: 0.84rem; }} }}

  .single-col {{ max-width: 920px; margin: 0 auto; }}
  .track-tier-section {{ margin-bottom: 24px; }}
  .track-tier-head {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; padding: 12px 16px; margin-bottom: 12px; border-radius: 10px; background: var(--card); border: 1px solid var(--border); border-left-width: 4px; }}
  .track-tier-head.tier-red {{ border-left-color: var(--red); background: linear-gradient(90deg, rgba(244,63,94,0.10), var(--card) 42%); }}
  .track-tier-head.tier-amber {{ border-left-color: var(--amber); background: linear-gradient(90deg, rgba(245,158,11,0.10), var(--card) 42%); }}
  .track-tier-head.tier-blue {{ border-left-color: var(--accent); background: linear-gradient(90deg, rgba(56,189,248,0.08), var(--card) 42%); }}
  .track-tier-left {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; flex: 1; min-width: 0; }}
  .track-tier-badge {{ font-size: 0.85rem; padding: 3px 10px; letter-spacing: 0.02em; }}
  .track-tier-desc {{ font-size: 0.92rem; font-weight: 600; color: var(--text-bright); line-height: 1.5; }}
  .track-card.tier-card-red {{ border-left: 3px solid rgba(244,63,94,0.55); }}
  .track-card.tier-card-amber {{ border-left: 3px solid rgba(245,158,11,0.50); }}
  .track-card.tier-card-blue {{ border-left: 3px solid rgba(56,189,248,0.40); }}
  .track-empty {{ font-size: 0.9rem; color: var(--text-muted); text-align: center; padding: 16px; }}
  .track-closed-box {{ opacity: 0.85; border-style: dashed; }}
  .track-closed-list {{ list-style: none; padding: 0; margin: 10px 0 0 0; }}
  .track-closed-row {{ display: flex; justify-content: space-between; align-items: baseline; gap: 12px; flex-wrap: wrap; padding: 9px 0; border-bottom: 1px dashed var(--border); font-size: 0.92rem; }}
  .track-closed-row:last-child {{ border-bottom: none; }}
  .track-closed-main {{ display: flex; flex-direction: column; gap: 3px; flex: 1; min-width: 200px; }}
  .track-closed-res {{ color: var(--text-muted); font-size: 0.86rem; }}
  .filter-pill.pill-red.active, .filter-pill.pill-red:hover {{ border-color: var(--red); color: var(--red); background: var(--red-bg); }}
  .filter-pill.pill-amber.active, .filter-pill.pill-amber:hover {{ border-color: var(--amber); color: var(--amber); background: var(--amber-bg); }}
  .track-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; margin-bottom: 14px; padding-bottom: 10px; border-bottom: 1px solid var(--border); }}
  .track-title-wrap {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }}
  .track-head h2 {{ margin: 0; font-size: 1.125rem; color: var(--text-bright); border: none; padding: 0; }}
  .upd-chip {{ font-size: 0.75rem; color: var(--text-muted); background: var(--card-2); padding: 3px 10px; border-radius: 999px; border: 1px solid var(--border); }}
  .tr-body {{ display: flex; flex-direction: column; gap: 10px; font-size: 1rem; }}
  .tr-row {{ display: flex; gap: 12px; align-items: baseline; }}
  .tr-key {{ flex: 0 0 56px; font-size: 0.75rem; font-weight: 700; text-align: center; padding: 2px 6px; border-radius: 6px; background: var(--card-2); color: var(--accent); border: 1px solid var(--border); }}

  .qa-toolbar {{ display: flex; align-items: center; justify-content: space-between; gap: 14px; margin-bottom: 14px; padding: 12px 16px; background: var(--card); border: 1px solid var(--border); border-radius: 10px; }}
  .radar-toolbar {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 12px; padding: 12px 14px; background: var(--card); border: 1px solid var(--border); border-radius: 12px; }}
  .radar-meta {{ font-size: 0.78rem; color: var(--text-muted); margin-bottom: 12px; }}
  .radar-list {{ display: flex; flex-direction: column; gap: 12px; }}
  .radar-card {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; box-shadow: var(--shadow); }}
  .radar-card.is-digest {{ opacity: 0.88; border-style: dashed; }}
  .radar-top {{ display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; font-size: 0.75rem; }}
  .r-chip {{ display: inline-flex; align-items: center; padding: 2px 8px; border-radius: 999px; font-weight: 700; font-size: 0.72rem; }}
  .r-chip.kind-news {{ background: var(--accent-bg); color: var(--accent); border: 1px solid rgba(56,189,248,0.3); }}
  .r-chip.kind-sec {{ background: var(--purple-bg); color: var(--purple); border: 1px solid rgba(167,139,250,0.3); }}
  .r-chip.dir-bull {{ background: var(--green-bg); color: var(--green); border: 1px solid rgba(16,185,129,0.3); }}
  .r-chip.dir-bear {{ background: var(--red-bg); color: var(--red); border: 1px solid rgba(244,63,94,0.3); }}
  .r-chip.dir-watch {{ background: var(--amber-bg); color: var(--amber); border: 1px solid rgba(245,158,11,0.3); }}
  .r-chip.dir-neu {{ background: var(--card-2); color: var(--text-muted); border: 1px solid var(--border-strong); }}
  .r-tag {{ color: var(--text-muted); font-size: 0.75rem; }}
  .r-time {{ margin-left: auto; color: var(--text-muted); font-size: 0.75rem; font-variant-numeric: tabular-nums; }}
  .radar-title {{ font-size: 1rem; font-weight: 700; color: var(--text-bright); line-height: 1.45; margin-bottom: 4px; }}
  .radar-en {{ font-size: 0.78rem; color: var(--text-muted); line-height: 1.45; margin-bottom: 8px; }}
  .radar-summary {{ font-size: 0.875rem; color: var(--text); line-height: 1.7; background: var(--card-2); border: 1px solid var(--border); border-radius: 9px; padding: 10px 13px; margin-top: 8px; white-space: pre-wrap; }}
  .radar-foot {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-top: 10px; font-size: 0.75rem; color: var(--text-muted); }}
  .radar-link {{ color: var(--accent); text-decoration: none; font-weight: 700; }}
  .radar-link:hover {{ text-decoration: underline; }}
  .qa-progress-wrap {{ flex: 1; display: flex; align-items: center; gap: 12px; font-size: 0.84rem; font-weight: 600; }}
  .qa-progress-bar {{ flex: 1; max-width: 260px; height: 8px; background: var(--card-2); border-radius: 999px; overflow: hidden; }}
  #qaProgressFill {{ height: 100%; background: var(--green); transition: width 0.2s; }}
  .filter-bar {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 16px; }}
  .filter-pill {{ background: var(--card); border: 1px solid var(--border); color: var(--text-muted); padding: 5px 12px; border-radius: 999px; font-size: 0.8125rem; cursor: pointer; font-family: inherit; }}
  .filter-pill.active, .filter-pill:hover {{ border-color: var(--accent); color: var(--accent); background: var(--accent-bg); }}
  .count-chip {{ font-size: 0.75rem; font-weight: 600; color: var(--text-muted); background: var(--card-2); padding: 2px 9px; border-radius: 999px; vertical-align: middle; }}
  .qa-list {{ list-style: none; padding: 0; margin: 0; font-size: 1rem; }}
  .qa-row {{ padding: 10px 0; border-bottom: 1px dashed var(--border); }}
  .qa-row:last-child {{ border-bottom: none; }}
  .qa-check-wrap {{ display: flex; gap: 12px; align-items: flex-start; cursor: pointer; }}
  .qa-cb {{ margin-top: 6px; width: 17px; height: 17px; accent-color: var(--green); flex-shrink: 0; }}
  .qa-row.checked .qa-text {{ opacity: 0.48; text-decoration: line-through; }}
  .qa-note {{ margin-top: 6px; padding: 8px 12px; background: var(--card-2); border-radius: 8px; font-size: 0.84rem; color: var(--text-muted); }}

  .tech-panel {{ border-left: 4px solid var(--accent); }}
  .tech-panel.sig-BUY {{ border-left-color: var(--green); }}
  .tech-panel.sig-REBOUND {{ border-left-color: var(--accent); }}
  .tech-panel.sig-WAIT {{ border-left-color: var(--amber); }}
  .tech-panel.sig-SELL {{ border-left-color: var(--red); }}
  .tech-head {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 12px; }}
  .tech-head-left {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }}
  .tech-sig-badge {{ display: inline-flex; align-items: center; gap: 6px; padding: 4px 12px; border-radius: 999px; font-size: 0.85rem; font-weight: 800; }}
  .tech-sig-badge.sig-BUY {{ background: var(--green-bg); color: var(--green); border: 1px solid rgba(16,185,129,0.35); }}
  .tech-sig-badge.sig-REBOUND {{ background: var(--accent-bg); color: var(--accent); border: 1px solid rgba(56,189,248,0.35); }}
  .tech-sig-badge.sig-WAIT {{ background: var(--amber-bg); color: var(--amber); border: 1px solid rgba(245,158,11,0.35); }}
  .tech-sig-badge.sig-SELL {{ background: var(--red-bg); color: var(--red); border: 1px solid rgba(244,63,94,0.35); }}
  .tech-chase-warn {{ font-size: 0.82rem; font-weight: 700; color: var(--amber); background: var(--amber-bg); border: 1px solid rgba(245,158,11,0.38); border-radius: 8px; padding: 7px 12px; margin-bottom: 10px; }}
  .tech-chg-chip {{ font-size: 0.82rem; font-weight: 700; padding: 3px 10px; border-radius: 8px; background: var(--card-2); color: var(--text-muted); border: 1px solid var(--border); }}
  .tech-chg-chip.dir-UP {{ background: var(--green-bg); color: var(--green); border-color: rgba(16,185,129,0.35); }}
  .tech-chg-chip.dir-DOWN {{ background: var(--red-bg); color: var(--red); border-color: rgba(244,63,94,0.35); }}
  .tech-tv-btn {{ display: inline-flex; align-items: center; gap: 5px; font-size: 0.8rem; font-weight: 700; color: var(--accent); text-decoration: none; padding: 5px 11px; border-radius: 8px; background: var(--accent-bg); border: 1px solid rgba(56,189,248,0.32); cursor: pointer; font-family: inherit; }}
  .tech-tv-btn:hover {{ filter: brightness(1.1); }}
  .tech-head-right {{ display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }}
  .tech-chart-btn {{ background: var(--card-2); color: var(--text-bright); border-color: var(--border-strong); }}
  .tech-chart-btn.active {{ background: var(--accent-bg); color: var(--accent); border-color: rgba(56,189,248,0.45); }}
  .tv-chart-wrap {{ margin-top: 12px; border: 1px solid var(--border); border-radius: 10px; overflow: hidden; background: var(--card-2); }}
  .tv-chart-box {{ width: 100%; height: 460px; }}
  @media (max-width: 700px) {{ .tv-chart-box {{ height: 380px; }} }}
  .tech-metrics {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-bottom: 12px; }}
  .tech-m {{ background: var(--card-2); border: 1px solid var(--border); border-radius: 10px; padding: 10px 13px; }}
  .tech-m-k {{ font-size: 0.74rem; color: var(--text-muted); font-weight: 600; }}
  .tech-m-v {{ font-size: 1.08rem; font-weight: 800; color: var(--text-bright); margin-top: 2px; }}
  .tech-m-sub {{ font-size: 0.74rem; color: var(--text-muted); margin-top: 2px; }}
  .tech-ind-row {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; }}
  .tech-ind {{ font-size: 0.8rem; font-weight: 700; padding: 4px 10px; border-radius: 8px; background: var(--card-2); border: 1px solid var(--border); color: var(--text); }}
  .tech-ind.tone-green {{ color: var(--green); background: var(--green-bg); border-color: rgba(16,185,129,0.3); }}
  .tech-ind.tone-red {{ color: var(--red); background: var(--red-bg); border-color: rgba(244,63,94,0.3); }}
  .tech-ind.tone-amber {{ color: var(--amber); background: var(--amber-bg); border-color: rgba(245,158,11,0.3); }}
  .tech-ind.tone-blue {{ color: var(--accent); background: var(--accent-bg); border-color: rgba(56,189,248,0.3); }}
  .tech-summary {{ font-size: 0.88rem; color: var(--text); background: var(--card-2); border-radius: 8px; padding: 9px 13px; border: 1px solid var(--border); }}
  .tech-meta {{ font-size: 0.74rem; color: var(--text-muted); margin-top: 8px; }}

  @media (max-width: 900px) {{
    .stage-layout {{ grid-template-columns: 1fr; gap: 14px; }}
    .toc-sidebar {{ position: static; max-height: none; padding: 10px 14px; }}
    .toc-title {{ cursor: pointer; margin-bottom: 0; padding-bottom: 0; border-bottom: none; min-height: 36px; font-size: 0.84rem; color: var(--text-bright); }}
    .toc-chevron {{ display: inline-block; }}
    .toc-sidebar.toc-open .toc-title {{ margin-bottom: 10px; padding-bottom: 8px; border-bottom: 1px solid var(--border); }}
    .toc-sidebar.toc-open .toc-chevron {{ transform: rotate(180deg); }}
    .toc-sidebar:not(.toc-open) .toc-nav {{ display: none; }}
    .toc-link {{ min-height: 40px; display: flex; align-items: center; }}
    .stage-ov-grid, .bb-grid {{ grid-template-columns: 1fr; }}
  }}
  @media (max-width: 640px) {{
    .topbar-inner {{ padding: 8px 10px 0 10px; }}
    .header-row {{ margin-bottom: 4px; gap: 6px; }}
    .identity {{ width: 100%; flex-wrap: wrap; align-items: center; gap: 6px; }}
    .back-btn {{ min-height: 38px; padding: 6px 9px; display: inline-flex; align-items: center; flex-shrink: 0; font-size: 12.5px; white-space: nowrap; }}
    .stock-switcher {{ height: 38px; flex: 1 1 140px; min-width: 0; max-width: 100%; font-size: 13px; padding: 6px 8px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    .ticker-pill, .co-name {{ display: none; }}
    .co-sub {{ display: block; width: 100%; font-size: 12px; line-height: 1.5; margin-top: 2px; }}
    #hdrZoneBadge {{ flex-shrink: 0; font-size: 11.5px; padding: 3px 8px; white-space: nowrap; }}
    .mobile-tools-btn {{ display: none !important; }}
    .controls {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); width: 100%; padding: 6px 0 8px 0; border-top: 1px solid var(--border); gap: 6px; }}
    .controls .search-box {{ grid-column: 1 / -1; width: 100%; min-height: 40px; }}
    .controls > .ctrl-btn {{ width: 100%; min-width: 0; min-height: 36px; padding: 6px 4px; font-size: 11.5px; white-space: nowrap; justify-content: center; }}
    .tab-nav-wrap::after {{ opacity: 1; }}
    .tab-nav {{ padding-right: 24px; }}
    .tab-btn {{ min-height: 42px; padding: 9px 12px; font-size: 13.5px; }}
    .main-wrap {{ padding: 0 8px; margin: 12px auto 72px auto; }}
    .panel-card {{ padding: 15px 14px; border-radius: 12px; margin-bottom: 12px; }}
    .stage-title-bar h1 {{ font-size: 1.3rem; }}
    .takeaway {{ padding: 11px 12px; gap: 8px; }}
    .content-panel .num, .summary-panel .num, .stress-summary-panel .num, .update-panel .num, .bb-list .num, .tr-body .num {{
      background: transparent;
      padding: 0;
      border-radius: 0;
      font-weight: 700;
    }}
    .fin-table-hint {{ display: block; }}
    .fin-table-wrap {{ position: relative; }}
    .fin-table thead th:first-child,
    .fin-table tbody td:first-child {{
      position: sticky;
      left: 0;
      z-index: 2;
      background: var(--card-2);
      box-shadow: 2px 0 6px rgba(0, 0, 0, 0.16);
      max-width: 128px;
    }}
    .fin-table thead th:first-child {{
      z-index: 3;
      background: var(--card);
    }}
    .fin-table tbody tr.row-hl td:first-child {{
      background: var(--card);
    }}
    .filter-pill {{ min-height: 38px; padding: 7px 12px; display: inline-flex; align-items: center; }}
  }}
  /* ===== OVERVIEW V2 REFINEMENTS ===== */
  .topbar {{ transition: box-shadow 0.2s ease; }}
  .topbar .header-row {{ transition: max-height 0.22s ease, opacity 0.18s ease, margin 0.2s ease; max-height: 520px; }}
  .topbar.scrolled-slim:not(.mobile-tools-open) .header-row {{ max-height: 0; opacity: 0; margin-bottom: 0; overflow: hidden; pointer-events: none; }}
  .topbar.scrolled-slim:not(.mobile-tools-open) .topbar-inner {{ padding-top: 2px; }}
  .topbar.scrolled-slim {{ box-shadow: 0 6px 20px rgba(0, 0, 0, 0.32); }}

  .settings-wrap {{ position: relative; }}
  .settings-menu {{
    display: none;
    position: absolute;
    right: 0;
    top: calc(100% + 8px);
    min-width: 215px;
    background: var(--bg-elev);
    border: 1px solid var(--border-strong);
    border-radius: 12px;
    padding: 8px;
    box-shadow: 0 14px 36px rgba(0, 0, 0, 0.42);
    z-index: 95;
    flex-direction: column;
    gap: 4px;
  }}
  .settings-menu.open {{ display: flex; }}
  .settings-menu .ctrl-btn {{ width: 100%; text-align: left; background: transparent; border-color: transparent; padding: 8px 11px; }}
  .settings-menu .ctrl-btn:hover {{ background: var(--card-2); border-color: var(--border); }}

  .layer-head {{ display: flex; align-items: center; justify-content: space-between; gap: 12px; margin: 22px 0 12px 0; flex-wrap: wrap; }}
  .layer-title {{ display: flex; align-items: center; gap: 8px; font-size: 0.8rem; font-weight: 800; letter-spacing: 0.6px; color: var(--text-muted); text-transform: uppercase; }}
  .layer-num {{ display: inline-flex; align-items: center; justify-content: center; width: 20px; height: 20px; border-radius: 6px; background: var(--accent-bg); color: var(--accent); font-size: 0.72rem; font-weight: 800; }}

  .num-clean {{ color: var(--text-bright); font-weight: 700; font-family: "JetBrains Mono", "Cascadia Code", "Consolas", "Microsoft JhengHei", monospace; font-variant-numeric: tabular-nums; }}

  .hero-action-panel {{ border: 1px solid rgba(56, 189, 248, 0.28); background: linear-gradient(180deg, rgba(56, 189, 248, 0.05), var(--card) 32%); }}
  .hero-top {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; flex-wrap: wrap; padding-bottom: 16px; margin-bottom: 16px; border-bottom: 1px solid var(--border); }}
  .hero-price-row {{ display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; margin: 4px 0 6px 0; }}
  .hero-price {{ font-size: 1.95rem; font-weight: 800; color: var(--text-bright); line-height: 1.1; }}
  .hero-verdict-box {{ display: flex; flex-direction: column; align-items: flex-end; gap: 6px; }}
  @media (max-width: 720px) {{ .hero-verdict-box {{ align-items: flex-start; }} }}
  .hero-action-pill {{ display: inline-flex; align-items: center; gap: 8px; padding: 6px 14px; border-radius: 10px; background: var(--accent-bg); border: 1px solid rgba(56, 189, 248, 0.38); color: var(--text-bright); font-weight: 700; font-size: 0.93rem; flex-wrap: wrap; }}

  .orig-val-drawer {{ margin-top: 14px; background: var(--card-2); border: 1px solid var(--border); border-radius: 10px; overflow: hidden; }}
  .orig-val-drawer summary {{ list-style: none; cursor: pointer; padding: 11px 16px; display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; font-size: 0.84rem; font-weight: 600; color: var(--text-muted); transition: background 0.15s, color 0.15s; }}
  .orig-val-drawer summary::-webkit-details-marker {{ display: none; }}
  .orig-val-drawer summary:hover {{ background: rgba(148, 163, 184, 0.06); color: var(--text-bright); }}
  .orig-val-drawer[open] summary {{ border-bottom: 1px solid var(--border); color: var(--text-bright); }}
  .orig-val-summary-nums {{ font-size: 0.8rem; color: var(--text); }}
  .orig-val-body {{ padding: 18px 16px 14px 16px; }}

  .tech-panel.v2-compact {{ padding: 16px 22px; }}
  .tech-panel.v2-compact .tech-head {{ margin-bottom: 10px; }}
  .tech-compact-strip {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px 14px; background: var(--card-2); border: 1px solid var(--border); border-radius: 10px; padding: 10px 14px; margin-bottom: 10px; font-size: 0.84rem; }}
  .tc-stat {{ display: inline-flex; align-items: baseline; gap: 6px; }}
  .tc-k {{ color: var(--text-muted); font-size: 0.76rem; font-weight: 600; }}
  .tc-v {{ color: var(--text-bright); font-weight: 800; }}
  .tc-div {{ width: 1px; height: 16px; background: var(--border-strong); }}

  .bb-clean-list {{ list-style: none; padding: 0; margin: 0; display: flex; flex-direction: column; gap: 13px; }}
  .bb-clean-item {{ padding-bottom: 12px; border-bottom: 1px dashed var(--border); }}
  .bb-clean-item:last-child {{ padding-bottom: 0; border-bottom: none; }}
  .bb-item-head {{ display: flex; align-items: center; gap: 7px; flex-wrap: wrap; margin-bottom: 3px; }}
  .bb-lead {{ font-size: 0.96rem; color: var(--text-bright); font-weight: 700; }}
  .bb-item-body {{ font-size: 0.9rem; color: var(--text); line-height: 1.68; }}
  .rf-mini-badge {{ display: inline-flex; align-items: center; font-size: 0.7rem; font-weight: 800; padding: 1px 7px; border-radius: 6px; background: var(--red-bg); color: var(--red); border: 1px solid rgba(244, 63, 94, 0.35); white-space: nowrap; }}

  .tl2-grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }}
  @media (max-width: 780px) {{ .tl2-grid {{ grid-template-columns: 1fr; }} }}
  .tl2-card {{ background: var(--card-2); border: 1px solid var(--border); border-left: 3px solid var(--accent); border-radius: 10px; padding: 13px 16px; display: flex; flex-direction: column; gap: 4px; }}
  .tl2-card.is-soon {{ border-left-color: var(--amber); background: linear-gradient(90deg, rgba(245, 158, 11, 0.08), var(--card-2) 38%); border-color: rgba(245, 158, 11, 0.32); }}
  .tl2-card.is-past {{ opacity: 0.55; border-left-color: var(--text-muted); }}
  .tl2-top {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 2px; }}
  .tl2-date {{ font-size: 0.8rem; font-weight: 800; color: var(--accent); }}
  .tl2-card.is-soon .tl2-date {{ color: var(--amber); }}
  .tl2-countdown {{ font-size: 0.74rem; font-weight: 700; padding: 1px 8px; border-radius: 999px; background: var(--card); border: 1px solid var(--border); color: var(--text-muted); white-space: nowrap; }}
  .tl2-card.is-soon .tl2-countdown {{ background: var(--amber-bg); border-color: rgba(245, 158, 11, 0.4); color: var(--amber); }}
  .tl2-title {{ font-size: 0.92rem; font-weight: 700; color: var(--text-bright); line-height: 1.4; }}
  .tl2-desc {{ font-size: 0.85rem; color: var(--text); line-height: 1.6; }}

  .v2-stage-body {{ display: flex; flex-direction: column; gap: 8px; margin-top: 8px; }}
  .st-lead-line {{ margin: 0 0 2px 0; font-size: 0.93rem; font-weight: 600; color: var(--text-bright); line-height: 1.6; }}
  .st-point-line, .st-concl-line {{ display: flex; align-items: flex-start; gap: 8px; font-size: 0.88rem; line-height: 1.62; color: var(--text); }}
  .st-concl-line {{ margin-top: 2px; padding: 7px 10px; border-radius: 8px; background: var(--accent-bg); color: var(--text-bright); font-weight: 500; }}
  .st-dot {{ width: 7px; height: 7px; border-radius: 50%; margin-top: 9px; flex-shrink: 0; }}
  .dot-green {{ background: var(--green); }}
  .dot-red {{ background: var(--red); }}
  .dot-amber {{ background: var(--amber); }}
  .dot-blue {{ background: var(--accent); }}
  .st-mini-tag {{ display: inline-block; font-size: 0.7rem; font-weight: 800; padding: 0 6px; border-radius: 4px; margin-right: 6px; vertical-align: 1px; }}
  .tag-pos {{ background: var(--green-bg); color: var(--green); }}
  .tag-neg {{ background: var(--red-bg); color: var(--red); }}
  .tag-mid {{ background: var(--amber-bg); color: var(--amber); }}
  .stage-compact-hint {{ display: none; font-size: 0.84rem; color: var(--text-muted); margin-top: 4px; }}
  .stage-ov-grid.is-compact {{ grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }}
  @media (max-width: 960px) {{ .stage-ov-grid.is-compact {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} }}
  @media (max-width: 560px) {{ .stage-ov-grid.is-compact {{ grid-template-columns: 1fr; }} }}
  .stage-ov-grid.is-compact .v2-stage-body {{ display: none; }}
  .stage-ov-grid.is-compact .stage-compact-hint {{ display: block; }}
  .stage-ov-grid.is-compact .v2-stage-card {{ padding: 15px 17px; }}
  .mode-switch {{ display: inline-flex; background: var(--card); border: 1px solid var(--border-strong); border-radius: 8px; overflow: hidden; }}
  .ms-btn {{ background: transparent; border: none; color: var(--text-muted); padding: 5px 11px; font-size: 0.78rem; font-weight: 700; cursor: pointer; font-family: inherit; }}
  .ms-btn.active {{ background: var(--accent-bg); color: var(--accent); }}
  @media (max-width: 640px) {{
    .settings-wrap {{ width: 100%; }}
    .settings-menu {{ position: static; box-shadow: none; border-radius: 8px; margin-top: 6px; }}
    .tc-div {{ display: none; }}
  }}
</style>
<link rel="stylesheet" href="../assets/reader-tools.css?v=16" />
</head>
<body>
<header class="topbar" id="reportTopbar">
  <div class="topbar-inner">
    <div class="header-row">
      <div class="identity">
        <a class="back-btn" href="../index.html">← 總覽</a>
        <select class="stock-switcher" onchange="if(this.value) location.href=this.value" title="快速切換其他個股">
          {switcher_opts}
        </select>
        <span class="ticker-pill mono">{html.escape(ticker)}</span>
        <span class="co-name">{html.escape(ov.get('company_name',''))}</span>
        <span class="badge tone-{ov.get('status_tone','amber')}" id="hdrZoneBadge">{html.escape(ov.get('status_badge',''))}</span>
        <span class="co-sub">{html.escape(ov.get('subtitle',''))}｜{html.escape(ov.get('report_date',''))}</span>
      </div>
      <div class="controls">
        <input id="searchBox" class="search-box" type="search" placeholder="全報告搜尋關鍵字…" oninput="runSearch(this.value)" />
        <button class="ctrl-btn" onclick="syncLivePrice(true)" id="refreshPriceBtn">🔄 即時報價</button>
        <button class="ctrl-btn" onclick="window.__RT__ && window.__RT__.openNotes()" id="notesTopBtn" title="開啟螢光筆與閱讀筆記">📝 筆記 (<span id="notesTopCount">0</span>)</button>
        <button class="ctrl-btn" id="speedBtn" onclick="toggleSpeed()">⚡ 速讀模式</button>
        <button class="ctrl-btn" onclick="cycleFont()" id="fontBtn">A 字體</button>
        <button class="ctrl-btn" onclick="window.__RT__ && window.__RT__.openSettings()" id="rtSettingsTopBtn" title="設定 Claude API 與平板同步">⚙️ AI/同步</button>
        <button class="ctrl-btn" onclick="toggleTheme()" id="themeBtn">☀️ 淺色</button>
      </div>
    </div>
    <div class="tab-nav-wrap">
      <nav class="tab-nav">
        {''.join(tab_btns)}
      </nav>
    </div>
  </div>
</header>

<main class="main-wrap">
  <div id="searchBanner" class="search-banner"></div>
  {''.join(tab_panels)}
</main>

<script>
  const STORAGE_KEY = 'stock_reader_{ticker}_qa_v2';
  const TOTAL_QA = {total_qa};
  const TICKER = '{ticker}';
  const VAL_META = {json.dumps(ov.get('valuation'), ensure_ascii=False)};
  const STRESS_RULER = {json.dumps((ov.get('stress_test') or {}).get('ruler'), ensure_ascii=False)};

  function classifyZone(price, cheap, mid, hot) {{
    if (price < cheap) return {{ label: '便宜區', tone: 'green' }};
    if (price < mid) return {{ label: '合理偏便宜', tone: 'blue' }};
    if (price < hot) return {{ label: '合理偏貴', tone: 'amber' }};
    return {{ label: '過熱區', tone: 'red' }};
  }}

  function fmtLivePrice(tk, val) {{
    if (/^\\d{{4,6}}[A-Za-z]?$/.test(tk)) {{
      return 'NT$' + (Number.isInteger(val) ? val.toLocaleString('en-US') : val.toLocaleString('en-US', {{ maximumFractionDigits: 2 }}));
    }}
    return '$' + val.toFixed(2);
  }}

  const LIVE_QUOTE_API = '{LIVE_QUOTE_API}';

  function applyStockQuote(info, isLive) {{
    if (!info || typeof info.price !== 'number') return;
    const p = info.price;
    const chg = typeof info.change_pct === 'number' ? info.change_pct : null;

    // Update Top KPI Price Card
    const kpiCard = document.getElementById('kpiLivePriceCard');
    if (kpiCard) {{
      const kpiLabel = document.getElementById('kpiLivePriceLabel');
      const kpiVal = document.getElementById('kpiLivePriceVal');
      const kpiSub = document.getElementById('kpiLivePriceSub');
      const sess = info.session ? `${{info.session}}報價` : '即時報價';
      const timeTag = isLive ? `${{sess}} ${{info.tw_time || info.date}}` : `${{info.date}} 收盤`;
      if (kpiLabel) kpiLabel.textContent = `最新股價（${{timeTag}}）`;
      if (kpiVal) kpiVal.textContent = fmtLivePrice(TICKER, p);
      if (VAL_META && VAL_META.cheap && VAL_META.hot) {{
        const z = classifyZone(p, VAL_META.cheap, VAL_META.mid, VAL_META.hot);
        kpiCard.className = 'kpi-card tone-' + z.tone;
      }}
      if (kpiSub) {{
        const parts = [];
        if (chg !== null) {{
          parts.push(`當日 ${{chg >= 0 ? '+' : ''}}${{chg.toFixed(2)}}%`);
        }}
        if (VAL_META && typeof VAL_META.mid === 'number' && VAL_META.mid > 0) {{
          const diffPct = (p - VAL_META.mid) / VAL_META.mid * 100;
          if (Math.abs(diffPct) < 0.05) {{
            parts.push('貼近合理中樞');
          }} else {{
            parts.push(`比中樞${{diffPct >= 0 ? '高' : '低'}} ${{Math.abs(diffPct).toFixed(1)}}%`);
          }}
        }}
        if (VAL_META && typeof VAL_META.current === 'number') {{
          parts.push(`報告基準 ${{fmtLivePrice(TICKER, VAL_META.current)}}`);
        }}
        if (parts.length) kpiSub.textContent = parts.join('｜');
      }}
    }}

    // Update Valuation Ruler
    if (VAL_META && VAL_META.cheap && VAL_META.hot) {{
      const lowB = VAL_META.cheap * 0.82;
      const highB = VAL_META.hot * 1.18;
      const pct = Math.max(2, Math.min(98, (p - lowB) / (highB - lowB) * 100));
      const pin = document.getElementById('valCurPin');
      const pinTag = document.getElementById('valCurPinTag');
      const priceEl = document.getElementById('valCurPrice');
      const dateNote = document.getElementById('valDateNote');
      const chgEl = document.getElementById('valChgBadge');
      if (pin) pin.style.left = pct.toFixed(1) + '%';
      if (pinTag) pinTag.textContent = '現價 ' + fmtLivePrice(TICKER, p);
      if (priceEl) priceEl.textContent = fmtLivePrice(TICKER, p);
      if (dateNote) {{
        const sess = info.session ? `${{info.session}}報價` : '即時報價';
        const tag = isLive ? `${{sess}} ${{info.tw_time || info.date}}` : `最新收盤 ${{info.date}}`;
        dateNote.textContent = `${{tag}}｜報告基準 ${{fmtLivePrice(TICKER, VAL_META.current)}}`;
      }}
      if (chgEl && chg !== null) {{
        chgEl.textContent = (chg >= 0 ? '+' : '') + chg.toFixed(2) + '%';
        chgEl.className = 'live-chg mono ' + (chg >= 0 ? 'up' : 'down');
      }}
      const z = classifyZone(p, VAL_META.cheap, VAL_META.mid, VAL_META.hot);
      ['valZoneBadge', 'hdrZoneBadge'].forEach(id => {{
        const el = document.getElementById(id);
        if (el) {{
          el.textContent = z.label;
          el.className = 'badge tone-' + z.tone;
        }}
      }});
    }}

    // Update Stress Test Ruler & Hero Action Card
    if (STRESS_RULER && STRESS_RULER.panic_low && STRESS_RULER.sell_high) {{
      const lowB = Math.min(STRESS_RULER.panic_low * 0.88, STRESS_RULER.current * 0.90);
      const highB = Math.max(STRESS_RULER.sell_high * 1.06, STRESS_RULER.current * 1.08);
      const pct = Math.max(2, Math.min(98, (p - lowB) / (highB - lowB) * 100));
      const stPin = document.getElementById('stCurPin');
      const stTag = document.getElementById('stCurPinTag');
      if (stPin) stPin.style.left = pct.toFixed(1) + '%';
      if (stTag) stTag.textContent = '現價 ' + fmtLivePrice(TICKER, p);

      const heroPrice = document.getElementById('heroCurPrice');
      if (heroPrice) heroPrice.textContent = fmtLivePrice(TICKER, p);
      const heroChg = document.getElementById('heroChgBadge');
      if (heroChg && chg !== null) {{
        heroChg.textContent = (chg >= 0 ? '+' : '') + chg.toFixed(2) + '%';
        heroChg.className = 'live-chg mono ' + (chg >= 0 ? 'up' : 'down');
      }}
      const posBadge = document.getElementById('heroActionPosBadge');
      if (posBadge) {{
        let lbl = '', tn = 'blue';
        if (p <= STRESS_RULER.panic_high) {{
          lbl = '✦ 已落入極端加碼區'; tn = 'purple';
        }} else if (p <= STRESS_RULER.entry_high) {{
          lbl = '🟢 已落入正常試單區'; tn = 'green';
        }} else if (p >= STRESS_RULER.sell_low) {{
          lbl = '🔴 已進入過熱賣出區'; tn = 'red';
        }} else {{
          const diff = ((STRESS_RULER.entry_high / p - 1) * 100).toFixed(1);
          lbl = `目前在觀望區｜距試單上限 ${{fmtLivePrice(TICKER, STRESS_RULER.entry_high)}} (${{diff}}%)`;
          tn = 'blue';
        }}
        posBadge.textContent = lbl;
        posBadge.className = 'badge tone-' + tn;
      }}
    }}
  }}

  async function syncLivePrice(force = false) {{
    const btn = document.getElementById('refreshPriceBtn');
    if (btn && force) {{
      btn.disabled = true;
      btn.textContent = '⏳ 更新中…';
    }}
    if (!force) {{
      try {{
        const res = await fetch('../data/prices.json?t=' + Date.now(), {{ cache: 'no-store' }});
        if (res.ok) {{
          const data = await res.json();
          applyStockQuote(data.prices && data.prices[TICKER], false);
        }}
      }} catch (e) {{}}
    }}
    if (LIVE_QUOTE_API) {{
      try {{
        const url = `${{LIVE_QUOTE_API}}?tickers=${{encodeURIComponent(TICKER)}}${{force ? '&nocache=1' : ''}}`;
        const res = await fetch(url, {{ cache: 'no-store' }});
        if (res.ok) {{
          const data = await res.json();
          const info = data.prices && data.prices[TICKER];
          if (info) applyStockQuote(info, true);
        }}
      }} catch (e) {{}}
    }}
    if (btn && force) {{
      btn.disabled = false;
      btn.textContent = '🔄 即時報價';
    }}
  }}

  async function syncStockTechSignal() {{
    const panel = document.getElementById('techSignalPanel');
    if (!panel) return;
    try {{
      const res = await fetch('../data/signals.json?t=' + Date.now(), {{ cache: 'no-store' }});
      if (!res.ok) return;
      const data = await res.json();
      const s = data.signals && data.signals[TICKER];
      if (!s) return;
      const dot = s.signal === 'BUY' ? '🟢' : (s.signal === 'REBOUND' ? '🔵' : (s.signal === 'SELL' ? '🔴' : '🟡'));
      const tvUrl = `https://www.tradingview.com/chart/?symbol=${{encodeURIComponent(s.tv_symbol || TICKER)}}`;
      const chgColor = s.change_pct >= 0 ? 'var(--green)' : 'var(--red)';
      const r3Color = s.ret_3m_pct >= 0 ? 'var(--green)' : 'var(--red)';
      const chaseHtml = s.chase_warning && s.chase_text ? `<div class="tech-chase-warn">${{s.chase_text}}</div>` : '';
      panel.className = `panel-card tech-panel v2-compact sig-${{s.signal}}`;
      const ma20Str = s.ma20 ? fmtLivePrice(TICKER, s.ma20) : '—';
      const ma60Str = s.ma60 ? fmtLivePrice(TICKER, s.ma60) : '—';
      panel.innerHTML = `
        <div class="tech-head">
          <div class="tech-head-left">
            <span class="section-label accent" style="margin:0">TECHNICAL SIGNAL</span>
            <span class="tech-sig-badge sig-${{s.signal}}">${{dot}} ${{s.signal_label}}</span>
            <span class="tech-chg-chip dir-${{s.change_dir}}">${{s.change_text}}</span>
          </div>
          <div class="tech-head-right">
            <button type="button" class="tech-tv-btn tech-chart-btn" id="toggleTvChartBtn" onclick="toggleTvChart()">📊 展開互動 K 線圖</button>
            <a class="tech-tv-btn" href="${{tvUrl}}" target="_blank" rel="noopener">📈 TradingView ↗</a>
          </div>
        </div>
        ${{chaseHtml}}
        <div class="tech-compact-strip">
          <div class="tc-stat"><span class="tc-k">收盤（${{s.date}}）</span><span class="tc-v mono">${{fmtLivePrice(TICKER, s.close)}}</span><span class="mono" style="color:${{chgColor}};font-size:0.78rem">${{s.change_pct >= 0 ? '+' : ''}}${{s.change_pct.toFixed(2)}}%</span></div>
          <span class="tc-div"></span>
          <div class="tc-stat"><span class="tc-k">移動停損</span><span class="tc-v mono">${{fmtLivePrice(TICKER, s.stop_price)}}</span><span class="mono" style="color:var(--red);font-size:0.78rem">(${{s.stop_pct.toFixed(1)}}%)</span></div>
          <span class="tc-div"></span>
          <div class="tc-stat"><span class="tc-k">近 3 月</span><span class="tc-v mono" style="color:${{r3Color}}">${{s.ret_3m_pct >= 0 ? '+' : ''}}${{s.ret_3m_pct.toFixed(1)}}%</span></div>
          <span class="tc-div"></span>
          <div class="tc-stat"><span class="tc-k">20MA / 60MA</span><span class="tc-v mono">${{ma20Str}} / ${{ma60Str}}</span></div>
          <span class="tc-div"></span>
          <span class="tech-ind tone-${{s.ma_tone}}">${{s.ma_label}}</span>
          <span class="tech-ind tone-${{s.rsi_tone}} mono">RSI ${{s.rsi_label}}</span>
          <span class="tech-ind tone-${{s.macd_tone}}">MACD ${{s.macd_label}}</span>
          ${{s.vol_label ? `<span class="tech-ind tone-${{s.vol_tone || 'muted'}} mono">${{s.vol_label}}</span>` : ''}}
        </div>
        <div class="tech-summary">${{s.summary}}</div>
        <div class="tv-chart-wrap" id="tvChartWrap" style="display:none" data-symbol="${{s.tv_symbol || TICKER}}">
          <div class="tv-chart-box" id="tvChartBox"></div>
        </div>
        <div class="tech-meta">規則參考：${{data.rule_note || ''}}｜更新：${{data.updated_at || ''}}</div>
      `;
      panel.style.display = '';
      if (window.innerWidth >= 700) {{
        toggleTvChart();
      }}
    }} catch (e) {{}}
  }}

  let tvChartLoadedTheme = null;
  function mountTvWidget(symbol, theme) {{
    const box = document.getElementById('tvChartBox');
    if (!box) return;
    box.innerHTML = '';
    const container = document.createElement('div');
    container.className = 'tradingview-widget-container';
    container.style.cssText = 'height:100%;width:100%';
    const inner = document.createElement('div');
    inner.className = 'tradingview-widget-container__widget';
    inner.style.cssText = 'height:calc(100% - 32px);width:100%';
    container.appendChild(inner);
    const script = document.createElement('script');
    script.type = 'text/javascript';
    script.async = true;
    script.src = 'https://s3.tradingview.com/external-embedding/embed-widget-advanced-chart.js';
    script.textContent = JSON.stringify({{
      autosize: true,
      symbol: symbol,
      interval: 'D',
      timezone: 'Asia/Taipei',
      theme: theme,
      style: '1',
      locale: 'zh_TW',
      allow_symbol_change: false,
      calendar: false,
      studies: ['STD;Bollinger_Bands', 'STD;RSI', 'STD;MACD'],
      support_host: 'https://www.tradingview.com'
    }});
    container.appendChild(script);
    box.appendChild(container);
    tvChartLoadedTheme = theme;
  }}

  function toggleTvChart() {{
    const wrap = document.getElementById('tvChartWrap');
    const btn = document.getElementById('toggleTvChartBtn');
    if (!wrap || !btn) return;
    const isHidden = wrap.style.display === 'none';
    if (isHidden) {{
      wrap.style.display = '';
      btn.classList.add('active');
      btn.textContent = '🔼 收合 K 線圖';
      const curTheme = document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
      if (tvChartLoadedTheme !== curTheme) {{
        mountTvWidget(wrap.dataset.symbol || TICKER, curTheme);
      }}
    }} else {{
      wrap.style.display = 'none';
      btn.classList.remove('active');
      btn.textContent = '📊 展開互動 K 線圖';
    }}
  }}

  function toggleMobileTools() {{
    const hdr = document.getElementById('reportTopbar');
    const btn = document.getElementById('mobileToolsBtn');
    if (!hdr) return;
    const open = hdr.classList.toggle('mobile-tools-open');
    if (btn) {{
      btn.classList.toggle('active-mode', open);
      btn.setAttribute('aria-expanded', open ? 'true' : 'false');
      btn.textContent = open ? '✕ 收合' : '🛠️ 工具';
    }}
  }}
  function switchTab(id) {{
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.toggle('active', b.dataset.tab === id));
    document.querySelectorAll('.tab-panel').forEach(p => p.classList.toggle('active', p.id === 'panel-' + id));
    window.scrollTo({{ top: 0, behavior: 'smooth' }});
  }}
  function toggleTheme() {{
    const cur = document.documentElement.getAttribute('data-theme');
    const next = cur === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    document.getElementById('themeBtn').textContent = next === 'dark' ? '☀️ 淺色' : '🌙 深色';
    const wrap = document.getElementById('tvChartWrap');
    if (wrap && wrap.style.display !== 'none' && tvChartLoadedTheme !== next) {{
      mountTvWidget(wrap.dataset.symbol || TICKER, next);
    }}
  }}

  function forceReloadPage() {{
    const btn = document.getElementById('reloadPageBtn');
    if (btn) {{ btn.disabled = true; btn.textContent = '⏳ 重整中…'; }}
    try {{
      const u = new URL(window.location.href);
      u.searchParams.set('_r', String(Date.now()));
      window.location.replace(u.toString());
    }} catch (e) {{
      window.location.reload();
    }}
  }}

  const DR_FONT_KEY = 'portal_dr_font_v1';
  const DR_FONT_PRESETS = [
    {{ label: 'A 標準', size: '14.5px', lh: '1.75' }},
    {{ label: 'A+ 放大', size: '16.5px', lh: '1.82' }},
    {{ label: 'A++ 特大', size: '18.5px', lh: '1.88' }}
  ];
  let drFontIdx = 0;
  function applyDrFont(idx) {{
    drFontIdx = ((idx % DR_FONT_PRESETS.length) + DR_FONT_PRESETS.length) % DR_FONT_PRESETS.length;
    const p = DR_FONT_PRESETS[drFontIdx];
    document.documentElement.style.setProperty('--dr-font', p.size);
    document.documentElement.style.setProperty('--dr-lh', p.lh);
    document.querySelectorAll('.dr-font-btn').forEach(b => {{ b.textContent = p.label; }});
  }}
  function cycleDrFont() {{
    applyDrFont(drFontIdx + 1);
    try {{ localStorage.setItem(DR_FONT_KEY, String(drFontIdx)); }} catch (e) {{}}
  }}
  (function initDrFont() {{
    try {{
      const saved = parseInt(localStorage.getItem(DR_FONT_KEY) || '0', 10);
      if (!isNaN(saved) && saved >= 0 && saved < DR_FONT_PRESETS.length) applyDrFont(saved);
    }} catch (e) {{}}
  }})();
  function toggleSpeed() {{
    const on = document.body.classList.toggle('speed-mode');
    const btn = document.getElementById('speedBtn');
    btn.classList.toggle('active-mode', on);
    btn.textContent = on ? '📖 切回全文' : '⚡ 速讀模式';
  }}
  const FONT_STORAGE_KEY = 'stock_reader_font_idx';
  const fontSizes = ['16px', '18.5px', '21px'];
  const fontLabels = ['A 標準', 'A+ 放大', 'A++ 特大'];
  let fontIdx = 0;
  function applyFont(idx) {{
    fontIdx = ((idx % fontSizes.length) + fontSizes.length) % fontSizes.length;
    document.documentElement.style.fontSize = fontSizes[fontIdx];
    const btn = document.getElementById('fontBtn');
    if (btn) btn.textContent = fontLabels[fontIdx];
  }}
  function cycleFont() {{
    applyFont(fontIdx + 1);
    try {{ localStorage.setItem(FONT_STORAGE_KEY, String(fontIdx)); }} catch (e) {{}}
  }}
  (function initFont() {{
    try {{
      const saved = parseInt(localStorage.getItem(FONT_STORAGE_KEY) || '0', 10);
      if (!isNaN(saved) && saved >= 0 && saved < fontSizes.length) applyFont(saved);
    }} catch (e) {{}}
  }})();
  function runSearch(q) {{
    const banner = document.getElementById('searchBanner');
    const kw = q.trim().toLowerCase();
    document.querySelectorAll('.panel-card').forEach(c => c.style.display = '');
    if (!kw) {{ banner.style.display = 'none'; return; }}
    const labelMap = {{ s1:'第1階段', s2:'第2階段', s3:'第3階段', s4:'第4階段', track:'追蹤清單', qa:'待查疑問', stress:'反方壓測' }};
    let hits = [];
    document.querySelectorAll('.tab-panel').forEach(panel => {{
      const pid = panel.id.replace('panel-', '');
      if (pid === 'ov') return;
      let count = 0;
      panel.querySelectorAll('.panel-card').forEach(card => {{
        const match = card.textContent.toLowerCase().includes(kw);
        card.style.display = match ? '' : 'none';
        if (match) count++;
      }});
      if (count > 0) hits.push(`${{labelMap[pid]}} ${{count}} 段`);
    }});
    banner.style.display = 'block';
    banner.textContent = hits.length ? `搜尋「${{q}}」命中：${{hits.join(' ｜ ')}}（請點上方對應分頁查看）` : `找不到包含「${{q}}」的內容`;
  }}
  function loadQA() {{
    let saved = {{}};
    try {{ saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{{}}'); }} catch(e) {{}}
    document.querySelectorAll('.qa-cb').forEach(cb => {{
      const qid = cb.dataset.qid;
      const checked = !!saved[qid];
      cb.checked = checked;
      cb.closest('.qa-row').classList.toggle('checked', checked);
    }});
    updateQAProgress();
  }}
  function toggleQA(qid, checked) {{
    let saved = {{}};
    try {{ saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{{}}'); }} catch(e) {{}}
    if (checked) saved[qid] = true; else delete saved[qid];
    localStorage.setItem(STORAGE_KEY, JSON.stringify(saved));
    document.querySelector(`.qa-row[data-qid="${{qid}}"]`).classList.toggle('checked', checked);
    updateQAProgress();
  }}
  function resetQA() {{ localStorage.removeItem(STORAGE_KEY); loadQA(); }}
  function updateQAProgress() {{
    const done = document.querySelectorAll('.qa-cb:checked').length;
    document.getElementById('qaProgressText').textContent = `已查核 ${{done}} / ${{TOTAL_QA}} 題`;
    const pct = TOTAL_QA ? Math.round(done / TOTAL_QA * 100) : 0;
    document.getElementById('qaProgressFill').style.width = pct + '%';
  }}
  function filterTrack(groupId, btn) {{
    document.querySelectorAll('#panel-track .filter-pill').forEach(p => p.classList.remove('active'));
    btn.classList.add('active');
    document.querySelectorAll('#panel-track .track-tier-section').forEach(s => {{
      s.style.display = (groupId === 'ALL' || s.dataset.tgroup === groupId) ? '' : 'none';
    }});
  }}
  function filterQA(groupId, btn) {{
    document.querySelectorAll('#panel-qa .filter-pill').forEach(p => p.classList.remove('active'));
    btn.classList.add('active');
    document.querySelectorAll('.qa-group').forEach(g => {{
      g.style.display = (groupId === 'ALL' || g.dataset.group === groupId) ? '' : 'none';
    }});
  }}
  const observer = new IntersectionObserver(entries => {{
    entries.forEach(entry => {{
      if (entry.isIntersecting) {{
        const id = entry.target.id;
        const link = document.querySelector(`.toc-link[data-target="${{id}}"]`);
        if (link) {{
          const nav = link.closest('.toc-nav');
          nav.querySelectorAll('.toc-link').forEach(l => l.classList.remove('active'));
          link.classList.add('active');
        }}
      }}
    }});
  }}, {{ rootMargin: '-120px 0px -65% 0px' }});
  document.querySelectorAll('.stage-main article[id]').forEach(el => observer.observe(el));
  function toggleSettingsMenu(e) {{
    if (e) e.stopPropagation();
    const menu = document.getElementById('settingsMenu');
    if (menu) menu.classList.toggle('open');
  }}
  document.addEventListener('click', () => {{
    const menu = document.getElementById('settingsMenu');
    if (menu) menu.classList.remove('open');
  }});

  let _lastScrollY = 0;
  window.addEventListener('scroll', () => {{
    const y = window.scrollY || 0;
    const hdr = document.getElementById('reportTopbar');
    if (!hdr) return;
    if (y > 95 && y > _lastScrollY + 8) {{
      hdr.classList.add('scrolled-slim');
      const menu = document.getElementById('settingsMenu');
      if (menu) menu.classList.remove('open');
    }} else if (y < 50 || y < _lastScrollY - 14) {{
      hdr.classList.remove('scrolled-slim');
    }}
    _lastScrollY = y;
  }}, {{ passive: true }});

  function updateTimelineCountdowns() {{
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    document.querySelectorAll('.tl2-card').forEach(card => {{
      const raw = (card.dataset.date || '').trim();
      const badge = card.querySelector('.tl2-countdown');
      if (!badge) return;
      const m = raw.match(/^(\\d{{4}})-(\\d{{2}})-(\\d{{2}})$/);
      if (!m) {{
        badge.textContent = '季度追蹤';
        return;
      }}
      const target = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
      const days = Math.round((target - today) / 86400000);
      if (days < 0) {{
        card.classList.add('is-past');
        badge.textContent = `已過 ${{Math.abs(days)}} 天`;
      }} else if (days === 0) {{
        card.classList.add('is-soon');
        badge.textContent = '🔥 就是今天';
      }} else if (days <= 30) {{
        card.classList.add('is-soon');
        badge.textContent = `🔥 倒數 ${{days}} 天`;
      }} else {{
        badge.textContent = `還有 ${{days}} 天`;
      }}
    }});
  }}

  const STAGE_MODE_KEY = 'stock_reader_stage_brief_mode';
  function setStageMode(mode) {{
    const grid = document.getElementById('stageOvGrid');
    const bExp = document.getElementById('btnStageExpanded');
    const bCmp = document.getElementById('btnStageCompact');
    if (!grid) return;
    const isCompact = mode === 'compact';
    grid.classList.toggle('is-compact', isCompact);
    if (bExp) bExp.classList.toggle('active', !isCompact);
    if (bCmp) bCmp.classList.toggle('active', isCompact);
    try {{ localStorage.setItem(STAGE_MODE_KEY, mode); }} catch (e) {{}}
  }}
  (function initOverviewEnhancements() {{
    updateTimelineCountdowns();
    try {{
      const savedMode = localStorage.getItem(STAGE_MODE_KEY);
      if (savedMode === 'compact' || savedMode === 'expanded') setStageMode(savedMode);
    }} catch (e) {{}}
  }})();

  loadQA();
  syncLivePrice();
  syncStockTechSignal();
  if (location.hash === '#radar' && document.getElementById('panel-radar')) {{
    switchTab('radar');
  }}

  const RADAR_BASE = '{RADAR_FEED_BASE}';
  let stockRadarItems = [];
  let stockRadarFilter = 'ALL';

  function escHtml(s) {{
    return String(s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
  }}
  function fmtRadarSummary(s) {{
    return escHtml(s).replace(/\\*\\*(.+?)\\*\\*/g, '<strong>$1</strong>');
  }}
  function dirClass(d) {{
    if (d === '利多') return 'dir-bull';
    if (d === '利空') return 'dir-bear';
    if (d === '中性') return 'dir-neu';
    return 'dir-watch';
  }}
  function setRadarFilter(f, btn) {{
    stockRadarFilter = f;
    const bar = btn && btn.parentElement;
    if (bar) bar.querySelectorAll('.pill').forEach(p => p.classList.remove('active'));
    if (btn) btn.classList.add('active');
    renderStockRadar();
  }}
  function renderStockRadar() {{
    const listEl = document.getElementById('stockRadarList');
    const metaEl = document.getElementById('stockRadarMeta');
    if (!listEl) return;
    const filtered = stockRadarItems.filter(it => {{
      if (stockRadarFilter === 'news') return it.kind === 'news';
      if (stockRadarFilter === 'sec_alert') return it.kind === 'sec' && it.tier !== 'digest';
      if (stockRadarFilter === 'sec_digest') return it.kind === 'sec' && it.tier === 'digest';
      return true;
    }});
    if (metaEl) {{
      metaEl.textContent = `共 ${{stockRadarItems.length}} 則近期動態（目前顯示 ${{filtered.length}} 則）`;
    }}
    if (!filtered.length) {{
      listEl.innerHTML = '<div class="panel-card" style="color:var(--text-muted)">近 30 天內沒有符合條件的新聞或 SEC 申報紀錄。</div>';
      return;
    }}
    listEl.innerHTML = filtered.map(it => {{
      const kindLabel = it.kind === 'news' ? '📰 新聞' : (it.tier === 'digest' ? '📋 SEC 例行' : '📄 SEC 重要');
      const kindCls = it.kind === 'news' ? 'kind-news' : 'kind-sec';
      const enHtml = (it.title_en && it.title_en !== it.title_zh) ? `<div class="radar-en">${{escHtml(it.title_en)}}</div>` : '';
      const sumHtml = it.summary ? `<div class="radar-summary">${{fmtRadarSummary(it.summary)}}</div>` : '';
      const linkHtml = it.url ? `<a class="radar-link" href="${{escHtml(it.url)}}" target="_blank" rel="noopener">查看原文 ↗</a>` : '<span></span>';
      return `<article class="radar-card ${{it.tier === 'digest' ? 'is-digest' : ''}}">
        <div class="radar-top">
          <span class="r-chip ${{kindCls}}">${{kindLabel}}</span>
          <span class="r-chip ${{dirClass(it.direction)}}">${{escHtml(it.direction || '留意')}}</span>
          <span class="r-tag">${{escHtml(it.tag || '')}}</span>
          <span class="r-time">${{escHtml(it.time || '')}}</span>
        </div>
        <div class="radar-title">${{escHtml(it.title_zh || it.title_en || '（無標題）')}}</div>
        ${{enHtml}}${{sumHtml}}
        <div class="radar-foot">
          <span>來源：${{escHtml(it.source_name || (it.kind === 'sec' ? 'SEC EDGAR' : 'News Radar'))}}</span>
          ${{linkHtml}}
        </div>
      </article>`;
    }}).join('');
  }}
  async function fetchRadarFeeds(force = false) {{
    const cacheKey = 'secRadarFeedCacheV1';
    if (!force) {{
      try {{
        const raw = sessionStorage.getItem(cacheKey);
        if (raw) {{
          const parsed = JSON.parse(raw);
          if (Date.now() - parsed.ts < 5 * 60 * 1000 && Array.isArray(parsed.items)) return parsed;
        }}
      }} catch (e) {{}}
    }}
    const qs = '?t=' + Date.now();
    const [rNews, rSec] = await Promise.all([
      fetch(`${{RADAR_BASE}}/web_feed_news.json${{qs}}`, {{ cache: 'no-store' }}).then(r => r.ok ? r.json() : {{ items: [] }}).catch(() => ({{ items: [] }})),
      fetch(`${{RADAR_BASE}}/web_feed_sec.json${{qs}}`, {{ cache: 'no-store' }}).then(r => r.ok ? r.json() : {{ items: [] }}).catch(() => ({{ items: [] }}))
    ]);
    const merged = [...(rNews.items || []), ...(rSec.items || [])];
    merged.sort((a, b) => String(b.ts || b.time || '').localeCompare(String(a.ts || a.time || '')));
    const pack = {{ ts: Date.now(), items: merged, newsUpd: rNews.updated_at || '', secUpd: rSec.updated_at || '' }};
    try {{ sessionStorage.setItem(cacheKey, JSON.stringify(pack)); }} catch (e) {{}}
    return pack;
  }}
  async function loadStockRadar(force = false) {{
    const btn = document.getElementById('radarRefreshBtn');
    const tabBtn = document.getElementById('radarTabBtn');
    if (!tabBtn) return;
    if (btn && force) {{ btn.disabled = true; btn.textContent = '⏳ 更新中…'; }}
    try {{
      const pack = await fetchRadarFeeds(force);
      stockRadarItems = pack.items.filter(x => String(x.ticker || '').toUpperCase() === TICKER);
      const alertCnt = stockRadarItems.filter(x => x.tier !== 'digest').length;
      tabBtn.textContent = stockRadarItems.length ? `📡 雷達動態 (${{alertCnt || stockRadarItems.length}})` : '📡 雷達動態';
      renderStockRadar();
    }} catch (e) {{
      const metaEl = document.getElementById('stockRadarMeta');
      if (metaEl) metaEl.textContent = '雷達資料暫時無法連線，請稍後重試。';
    }} finally {{
      if (btn && force) {{ btn.disabled = false; btn.textContent = '🔄 更新雷達'; }}
    }}
  }}
  loadStockRadar(false);
</script>
<script>
  window.__REPORT_CTX__ = {json.dumps({
    "ticker": ticker,
    "companyName": ov.get("company_name", ""),
    "subtitle": ov.get("subtitle", ""),
    "reportDate": ov.get("report_date", "")
  }, ensure_ascii=False)};
</script>
<script src="../assets/reader-tools.js?v=17"></script>
</body>
</html>
"""
    STOCKS_OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = STOCKS_OUT_DIR / f"{ticker}.html"
    out_path.write_text(full_html, encoding="utf-8")
    print(f"Rendered stock page: {out_path}")

    vz = ov.get("valuation") or {}
    st_ov = ov.get("stress_test") or {}
    entry_zone = ""
    if st_ov.get("action_zones"):
        for z in st_ov["action_zones"]:
            if "試單" in z.get("label", ""):
                entry_zone = z.get("price", "")
                break

    return {
        "ticker": ticker,
        "company_name": ov.get("company_name", ticker),
        "subtitle": ov.get("subtitle", ""),
        "report_date": ov.get("report_date", ""),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "status_badge": ov.get("status_badge", ""),
        "status_tone": ov.get("status_tone", "blue"),
        "current_price": vz.get("current"),
        "cheap": vz.get("cheap"),
        "mid": vz.get("mid"),
        "hot": vz.get("hot"),
        "has_stress_test": bool(stress_data),
        "stress_verdict": st_ov.get("verdict", "") if stress_data else "",
        "stress_entry": entry_zone if stress_data else "",
        "stress_ruler": st_ov.get("ruler") if stress_data else None,
        "kpis_preview": ov.get("kpis", [])[:3],
    }

SECTOR_MAP = {
    # AI 晶片／半導體 (20)
    "NVDA": "AI 晶片／半導體", "AMD": "AI 晶片／半導體", "TSM": "AI 晶片／半導體", "AVGO": "AI 晶片／半導體",
    "ARM": "AI 晶片／半導體", "INTC": "AI 晶片／半導體", "QCOM": "AI 晶片／半導體", "TXN": "AI 晶片／半導體",
    "ADI": "AI 晶片／半導體", "CRUS": "AI 晶片／半導體", "SWKS": "AI 晶片／半導體", "IFNNY": "AI 晶片／半導體",
    "VSH": "AI 晶片／半導體", "RMBS": "AI 晶片／半導體", "MPWR": "AI 晶片／半導體", "VICR": "AI 晶片／半導體",
    "AEIS": "AI 晶片／半導體", "TTMI": "AI 晶片／半導體", "IONQ": "AI 晶片／半導體", "QNT": "AI 晶片／半導體",
    # 設備／封測／量測 (11)
    "KLAC": "設備／封測／量測", "ONTO": "設備／封測／量測", "AEHR": "設備／封測／量測", "UCTT": "設備／封測／量測",
    "MKSI": "設備／封測／量測", "ENTG": "設備／封測／量測", "AMKR": "設備／封測／量測", "ASX": "設備／封測／量測",
    "KEYS": "設備／封測／量測", "FORM": "設備／封測／量測", "TER": "設備／封測／量測",
    # 光通訊／互連 (12)
    "COHR": "光通訊／互連", "LITE": "光通訊／互連", "GLW": "光通訊／互連", "ALAB": "光通訊／互連",
    "CRDO": "光通訊／互連", "MRVL": "光通訊／互連", "MTSI": "光通訊／互連", "SMTC": "光通訊／互連",
    "CIEN": "光通訊／互連", "CSCO": "光通訊／互連", "ANET": "光通訊／互連", "VIAV": "光通訊／互連",
    # 雲端巨頭／電商廣告 (9)
    "MSFT": "雲端巨頭／電商廣告", "GOOG": "雲端巨頭／電商廣告", "AMZN": "雲端巨頭／電商廣告",
    "META": "雲端巨頭／電商廣告", "SHOP": "雲端巨頭／電商廣告", "APP": "雲端巨頭／電商廣告",
    "ZETA": "雲端巨頭／電商廣告", "TWLO": "雲端巨頭／電商廣告", "BAND": "雲端巨頭／電商廣告",
    # 企業軟體／資安 (21)
    "PLTR": "企業軟體／資安", "SNOW": "企業軟體／資安", "MDB": "企業軟體／資安", "DDOG": "企業軟體／資安",
    "NET": "企業軟體／資安", "FROG": "企業軟體／資安", "RBRK": "企業軟體／資安", "SAIL": "企業軟體／資安",
    "FFIV": "企業軟體／資安", "AKAM": "企業軟體／資安", "IOT": "企業軟體／資安", "CRWD": "企業軟體／資安",
    "PANW": "企業軟體／資安", "FTNT": "企業軟體／資安", "CVLT": "企業軟體／資安", "FSLY": "企業軟體／資安",
    "IBM": "企業軟體／資安", "BB": "企業軟體／資安", "OSPN": "企業軟體／資安", "RSKD": "企業軟體／資安",
    "VRSN": "企業軟體／資安",
    # 電力／核能／礦產 (19)
    "CEG": "電力／核能／礦產", "VST": "電力／核能／礦產", "TLN": "電力／核能／礦產", "GEV": "電力／核能／礦產",
    "ETN": "電力／核能／礦產", "VRT": "電力／核能／礦產", "BE": "電力／核能／礦產", "PWR": "電力／核能／礦產",
    "MTZ": "電力／核能／礦產", "BWXT": "電力／核能／礦產", "LEU": "電力／核能／礦產", "UUUU": "電力／核能／礦產",
    "SOLS": "電力／核能／礦產", "FCX": "電力／核能／礦產", "MP": "電力／核能／礦產", "USAR": "電力／核能／礦產",
    "TGB": "電力／核能／礦產", "MTRN": "電力／核能／礦產", "ELMT": "電力／核能／礦產",
    # 工業／環保／氣體 (7)
    "CAT": "工業／環保／氣體", "LIN": "工業／環保／氣體", "APD": "工業／環保／氣體", "ECL": "工業／環保／氣體",
    "WM": "工業／環保／氣體", "RSG": "工業／環保／氣體", "WCN": "工業／環保／氣體",
    # 消費／平台／金融 (9)
    "AAPL": "消費／平台／金融", "COST": "消費／平台／金融", "WMT": "消費／平台／金融", "PG": "消費／平台／金融",
    "UBER": "消費／平台／金融", "DASH": "消費／平台／金融", "V": "消費／平台／金融", "MA": "消費／平台／金融",
    "BRK.B": "消費／平台／金融",
    # 國防／航太／無人機 (22)
    "LMT": "國防／航太／無人機", "RTX": "國防／航太／無人機", "NOC": "國防／航太／無人機", "LHX": "國防／航太／無人機",
    "KTOS": "國防／航太／無人機", "AVAV": "國防／航太／無人機", "KRMN": "國防／航太／無人機", "AXON": "國防／航太／無人機",
    "MSI": "國防／航太／無人機", "ONDS": "國防／航太／無人機", "UMAC": "國防／航太／無人機", "AMPX": "國防／航太／無人機",
    "RKLB": "國防／航太／無人機", "SPCX": "國防／航太／無人機", "PL": "國防／航太／無人機", "BKSY": "國防／航太／無人機",
    "VSAT": "國防／航太／無人機", "FEIM": "國防／航太／無人機", "TDY": "國防／航太／無人機", "TSLA": "國防／航太／無人機",
    "OUST": "國防／航太／無人機", "CGNX": "國防／航太／無人機",
    # 醫療／健保 (15)
    "LLY": "醫療／健保", "ABBV": "醫療／健保", "TMO": "醫療／健保", "DHR": "醫療／健保",
    "ISRG": "醫療／健保", "TEM": "醫療／健保", "UNH": "醫療／健保", "ELV": "醫療／健保",
    "HUM": "醫療／健保", "CNC": "醫療／健保", "MOH": "醫療／健保", "OSCR": "醫療／健保",
    "CVS": "醫療／健保", "HCA": "醫療／健保", "PAYS": "醫療／健保",
}

SECTOR_ORDER = [
    "AI 晶片／半導體",
    "設備／封測／量測",
    "光通訊／互連",
    "雲端巨頭／電商廣告",
    "企業軟體／資安",
    "電力／核能／礦產",
    "工業／環保／氣體",
    "消費／平台／金融",
    "國防／航太／無人機",
    "醫療／健保",
    "台股",
    "其他／待分類",
]

def classify_sector(ticker: str, subtitle: str = "") -> str:
    tk = (ticker or "").strip().upper()
    if re.fullmatch(r"\d{4,6}[A-Za-z]?", tk):
        return "台股"
    if tk in SECTOR_MAP:
        return SECTOR_MAP[tk]
    s = subtitle or ""
    if any(k in s for k in ("垃圾", "廢棄物", "掩埋場", "工業氣體", "水處理", "營建機械")):
        return "工業／環保／氣體"
    if any(k in s for k in ("健保", "醫療", "醫院", "製藥", "減重藥", "生技", "手術機器人", "生命科學", "基因檢測")):
        return "醫療／健保"
    if any(k in s for k in ("無人機", "軍工", "國防", "戰機", "飛彈", "火箭", "衛星", "太空", "電動車", "自駕", "光達", "機器視覺")):
        return "國防／航太／無人機"
    if any(k in s for k in ("光通訊", "光纖", "光模組", "電纜", "互連", "交換器")):
        return "光通訊／互連"
    if any(k in s for k in ("核電", "核能", "核反應爐", "濃縮鈾", "鈾礦", "稀土", "銅礦", "電力", "電網", "渦輪", "燃料電池", "配電", "發電", "特材", "冷媒")):
        return "電力／核能／礦產"
    if any(k in s for k in ("封測", "封裝", "量測", "檢測", "老化測試", "探針卡", "晶圓傳送", "管路模組", "清洗代工")):
        return "設備／封測／量測"
    if any(k in s for k in ("資安", "網路安全", "防火牆", "資料庫", "資料倉儲", "可觀測", "備份", "身分治理", "防詐騙", "防盜刷", "邊緣運算", "軟體")):
        return "企業軟體／資安"
    if any(k in s for k in ("支付", "刷卡", "銀行", "金融", "信用卡", "量販", "超市", "日用消費", "外送", "叫車", "消費電子")):
        return "消費／平台／金融"
    if any(k in s for k in ("電商", "廣告", "搜尋", "行銷", "雲端通訊", "CPaaS")):
        return "雲端巨頭／電商廣告"
    if any(k in s for k in ("晶片", "半導體", "晶圓代工", "GPU", "CPU", "類比", "功率", "量子電腦", "電路板")):
        return "AI 晶片／半導體"
    return "其他／待分類"

def compact_subtitle(s: str) -> str:
    if not s:
        return ""
    # 移除超過 5 個字的長括號補充說明，保留短簡稱如（AEC）（伊頓）
    out = re.sub(r"[（(][^）)]{6,}[）)]", "", s)
    out = re.sub(r"[，、；\s]+$", "", out).strip()
    return out or s

def short_report_date(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    full_dates = re.findall(r"(20\d{2})[-/](\d{1,2})[-/](\d{1,2})", s)
    candidates = []
    base_year = int(full_dates[0][0]) if full_dates else 2026
    base_month = int(full_dates[0][1]) if full_dates else 1
    for y, m, d in full_dates:
        y, m, d = int(y), int(m), int(d)
        if 1 <= m <= 12 and 1 <= d <= 31:
            candidates.append(f"{y:04d}-{m:02d}-{d:02d}")
    s_rem = re.sub(r"20\d{2}[-/]\d{1,2}[-/]\d{1,2}", " ", s)
    for m, d in re.findall(r"(?<!\d)(\d{1,2})[-/](\d{1,2})(?!\d)", s_rem):
        m, d = int(m), int(d)
        if 1 <= m <= 12 and 1 <= d <= 31:
            y = base_year + 1 if (base_month >= 10 and m <= 3) else base_year
            candidates.append(f"{y:04d}-{m:02d}-{d:02d}")
    if candidates:
        return max(candidates)
    return re.split(r"[（(]", s)[0].strip()

def render_portal_index(registry: list[dict]):
    total_stocks = len(registry)
    total_stress = sum(1 for r in registry if r.get("has_stress_test"))
    last_upd = max((r.get("updated_at", "") for r in registry), default="-")

    prices_path = REPO_ROOT / "data" / "prices.json"
    initial_prices_json = "{}"
    if prices_path.exists():
        try:
            initial_prices_json = json.dumps(json.loads(prices_path.read_text(encoding="utf-8")), ensure_ascii=False)
        except Exception:
            initial_prices_json = "{}"

    sector_counts: dict[str, int] = {sec: 0 for sec in SECTOR_ORDER}
    cards_html = ""
    for r in registry:
        sector = classify_sector(r["ticker"], r.get("subtitle", ""))
        sector_counts[sector] = sector_counts.get(sector, 0) + 1
        vz_bar = ""
        if r.get("current_price") and r.get("cheap") and r.get("hot"):
            low_b = r["cheap"] * 0.82
            high_b = r["hot"] * 1.18
            span = high_b - low_b if high_b > low_b else 1
            p_c = max(5, min(95, (r["cheap"] - low_b) / span * 100))
            p_h = max(5, min(95, (r["hot"] - low_b) / span * 100))
            p_cur = max(3, min(97, (r["current_price"] - low_b) / span * 100))
            vz_bar = f"""
            <div class="mini-ruler">
              <div class="mini-bar">
                <div class="mb-cheap" style="width:{p_c:.1f}%"></div>
                <div class="mb-fair" style="width:{p_h - p_c:.1f}%"></div>
                <div class="mb-hot" style="width:{100 - p_h:.1f}%"></div>
              </div>
              <div class="mini-dot" style="left:{p_cur:.1f}%"></div>
            </div>
            <div class="mini-labels mono">
              <span>便宜 &lt;{fmt_price(r['cheap'], r['ticker'], compact=True)}</span>
              <span>中樞 {fmt_price(r['mid'], r['ticker'], compact=True)}</span>
              <span>過熱 &ge;{fmt_price(r['hot'], r['ticker'], compact=True)}</span>
            </div>
            """

        stress_chip = ""
        list_zones_txt = ""
        sr = r.get("stress_ruler")
        sr_attrs = ""
        # Compute initial badge from stress ruler if available, else valuation status
        badge_label = r.get("status_badge", "")
        badge_tone = r.get("status_tone", "blue")
        action_cat = "WAIT"
        init_prio = 2
        init_dist = 999.0
        if "便宜" in badge_label and "合理" not in badge_label:
            action_cat = "BUY"
            init_prio = 1
            init_dist = 0.0
        elif "過熱" in badge_label:
            action_cat = "SELL"
            init_prio = 3
        if r.get("has_stress_test"):
            entry_txt = f"｜試單 {html.escape(r['stress_entry'])}" if r.get("stress_entry") else ""
            st_mini_bar = ""
            if sr and all(k in sr for k in ("current", "panic_low", "panic_high", "entry_low", "entry_high", "mid", "sell_low", "sell_high")):
                s_low = min(sr["panic_low"] * 0.88, sr["current"] * 0.90)
                s_high = max(sr["sell_high"] * 1.06, sr["current"] * 1.08)
                s_span = s_high - s_low if s_high > s_low else 1
                def spct(v): return max(0.0, min(100.0, (v - s_low) / s_span * 100.0))
                p_pl, p_ph = spct(sr["panic_low"]), spct(sr["panic_high"])
                p_el, p_eh = spct(sr["entry_low"]), spct(sr["entry_high"])
                p_sl = spct(sr["sell_low"])
                p_sc = max(3.0, min(97.0, spct(sr["current"])))
                sr_attrs = (
                    f' data-sr-low="{s_low:.2f}" data-sr-high="{s_high:.2f}"'
                    f' data-sr-ph="{sr["panic_high"]}" data-sr-eh="{sr["entry_high"]}" data-sr-sl="{sr["sell_low"]}"'
                )
                cur_p = sr["current"]
                if cur_p <= sr["panic_high"]:
                    badge_label, badge_tone, action_cat, init_prio, init_dist = "✦ 加碼", "purple", "BUY", 0, 0.0
                elif cur_p <= sr["entry_high"]:
                    badge_label, badge_tone, action_cat, init_prio, init_dist = "試單", "green", "BUY", 1, 0.0
                elif cur_p >= sr["sell_low"]:
                    sell_dist = abs((sr["entry_high"] / cur_p - 1) * 100) if cur_p > 0 else 999.0
                    badge_label, badge_tone, action_cat, init_prio, init_dist = "賣出", "red", "SELL", 3, sell_dist
                else:
                    diff_pct = (sr["entry_high"] / cur_p - 1) * 100
                    badge_label, badge_tone, action_cat, init_prio, init_dist = f"觀望｜距試單 {diff_pct:.1f}%", "blue", "WAIT", 2, abs(diff_pct)
                list_zones_txt = (
                    f"<span class='lz-item' style='color:#a78bfa'>加碼 {fmt_range(sr['panic_low'], sr['panic_high'], r['ticker'])}</span>"
                    f"<span class='lz-item' style='color:#10b981'>試單 {fmt_range(sr['entry_low'], sr['entry_high'], r['ticker'])}</span>"
                    f"<span class='lz-item' style='color:#f43f5e'>賣出 {fmt_price(sr['sell_low'], r['ticker'], compact=True)}+</span>"
                )
                has_sr_right = (
                    sr.get("right_low") is not None
                    and sr.get("right_high") is not None
                    and sr["right_low"] < sr["right_high"]
                    and sr["right_low"] >= sr["entry_high"]
                    and sr["right_high"] <= sr["sell_low"]
                )
                if has_sr_right:
                    p_rl, p_rh = spct(sr["right_low"]), spct(sr["right_high"])
                    mb_wait_html = (
                        f'<div class="mb-fair" style="width:{max(0,p_rl-p_eh):.1f}%"></div>'
                        f'<div class="mb-right" style="width:{max(0,p_rh-p_rl):.1f}%"></div>'
                        f'<div class="mb-fair" style="width:{max(0,p_sl-p_rh):.1f}%"></div>'
                    )
                else:
                    mb_wait_html = f'<div class="mb-fair" style="width:{max(0,p_sl-p_eh):.1f}%"></div>'
                st_mini_bar = f"""
                <div class="mini-ruler" style="margin-top:6px">
                  <div class="mini-bar">
                    <div class="mb-tail" style="width:{p_pl:.1f}%"></div>
                    <div class="mb-panic" style="width:{max(0,p_ph-p_pl):.1f}%"></div>
                    <div class="mb-gap" style="width:{max(0,p_el-p_ph):.1f}%"></div>
                    <div class="mb-cheap" style="width:{max(0,p_eh-p_el):.1f}%"></div>
                    {mb_wait_html}
                    <div class="mb-hot" style="width:{max(0,100-p_sl):.1f}%"></div>
                  </div>
                  <div class="mini-dot st-mini-dot" style="left:{p_sc:.1f}%"></div>
                </div>
                <div class="mini-labels mono" style="margin-top:0">
                  <span style="color:#a78bfa">加碼 {fmt_range(sr['panic_low'], sr['panic_high'], r['ticker'])}</span>
                  <span style="color:#10b981">試單 {fmt_range(sr['entry_low'], sr['entry_high'], r['ticker'])}</span>
                  <span style="color:#f43f5e">賣出 {fmt_price(sr['sell_low'], r['ticker'], compact=True)}+</span>
                </div>
                """
                stress_chip = f'<div class="stress-tag"><div>🛡️ 反方壓測行動區間</div>{st_mini_bar}</div>'
            else:
                # No stress ruler (e.g. "直接略過" with no general entry zone):
                # Read action_zones from overview JSON to show clear panic / skipped-entry / sell summary.
                st_title = f"🛡️ 反方壓測行動區間{entry_txt}"
                ov_path = OVERVIEWS_DIR / f"{r['ticker']}.json"
                panic_str = ""
                sell_str = ""
                verdict_raw = r.get("stress_verdict", "")
                if ov_path.exists():
                    try:
                        ov_obj = json.loads(ov_path.read_text(encoding="utf-8"))
                        st_obj = ov_obj.get("stress_test") or {}
                        verdict_raw = verdict_raw or st_obj.get("verdict", "")
                        for z in st_obj.get("action_zones") or []:
                            zl = z.get("label", "")
                            zp = (z.get("price") or "").replace(" – ", "–")
                            if ("加碼" in zl or "恐慌" in zl) and not panic_str:
                                panic_str = zp
                            elif "賣出" in zl and not sell_str:
                                sell_str = zp
                    except Exception:
                        pass
                short_verdict = verdict_raw.split("（")[0].split("(")[0].strip() if verdict_raw else ""
                if short_verdict:
                    st_title = f"🛡️ 反方壓測｜{html.escape(short_verdict)}（不設一般試單）"
                zone_spans = []
                list_spans = []
                if panic_str:
                    zone_spans.append(f'<span style="color:#a78bfa">恐慌加碼 {html.escape(panic_str)}</span>')
                    list_spans.append(f"<span class='lz-item' style='color:#a78bfa'>恐慌加碼 {html.escape(panic_str)}</span>")
                zone_spans.append('<span style="color:#f59e0b">一般試單 不設</span>')
                list_spans.append("<span class='lz-item' style='color:#f59e0b'>一般試單 不設</span>")
                if sell_str:
                    zone_spans.append(f'<span style="color:#f43f5e">賣出 {html.escape(sell_str)}</span>')
                    list_spans.append(f"<span class='lz-item' style='color:#f43f5e'>賣出 {html.escape(sell_str)}</span>")
                st_mini_bar = f'<div class="mini-labels mono" style="margin-top:6px">{"".join(zone_spans)}</div>'
                list_zones_txt = "".join(list_spans)
                stress_chip = f'<div class="stress-tag"><div>{st_title}</div>{st_mini_bar}</div>'

        price_str = fmt_price(r['current_price'], r['ticker']) if r.get("current_price") is not None else "-"
        ov_file = OVERVIEWS_DIR / f"{r['ticker']}.json"
        uploaded_ts = int(ov_file.stat().st_mtime) if ov_file.exists() else 0
        cards_html += f"""
        <a class="stock-card" href="stocks/{r['ticker']}.html"
           data-ticker="{html.escape(r['ticker'])}"
           data-sector="{html.escape(sector)}"
           data-cheap="{r.get('cheap') or ''}"
           data-mid="{r.get('mid') or ''}"
           data-hot="{r.get('hot') or ''}"{sr_attrs}
           data-prio="{init_prio}"
           data-dist="{init_dist:.2f}"
           data-chg="0"
           data-uploaded="{uploaded_ts}"
           data-search="{html.escape((r['ticker'] + ' ' + r['company_name'] + ' ' + r['subtitle'] + ' ' + sector).lower())}"
           data-action="{action_cat}"
           data-stress="{'1' if r.get('has_stress_test') else '0'}"
           data-radar7="0"
           data-radar24="0"
           data-fav="0">
          <div class="sc-top">
            <div class="sc-id">
              <div class="sc-left-col">
                <span class="ticker-pill mono">{html.escape(r['ticker'])}</span>
                <button type="button" class="fav-star-btn" title="加入／移除我的最愛" aria-label="加入我的最愛" onclick="toggleFav(event, '{html.escape(r['ticker'])}')">☆</button>
                <span class="radar-lamp" role="button" tabindex="0" title="點此直接查看該股雷達動態" style="display:none" onclick="openStockRadar(event, '{html.escape(r['ticker'])}')"></span>
              </div>
              <div class="sc-title-wrap">
                <div class="sc-co-row">
                  <span class="sc-co">{html.escape(r['company_name'])}</span>
                  <span class="sec-pill">{html.escape(sector)}</span>
                </div>
                <div class="sc-sub">{html.escape(compact_subtitle(r['subtitle']))}</div>
              </div>
            </div>
            <div class="sc-list-zones mono">{list_zones_txt}</div>
            <div class="sc-price-box">
              <div class="sc-cur-row">
                <span class="sc-cur mono">{price_str}</span>
                <span class="sc-chg mono"></span>
              </div>
              <div class="sc-badges-row">
                <span class="badge tone-{badge_tone}">{html.escape(badge_label)}</span>
                <span class="sc-tech-pill" style="display:none"></span>
              </div>
            </div>
          </div>
          <div class="sc-visuals">
            {vz_bar}
            {stress_chip}
          </div>
          <div class="sc-foot">
            <span class="sc-date" title="資料基準：{html.escape(r.get('report_date',''))}">報告日期：{html.escape(short_report_date(r.get('report_date','')))}</span>
            <span class="sc-open">開啟儀表板 →</span>
          </div>
        </a>
        """

    sector_btns_html = f'<button class="s-btn active" onclick="setSector(\'ALL\', this)">全部族群 ({total_stocks})</button>'
    for sec in SECTOR_ORDER:
        cnt = sector_counts.get(sec, 0)
        if cnt > 0:
            sector_btns_html += f'\n    <button class="s-btn" onclick="setSector(\'{html.escape(sec)}\', this)">{html.escape(sec)} ({cnt})</button>'

    weekly_badge_text = ""
    try:
        from build_weekly_patrol import get_weekly_patrol_badge
        weekly_badge_text = get_weekly_patrol_badge()
    except Exception:
        weekly_badge_text = ""
    weekly_badge_html = f' <span class="pt-badge">{html.escape(weekly_badge_text)}</span>' if weekly_badge_text else ""

    index_html = f"""<!DOCTYPE html>
<html lang="zh-Hant" data-theme="dark">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<meta name="color-scheme" content="dark light" />
<meta name="darkreader-lock" />
<title>美股快速看懂｜投資研究儀表板總覽大廳</title>
<style>
  :root, [data-theme="dark"] {{
    --bg: #0b0f17;
    --bg-elev: #111827;
    --card: #151d2e;
    --card-2: #1b2538;
    --border: rgba(148, 163, 184, 0.14);
    --border-strong: rgba(148, 163, 184, 0.28);
    --text: #e2e8f0;
    --text-bright: #f8fafc;
    --text-muted: #94a3b8;
    --accent: #38bdf8;
    --accent-bg: rgba(56, 189, 248, 0.10);
    --green: #10b981;
    --green-bg: rgba(16, 185, 129, 0.10);
    --red: #f43f5e;
    --red-bg: rgba(244, 63, 94, 0.10);
    --amber: #f59e0b;
    --amber-bg: rgba(245, 158, 11, 0.10);
    --shadow: 0 8px 24px rgba(0,0,0,0.28);
  }}
  [data-theme="light"] {{
    --bg: #f3f5f8;
    --bg-elev: #ffffff;
    --card: #ffffff;
    --card-2: #f8fafc;
    --border: #e2e8f0;
    --border-strong: #cbd5e1;
    --text: #1e293b;
    --text-bright: #0f172a;
    --text-muted: #64748b;
    --accent: #0284c7;
    --accent-bg: #f0f9ff;
    --green: #059669;
    --green-bg: #ecfdf5;
    --red: #e11d48;
    --red-bg: #fff1f2;
    --amber: #d97706;
    --amber-bg: #fffbeb;
    --shadow: 0 2px 10px rgba(15,23,42,0.06);
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: "Microsoft JhengHei", "PingFang TC", "Noto Sans TC", system-ui, sans-serif;
    line-height: 1.6;
  }}
  .mono {{ font-family: "JetBrains Mono", "Cascadia Code", "Consolas", monospace; font-variant-numeric: tabular-nums; }}
  .topbar {{ background: var(--bg-elev); border-bottom: 1px solid var(--border); padding: 18px 24px; }}
  .topbar-inner {{ max-width: 1200px; margin: 0 auto; display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap; }}
  .portal-title {{ font-size: 21px; font-weight: 800; color: var(--text-bright); display: flex; align-items: center; gap: 10px; }}
  .portal-sub {{ font-size: 13px; color: var(--text-muted); margin-top: 2px; }}
  .controls {{ display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }}
  .search-box {{ background: var(--card-2); border: 1px solid var(--border-strong); color: var(--text); padding: 8px 14px; border-radius: 9px; font-size: 14px; width: 250px; outline: none; }}
  .search-box:focus {{ border-color: var(--accent); }}
  .ctrl-btn {{ background: var(--card-2); border: 1px solid var(--border); color: var(--text); padding: 8px 13px; border-radius: 9px; font-size: 13px; font-weight: 600; cursor: pointer; font-family: inherit; }}

  .container {{ max-width: 1200px; margin: 26px auto 64px auto; padding: 0 24px; }}
  .stats-row {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; margin-bottom: 18px; }}
  @media (max-width: 700px) {{ .stats-row {{ grid-template-columns: 1fr; }} }}
  .stat-box {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px 20px; box-shadow: var(--shadow); }}
  .stat-k {{ font-size: 12.5px; color: var(--text-muted); font-weight: 600; }}
  .stat-v {{ font-size: 24px; font-weight: 800; color: var(--text-bright); margin-top: 2px; }}

  .toolbar-row {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 10px; }}
  .filter-bar {{ display: flex; gap: 8px; flex-wrap: wrap; }}
  .sector-bar {{ display: flex; gap: 7px; flex-wrap: wrap; margin-bottom: 16px; padding-bottom: 12px; border-bottom: 1px solid var(--border); }}
  .f-btn {{ background: var(--card); border: 1px solid var(--border); color: var(--text-muted); padding: 6px 13px; border-radius: 999px; font-size: 13px; font-weight: 600; cursor: pointer; font-family: inherit; transition: all 0.12s; }}
  .f-btn.active, .f-btn:hover {{ border-color: var(--accent); color: var(--accent); background: var(--accent-bg); }}
  .s-btn {{ background: var(--card-2); border: 1px solid var(--border); color: var(--text-muted); padding: 4px 11px; border-radius: 8px; font-size: 12.5px; font-weight: 600; cursor: pointer; font-family: inherit; transition: all 0.12s; }}
  .s-btn.active, .s-btn:hover {{ border-color: #a78bfa; color: #c4b5fd; background: rgba(167, 139, 250, 0.14); }}
  [data-theme="light"] .s-btn.active, [data-theme="light"] .s-btn:hover {{ color: #6d28d9; border-color: #8b5cf6; background: #f5f3ff; }}
  .right-tools {{ display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }}
  .sort-select {{ background: var(--card); border: 1px solid var(--border-strong); color: var(--text); padding: 6px 10px; border-radius: 8px; font-size: 13px; font-weight: 600; font-family: inherit; cursor: pointer; outline: none; }}
  .view-toggle {{ display: inline-flex; background: var(--card); border: 1px solid var(--border-strong); border-radius: 8px; overflow: hidden; }}
  .v-btn {{ background: transparent; border: none; color: var(--text-muted); padding: 6px 11px; font-size: 12.5px; font-weight: 700; cursor: pointer; font-family: inherit; transition: color 0.12s, background 0.12s; }}
  .v-btn:hover {{ color: var(--text-bright); }}
  .v-btn.active {{ background: var(--accent-bg); color: var(--accent); }}
  .result-meta {{ font-size: 12.5px; color: var(--text-muted); margin-bottom: 12px; display: flex; justify-content: space-between; align-items: center; }}

  .cards-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(min(350px, 100%), 1fr)); gap: 18px; }}
  .cards-grid.list-view {{ display: flex; flex-direction: column; gap: 8px; }}
  .stock-card {{
    display: flex;
    flex-direction: column;
    gap: 14px;
    text-decoration: none;
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 20px 22px;
    color: inherit;
    box-shadow: var(--shadow);
    transition: transform 0.15s, border-color 0.15s;
  }}
  .stock-card:hover {{ transform: translateY(-3px); border-color: var(--accent); }}
  .sc-visuals {{ display: flex; flex-direction: column; gap: 12px; }}
  .sc-list-zones {{ display: none; }}
  .sc-co-row {{ display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }}
  .sec-pill {{ font-size: 11px; font-weight: 700; color: var(--text-muted); background: var(--card-2); border: 1px solid var(--border); padding: 1px 7px; border-radius: 6px; white-space: nowrap; }}
  .sc-cur-row {{ display: flex; align-items: baseline; justify-content: flex-end; gap: 6px; }}
  .sc-badges-row {{ display: contents; }}
  .sc-chg {{ font-size: 12px; font-weight: 700; }}
  .sc-chg.up {{ color: var(--green); }}
  .sc-chg.dn {{ color: var(--red); }}

  /* 精簡列表模式 */
  .cards-grid.list-view .stock-card {{
    padding: 11px 16px;
    border-radius: 10px;
    gap: 0;
  }}
  .cards-grid.list-view .stock-card:hover {{ transform: translateY(-1px); }}
  .cards-grid.list-view .sc-visuals,
  .cards-grid.list-view .sc-foot {{ display: none; }}
  .cards-grid.list-view .sc-top {{
    display: grid;
    grid-template-columns: minmax(240px, 1.5fr) minmax(240px, 1.2fr) minmax(195px, 0.9fr);
    align-items: center;
    gap: 14px;
  }}
  .cards-grid.list-view .sc-id {{ min-width: 0; }}
  .cards-grid.list-view .sc-title-wrap {{ min-width: 0; }}
  .cards-grid.list-view .sc-co {{ font-size: 14.5px; }}
  .cards-grid.list-view .sc-sub {{ font-size: 12px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 340px; }}
  .cards-grid.list-view .ticker-pill {{ padding: 4px 10px; font-size: 13.5px; min-width: 66px; text-align: center; }}
  .cards-grid.list-view .sc-list-zones {{
    display: flex;
    gap: 10px;
    flex-wrap: wrap;
    font-size: 12px;
    font-weight: 600;
  }}
  .cards-grid.list-view .sc-price-box {{
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 10px;
    flex-wrap: wrap;
  }}
  .cards-grid.list-view .sc-cur {{ font-size: 16px; }}
  .cards-grid.list-view .badge {{ margin-top: 0; }}
  .cards-grid.list-view .stock-card.alert-entry {{ border-left: 4px solid var(--green); }}
  .cards-grid.list-view .stock-card.alert-sell {{ border-left: 4px solid var(--red); }}
  .cards-grid.list-view .stock-card.alert-panic {{ border-left: 4px solid #a855f7; }}
  @media (max-width: 900px) {{
    .cards-grid.list-view .sc-top {{ grid-template-columns: 1fr; gap: 8px; }}
    .cards-grid.list-view .sc-price-box {{ justify-content: flex-start; }}
  }}
  @keyframes pulsePurple {{
    0%, 100% {{
      border-color: #a855f7;
      box-shadow: 0 0 0 1px rgba(192, 132, 252, 0.55), 0 0 24px rgba(168, 85, 247, 0.38);
    }}
    50% {{
      border-color: #e9d5ff;
      box-shadow: 0 0 0 2px rgba(216, 180, 254, 0.95), 0 0 42px rgba(168, 85, 247, 0.72);
    }}
  }}
  @keyframes shimmerSweep {{
    0% {{ transform: translateX(-140%) skewX(-22deg); }}
    55%, 100% {{ transform: translateX(240%) skewX(-22deg); }}
  }}
  .stock-card.alert-panic {{
    position: relative;
    overflow: hidden;
    border-width: 1.5px;
    border-color: #c084fc;
    background: linear-gradient(160deg, rgba(168, 85, 247, 0.24), var(--card) 62%);
    animation: pulsePurple 1.9s ease-in-out infinite;
  }}
  .stock-card.alert-panic::after {{
    content: "";
    position: absolute;
    inset: 0;
    width: 55%;
    background: linear-gradient(90deg, transparent, rgba(233, 213, 255, 0.22), transparent);
    pointer-events: none;
    animation: shimmerSweep 2.8s ease-in-out infinite;
  }}
  .stock-card.alert-panic .badge.tone-purple {{
    background: rgba(168, 85, 247, 0.30);
    color: #f3e8ff;
    border-color: #d8b4fe;
    box-shadow: 0 0 12px rgba(192, 132, 252, 0.65);
  }}
  .stock-card.alert-entry {{
    border-color: rgba(16, 185, 129, 0.65);
    background: linear-gradient(180deg, rgba(16, 185, 129, 0.08), var(--card) 55%);
    box-shadow: 0 0 18px rgba(16, 185, 129, 0.14);
  }}
  .stock-card.alert-sell {{
    border-color: rgba(244, 63, 94, 0.65);
    background: linear-gradient(180deg, rgba(244, 63, 94, 0.08), var(--card) 55%);
    box-shadow: 0 0 18px rgba(244, 63, 94, 0.14);
  }}
  .alert-banner {{
    display: none;
    align-items: center;
    flex-wrap: wrap;
    gap: 10px 16px;
    background: var(--card);
    border: 1px solid var(--border-strong);
    border-left: 4px solid var(--green);
    border-radius: 12px;
    padding: 12px 18px;
    margin-bottom: 16px;
    font-size: 13.5px;
    box-shadow: var(--shadow);
  }}
  .alert-banner.has-panic {{ border-left-color: #a78bfa; }}
  .ab-group {{ display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }}
  .ab-title {{ font-weight: 700; color: var(--text-bright); }}
  .ab-chip {{
    text-decoration: none;
    font-weight: 700;
    padding: 2px 9px;
    border-radius: 6px;
    font-size: 12.5px;
    transition: opacity 0.15s;
  }}
  .ab-chip:hover {{ opacity: 0.8; }}
  .ab-chip.panic {{ background: rgba(167, 139, 250, 0.20); color: #c4b5fd; border: 1px solid rgba(167, 139, 250, 0.5); }}
  .ab-chip.entry {{ background: var(--green-bg); color: var(--green); border: 1px solid rgba(16, 185, 129, 0.45); }}
  .ab-chip.near {{ background: var(--amber-bg); color: var(--amber); border: 1px solid rgba(245, 158, 11, 0.45); }}
  .ab-chip.sell {{ background: var(--red-bg); color: var(--red); border: 1px solid rgba(244, 63, 94, 0.45); }}
  .ab-more-btn {{
    background: var(--card-2);
    border: 1px solid var(--border-strong);
    color: var(--accent);
    font-weight: 700;
    padding: 2px 10px;
    border-radius: 6px;
    font-size: 12px;
    cursor: pointer;
    font-family: inherit;
  }}
  .ab-group.ab-collapsed .ab-extra {{ display: none; }}
  .portal-tabs-wrap {{ position: relative; }}
  .portal-tabs-wrap::after {{
    content: "";
    position: absolute;
    top: 0;
    right: 0;
    bottom: 10px;
    width: 30px;
    pointer-events: none;
    background: linear-gradient(90deg, transparent, var(--bg));
    opacity: 0;
  }}
  .sc-top {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }}
  .sc-id {{ display: flex; align-items: flex-start; gap: 11px; min-width: 0; flex: 1; }}
  .sc-left-col {{ display: flex; flex-direction: column; align-items: center; gap: 6px; flex-shrink: 0; }}
  .cards-grid.list-view .sc-left-col {{ flex-direction: row; gap: 8px; }}
  .sc-title-wrap {{ min-width: 0; flex: 1; }}
  .ticker-pill {{ background: linear-gradient(135deg, #0ea5e9, #2563eb); color: #fff; font-weight: 800; padding: 6px 11px; border-radius: 8px; font-size: 14.5px; letter-spacing: 0.6px; flex-shrink: 0; text-align: center; min-width: 62px; }}
  .sc-co {{ font-size: 15.5px; font-weight: 700; color: var(--text-bright); line-height: 1.3; }}
  .sc-sub {{ font-size: 12.5px; color: var(--text-muted); margin-top: 4px; line-height: 1.45; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }}
  .sc-price-box {{ text-align: right; flex-shrink: 0; display: flex; flex-direction: column; align-items: flex-end; gap: 5px; }}
  .sc-cur {{ font-size: 19px; font-weight: 800; color: var(--text-bright); }}

  .badge {{ display: inline-flex; padding: 2px 9px; border-radius: 999px; font-size: 11.5px; font-weight: 700; margin-top: 3px; white-space: nowrap; }}
  .badge.tone-amber {{ background: var(--amber-bg); color: var(--amber); border: 1px solid rgba(245,158,11,0.35); }}
  .badge.tone-green {{ background: var(--green-bg); color: var(--green); border: 1px solid rgba(16,185,129,0.35); }}
  .badge.tone-red {{ background: var(--red-bg); color: var(--red); border: 1px solid rgba(244,63,94,0.35); }}
  .badge.tone-blue {{ background: var(--accent-bg); color: var(--accent); border: 1px solid rgba(56,189,248,0.35); }}
  .badge.tone-purple {{ background: rgba(167,139,250,0.14); color: #a78bfa; border: 1px solid rgba(167,139,250,0.38); }}
  .badge.tone-muted {{ background: var(--card-2); color: var(--text-muted); border: 1px solid var(--border-strong); }}

  .mini-ruler {{ position: relative; padding: 6px 0; }}
  .mini-bar {{ display: flex; height: 8px; border-radius: 999px; overflow: hidden; }}
  .mb-cheap {{ background: #10b981; }}
  .mb-fair {{ background: #3b82f6; }}
  .mb-hot {{ background: #f43f5e; }}
  .mb-tail {{ background: rgba(124, 58, 237, 0.28); }}
  .mb-panic {{ background: #8b5cf6; }}
  .mb-right {{ background: #f59e0b; }}
  .mb-gap {{ background: rgba(148, 163, 184, 0.22); }}
  @keyframes miniDotRing {{
    0% {{ transform: scale(1); opacity: 0.78; }}
    70%, 100% {{ transform: scale(2.35); opacity: 0; }}
  }}
  @keyframes miniDotGlow {{
    0%, 100% {{ box-shadow: 0 0 0 0 var(--dot-glow, rgba(248, 250, 252, 0.72)); }}
    50% {{ box-shadow: 0 0 10px 2px var(--dot-glow, rgba(248, 250, 252, 0.72)); }}
  }}
  .mini-dot {{ position: absolute; top: 2px; width: 16px; height: 16px; border-radius: 50%; background: var(--text-bright); border: 3px solid var(--bg); transform: translateX(-50%); z-index: 2; --dot-glow: rgba(248, 250, 252, 0.72); animation: miniDotGlow 2.4s ease-in-out infinite; }}
  .mini-dot::after {{ content: ""; position: absolute; inset: -3px; border-radius: 50%; background: var(--dot-glow, rgba(248, 250, 252, 0.72)); pointer-events: none; z-index: -1; animation: miniDotRing 2.4s cubic-bezier(0.22, 0.61, 0.36, 1) infinite; }}
  [data-theme="light"] .mini-dot {{ --dot-glow: rgba(15, 23, 42, 0.38); }}
  @media (prefers-reduced-motion: reduce) {{ .mini-dot, .mini-dot::after {{ animation: none; }} }}
  .mini-labels {{ display: flex; justify-content: space-between; font-size: 11.5px; color: var(--text-muted); margin-top: -6px; }}

  .stress-tag {{ background: var(--red-bg); border: 1px solid rgba(244,63,94,0.28); color: var(--text-bright); font-size: 12.5px; font-weight: 600; padding: 6px 11px; border-radius: 8px; }}
  .sc-foot {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; font-size: 12px; color: var(--text-muted); padding-top: 10px; border-top: 1px solid var(--border); }}
  .sc-date {{ overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .sc-open {{ color: var(--accent); font-weight: 700; flex-shrink: 0; white-space: nowrap; }}

  .portal-tabs {{ display: flex; gap: 7px; margin-bottom: 18px; border-bottom: 1px solid var(--border); padding-bottom: 10px; flex-wrap: wrap; }}
  .portal-tab {{ background: var(--card); color: var(--text-muted); border: 1px solid var(--border); padding: 8px 13px; border-radius: 10px; font-size: 13.5px; font-weight: 700; cursor: pointer; display: inline-flex; align-items: center; gap: 6px; transition: all 0.15s; white-space: nowrap; }}
  .portal-tab:hover {{ color: var(--text-bright); border-color: var(--border-strong); }}
  .portal-tab.active {{ background: var(--accent-bg); color: var(--accent); border-color: rgba(56,189,248,0.45); }}
  .pt-badge {{ font-size: 11.5px; padding: 1px 7px; border-radius: 999px; background: var(--card-2); color: var(--text-muted); font-variant-numeric: tabular-nums; }}
  .portal-tab.active .pt-badge {{ background: rgba(56,189,248,0.18); color: var(--accent); }}

  .radar-controls {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 12px; }}
  .radar-subfilters {{ display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-bottom: 14px; }}
  .radar-list {{ display: flex; flex-direction: column; gap: 12px; }}
  .radar-card {{ background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 16px 20px; box-shadow: var(--shadow); }}
  .radar-card.is-digest {{ opacity: 0.88; border-style: dashed; }}
  .radar-top {{ display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; font-size: 12px; }}
  .r-tk {{ display: inline-flex; align-items: center; gap: 5px; background: linear-gradient(135deg, #0ea5e9, #2563eb); color: #fff; font-weight: 800; padding: 2px 9px; border-radius: 6px; font-size: 12.5px; text-decoration: none; letter-spacing: 0.4px; }}
  .r-tk.no-report {{ background: var(--card-2); color: var(--text-bright); border: 1px solid var(--border-strong); }}
  .r-tk-tag {{ font-size: 10.5px; font-weight: 700; opacity: 0.92; }}
  .r-chip {{ display: inline-flex; align-items: center; padding: 2px 8px; border-radius: 999px; font-weight: 700; font-size: 11.5px; }}
  .r-chip.kind-news {{ background: var(--accent-bg); color: var(--accent); border: 1px solid rgba(56,189,248,0.3); }}
  .r-chip.kind-sec {{ background: rgba(167,139,250,0.14); color: #a78bfa; border: 1px solid rgba(167,139,250,0.32); }}
  .r-chip.dir-bull {{ background: var(--green-bg); color: var(--green); border: 1px solid rgba(16,185,129,0.3); }}
  .r-chip.dir-bear {{ background: var(--red-bg); color: var(--red); border: 1px solid rgba(244,63,94,0.3); }}
  .r-chip.dir-watch {{ background: var(--amber-bg); color: var(--amber); border: 1px solid rgba(245,158,11,0.3); }}
  .r-chip.dir-neu {{ background: var(--card-2); color: var(--text-muted); border: 1px solid var(--border-strong); }}
  .r-tag {{ color: var(--text-muted); font-size: 12px; }}
  .r-time {{ margin-left: auto; color: var(--text-muted); font-size: 12px; font-variant-numeric: tabular-nums; }}
  .radar-title {{ font-size: 15.5px; font-weight: 700; color: var(--text-bright); line-height: 1.45; margin-bottom: 4px; }}
  .radar-en {{ font-size: 12.5px; color: var(--text-muted); line-height: 1.45; margin-bottom: 6px; }}
  .radar-summary {{ font-size: 13.5px; color: var(--text); line-height: 1.7; background: var(--card-2); border: 1px solid var(--border); border-radius: 9px; padding: 10px 13px; margin-top: 8px; white-space: pre-wrap; }}
  .radar-foot {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-top: 10px; font-size: 12px; color: var(--text-muted); }}
  .radar-link {{ color: var(--accent); text-decoration: none; font-weight: 700; }}
  .radar-link:hover {{ text-decoration: underline; }}

  @keyframes radarPulse {{
    0% {{ box-shadow: 0 0 0 0 rgba(192,132,252,0.9), 0 0 12px rgba(168,85,247,0.65); }}
    70% {{ box-shadow: 0 0 0 8px rgba(192,132,252,0), 0 0 16px rgba(168,85,247,0.4); }}
    100% {{ box-shadow: 0 0 0 0 rgba(192,132,252,0), 0 0 12px rgba(168,85,247,0.65); }}
  }}
  @keyframes radarPulseHot {{
    0% {{ box-shadow: 0 0 0 0 rgba(251,191,36,0.95), 0 0 12px rgba(245,158,11,0.7); }}
    70% {{ box-shadow: 0 0 0 9px rgba(251,191,36,0), 0 0 16px rgba(245,158,11,0.45); }}
    100% {{ box-shadow: 0 0 0 0 rgba(251,191,36,0), 0 0 12px rgba(245,158,11,0.7); }}
  }}
  .radar-lamp {{ display: inline-flex; align-items: center; justify-content: center; gap: 5px; padding: 3px 8px; min-width: 62px; border-radius: 7px; font-size: 11.5px; font-weight: 800; cursor: pointer; background: linear-gradient(135deg, #7c3aed, #a855f7); color: #ffffff; border: 1.5px solid #e9d5ff; animation: radarPulse 2.4s infinite; transition: transform 0.12s, filter 0.12s; white-space: nowrap; }}
  .radar-lamp:hover {{ transform: scale(1.07); filter: brightness(1.12); }}
  .radar-lamp .rl-dot {{ width: 7px; height: 7px; border-radius: 50%; background: #ffffff; display: inline-block; flex-shrink: 0; box-shadow: 0 0 4px rgba(255,255,255,0.85); }}
  .radar-lamp.is-hot {{ background: linear-gradient(135deg, #f59e0b, #fbbf24); color: #111827; border: 1.5px solid #fde68a; animation: radarPulseHot 1.6s infinite; }}
  .radar-lamp.is-hot:hover {{ transform: scale(1.08); filter: brightness(1.08); }}
  .radar-lamp.is-hot .rl-dot {{ background: #dc2626; animation: none; box-shadow: 0 0 4px rgba(220,38,38,0.8); }}
  #radarLampTip {{ position: fixed; z-index: 9999; pointer-events: auto; display: none; width: min(540px, calc(100vw - 24px)); max-height: min(74vh, 580px); overflow-y: auto; background: rgba(15, 23, 42, 0.98); color: #e2e8f0; border: 1px solid rgba(251, 191, 36, 0.58); border-radius: 12px; padding: 12px 14px; box-shadow: 0 16px 40px rgba(0, 0, 0, 0.62), 0 0 0 1px rgba(255,255,255,0.06) inset; backdrop-filter: blur(12px); font-size: 12.5px; line-height: 1.5; }}
  #radarLampTip.is-7d {{ border-color: rgba(168, 85, 247, 0.55); }}
  #radarLampTip .rlt-head {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; padding-bottom: 8px; margin-bottom: 9px; border-bottom: 1px solid rgba(148, 163, 184, 0.24); font-size: 12.5px; font-weight: 700; color: #fde68a; }}
  #radarLampTip.is-7d .rlt-head {{ color: #d8b4fe; }}
  #radarLampTip .rlt-sub {{ font-weight: 500; color: #94a3b8; font-size: 11.5px; }}
  #radarLampTip .rlt-list {{ display: flex; flex-direction: column; gap: 10px; }}
  #radarLampTip .rlt-item {{ display: flex; flex-direction: column; gap: 5px; padding-bottom: 9px; border-bottom: 1px solid rgba(148, 163, 184, 0.14); }}
  #radarLampTip .rlt-item:last-child {{ padding-bottom: 0; border-bottom: none; }}
  #radarLampTip .rlt-row {{ display: flex; align-items: flex-start; gap: 6px; }}
  #radarLampTip .rlt-tag {{ flex-shrink: 0; font-size: 10.5px; font-weight: 800; padding: 1px 6px; border-radius: 5px; margin-top: 1px; letter-spacing: 0.02em; }}
  #radarLampTip .rlt-tag.news {{ background: rgba(56, 189, 248, 0.18); color: #7dd3fc; border: 1px solid rgba(56, 189, 248, 0.4); }}
  #radarLampTip .rlt-tag.sec {{ background: rgba(251, 146, 60, 0.18); color: #fdba74; border: 1px solid rgba(251, 146, 60, 0.4); }}
  #radarLampTip .rlt-dir {{ flex-shrink: 0; font-size: 10.5px; font-weight: 700; padding: 1px 6px; border-radius: 5px; margin-top: 1px; }}
  #radarLampTip .rlt-dir.bull {{ background: rgba(34, 197, 94, 0.18); color: #86efac; border: 1px solid rgba(34, 197, 94, 0.4); }}
  #radarLampTip .rlt-dir.bear {{ background: rgba(239, 68, 68, 0.18); color: #fca5a5; border: 1px solid rgba(239, 68, 68, 0.4); }}
  #radarLampTip .rlt-dir.watch {{ background: rgba(250, 204, 21, 0.16); color: #fde047; border: 1px solid rgba(250, 204, 21, 0.36); }}
  #radarLampTip .rlt-dir.neu {{ background: rgba(148, 163, 184, 0.16); color: #cbd5e1; border: 1px solid rgba(148, 163, 184, 0.35); }}
  #radarLampTip .rlt-text {{ flex: 1; min-width: 0; color: #f8fafc; font-weight: 600; word-break: break-word; }}
  #radarLampTip .rlt-time {{ color: #94a3b8; font-size: 11px; font-weight: 400; margin-left: 6px; white-space: nowrap; }}
  #radarLampTip .rlt-src {{ color: #60a5fa; font-size: 11px; font-weight: 600; margin-left: 6px; text-decoration: none; white-space: nowrap; }}
  #radarLampTip .rlt-src:hover {{ text-decoration: underline; }}
  #radarLampTip .rlt-summary {{ font-size: 12px; line-height: 1.52; color: #cbd5e1; background: rgba(30, 41, 59, 0.65); border-left: 2.5px solid rgba(148, 163, 184, 0.38); border-radius: 6px; padding: 6px 9px; white-space: pre-line; word-break: break-word; }}
  #radarLampTip .rlt-summary.sec {{ border-left-color: rgba(251, 146, 60, 0.72); }}
  #radarLampTip .rlt-summary.news {{ border-left-color: rgba(56, 189, 248, 0.62); }}
  #radarLampTip .rlt-summary strong {{ color: #f8fafc; }}
  #radarLampTip .rlt-more {{ margin-top: 7px; font-size: 11.5px; color: #94a3b8; }}
  #radarLampTip .rlt-foot {{ margin-top: 9px; padding-top: 7px; border-top: 1px dashed rgba(148, 163, 184, 0.24); font-size: 11.5px; color: #94a3b8; display: flex; justify-content: flex-end; }}
  #radarLampTip .rlt-foot a {{ color: #93c5fd; text-decoration: none; font-weight: 600; }}
  #radarLampTip .rlt-foot a:hover {{ text-decoration: underline; }}
  [data-theme="light"] #radarLampTip {{ background: rgba(255, 255, 255, 0.99); color: #0f172a; border-color: rgba(217, 119, 6, 0.55); box-shadow: 0 14px 34px rgba(15, 23, 42, 0.18); }}
  [data-theme="light"] #radarLampTip.is-7d {{ border-color: rgba(124, 58, 237, 0.45); }}
  [data-theme="light"] #radarLampTip .rlt-head {{ color: #b45309; border-bottom-color: rgba(148, 163, 184, 0.28); }}
  [data-theme="light"] #radarLampTip.is-7d .rlt-head {{ color: #6d28d9; }}
  [data-theme="light"] #radarLampTip .rlt-text {{ color: #0f172a; }}
  [data-theme="light"] #radarLampTip .rlt-sub, [data-theme="light"] #radarLampTip .rlt-time, [data-theme="light"] #radarLampTip .rlt-more, [data-theme="light"] #radarLampTip .rlt-foot {{ color: #64748b; }}
  [data-theme="light"] #radarLampTip .rlt-tag.news {{ background: #e0f2fe; color: #0369a1; border-color: #7dd3fc; }}
  [data-theme="light"] #radarLampTip .rlt-tag.sec {{ background: #ffedd5; color: #c2410c; border-color: #fdba74; }}
  [data-theme="light"] #radarLampTip .rlt-dir.bull {{ background: #dcfce7; color: #15803d; border-color: #86efac; }}
  [data-theme="light"] #radarLampTip .rlt-dir.bear {{ background: #fee2e2; color: #b91c1c; border-color: #fca5a5; }}
  [data-theme="light"] #radarLampTip .rlt-dir.watch {{ background: #fef9c3; color: #a16207; border-color: #fde047; }}
  [data-theme="light"] #radarLampTip .rlt-dir.neu {{ background: #f1f5f9; color: #475569; border-color: #cbd5e1; }}
  [data-theme="light"] #radarLampTip .rlt-summary {{ background: #f8fafc; color: #334155; }}
  [data-theme="light"] #radarLampTip .rlt-summary strong {{ color: #0f172a; }}
  [data-theme="light"] #radarLampTip .rlt-src, [data-theme="light"] #radarLampTip .rlt-foot a {{ color: #2563eb; }}
  @keyframes radar24Pulse {{
    0% {{ box-shadow: 0 0 0 0 rgba(251,191,36,0.85), 0 0 12px rgba(245,158,11,0.55); }}
    70% {{ box-shadow: 0 0 0 7px rgba(251,191,36,0), 0 0 16px rgba(245,158,11,0.35); }}
    100% {{ box-shadow: 0 0 0 0 rgba(251,191,36,0), 0 0 12px rgba(245,158,11,0.55); }}
  }}
  .radar-pill-group {{ display: inline-flex; align-items: stretch; border-radius: 999px; padding: 2px; background: rgba(15,23,42,0.65); border: 1px solid rgba(168,85,247,0.38); gap: 2px; }}
  [data-theme="light"] .radar-pill-group {{ background: rgba(241,245,249,0.9); border-color: rgba(139,92,246,0.35); }}
  .radar-pill-group .rpg-btn {{ padding: 5px 12px; font-size: 13px; border-width: 1px; }}
  .radar-pill-group .rpg-24h {{ border-radius: 999px 6px 6px 999px; background: rgba(148,163,184,0.08); border-color: transparent; color: var(--text-muted); font-weight: 700; }}
  .radar-pill-group .rpg-24h:hover {{ background: rgba(245,158,11,0.22); border-color: rgba(251,191,36,0.70); color: #fef3c7; }}
  .radar-pill-group .rpg-24h.has-hot {{ background: rgba(245,158,11,0.28); border-color: #fbbf24; color: #fef3c7; font-weight: 800; animation: radar24Pulse 1.9s infinite; }}
  .radar-pill-group .rpg-24h.has-hot:hover {{ background: rgba(245,158,11,0.44); border-color: #fde68a; color: #ffffff; }}
  .radar-pill-group .rpg-24h.active {{ background: linear-gradient(135deg, #f59e0b, #fbbf24); border-color: #fde68a; color: #111827; font-weight: 800; box-shadow: 0 0 14px rgba(251,191,36,0.75); animation: none; }}
  [data-theme="light"] .radar-pill-group .rpg-24h {{ color: #64748b; background: transparent; }}
  [data-theme="light"] .radar-pill-group .rpg-24h.has-hot {{ background: #fef3c7; border-color: #f59e0b; color: #92400e; }}
  [data-theme="light"] .radar-pill-group .rpg-24h.has-hot:hover {{ background: #fde68a; border-color: #d97706; color: #78350f; }}
  [data-theme="light"] .radar-pill-group .rpg-24h.active {{ background: linear-gradient(135deg, #f59e0b, #fbbf24); border-color: #d97706; color: #111827; }}
  .radar-pill-group .rpg-7d {{ border-radius: 6px 999px 999px 6px; }}
  #radarFilterBtn {{ background: rgba(139,92,246,0.22); border-color: rgba(168,85,247,0.75); color: #f3e8ff; font-weight: 800; box-shadow: 0 0 8px rgba(168,85,247,0.28); }}
  #radarFilterBtn:hover {{ background: rgba(139,92,246,0.35); border-color: #d8b4fe; color: #ffffff; }}
  #radarFilterBtn.active {{ background: linear-gradient(135deg, #7c3aed, #a855f7); border-color: #e9d5ff; color: #ffffff; box-shadow: 0 0 14px rgba(168,85,247,0.68); }}
  [data-theme="light"] #radarFilterBtn {{ background: #f3e8ff; border-color: #a855f7; color: #6b21a8; box-shadow: none; }}
  [data-theme="light"] #radarFilterBtn:hover {{ background: #e9d5ff; color: #581c87; }}
  [data-theme="light"] #radarFilterBtn.active {{ background: linear-gradient(135deg, #7c3aed, #a855f7); border-color: #6b21a8; color: #ffffff; }}
  #favFilterBtn {{ background: rgba(236,72,153,0.20); border-color: #f472b6; color: #fce7f3; font-weight: 800; box-shadow: 0 0 10px rgba(236,72,153,0.34); }}
  #favFilterBtn:hover {{ background: rgba(236,72,153,0.36); border-color: #f9a8d4; color: #ffffff; }}
  #favFilterBtn.active {{ background: linear-gradient(135deg, #db2777, #ec4899); border-color: #fbcfe8; color: #ffffff; box-shadow: 0 0 14px rgba(236,72,153,0.72); }}
  [data-theme="light"] #favFilterBtn {{ background: #fce7f3; border-color: #ec4899; color: #be185d; box-shadow: 0 0 8px rgba(236,72,153,0.22); }}
  [data-theme="light"] #favFilterBtn:hover {{ background: #fbcfe8; border-color: #db2777; color: #9d174d; }}
  [data-theme="light"] #favFilterBtn.active {{ background: linear-gradient(135deg, #db2777, #ec4899); border-color: #9d174d; color: #ffffff; }}
  .fav-star-btn {{ display: inline-flex; align-items: center; justify-content: center; min-width: 44px; background: rgba(148,163,184,0.06); border: 1px solid var(--border); color: var(--text-muted); font-size: 16px; line-height: 1; padding: 3px 10px; border-radius: 7px; cursor: pointer; transition: transform 0.12s, color 0.15s, background 0.15s, border-color 0.15s; flex-shrink: 0; }}
  .fav-star-btn:hover {{ color: #f472b6; background: rgba(236,72,153,0.16); border-color: rgba(244,114,182,0.50); transform: scale(1.06); }}
  .fav-star-btn.is-fav {{ color: #f472b6; background: rgba(236,72,153,0.18); border-color: rgba(244,114,182,0.55); text-shadow: 0 0 8px rgba(236,72,153,0.58); }}
  [data-theme="light"] .fav-star-btn.is-fav {{ color: #db2777; background: #fce7f3; border-color: #ec4899; text-shadow: none; }}
  .cards-grid.list-view .fav-star-btn {{ order: -1; min-width: 30px; padding: 4px 6px; font-size: 15px; }}

  .dr-card {{ background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 20px 24px; box-shadow: var(--shadow); }}
  .dr-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; padding-bottom: 12px; margin-bottom: 14px; border-bottom: 1px solid var(--border); }}
  .dr-title {{ font-size: 19px; font-weight: 800; color: var(--text-bright); margin: 0 0 4px 0; }}
  .dr-meta {{ font-size: 12.5px; color: var(--text-muted); }}
  .dr-tickers {{ display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 14px; }}
  .dr-body {{ font-size: var(--dr-font, 14.5px); line-height: var(--dr-lh, 1.75); color: var(--text); }}
  .dr-body h1 {{ color: var(--text-bright); margin: 14px 0 8px 0; font-size: calc(var(--dr-font, 14.5px) + 3.5px); font-weight: 800; }}
  .dr-body h2, .dr-body h3 {{ color: var(--text-bright); margin: 16px 0 8px 0; font-size: calc(var(--dr-font, 14.5px) + 1.5px); border-bottom: 1px solid var(--border); padding-bottom: 5px; }}
  .dr-body hr {{ border: none; border-top: 1px solid var(--border); margin: 16px 0; }}
  .dr-body p {{ margin: 0 0 10px 0; }}
  .dr-body ul {{ margin: 0 0 12px 0; padding-left: 20px; }}
  .dr-body li {{ margin-bottom: 6px; }}
  .dr-body a {{ color: var(--accent); text-decoration: none; font-weight: 600; }}
  .dr-body a:hover {{ text-decoration: underline; }}
  .dr-head-right {{ display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }}
  .r-chip.slot-am {{ background: rgba(245,158,11,0.15); color: #fbbf24; border: 1px solid rgba(245,158,11,0.35); }}
  .r-chip.slot-pm {{ background: rgba(99,102,241,0.16); color: #a5b4fc; border: 1px solid rgba(99,102,241,0.35); }}
  [data-theme="light"] .r-chip.slot-am {{ color: #b45309; background: #fef3c7; border-color: #f59e0b; }}
  [data-theme="light"] .r-chip.slot-pm {{ color: #4338ca; background: #e0e7ff; border-color: #6366f1; }}
  .dr-doc-link {{ font-size: 12px; font-weight: 700; color: var(--text-muted); text-decoration: none; padding: 2px 9px; border-radius: 999px; border: 1px solid var(--border-strong); background: var(--card-2); transition: all 0.12s; }}
  .dr-doc-link:hover {{ color: var(--accent); border-color: var(--accent); }}
  .dg-analysis {{ background: rgba(56,189,248,0.08); border: 1px solid rgba(56,189,248,0.22); border-left: 3.5px solid var(--accent); border-radius: 9px; padding: 10px 14px; margin: 10px 0 10px 0; color: var(--text-bright); line-height: 1.72; }}
  [data-theme="light"] .dg-analysis {{ background: #f0f9ff; border-color: #bae6fd; border-left-color: #0284c7; color: #0f172a; }}
  .dg-analysis-tag {{ display: inline-block; font-weight: 800; color: var(--accent); margin-right: 6px; }}
  .dg-source {{ font-size: 12.5px; color: var(--text-muted); margin: 4px 0 14px 0; line-height: 1.55; }}
  .dg-source a {{ color: var(--text-muted); text-decoration: underline; text-underline-offset: 2px; font-weight: 500; }}
  .dg-source a:hover {{ color: var(--accent); }}
  .dg-footnote {{ font-size: 12.5px; color: var(--text-muted); background: var(--card-2); border: 1px solid var(--border); border-radius: 9px; padding: 10px 14px; margin-top: 14px; line-height: 1.65; }}

  .sc-tech-pill {{ font-size: 11.5px; font-weight: 800; padding: 2px 8px; border-radius: 999px; border: 1px solid var(--border); background: var(--card-2); color: var(--text-muted); white-space: nowrap; }}
  .sc-tech-pill.sig-BUY {{ background: var(--green-bg); color: var(--green); border-color: rgba(16,185,129,0.35); }}
  .sc-tech-pill.sig-REBOUND {{ background: var(--accent-bg); color: var(--accent); border-color: rgba(56,189,248,0.35); }}
  .sc-tech-pill.sig-WAIT {{ background: var(--amber-bg); color: var(--amber); border-color: rgba(245,158,11,0.35); }}
  .sc-tech-pill.sig-SELL {{ background: var(--red-bg); color: var(--red); border-color: rgba(244,63,94,0.35); }}

  .sig-rule-bar {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 10px 14px; font-size: 12.5px; color: var(--text-muted); margin-bottom: 14px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }}
  .sig-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(min(340px, 100%), 1fr)); gap: 16px; }}
  .sig-card {{ background: var(--card); border: 1px solid var(--border); border-left: 5px solid var(--amber); border-radius: 14px; padding: 16px 18px; box-shadow: var(--shadow); display: flex; flex-direction: column; gap: 10px; transition: transform 0.14s, border-color 0.14s; }}
  .sig-card:hover {{ transform: translateY(-2px); border-color: var(--accent); }}
  .sig-card.sig-BUY {{ border-left-color: var(--green); }}
  .sig-card.sig-REBOUND {{ border-left-color: var(--accent); }}
  .sig-card.sig-WAIT {{ border-left-color: var(--amber); }}
  .sig-card.sig-SELL {{ border-left-color: var(--red); }}
  .sig-top {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; }}
  .sig-id {{ display: flex; flex-direction: column; gap: 3px; min-width: 0; }}
  .sig-title-row {{ display: flex; align-items: baseline; gap: 7px; flex-wrap: wrap; }}
  .sig-tk {{ font-size: 18px; font-weight: 900; color: var(--text-bright); letter-spacing: 0.4px; }}
  .sig-name {{ font-size: 13px; color: var(--text-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 190px; }}
  .sig-sub-row {{ display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }}
  .sig-sec {{ font-size: 11.5px; color: var(--text-muted); }}
  .sig-val-pill {{ font-size: 11px; font-weight: 800; padding: 1px 7px; border-radius: 999px; border: 1px solid var(--border); }}
  .sig-val-pill.val-BUY {{ background: var(--green-bg); color: var(--green); border-color: rgba(16,185,129,0.35); }}
  .sig-val-pill.val-NEAR {{ background: var(--amber-bg); color: var(--amber); border-color: rgba(245,158,11,0.35); }}
  .sig-val-pill.val-WAIT {{ background: var(--accent-bg); color: var(--accent); border-color: rgba(56,189,248,0.3); }}
  .sig-val-pill.val-SELL {{ background: var(--red-bg); color: var(--red); border-color: rgba(244,63,94,0.35); }}
  .sig-badge {{ display: inline-flex; align-items: center; gap: 5px; padding: 4px 12px; border-radius: 999px; font-size: 12.5px; font-weight: 800; white-space: nowrap; flex-shrink: 0; }}
  .sig-badge.sig-BUY {{ background: var(--green-bg); color: var(--green); border: 1px solid rgba(16,185,129,0.35); }}
  .sig-badge.sig-REBOUND {{ background: var(--accent-bg); color: var(--accent); border: 1px solid rgba(56,189,248,0.35); }}
  .sig-badge.sig-WAIT {{ background: var(--amber-bg); color: var(--amber); border: 1px solid rgba(245,158,11,0.35); }}
  .sig-badge.sig-SELL {{ background: var(--red-bg); color: var(--red); border: 1px solid rgba(244,63,94,0.35); }}
  .sig-chase {{ font-size: 12px; font-weight: 700; color: var(--amber); background: var(--amber-bg); border: 1px solid rgba(245,158,11,0.35); border-radius: 8px; padding: 5px 9px; line-height: 1.4; }}
  .sig-change {{ font-size: 13px; font-weight: 800; display: inline-flex; align-items: center; gap: 6px; }}
  .sig-change.dir-UP {{ color: var(--green); }}
  .sig-change.dir-DOWN {{ color: var(--red); }}
  .sig-change.dir-NONE {{ color: var(--text-muted); font-weight: 600; font-size: 12px; }}
  .sig-metrics {{ display: flex; flex-wrap: wrap; gap: 14px; align-items: baseline; font-size: 13.5px; color: var(--text); }}
  .sig-metrics strong {{ color: var(--text-bright); font-size: 15px; }}
  .sig-3m {{ font-size: 13px; font-weight: 700; }}
  .sig-ind-row {{ display: flex; flex-wrap: wrap; gap: 6px; }}
  .sig-ind {{ font-size: 11.5px; font-weight: 700; padding: 3px 8px; border-radius: 7px; background: var(--card-2); border: 1px solid var(--border); color: var(--text); }}
  .sig-ind.tone-green {{ color: var(--green); background: var(--green-bg); border-color: rgba(16,185,129,0.28); }}
  .sig-ind.tone-red {{ color: var(--red); background: var(--red-bg); border-color: rgba(244,63,94,0.28); }}
  .sig-ind.tone-amber {{ color: var(--amber); background: var(--amber-bg); border-color: rgba(245,158,11,0.28); }}
  .sig-ind.tone-blue {{ color: var(--accent); background: var(--accent-bg); border-color: rgba(56,189,248,0.28); }}
  .sig-summary {{ font-size: 12.5px; color: var(--text); background: var(--card-2); border-radius: 8px; padding: 7px 10px; line-height: 1.5; }}
  .sig-foot {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; padding-top: 8px; border-top: 1px solid var(--border); font-size: 12px; color: var(--text-muted); }}
  .sig-links {{ display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }}
  .sig-link {{ color: var(--accent); text-decoration: none; font-weight: 700; }}
  .sig-link:hover {{ text-decoration: underline; }}
  .sig-chart-btn {{ background: var(--accent-bg); color: var(--accent); border: 1px solid rgba(56,189,248,0.38); border-radius: 7px; padding: 3px 9px; font-size: 12px; font-weight: 800; cursor: pointer; font-family: inherit; transition: filter 0.12s; }}
  .sig-chart-btn:hover {{ filter: brightness(1.15); }}

  .tv-modal-backdrop {{ position: fixed; inset: 0; background: rgba(2,6,23,0.78); backdrop-filter: blur(4px); z-index: 9999; display: none; align-items: center; justify-content: center; padding: 18px; }}
  .tv-modal-backdrop.open {{ display: flex; }}
  .tv-modal {{ width: min(1140px, 95vw); height: min(760px, 88vh); background: var(--bg-elev); border: 1px solid var(--border-strong); border-radius: 16px; box-shadow: 0 24px 60px rgba(0,0,0,0.55); display: flex; flex-direction: column; overflow: hidden; }}
  .tv-modal-head {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 12px 18px; border-bottom: 1px solid var(--border); background: var(--card); }}
  .tv-modal-title {{ font-size: 16px; font-weight: 800; color: var(--text-bright); display: flex; align-items: center; gap: 8px; }}
  .tv-modal-actions {{ display: flex; align-items: center; gap: 10px; }}
  .tv-modal-close {{ background: var(--card-2); color: var(--text-bright); border: 1px solid var(--border-strong); border-radius: 8px; padding: 5px 12px; font-size: 13px; font-weight: 700; cursor: pointer; font-family: inherit; }}
  .tv-modal-close:hover {{ border-color: var(--red); color: var(--red); }}
  .tv-modal-body {{ flex: 1; min-height: 0; background: var(--bg); }}

  .ev-stats {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 12px; margin-bottom: 16px; }}
  .ev-stat-box {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 12px 16px; box-shadow: var(--shadow); }}
  .ev-stat-k {{ font-size: 12px; color: var(--text-muted); margin-bottom: 4px; }}
  .ev-stat-v {{ font-size: 22px; font-weight: 800; color: var(--text-bright); font-variant-numeric: tabular-nums; }}
  .ev-stat-sub {{ font-size: 11.5px; color: var(--text-muted); margin-top: 2px; }}
  .ev-controls {{ display: flex; flex-direction: column; gap: 10px; margin-bottom: 14px; }}
  .ev-ctrl-row {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }}
  .ev-day-group {{ margin-bottom: 20px; }}
  .ev-day-head {{ display: flex; align-items: center; gap: 10px; margin-bottom: 10px; padding-bottom: 6px; border-bottom: 1px solid var(--border); }}
  .ev-day-date {{ font-size: 15px; font-weight: 800; color: var(--text-bright); font-variant-numeric: tabular-nums; }}
  .ev-day-pill {{ font-size: 11.5px; font-weight: 800; padding: 2px 9px; border-radius: 999px; background: var(--card-2); color: var(--text-muted); border: 1px solid var(--border-strong); }}
  .ev-day-pill.is-today {{ background: var(--red-bg); color: var(--red); border-color: rgba(244,63,94,0.4); }}
  .ev-day-pill.is-soon {{ background: var(--amber-bg); color: var(--amber); border-color: rgba(245,158,11,0.4); }}
  .ev-day-pill.is-past {{ opacity: 0.7; }}
  .ev-day-cnt {{ margin-left: auto; font-size: 12px; color: var(--text-muted); }}
  .ev-list {{ display: flex; flex-direction: column; gap: 10px; }}
  .ev-card {{ background: var(--card); border: 1px solid var(--border); border-left: 4px solid var(--accent); border-radius: 12px; padding: 13px 16px; box-shadow: var(--shadow); display: flex; flex-direction: column; gap: 8px; transition: border-color 0.14s, transform 0.12s; }}
  .ev-card:hover {{ border-color: var(--accent); transform: translateY(-1px); }}
  .ev-card.cat-earnings {{ border-left-color: #38bdf8; }}
  .ev-card.cat-policy {{ border-left-color: #f43f5e; }}
  .ev-card.cat-dividend {{ border-left-color: #10b981; }}
  .ev-card.cat-milestone {{ border-left-color: #a78bfa; }}
  .ev-card.is-holding {{ box-shadow: 0 0 0 1px rgba(245,158,11,0.28), var(--shadow); }}
  .ev-top {{ display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }}
  .ev-co {{ font-size: 13.5px; font-weight: 700; color: var(--text-bright); }}
  .ev-hold-badge {{ display: inline-flex; align-items: center; gap: 3px; font-size: 11px; font-weight: 800; padding: 2px 8px; border-radius: 999px; background: rgba(245,158,11,0.16); color: #fbbf24; border: 1px solid rgba(245,158,11,0.42); }}
  [data-theme="light"] .ev-hold-badge {{ background: #fef3c7; color: #b45309; border-color: #f59e0b; }}
  .ev-price-tag {{ font-size: 12.5px; font-weight: 800; color: var(--text-bright); font-variant-numeric: tabular-nums; display: inline-flex; align-items: center; gap: 4px; }}
  .ev-price-tag .up {{ color: var(--green); font-weight: 700; }}
  .ev-price-tag .down {{ color: var(--red); font-weight: 700; }}
  .ev-top-right {{ margin-left: auto; display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }}
  .ev-cat {{ font-size: 11px; font-weight: 800; padding: 2px 8px; border-radius: 999px; border: 1px solid var(--border); }}
  .ev-cat.cat-earnings {{ background: var(--accent-bg); color: var(--accent); border-color: rgba(56,189,248,0.35); }}
  .ev-cat.cat-policy {{ background: var(--red-bg); color: var(--red); border-color: rgba(244,63,94,0.35); }}
  .ev-cat.cat-dividend {{ background: var(--green-bg); color: var(--green); border-color: rgba(16,185,129,0.35); }}
  .ev-cat.cat-milestone {{ background: rgba(167,139,250,0.14); color: #a78bfa; border-color: rgba(167,139,250,0.35); }}
  .ev-src {{ font-size: 11px; font-weight: 700; padding: 2px 7px; border-radius: 999px; background: var(--card-2); color: var(--text-muted); border: 1px solid var(--border); }}
  .ev-src.is-yahoo {{ background: rgba(168,85,247,0.14); color: #c084fc; border-color: rgba(168,85,247,0.35); }}
  .ev-tier {{ display: inline-flex; align-items: center; gap: 3px; font-size: 11px; font-weight: 800; padding: 2px 8px; border-radius: 999px; border: 1px solid var(--border); }}
  .ev-tier.tier-A {{ background: rgba(244,63,94,0.16); color: #fb7185; border-color: rgba(244,63,94,0.45); }}
  .ev-tier.tier-B {{ background: rgba(245,158,11,0.14); color: #fbbf24; border-color: rgba(245,158,11,0.38); }}
  .ev-tier.tier-C {{ background: var(--card-2); color: var(--text-muted); border-color: var(--border); opacity: 0.85; }}
  [data-theme="light"] .ev-tier.tier-A {{ background: #ffe4e6; color: #be123c; border-color: #fda4af; }}
  [data-theme="light"] .ev-tier.tier-B {{ background: #fef3c7; color: #b45309; border-color: #fcd34d; }}
  .ev-yf-diff {{ font-size: 11.5px; font-weight: 700; padding: 2px 8px; border-radius: 7px; background: var(--amber-bg); color: var(--amber); border: 1px solid rgba(245,158,11,0.35); }}
  .ev-text {{ font-size: 14.5px; font-weight: 700; color: var(--text-bright); line-height: 1.55; }}
  .ev-co-sub {{ font-size: 12px; color: var(--text-muted); line-height: 1.45; margin-top: -2px; }}
  .ev-detail-box {{ background: var(--card-2); border: 1px solid var(--border); border-radius: 9px; padding: 9px 12px; display: flex; flex-direction: column; gap: 5px; font-size: 13px; line-height: 1.62; color: var(--text); }}
  .ev-detail-row {{ display: flex; gap: 8px; align-items: baseline; }}
  .ev-detail-lbl {{ flex-shrink: 0; font-size: 11.5px; font-weight: 800; color: var(--accent); min-width: 58px; }}
  .ev-detail-lbl.lbl-imp {{ color: var(--amber); }}
  .ev-detail-lbl.lbl-inv {{ color: var(--text-muted); }}
  .ev-res-box {{ background: rgba(56,189,248,0.06); border: 1px solid rgba(56,189,248,0.28); border-radius: 9px; padding: 9px 12px; display: flex; flex-direction: column; gap: 6px; font-size: 13px; line-height: 1.58; color: var(--text); }}
  .ev-res-box.tone-green {{ background: rgba(16,185,129,0.08); border-color: rgba(16,185,129,0.34); }}
  .ev-res-box.tone-red {{ background: rgba(244,63,94,0.08); border-color: rgba(244,63,94,0.34); }}
  .ev-res-box.tone-blue {{ background: rgba(56,189,248,0.08); border-color: rgba(56,189,248,0.32); }}
  .ev-res-box.tone-amber {{ background: rgba(245,158,11,0.08); border-color: rgba(245,158,11,0.32); }}
  .ev-res-box.tone-muted {{ background: var(--card-2); border-color: var(--border); }}
  .ev-res-head {{ display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }}
  .ev-res-badge {{ font-size: 12px; font-weight: 800; color: var(--text-bright); }}
  .ev-res-meta {{ font-size: 11px; color: var(--text-muted); }}
  .ev-res-links {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 2px; }}
  .ev-res-link {{ display: inline-flex; align-items: center; gap: 4px; font-size: 11.5px; font-weight: 700; color: var(--accent); background: var(--accent-bg); border: 1px solid rgba(56,189,248,0.35); padding: 3px 9px; border-radius: 7px; text-decoration: none; }}
  .ev-res-link:hover {{ filter: brightness(1.12); text-decoration: none; }}
  .ev-foot {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; font-size: 12px; color: var(--text-muted); flex-wrap: wrap; }}
  .ev-fuzzy-sec {{ margin-top: 24px; padding-top: 16px; border-top: 1px dashed var(--border-strong); }}
  .ev-fuzzy-head {{ display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 12px; flex-wrap: wrap; }}
  .ev-fuzzy-title {{ font-size: 15px; font-weight: 800; color: var(--amber); }}
  .ev-empty {{ background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 30px 20px; text-align: center; color: var(--text-muted); font-size: 14px; }}
  @media (max-width: 640px) {{
    .topbar {{ padding: 12px 12px; }}
    .topbar-inner {{ gap: 10px; }}
    .portal-title {{ font-size: 17.5px; }}
    .portal-sub {{ font-size: 12px; }}
    .controls {{ width: 100%; gap: 8px; }}
    .search-box {{ width: 100%; flex: 1 1 100%; min-height: 42px; font-size: 14px; }}
    .ctrl-btn {{ min-height: 40px; padding: 7px 8px; font-size: 12.5px; white-space: nowrap; flex: 1 1 auto; }}
    .container {{ padding: 0 10px; margin: 14px auto 48px auto; }}
    .portal-tabs-wrap::after {{ display: none; }}
    .portal-tabs {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px; overflow-x: visible; padding-right: 0; margin-bottom: 12px; }}
    .portal-tab {{ justify-content: space-between; width: 100%; min-width: 0; min-height: 38px; padding: 6px 7px; font-size: 11.5px; gap: 3px; white-space: nowrap; line-height: 1.25; }}
    .portal-tab:last-child {{ grid-column: 1 / -1; justify-content: center; }}
    .pt-badge {{ font-size: 10px; padding: 1px 5px; letter-spacing: -0.2px; flex-shrink: 0; }}
    .stats-row {{ grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; margin-bottom: 12px; }}
    .stat-box {{ padding: 10px 8px; border-radius: 10px; }}
    .stat-k {{ font-size: 11px; }}
    .stat-v {{ font-size: 15px !important; margin-top: 3px !important; }}
    .alert-banner {{ padding: 10px 12px; gap: 8px; margin-bottom: 12px; }}
    .ab-chip {{ min-height: 34px; padding: 5px 10px; display: inline-flex; align-items: center; font-size: 12.5px; }}
    .ab-more-btn {{ min-height: 34px; padding: 5px 11px; display: inline-flex; align-items: center; }}
    .toolbar-row {{ gap: 8px; }}
    .filter-bar {{ width: 100%; flex-wrap: wrap; overflow-x: visible; gap: 6px; padding-bottom: 2px; }}
    .f-btn {{ flex-shrink: 0; min-height: 34px; padding: 5px 10px; font-size: 12px; }}
    .sector-bar {{ flex-wrap: wrap; overflow-x: visible; gap: 5px; padding-bottom: 10px; margin-bottom: 12px; }}
    .s-btn {{ flex-shrink: 0; min-height: 32px; padding: 5px 9px; font-size: 11.5px; }}
    .right-tools {{ width: 100%; justify-content: space-between; }}
    .sort-select {{ flex: 1 1 auto; min-height: 40px; }}
    .v-btn {{ min-height: 38px; padding: 7px 12px; }}
    .cards-grid {{ gap: 12px; }}
    .stock-card {{ padding: 15px 14px; border-radius: 12px; gap: 11px; }}
    .cards-grid.list-view .stock-card {{ padding: 10px 11px; border-radius: 10px; }}
    .cards-grid.list-view .sc-top {{ display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 5px 8px; align-items: center; }}
    .cards-grid.list-view .sc-id,
    .cards-grid.list-view .sc-title-wrap,
    .cards-grid.list-view .sc-price-box {{ display: contents; }}
    .cards-grid.list-view .sc-left-col {{ grid-column: 1; grid-row: 1; flex-direction: row; flex-wrap: nowrap; align-items: center; gap: 6px; min-width: 0; overflow: hidden; }}
    .cards-grid.list-view .fav-star-btn {{ min-width: 26px; padding: 2px 5px; font-size: 13px; }}
    .cards-grid.list-view .ticker-pill {{ padding: 2px 8px; font-size: 12.5px; min-width: 54px; }}
    .cards-grid.list-view .sc-cur-row {{ grid-column: 2; grid-row: 1; justify-content: flex-end; gap: 5px; white-space: nowrap; }}
    .cards-grid.list-view .sc-cur {{ font-size: 15.5px; }}
    .cards-grid.list-view .sc-chg {{ font-size: 11.5px; }}
    .cards-grid.list-view .sc-co-row {{ display: none; }}
    .cards-grid.list-view .sc-sub {{ grid-column: 1 / -1; grid-row: 2; margin-top: 0; font-size: 12px; display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%; }}
    .cards-grid.list-view .sc-badges-row {{ grid-column: 1 / -1; grid-row: 3; display: flex; align-items: center; flex-wrap: wrap; gap: 5px; }}
    .cards-grid.list-view .sc-list-zones {{ grid-column: 1 / -1; grid-row: 4; display: flex; flex-wrap: wrap; gap: 6px 10px; font-size: 12px; padding-top: 6px; margin-top: 1px; border-top: 1px dashed var(--border); }}
  }}
</style>
</head>
<body>
<header class="topbar">
  <div class="topbar-inner">
    <div>
      <div class="portal-title">📊 美股快速看懂｜投資研究儀表板</div>
      <div class="portal-sub">整合 Claude 第 1～4 階段研究、追蹤清單、反方壓力測試與每日新聞／SEC 雷達</div>
    </div>
    <div class="controls">
      <input id="qBox" class="search-box" type="search" placeholder="搜尋代號、名稱、新聞或 SEC 關鍵字…" oninput="onSearchInput()" />
      <button class="ctrl-btn" id="refreshAllBtn" onclick="fetchLivePortalQuotes(true)">🔄 更新報價</button>
      <button class="ctrl-btn" id="reloadPageBtn" onclick="forceReloadPage()" title="強制重新載入最新網頁與資料（破除手機快取）">🔁 重整網頁</button>
      <button class="ctrl-btn" id="themeBtn" onclick="toggleTheme()">☀️ 淺色</button>
    </div>
  </div>
</header>

<main class="container">
  <div class="portal-tabs-wrap">
  <div class="portal-tabs">
    <button class="portal-tab active" id="ptab-stocks" onclick="switchPortalTab('stocks')">📊 個股研究總覽 <span class="pt-badge">{total_stocks}</span></button>
    <button class="portal-tab" id="ptab-events" onclick="switchPortalTab('events')">📅 未來事件提醒 <span class="pt-badge" id="portalEventsBadge">…</span></button>
    <button class="portal-tab" id="ptab-digest" onclick="switchPortalTab('digest')">🌍 早晚美股摘要 <span class="pt-badge" id="portalDigestBadge">…</span></button>
    <button class="portal-tab" id="ptab-radar" onclick="switchPortalTab('radar')">📋 早晚雷達整理報告 <span class="pt-badge" id="portalRadarBadge">…</span></button>
    <button class="portal-tab" id="ptab-signals" onclick="switchPortalTab('signals')">📈 K線技術訊號 <span class="pt-badge" id="portalSigBadge">…</span></button>
    <a class="portal-tab" href="weekly-patrol.html" style="text-decoration:none">🗓️ 每週巡檢快報{weekly_badge_html}</a>
    <a class="portal-tab" href="tw-board.html" style="text-decoration:none">🗺️ 台美股熱力圖與全球原物料資訊</a>
  </div>
  </div>

  <div id="portalStocksView">
  <div class="stats-row">
    <div class="stat-box"><div class="stat-k">已收錄個股</div><div class="stat-v mono">{total_stocks} 檔</div></div>
    <div class="stat-box"><div class="stat-k">已完成反方壓測</div><div class="stat-v mono">{total_stress} 檔</div></div>
    <div class="stat-box"><div class="stat-k">最後更新時間</div><div class="stat-v mono" style="font-size:18px;margin-top:6px">{html.escape(last_upd)}</div></div>
  </div>

  <div id="alertBanner" class="alert-banner"></div>

  <div class="toolbar-row">
    <div class="filter-bar">
      <button class="f-btn active" onclick="setMode('ALL', this)">全部 ({total_stocks})</button>
      <button class="f-btn" id="modeBtnBuy" onclick="setMode('BUY', this)">🟢 試單 / 便宜</button>
      <button class="f-btn" id="modeBtnNear" onclick="setMode('NEAR', this)">🟡 快到試單 5% 內</button>
      <button class="f-btn" id="modeBtnWait" onclick="setMode('WAIT', this)">🔵 觀望 / 合理</button>
      <button class="f-btn" id="modeBtnSell" onclick="setMode('SELL', this)">🔴 賣出 / 過熱</button>
      <div class="radar-pill-group" role="group" aria-label="雷達篩選">
        <button class="f-btn rpg-btn rpg-24h" id="radar24FilterBtn" onclick="setMode('RADAR24', this)">🔥 24h 雷達 (0)</button>
        <button class="f-btn rpg-btn rpg-7d" id="radarFilterBtn" onclick="setMode('RADAR7', this)">📡 7 天 (0)</button>
      </div>
      <button class="f-btn" id="favFilterBtn" onclick="setMode('FAV', this)">⭐ 我的最愛 (0)</button>
    </div>
    <div class="right-tools">
      <select id="sortSel" class="sort-select" onchange="applySort()">
        <option value="PRIO">排序：離買點最近</option>
        <option value="UPLOADED">排序：最新上傳優先</option>
        <option value="CHG_ASC">排序：今日跌幅優先</option>
        <option value="CHG_DESC">排序：今日漲幅優先</option>
        <option value="TICKER">排序：代號 A–Z</option>
      </select>
      <div class="view-toggle">
        <button class="v-btn active" id="vCard" onclick="setView('card')">⊞ 卡片</button>
        <button class="v-btn" id="vList" onclick="setView('list')">☰ 精簡表</button>
      </div>
    </div>
  </div>

  <div class="sector-bar">
    {sector_btns_html}
  </div>

  <div class="result-meta">
    <span id="shownCount">顯示 {total_stocks} / {total_stocks} 檔</span>
    <span id="quoteStatus" class="mono"></span>
  </div>

  <div class="cards-grid" id="cardsGrid">
    {cards_html}
  </div>
  </div>

  <div id="portalEventsView" style="display:none">
    <div class="ev-stats" id="evStatsRow">
      <div class="ev-stat-box"><div class="ev-stat-k">本區間精確事件</div><div class="ev-stat-v" id="evStatExact">-</div><div class="ev-stat-sub" id="evStatRangeSub">未來 7 天</div></div>
      <div class="ev-stat-box"><div class="ev-stat-k">涵蓋區間／預估提醒</div><div class="ev-stat-v" id="evStatFuzzy">-</div><div class="ev-stat-sub">上／中／下旬等模糊日</div></div>
      <div class="ev-stat-box"><div class="ev-stat-k">★ 我的持股事件</div><div class="ev-stat-v" id="evStatHold" style="color:var(--amber)">-</div><div class="ev-stat-sub" id="evStatHoldSub">同步自 sec-radar</div></div>
      <div class="ev-stat-box"><div class="ev-stat-k">🟢 試單 / 🟡 快到試單</div><div class="ev-stat-v" id="evStatBuy" style="color:var(--green)">-</div><div class="ev-stat-sub">估值便宜區連動</div></div>
    </div>
    <div class="ev-controls">
      <div class="ev-ctrl-row">
        <div class="filter-bar">
          <button class="f-btn ev-rbtn active" onclick="setEvRange('7D', this)">📅 未來 7 天</button>
          <button class="f-btn ev-rbtn" onclick="setEvRange('14D', this)">📆 未來 14 天</button>
          <button class="f-btn ev-rbtn" onclick="setEvRange('30D', this)">🗓️ 未來 30 天</button>
          <button class="f-btn ev-rbtn" onclick="setEvRange('ALL', this)">📋 全部未來事件</button>
          <button class="f-btn ev-rbtn" onclick="setEvRange('PAST7', this)">⏪ 近 7 天已過</button>
        </div>
        <div class="right-tools">
          <button class="f-btn active" id="evDetailToggleBtn" onclick="toggleEvDetails()" title="切換是否顯示追蹤清單的完整白話背景說明">📖 背景詳情：開</button>
          <select id="evSourceSel" class="sort-select" onchange="renderPortalEvents()">
            <option value="ALL">來源：研究報告＋Yahoo 官方</option>
            <option value="report">僅研究報告時間軸</option>
            <option value="yahoo">僅 Yahoo 自動補齊</option>
          </select>
        </div>
      </div>
      <div class="ev-ctrl-row">
        <div class="filter-bar">
          <button class="f-btn ev-tbtn active" id="evTierBtnA" onclick="setEvTier('A', this)" title="持股或試單／快到試單區的高衝擊事件（財報、重大法規／併購／合約／融資）">🔴 甲級必看</button>
          <button class="f-btn ev-tbtn" id="evTierBtnAB" onclick="setEvTier('AB', this)" title="顯示甲級與乙級，自動隱藏除息、季底結帳等低噪音丙級事件">🟡 甲＋乙級（藏丙級）</button>
          <button class="f-btn ev-tbtn" id="evTierBtnALL" onclick="setEvTier('ALL', this)" title="顯示全部事件（含除息等丙級事件）">📋 全部（含丙級）</button>
        </div>
        <div class="filter-bar">
          <button class="f-btn ev-fbtn active" onclick="setEvFocus('ALL', this)">全部標的</button>
          <button class="f-btn ev-fbtn" id="evHoldFilterBtn" onclick="setEvFocus('HOLD', this)">★ 只看我的持股</button>
          <button class="f-btn ev-fbtn" onclick="setEvFocus('BUYNEAR', this)">🟢 試單 / 🟡 快到試單</button>
        </div>
      </div>
      <div class="ev-ctrl-row">
        <div class="filter-bar">
          <button class="f-btn ev-cbtn active" onclick="setEvCat('ALL', this)">全部分類</button>
          <button class="f-btn ev-cbtn" onclick="setEvCat('earnings', this)">📊 財報 / 法說</button>
          <button class="f-btn ev-cbtn" onclick="setEvCat('policy', this)">⚖️ 法規 / 訴訟</button>
          <button class="f-btn ev-cbtn" onclick="setEvCat('dividend', this)">💰 除息 / 營收</button>
          <button class="f-btn ev-cbtn" onclick="setEvCat('milestone', this)">🚀 營運 / 會議</button>
        </div>
      </div>
    </div>
    <div class="result-meta">
      <span id="evShownCount">正在載入 93 檔追蹤清單事件…</span>
      <span id="evUpdatedAt" class="mono" style="font-size:12px"></span>
    </div>
    <div id="portalEventsBody"></div>
  </div>

  <div id="portalRadarView" style="display:none">
    <div class="radar-controls">
      <div class="filter-bar">
        <button class="f-btn rf-kind active" onclick="setPRadarKind('ALL', this)">全部日報</button>
        <button class="f-btn rf-kind" onclick="setPRadarKind('news', this)">📰 新聞雷達日報</button>
        <button class="f-btn rf-kind" onclick="setPRadarKind('sec', this)">📄 SEC 雷達日報</button>
      </div>
      <div class="right-tools">
        <div class="view-toggle" role="group" aria-label="切換早晚報告">
          <button class="v-btn rf-slot active" onclick="setPRadarSlot('ALL', this)">早＋晚</button>
          <button class="v-btn rf-slot" onclick="setPRadarSlot('AM', this)">🌅 早上</button>
          <button class="v-btn rf-slot" onclick="setPRadarSlot('PM', this)">🌙 晚上</button>
        </div>
        <select id="portalRadarDateSel" class="sort-select" onchange="onPRadarDateChange()" title="選擇要查看的報告日期">
          <option value="LATEST">📅 最新早晚報告</option>
        </select>
        <button class="ctrl-btn dr-font-btn" onclick="cycleDrFont()" title="切換報告閱讀字體大小">A 標準</button>
        <button class="ctrl-btn" id="portalRadarRefreshBtn" onclick="loadPortalDailyReports(true)">🔄 更新報告</button>
      </div>
    </div>
    <div class="result-meta">
      <span id="portalRadarCount">正在同步早晚雷達整理報告…</span>
      <span id="portalRadarUpdated" class="mono"></span>
    </div>
    <div id="portalRadarList" class="radar-list"></div>
  </div>

  <div id="portalDigestView" style="display:none">
    <div class="radar-controls">
      <div class="filter-bar">
        <button class="f-btn df-slot active" onclick="setPDigestSlot('ALL', this)">早＋晚</button>
        <button class="f-btn df-slot" onclick="setPDigestSlot('AM', this)">🌅 早上</button>
        <button class="f-btn df-slot" onclick="setPDigestSlot('PM', this)">🌙 晚上</button>
      </div>
      <div class="right-tools">
        <select id="portalDigestDateSel" class="sort-select" onchange="onPDigestDateChange()" title="選擇要查看的摘要日期">
          <option value="LATEST">📅 最新早晚（預設）</option>
        </select>
        <button class="ctrl-btn dr-font-btn" onclick="cycleDrFont()" title="切換摘要閱讀字體大小">A 標準</button>
        <button class="ctrl-btn" id="portalDigestRefreshBtn" onclick="loadPortalUsDigest(true)">🔄 更新摘要</button>
      </div>
    </div>
    <div class="result-meta">
      <span id="portalDigestCount">正在載入早晚美股摘要…</span>
      <span id="portalDigestUpdated" class="mono"></span>
    </div>
    <div id="portalDigestList" class="radar-list"></div>
  </div>

  <div id="portalSignalsView" style="display:none">
    <div id="sigAlertBanner" class="alert-banner"></div>
    <div class="sig-rule-bar">
      <span id="sigRuleNote">載入 K 線技術訊號中…</span>
      <span id="sigUpdatedAt" class="mono"></span>
    </div>
    <div class="toolbar-row">
      <div class="filter-bar">
        <button class="f-btn sig-fbtn active" onclick="setSigFilter('ALL', this)">全部</button>
        <button class="f-btn sig-fbtn" onclick="setSigFilter('RESONANCE', this)">💎 便宜＋轉強共振</button>
        <button class="f-btn sig-fbtn" onclick="setSigFilter('OVERHEAT', this)">🔥 過熱警戒</button>
        <button class="f-btn sig-fbtn" onclick="setSigFilter('CHANGED', this)">⚡ 今日剛切換</button>
        <button class="f-btn sig-fbtn" onclick="setSigFilter('BUY', this)">🟢 多頭買進</button>
        <button class="f-btn sig-fbtn" onclick="setSigFilter('REBOUND', this)">🔵 弱轉強／反彈</button>
        <button class="f-btn sig-fbtn" onclick="setSigFilter('WAIT', this)">🟡 觀望</button>
        <button class="f-btn sig-fbtn" onclick="setSigFilter('SELL', this)">🔴 轉弱</button>
      </div>
      <div class="right-tools">
        <select id="sigSortSel" class="sort-select" onchange="renderPortalSignals()">
          <option value="CHANGED">排序：剛切換優先</option>
          <option value="BUY_FIRST">排序：買進優先</option>
          <option value="RSI_DESC">排序：RSI 由高到低</option>
          <option value="RET3M_DESC">排序：3 個月漲幅</option>
          <option value="TICKER">排序：代號 A–Z</option>
        </select>
      </div>
    </div>
    <div class="result-meta">
      <span id="sigShownCount">載入中…</span>
      <span class="mono" style="font-size:12px">每日美股收盤後自動更新（台灣時間 06:17）</span>
    </div>
    <div id="signalsGrid" class="sig-grid"></div>
  </div>
</main>

<div id="tvModal" class="tv-modal-backdrop" onclick="if(event.target===this) closePortalTvModal()">
  <div class="tv-modal">
    <div class="tv-modal-head">
      <div class="tv-modal-title" id="tvModalTitle">📈 互動 K 線圖</div>
      <div class="tv-modal-actions">
        <a id="tvModalExt" class="sig-link" href="#" target="_blank" rel="noopener" style="font-size:13px">TradingView 完整版 ↗</a>
        <button type="button" class="tv-modal-close" onclick="closePortalTvModal()">✕ 關閉 (ESC)</button>
      </div>
    </div>
    <div class="tv-modal-body" id="tvModalBody"></div>
  </div>
</div>

<script>
  window.__INITIAL_PRICES__ = {initial_prices_json};
  let curMode = 'ALL';
  let curSector = 'ALL';

  function setMode(m, btn) {{
    curMode = m;
    document.querySelectorAll('#portalStocksView .f-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    applyFilter();
  }}

  function setSector(sec, btn) {{
    curSector = sec;
    document.querySelectorAll('.s-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    applyFilter();
  }}

  function setView(v) {{
    const grid = document.getElementById('cardsGrid');
    grid.classList.toggle('list-view', v === 'list');
    document.getElementById('vCard').classList.toggle('active', v === 'card');
    document.getElementById('vList').classList.toggle('active', v === 'list');
    try {{ localStorage.setItem('portalView', v); }} catch(e) {{}}
  }}

  function updateModeCounts() {{
    let cBuy = 0, cNear = 0, cWait = 0, cSell = 0;
    document.querySelectorAll('.stock-card').forEach(card => {{
      const act = card.dataset.action || 'WAIT';
      const dist = parseFloat(card.dataset.dist || '999');
      if (act === 'BUY') cBuy++;
      else if (act === 'SELL') cSell++;
      else {{
        cWait++;
        if (dist <= 5.0) cNear++;
      }}
    }});
    const bBuy = document.getElementById('modeBtnBuy');
    const bNear = document.getElementById('modeBtnNear');
    const bWait = document.getElementById('modeBtnWait');
    const bSell = document.getElementById('modeBtnSell');
    if (bBuy) bBuy.textContent = `🟢 試單 / 便宜 (${{cBuy}})`;
    if (bNear) bNear.textContent = `🟡 快到試單 5% 內 (${{cNear}})`;
    if (bWait) bWait.textContent = `🔵 觀望 / 合理 (${{cWait}})`;
    if (bSell) bSell.textContent = `🔴 賣出 / 過熱 (${{cSell}})`;
  }}

  function applyFilter() {{
    const kw = document.getElementById('qBox').value.trim().toLowerCase();
    const cards = document.querySelectorAll('.stock-card');
    let shown = 0;
    cards.forEach(card => {{
      const matchKw = !kw || card.dataset.search.includes(kw);
      const matchSector = curSector === 'ALL' || card.dataset.sector === curSector;
      let matchMode = true;
      const act = card.dataset.action || 'WAIT';
      const dist = parseFloat(card.dataset.dist || '999');
      if (curMode === 'NEAR') matchMode = (act === 'WAIT' && dist <= 5.0);
      else if (curMode === 'RADAR24') matchMode = parseInt(card.dataset.radar24 || '0', 10) > 0;
      else if (curMode === 'RADAR7') matchMode = parseInt(card.dataset.radar7 || '0', 10) > 0;
      else if (curMode === 'FAV') matchMode = card.dataset.fav === '1';
      else if (curMode !== 'ALL') matchMode = act === curMode;
      const vis = matchKw && matchSector && matchMode;
      card.style.display = vis ? '' : 'none';
      if (vis) shown++;
    }});
    const el = document.getElementById('shownCount');
    if (el) el.textContent = `顯示 ${{shown}} / ${{cards.length}} 檔`;
  }}

  function applySort() {{
    const mode = document.getElementById('sortSel').value;
    const grid = document.getElementById('cardsGrid');
    const cards = Array.from(grid.querySelectorAll('.stock-card'));
    cards.sort((a, b) => {{
      if (mode === 'UPLOADED') {{
        const diff = parseInt(b.dataset.uploaded || '0', 10) - parseInt(a.dataset.uploaded || '0', 10);
        if (diff !== 0) return diff;
        return (a.dataset.ticker || '').localeCompare(b.dataset.ticker || '');
      }}
      if (mode === 'TICKER') {{
        return (a.dataset.ticker || '').localeCompare(b.dataset.ticker || '');
      }}
      if (mode === 'CHG_ASC') {{
        return parseFloat(a.dataset.chg || '0') - parseFloat(b.dataset.chg || '0');
      }}
      if (mode === 'CHG_DESC') {{
        return parseFloat(b.dataset.chg || '0') - parseFloat(a.dataset.chg || '0');
      }}
      const pa = parseInt(a.dataset.prio || '2', 10);
      const pb = parseInt(b.dataset.prio || '2', 10);
      if (pa !== pb) return pa - pb;
      return parseFloat(a.dataset.dist || '999') - parseFloat(b.dataset.dist || '999');
    }});
    cards.forEach(c => grid.appendChild(c));
  }}

  function toggleTheme() {{
    const cur = document.documentElement.getAttribute('data-theme');
    const next = cur === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    document.getElementById('themeBtn').textContent = next === 'dark' ? '☀️ 淺色' : '🌙 深色';
    const wrap = document.getElementById('tvChartWrap');
    if (wrap && wrap.style.display !== 'none' && tvChartLoadedTheme !== next) {{
      mountTvWidget(wrap.dataset.symbol || TICKER, next);
    }}
  }}

  function forceReloadPage() {{
    const btn = document.getElementById('reloadPageBtn');
    if (btn) {{ btn.disabled = true; btn.textContent = '⏳ 重整中…'; }}
    try {{
      const u = new URL(window.location.href);
      u.searchParams.set('_r', String(Date.now()));
      window.location.replace(u.toString());
    }} catch (e) {{
      window.location.reload();
    }}
  }}

  const DR_FONT_KEY = 'portal_dr_font_v1';
  const DR_FONT_PRESETS = [
    {{ label: 'A 標準', size: '14.5px', lh: '1.75' }},
    {{ label: 'A+ 放大', size: '16.5px', lh: '1.82' }},
    {{ label: 'A++ 特大', size: '18.5px', lh: '1.88' }}
  ];
  let drFontIdx = 0;
  function applyDrFont(idx) {{
    drFontIdx = ((idx % DR_FONT_PRESETS.length) + DR_FONT_PRESETS.length) % DR_FONT_PRESETS.length;
    const p = DR_FONT_PRESETS[drFontIdx];
    document.documentElement.style.setProperty('--dr-font', p.size);
    document.documentElement.style.setProperty('--dr-lh', p.lh);
    document.querySelectorAll('.dr-font-btn').forEach(b => {{ b.textContent = p.label; }});
  }}
  function cycleDrFont() {{
    applyDrFont(drFontIdx + 1);
    try {{ localStorage.setItem(DR_FONT_KEY, String(drFontIdx)); }} catch (e) {{}}
  }}
  (function initDrFont() {{
    try {{
      const saved = parseInt(localStorage.getItem(DR_FONT_KEY) || '0', 10);
      if (!isNaN(saved) && saved >= 0 && saved < DR_FONT_PRESETS.length) applyDrFont(saved);
    }} catch (e) {{}}
  }})();

  function applyPricesData(data, isLive = false) {{
    const prices = (data && data.prices) ? data.prices : {{}};
    document.querySelectorAll('.stock-card').forEach(card => {{
      const tk = card.dataset.ticker;
      const info = prices[tk];
      if (!info || typeof info.price !== 'number') return;
      const p = info.price;
      const cheap = parseFloat(card.dataset.cheap);
      const mid = parseFloat(card.dataset.mid);
      const hot = parseFloat(card.dataset.hot);
      const curEl = card.querySelector('.sc-cur');
      if (curEl) curEl.textContent = /^\\d{{4,6}}[A-Za-z]?$/.test(tk) ? ('NT$' + (Number.isInteger(p) ? p.toLocaleString('en-US') : p.toLocaleString('en-US', {{ maximumFractionDigits: 2 }}))) : ('$' + p.toFixed(2));
      const chgEl = card.querySelector('.sc-chg');
      if (typeof info.change_pct === 'number') {{
        card.dataset.chg = info.change_pct.toFixed(2);
        if (chgEl) {{
          chgEl.textContent = `${{info.change_pct >= 0 ? '+' : ''}}${{info.change_pct.toFixed(2)}}%`;
          chgEl.className = 'sc-chg mono ' + (info.change_pct >= 0 ? 'up' : 'dn');
        }}
      }}
      if (!isNaN(cheap) && !isNaN(mid) && !isNaN(hot)) {{
        const lowB = cheap * 0.82, highB = hot * 1.18;
        const pct = Math.max(3, Math.min(97, (p - lowB) / (highB - lowB) * 100));
        const dot = card.querySelector('.mini-dot:not(.st-mini-dot)');
        if (dot) dot.style.left = pct.toFixed(1) + '%';
      }}
      const srLow = parseFloat(card.dataset.srLow);
      const srHigh = parseFloat(card.dataset.srHigh);
      const srPh = parseFloat(card.dataset.srPh);
      const srEh = parseFloat(card.dataset.srEh);
      const srSl = parseFloat(card.dataset.srSl);
      const badge = card.querySelector('.badge');
      card.classList.remove('alert-panic', 'alert-entry', 'alert-sell');
      let prio = 2, dist = 999;
      if (!isNaN(srLow) && !isNaN(srHigh) && srHigh > srLow) {{
        const spct = Math.max(3, Math.min(97, (p - srLow) / (srHigh - srLow) * 100));
        const sdot = card.querySelector('.st-mini-dot');
        if (sdot) sdot.style.left = spct.toFixed(1) + '%';
        let label = '', tone = 'blue', act = 'WAIT';
        if (p <= srPh) {{ label = '✦ 加碼'; tone = 'purple'; act = 'BUY'; prio = 0; dist = 0; card.classList.add('alert-panic'); }}
        else if (p <= srEh) {{ label = '試單'; tone = 'green'; act = 'BUY'; prio = 1; dist = 0; card.classList.add('alert-entry'); }}
        else if (p >= srSl) {{ label = '賣出'; tone = 'red'; act = 'SELL'; prio = 3; dist = (!isNaN(srEh) && p > 0) ? Math.abs((srEh / p - 1) * 100) : 999; card.classList.add('alert-sell'); }}
        else {{
          const diffPct = ((srEh / p - 1) * 100);
          label = `觀望｜距試單 ${{diffPct.toFixed(1)}}%`;
          tone = 'blue';
          act = 'WAIT';
          prio = 2;
          dist = Math.abs(diffPct);
        }}
        card.dataset.action = act;
        if (badge) {{ badge.textContent = label; badge.className = 'badge tone-' + tone; }}
      }} else if (!isNaN(cheap) && !isNaN(mid) && !isNaN(hot)) {{
        let label = '過熱', tone = 'red', act = 'SELL';
        if (p < cheap) {{ label = '便宜'; tone = 'green'; act = 'BUY'; prio = 1; dist = 0; card.classList.add('alert-entry'); }}
        else if (p < mid) {{ label = '合理偏便宜'; tone = 'blue'; act = 'WAIT'; prio = 2; dist = Math.abs((cheap / p - 1) * 100); }}
        else if (p < hot) {{ label = '合理偏貴'; tone = 'amber'; act = 'WAIT'; prio = 2; dist = Math.abs((cheap / p - 1) * 100); }}
        else {{ prio = 3; dist = p > 0 ? Math.abs((cheap / p - 1) * 100) : 999; card.classList.add('alert-sell'); }}
        card.dataset.action = act;
        if (badge) {{ badge.textContent = label; badge.className = 'badge tone-' + tone; }}
      }}
      card.dataset.prio = String(prio);
      card.dataset.dist = dist.toFixed(2);
    }});
    sortAndRenderAlerts();
    updateModeCounts();
    applyFilter();
    if (typeof curPortalTab !== 'undefined' && curPortalTab === 'events') renderPortalEvents();
  }}

  const LIVE_QUOTE_API = '{LIVE_QUOTE_API}';
  let liveFetching = false;

  async function fetchLivePortalQuotes(force = false) {{
    if (!LIVE_QUOTE_API || liveFetching) return;
    liveFetching = true;
    const btn = document.getElementById('refreshAllBtn');
    const st = document.getElementById('quoteStatus');
    const allTickers = Array.from(document.querySelectorAll('.stock-card'))
      .map(c => c.dataset.ticker)
      .filter(Boolean);
    const total = allTickers.length;
    if (btn) {{ btn.disabled = true; btn.textContent = '⏳ 更新中…'; }}
    if (st) st.textContent = `⏳ 正在同步即時報價 0 / ${{total}} 檔…`;

    const chunks = [];
    for (let i = 0; i < allTickers.length; i += 10) {{
      chunks.push(allTickers.slice(i, i + 10));
    }}

    let synced = 0;
    const merged = {{}};
    let cursor = 0;

    async function worker() {{
      while (cursor < chunks.length) {{
        const batch = chunks[cursor++];
        try {{
          const url = `${{LIVE_QUOTE_API}}?tickers=${{encodeURIComponent(batch.join(','))}}${{force ? '&nocache=1' : ''}}`;
          const res = await fetch(url, {{ cache: 'no-store' }});
          if (res.ok) {{
            const data = await res.json();
            if (data && data.prices) {{
              Object.assign(merged, data.prices);
              synced = Object.keys(merged).length;
              applyPricesData({{ prices: data.prices }}, true);
              if (st) st.textContent = `⏳ 正在同步即時報價 ${{synced}} / ${{total}} 檔…`;
            }}
          }}
        }} catch (e) {{}}
      }}
    }}

    await Promise.all([worker(), worker()]);

    const now = new Date();
    const hh = String(now.getHours()).padStart(2, '0');
    const mm = String(now.getMinutes()).padStart(2, '0');
    if (st) {{
      if (synced > 0) {{
        st.textContent = `🟢 即時報價已同步 ${{synced}} / ${{total}} 檔（${{hh}}:${{mm}}）`;
      }} else {{
        st.textContent = '⚪ 即時報價暫時無法連線，目前顯示最新收盤價';
      }}
    }}
    if (btn) {{ btn.disabled = false; btn.textContent = '🔄 更新報價'; }}
    liveFetching = false;
  }}

  async function syncPortalPrices() {{
    if (window.__INITIAL_PRICES__ && window.__INITIAL_PRICES__.prices) {{
      applyPricesData(window.__INITIAL_PRICES__, false);
    }}
    try {{
      const res = await fetch('data/prices.json?t=' + Date.now(), {{ cache: 'no-store' }});
      if (res.ok) {{
        const data = await res.json();
        applyPricesData(data, false);
      }}
    }} catch (e) {{}}
    fetchLivePortalQuotes(false);
  }}

  function sortAndRenderAlerts() {{
    applySort();
    const cards = Array.from(document.querySelectorAll('#cardsGrid .stock-card'));
    const panicList = [], entryList = [], nearList = [], sellList = [];
    cards.forEach(c => {{
      const tk = c.dataset.ticker;
      const href = c.getAttribute('href');
      const act = c.dataset.action || 'WAIT';
      const dist = parseFloat(c.dataset.dist || '999');
      if (c.classList.contains('alert-panic')) panicList.push({{ tk, href }});
      else if (c.classList.contains('alert-entry')) entryList.push({{ tk, href }});
      else if (c.classList.contains('alert-sell')) sellList.push({{ tk, href }});
      else if (act === 'WAIT' && dist <= 5.0) nearList.push({{ tk, href, dist }});
    }});
    nearList.sort((a, b) => a.dist - b.dist);
    const banner = document.getElementById('alertBanner');
    if (!panicList.length && !entryList.length && !nearList.length && !sellList.length) {{
      banner.style.display = 'none';
      return;
    }}
    const isMobile = window.matchMedia && window.matchMedia('(max-width: 640px)').matches;
    const maxPreview = isMobile ? 6 : 18;
    function renderAbGroup(title, list, cls) {{
      const over = list.length > maxPreview;
      const chips = list.map((x, idx) => {{
        const extraCls = (over && idx >= maxPreview) ? ' ab-extra' : '';
        const titleAttr = x.dist !== undefined ? ` title="距試單區約 +${{x.dist.toFixed(1)}}%"` : '';
        return `<a class="ab-chip ${{cls}} mono${{extraCls}}" href="${{x.href}}"${{titleAttr}}>${{x.tk}}</a>`;
      }}).join('');
      const moreBtn = over
        ? `<button type="button" class="ab-more-btn" onclick="const g=this.closest('.ab-group');const c=g.classList.toggle('ab-collapsed');this.textContent=c?'+${{list.length - maxPreview}} 展開':'收合'">+${{list.length - maxPreview}} 展開</button>`
        : '';
      return `<div class="ab-group${{over ? ' ab-collapsed' : ''}}"><span class="ab-title">${{title}}</span>${{chips}}${{moreBtn}}</div>`;
    }}
    let htmlParts = [];
    if (panicList.length) htmlParts.push(renderAbGroup('🟣 加碼區：', panicList, 'panic'));
    if (entryList.length) htmlParts.push(renderAbGroup('🟢 試單／便宜區：', entryList, 'entry'));
    if (nearList.length) htmlParts.push(renderAbGroup('🟡 快到試單 (5% 內)：', nearList, 'near'));
    if (sellList.length) htmlParts.push(renderAbGroup('🔴 賣出／過熱區：', sellList, 'sell'));
    banner.innerHTML = htmlParts.join('');
    banner.classList.toggle('has-panic', panicList.length > 0);
    banner.style.display = 'flex';
  }}

  let curPortalTab = 'stocks';
  const FAV_STORAGE_KEY = 'portalFavTickers';
  function getFavSet() {{
    try {{
      const raw = JSON.parse(localStorage.getItem(FAV_STORAGE_KEY) || '[]');
      if (Array.isArray(raw)) return new Set(raw.map(x => String(x).toUpperCase()));
    }} catch(e) {{}}
    return new Set();
  }}
  function saveFavSet(setObj) {{
    try {{ localStorage.setItem(FAV_STORAGE_KEY, JSON.stringify(Array.from(setObj))); }} catch(e) {{}}
  }}
  function syncFavUI() {{
    const favs = getFavSet();
    let count = 0;
    document.querySelectorAll('.stock-card').forEach(card => {{
      const tk = (card.dataset.ticker || '').toUpperCase();
      const isFav = favs.has(tk);
      card.dataset.fav = isFav ? '1' : '0';
      if (isFav) count++;
      const btn = card.querySelector('.fav-star-btn');
      if (btn) {{
        btn.classList.toggle('is-fav', isFav);
        btn.textContent = isFav ? '★' : '☆';
        btn.title = isFav ? '從我的最愛移除' : '加入我的最愛';
        btn.setAttribute('aria-pressed', isFav ? 'true' : 'false');
      }}
    }});
    const fBtn = document.getElementById('favFilterBtn');
    if (fBtn) fBtn.textContent = `⭐ 我的最愛 (${{count}})`;
  }}
  function toggleFav(e, ticker) {{
    if (e) {{ e.preventDefault(); e.stopPropagation(); }}
    const tk = String(ticker || '').toUpperCase();
    const favs = getFavSet();
    if (favs.has(tk)) favs.delete(tk);
    else favs.add(tk);
    saveFavSet(favs);
    syncFavUI();
    if (curMode === 'FAV') applyFilter();
  }}
  syncFavUI();
  try {{
    const savedV = localStorage.getItem('portalView');
    if (savedV === 'list') setView('list');
  }} catch(e) {{}}
  syncPortalPrices();

  const RADAR_BASE = '{RADAR_FEED_BASE}';
  const US_DIGEST_API = '{US_DIGEST_API}';
  const REPORTED_TICKERS = new Set(Array.from(document.querySelectorAll('.stock-card')).map(c => (c.dataset.ticker || '').toUpperCase()));
  let pDailyReports = [];
  let pRadarKind = 'ALL';
  let pUsDigests = [];
  let pDigestDate = 'LATEST';
  let pDigestSlot = 'ALL';
  let pDigestLastSyncMs = 0;
  let pDigestSyncing = false;
  let pDigestFullLoaded = false;
  let pDigestFullLoading = false;
  const DIGEST_STALE_MS = 5 * 60 * 1000;

  function switchPortalTab(tab) {{
    curPortalTab = tab;
    document.getElementById('portalStocksView').style.display = tab === 'stocks' ? '' : 'none';
    document.getElementById('portalEventsView').style.display = tab === 'events' ? '' : 'none';
    document.getElementById('portalSignalsView').style.display = tab === 'signals' ? '' : 'none';
    document.getElementById('portalRadarView').style.display = tab === 'radar' ? '' : 'none';
    document.getElementById('portalDigestView').style.display = tab === 'digest' ? '' : 'none';
    document.getElementById('ptab-stocks').classList.toggle('active', tab === 'stocks');
    document.getElementById('ptab-events').classList.toggle('active', tab === 'events');
    document.getElementById('ptab-signals').classList.toggle('active', tab === 'signals');
    document.getElementById('ptab-radar').classList.toggle('active', tab === 'radar');
    document.getElementById('ptab-digest').classList.toggle('active', tab === 'digest');
    if (tab === 'events') renderPortalEvents();
    if (tab === 'radar') renderPortalDailyReports();
    if (tab === 'digest') {{
      renderPortalUsDigest();
      maybeAutoSyncUsDigest();
    }}
    if (tab === 'signals') renderPortalSignals();
  }}
  function onSearchInput() {{
    applyFilter();
    if (curPortalTab === 'events') renderPortalEvents();
    if (curPortalTab === 'radar') renderPortalDailyReports();
    if (curPortalTab === 'digest') renderPortalUsDigest();
    if (curPortalTab === 'signals') renderPortalSignals();
  }}
  function escHtml(s) {{
    return String(s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
  }}
  function renderMarkdownLite(md) {{
    const lines = String(md || '').replace(/\\r\\n/g, '\\n').split('\\n');
    let out = [];
    let inUl = false;
    function inlineFmt(str) {{
      let s = escHtml(str);
      s = s.replace(/\\[([^\\]]+)\\]\\((https?:\\/\\/[^\\s)]+)\\)/g, '<a href="$2" target="_blank" rel="noopener">$1 ↗</a>');
      s = s.replace(/\\*\\*(.+?)\\*\\*/g, '<strong>$1</strong>');
      s = s.replace(/`([^`]+)`/g, '<code class="mono" style="background:var(--card-2);padding:1px 5px;border-radius:4px">$1</code>');
      return s;
    }}
    for (const raw of lines) {{
      const line = raw.trim();
      if (!line) {{
        if (inUl) {{ out.push('</ul>'); inUl = false; }}
        continue;
      }}
      if (line === '---' || line === '***' || line === '___') {{
        if (inUl) {{ out.push('</ul>'); inUl = false; }}
        out.push('<hr>');
      }} else if (line.startsWith('### ')) {{
        if (inUl) {{ out.push('</ul>'); inUl = false; }}
        out.push(`<h3>${{inlineFmt(line.slice(4))}}</h3>`);
      }} else if (line.startsWith('## ')) {{
        if (inUl) {{ out.push('</ul>'); inUl = false; }}
        out.push(`<h2>${{inlineFmt(line.slice(3))}}</h2>`);
      }} else if (line.startsWith('# ')) {{
        if (inUl) {{ out.push('</ul>'); inUl = false; }}
        out.push(`<h1>${{inlineFmt(line.slice(2))}}</h1>`);
      }} else if (/^[-*•]\\s+/.test(line)) {{
        if (!inUl) {{ out.push('<ul>'); inUl = true; }}
        out.push(`<li>${{inlineFmt(line.replace(/^[-*•]\\s+/, ''))}}</li>`);
      }} else {{
        if (inUl) {{ out.push('</ul>'); inUl = false; }}
        out.push(`<p>${{inlineFmt(line)}}</p>`);
      }}
    }}
    if (inUl) out.push('</ul>');
    return out.join('');
  }}
  let pRadarDate = 'LATEST';
  let pRadarSlot = 'ALL';
  function setPRadarKind(k, btn) {{
    pRadarKind = k;
    document.querySelectorAll('.rf-kind').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    renderPortalDailyReports();
  }}
  function setPRadarSlot(s, btn) {{
    pRadarSlot = s;
    document.querySelectorAll('.rf-slot').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    renderPortalDailyReports();
  }}
  function getPRadarSlot(rp) {{
    const s = String(rp.slot || '');
    if (s.includes('早')) return 'AM';
    if (s.includes('晚')) return 'PM';
    const title = String(rp.title || '');
    if (title.includes('早盤') || title.includes('早報')) return 'AM';
    if (title.includes('晚盤') || title.includes('晚報')) return 'PM';
    const m = String(rp.time || rp.ts || '').match(/(\\d{{2}}):\\d{{2}}/);
    if (m) return parseInt(m[1], 10) < 14 ? 'AM' : 'PM';
    return '';
  }}
  function onPRadarDateChange() {{
    const sel = document.getElementById('portalRadarDateSel');
    pRadarDate = sel ? sel.value : 'LATEST';
    renderPortalDailyReports();
  }}
  function getLatestRadarSlots(items) {{
    const slots = [];
    for (const it of items) {{
      const slot = String(it.time || it.ts || '').slice(0, 16);
      if (slot && !slots.includes(slot)) slots.push(slot);
      if (slots.length >= 2) break;
    }}
    return slots;
  }}
  function populatePRadarDateSelector(items) {{
    const sel = document.getElementById('portalRadarDateSel');
    if (!sel) return;
    const dates = [];
    for (const it of items) {{
      const d = String(it.time || it.ts || '').slice(0, 10);
      if (d && !dates.includes(d)) dates.push(d);
    }}
    const opts = ['<option value="LATEST">📅 最新早晚（預設）</option>'];
    for (const d of dates) {{
      opts.push(`<option value="${{escHtml(d)}}">📅 ${{escHtml(d)}}</option>`);
    }}
    opts.push(`<option value="ALL">📅 全部（近 14 天，共 ${{items.length}} 份）</option>`);
    sel.innerHTML = opts.join('');
    sel.value = pRadarDate;
    if (!sel.value) {{ pRadarDate = 'LATEST'; sel.value = 'LATEST'; }}
  }}
  function renderPortalDailyReports() {{
    const listEl = document.getElementById('portalRadarList');
    const cntEl = document.getElementById('portalRadarCount');
    if (!listEl) return;
    const kw = (document.getElementById('qBox').value || '').trim().toLowerCase();
    const latestSlots = getLatestRadarSlots(pDailyReports);
    const dateFiltered = pDailyReports.filter(rp => {{
      if (pRadarDate === 'ALL') return true;
      if (pRadarDate === 'LATEST') {{
        const slot = String(rp.time || rp.ts || '').slice(0, 16);
        return latestSlots.length ? latestSlots.includes(slot) : true;
      }}
      return String(rp.time || rp.ts || '').slice(0, 10) === pRadarDate;
    }});
    const filtered = dateFiltered.filter(rp => {{
      if (pRadarKind !== 'ALL' && rp.kind !== pRadarKind) return false;
      if (pRadarSlot !== 'ALL' && getPRadarSlot(rp) !== pRadarSlot) return false;
      if (kw) {{
        const hay = `${{rp.title || ''}} ${{(rp.tickers || []).join(' ')}} ${{rp.body || ''}}`.toLowerCase();
        if (!hay.includes(kw)) return false;
      }}
      return true;
    }});
    const scopeLbl = pRadarDate === 'LATEST'
      ? '最新早／晚兩輪，可由右側選單切換歷史日期'
      : (pRadarDate === 'ALL' ? '近 14 天全部' : `${{pRadarDate}} 當日`);
    const slotLbl = pRadarSlot === 'AM' ? '・僅看早上' : (pRadarSlot === 'PM' ? '・僅看晚上' : '');
    if (cntEl) cntEl.textContent = `顯示 ${{filtered.length}} / ${{dateFiltered.length}} 份整理報告（${{scopeLbl}}${{slotLbl}}）`;
    if (!filtered.length) {{
      listEl.innerHTML = pDailyReports.length
        ? '<div class="dr-card" style="color:var(--text-muted)">沒有符合篩選條件的早晚整理報告。</div>'
        : '<div class="dr-card" style="color:var(--text-muted)">目前尚未有早晚整理報告存檔。今晚 21:00／明早 08:30 GitHub 雷達日報送出後，完整整理報告就會自動同步顯示在這裡（保留近 14 天）。</div>';
      return;
    }}
    listEl.innerHTML = filtered.map(rp => {{
      const kindCls = rp.kind === 'sec' ? 'kind-sec' : 'kind-news';
      const kindLbl = rp.kind === 'sec' ? '📄 SEC 日報' : '📰 新聞日報';
      const tks = (rp.tickers || []).map(tk => {{
        const u = String(tk).toUpperCase();
        return REPORTED_TICKERS.has(u)
          ? `<a class="r-tk mono" href="stocks/${{encodeURIComponent(u)}}.html">${{escHtml(u)}} <span class="r-tk-tag">📊 報告</span></a>`
          : `<span class="r-tk no-report mono">${{escHtml(u)}}</span>`;
      }}).join('');
      return `<article class="dr-card">
        <div class="dr-head">
          <div>
            <h2 class="dr-title">${{escHtml(rp.title || '雷達整理報告')}}</h2>
            <div class="dr-meta">時段：${{escHtml(rp.range || rp.time || '')}}${{rp.used ? ' ｜ 撰寫：' + escHtml(rp.used) : ''}}</div>
          </div>
          <span class="r-chip ${{kindCls}}">${{kindLbl}}</span>
        </div>
        ${{tks ? `<div class="dr-tickers">${{tks}}</div>` : ''}}
        <div class="dr-body">${{renderMarkdownLite(rp.body || '')}}</div>
      </article>`;
    }}).join('');
  }}
  function openStockRadar(ev, tk) {{
    if (ev) {{ ev.preventDefault(); ev.stopPropagation(); }}
    window.location.href = `stocks/${{encodeURIComponent(tk)}}.html#radar`;
  }}

  const radarLampInfoMap = {{}};
  let radarLampTipEl = null;
  let radarLampHideTimer = null;
  function cancelHideRadarLampTip() {{
    if (radarLampHideTimer) {{
      clearTimeout(radarLampHideTimer);
      radarLampHideTimer = null;
    }}
  }}
  function scheduleHideRadarLampTip() {{
    cancelHideRadarLampTip();
    radarLampHideTimer = setTimeout(() => {{
      if (radarLampTipEl) radarLampTipEl.style.display = 'none';
    }}, 180);
  }}
  function hideRadarLampTipNow() {{
    cancelHideRadarLampTip();
    if (radarLampTipEl) radarLampTipEl.style.display = 'none';
  }}
  function getRadarLampTip() {{
    if (!radarLampTipEl) {{
      radarLampTipEl = document.createElement('div');
      radarLampTipEl.id = 'radarLampTip';
      radarLampTipEl.addEventListener('mouseenter', cancelHideRadarLampTip);
      radarLampTipEl.addEventListener('mouseleave', scheduleHideRadarLampTip);
      document.body.appendChild(radarLampTipEl);
      window.addEventListener('scroll', hideRadarLampTipNow, {{ passive: true }});
      window.addEventListener('resize', hideRadarLampTipNow, {{ passive: true }});
    }}
    return radarLampTipEl;
  }}
  function fmtRadarRelTime(tsStr) {{
    const ms = Date.parse(tsStr || '');
    if (isNaN(ms)) return '';
    const diffMin = Math.max(0, Math.round((Date.now() - ms) / 60000));
    if (diffMin < 60) return diffMin <= 1 ? '剛剛' : `${{diffMin}} 分鐘前`;
    const diffHr = Math.floor(diffMin / 60);
    if (diffHr < 24) return `${{diffHr}} 小時前`;
    const d = new Date(ms);
    const mm = String(d.getMonth() + 1).padStart(2, '0');
    const dd = String(d.getDate()).padStart(2, '0');
    return `${{mm}}/${{dd}}`;
  }}
  function fmtRadarTipSummary(s) {{
    const clean = String(s || '').trim().replace(/\\n{{3,}}/g, '\\n\\n');
    return escHtml(clean).replace(/\\*\\*(.+?)\\*\\*/g, '<strong>$1</strong>');
  }}
  function radarDirCls(d) {{
    if (d === '利多') return 'bull';
    if (d === '利空') return 'bear';
    if (d === '中性') return 'neu';
    return 'watch';
  }}
  function showRadarLampTip(lamp, tk) {{
    cancelHideRadarLampTip();
    const info = radarLampInfoMap[tk];
    if (!info) return;
    const tip = getRadarLampTip();
    const {{ isHot, hotEvs, allEvs, parts }} = info;
    const listEvs = isHot ? hotEvs : allEvs;
    const MAX_SHOW = 8;
    const shown = listEvs.slice(0, MAX_SHOW);
    const extraInScope = listEvs.length - shown.length;
    const older7d = isHot ? (allEvs.length - hotEvs.length) : 0;
    const headLeft = isHot ? `🔥 24 小時內：${{hotEvs.length}} 則` : `📡 近 7 天：${{allEvs.length}} 則`;
    const headRight = isHot
      ? `近 7 天共 ${{allEvs.length}} 則（${{parts.join('、')}}）`
      : `${{parts.join('、')}}`;
    const itemsHtml = shown.map((ev, idx) => {{
      const isSec = ev.kind === 'sec';
      const tagCls = isSec ? 'sec' : 'news';
      const tagTxt = isSec ? 'SEC' : '新聞';
      const dirTxt = ev.direction ? `<span class="rlt-dir ${{radarDirCls(ev.direction)}}">${{escHtml(ev.direction)}}</span>` : '';
      const rawTitle = ev.title_zh || ev.title_en || '（無標題）';
      const title = escHtml(rawTitle);
      const rel = fmtRadarRelTime(ev.ts || ev.time || '');
      const srcLink = ev.url ? `<a class="rlt-src" href="${{escHtml(ev.url)}}" target="_blank" rel="noopener">原文 ↗</a>` : '';
      const sumHtml = ev.summary ? `<div class="rlt-summary ${{tagCls}}">${{fmtRadarTipSummary(ev.summary)}}</div>` : '';
      return `<div class="rlt-item"><div class="rlt-row"><span class="rlt-tag ${{tagCls}}">${{idx + 1}}. ${{tagTxt}}</span>${{dirTxt}}<div class="rlt-text">${{title}}${{rel ? `<span class="rlt-time">${{escHtml(rel)}}</span>` : ''}}${{srcLink}}</div></div>${{sumHtml}}</div>`;
    }}).join('');
    let moreHtml = '';
    if (extraInScope > 0) {{
      moreHtml += `<div class="rlt-more">…尚有 ${{extraInScope}} 則未展開</div>`;
    }}
    if (older7d > 0) {{
      moreHtml += `<div class="rlt-more">另有 ${{older7d}} 則近 7 天較早消息，點此查看全部</div>`;
    }}
    const stockRadarUrl = `stocks/${{encodeURIComponent(tk)}}.html#radar`;
    tip.classList.toggle('is-7d', !isHot);
    tip.innerHTML = `<div class="rlt-head"><span>${{headLeft}}</span><span class="rlt-sub">${{escHtml(headRight)}}</span></div><div class="rlt-list">${{itemsHtml}}</div>${{moreHtml}}<div class="rlt-foot"><a href="${{stockRadarUrl}}">前往該股雷達動態分頁 →</a></div>`;
    tip.style.display = 'block';
    tip.scrollTop = 0;
    const rect = lamp.getBoundingClientRect();
    const tw = tip.offsetWidth;
    const th = tip.offsetHeight;
    const pad = 10;
    let left = rect.right + 4;
    if (left + tw > window.innerWidth - pad) {{
      left = Math.max(pad, Math.min(rect.left, window.innerWidth - tw - pad));
    }}
    let top = rect.bottom + 4;
    if (rect.right + 4 + tw <= window.innerWidth - pad && rect.top + th <= window.innerHeight - pad) {{
      top = Math.max(pad, rect.top - 4);
    }} else if (top + th > window.innerHeight - pad) {{
      top = Math.max(pad, rect.top - th - 4);
    }}
    tip.style.left = `${{Math.round(left)}}px`;
    tip.style.top = `${{Math.round(top)}}px`;
  }}

  async function loadPortalCardRadarBadges() {{
    try {{
      const qs = '?t=' + Date.now();
      const [rNews, rSec] = await Promise.all([
        fetch(`${{RADAR_BASE}}/web_feed_news.json${{qs}}`, {{ cache: 'no-store' }}).then(r => r.ok ? r.json() : {{ items: [] }}).catch(() => ({{ items: [] }})),
        fetch(`${{RADAR_BASE}}/web_feed_sec.json${{qs}}`, {{ cache: 'no-store' }}).then(r => r.ok ? r.json() : {{ items: [] }}).catch(() => ({{ items: [] }}))
      ]);
      const nowMs = Date.now();
      const cutoff = nowMs - 7 * 24 * 60 * 60 * 1000;
      const hotCutoff = nowMs - 24 * 60 * 60 * 1000;
      const byTicker = {{}};
      for (const it of [...(rNews.items || []), ...(rSec.items || [])]) {{
        if (it.tier === 'digest') continue;
        const tms = Date.parse(it.ts || it.time || '');
        if (!isNaN(tms) && tms < cutoff) continue;
        const tk = String(it.ticker || '').toUpperCase();
        if (!tk) continue;
        (byTicker[tk] = byTicker[tk] || []).push(it);
      }}
      let litStocks = 0;
      let hotStocks = 0;
      document.querySelectorAll('.stock-card').forEach(card => {{
        const tk = (card.dataset.ticker || '').toUpperCase();
        const evs = byTicker[tk] || [];
        card.dataset.radar7 = String(evs.length);
        const lamp = card.querySelector('.radar-lamp');
        if (!evs.length) {{
          card.dataset.radar24 = '0';
          delete radarLampInfoMap[tk];
          if (lamp) lamp.style.display = 'none';
          return;
        }}
        litStocks++;
        evs.sort((a, b) => String(b.ts || b.time || '').localeCompare(String(a.ts || a.time || '')));
        const hotEvs = evs.filter(x => {{
          const t = Date.parse(x.ts || x.time || '');
          return !isNaN(t) && t >= hotCutoff;
        }});
        const hotCnt = hotEvs.length;
        card.dataset.radar24 = String(hotCnt);
        const isHot = hotCnt > 0;
        if (isHot) hotStocks++;
        const nNews = evs.filter(x => x.kind === 'news').length;
        const nSec = evs.filter(x => x.kind === 'sec').length;
        const parts = [];
        if (nNews) parts.push(`新聞 ${{nNews}} 則`);
        if (nSec) parts.push(`SEC ${{nSec}} 則`);
        if (lamp) {{
          radarLampInfoMap[tk] = {{ isHot, hotEvs, allEvs: evs, parts }};
          lamp.classList.toggle('is-hot', isHot);
          lamp.innerHTML = `<span class="rl-dot"></span><span>${{isHot ? ('24h · ' + hotCnt) : ('7天 · ' + evs.length)}}</span>`;
          lamp.removeAttribute('title');
          if (!lamp.dataset.tipBound) {{
            lamp.dataset.tipBound = '1';
            lamp.addEventListener('mouseenter', () => showRadarLampTip(lamp, tk));
            lamp.addEventListener('mouseleave', scheduleHideRadarLampTip);
            lamp.addEventListener('focus', () => showRadarLampTip(lamp, tk));
            lamp.addEventListener('blur', scheduleHideRadarLampTip);
          }}
          lamp.style.display = 'inline-flex';
        }}
      }});
      const f24Btn = document.getElementById('radar24FilterBtn');
      if (f24Btn) {{
        f24Btn.textContent = `🔥 24h 雷達 (${{hotStocks}})`;
        f24Btn.classList.toggle('has-hot', hotStocks > 0);
      }}
      const fBtn = document.getElementById('radarFilterBtn');
      if (fBtn) fBtn.textContent = `📡 7 天 (${{litStocks}})`;
      if (curMode === 'RADAR7' || curMode === 'RADAR24') applyFilter();
    }} catch (e) {{}}
  }}
  async function loadPortalDailyReports(force = false) {{
    const btn = document.getElementById('portalRadarRefreshBtn');
    const badge = document.getElementById('portalRadarBadge');
    const updEl = document.getElementById('portalRadarUpdated');
    if (btn && force) {{ btn.disabled = true; btn.textContent = '⏳ 更新中…'; }}
    try {{
      const res = await fetch(`${{RADAR_BASE}}/web_daily_reports.json?t=` + Date.now(), {{ cache: 'no-store' }});
      const data = res.ok ? await res.json() : {{ items: [] }};
      pDailyReports = Array.isArray(data.items) ? data.items : [];
      populatePRadarDateSelector(pDailyReports);
      const latestSlots = getLatestRadarSlots(pDailyReports);
      const latestCnt = latestSlots.length
        ? pDailyReports.filter(it => latestSlots.includes(String(it.time || it.ts || '').slice(0, 16))).length
        : pDailyReports.length;
      if (badge) badge.textContent = String(latestCnt);
      if (updEl && data.updated_at) updEl.textContent = `最後同步：${{String(data.updated_at).replace('T', ' ').slice(0, 16)}}`;
      if (curPortalTab === 'radar') renderPortalDailyReports();
    }} catch (e) {{
      if (badge) badge.textContent = '!';
      const cntEl = document.getElementById('portalRadarCount');
      if (cntEl) cntEl.textContent = '早晚報告暫時無法連線，請稍後重試。';
    }} finally {{
      if (btn && force) {{ btn.disabled = false; btn.textContent = '🔄 更新報告'; }}
    }}
  }}
  let pSignalsData = null;
  let curSigFilter = 'ALL';

  function fmtSigPrice(tk, val) {{
    if (typeof val !== 'number') return '—';
    if (/^\\d{{4,6}}[A-Za-z]?$/.test(tk)) {{
      return 'NT$' + (Number.isInteger(val) ? val.toLocaleString('en-US') : val.toLocaleString('en-US', {{ maximumFractionDigits: 2 }}));
    }}
    return '$' + val.toFixed(2);
  }}

  function setSigFilter(mode, btn) {{
    curSigFilter = mode;
    document.querySelectorAll('.sig-fbtn').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    renderPortalSignals();
  }}

  function jumpToSignalCard(tk) {{
    const qBox = document.getElementById('qBox');
    if (qBox) qBox.value = tk;
    curSigFilter = 'ALL';
    document.querySelectorAll('.sig-fbtn').forEach((b, idx) => b.classList.toggle('active', idx === 0));
    renderPortalSignals();
  }}

  function getFundamentalMetaMap() {{
    const m = {{}};
    document.querySelectorAll('#cardsGrid .stock-card').forEach(c => {{
      const tk = (c.dataset.ticker || '').toUpperCase();
      if (!tk) return;
      const badgeEl = c.querySelector('.sc-price-box .badge');
      const secEl = c.querySelector('.sec-pill');
      m[tk] = {{
        action: c.dataset.action || 'WAIT',
        dist: parseFloat(c.dataset.dist || '999'),
        badge: badgeEl ? badgeEl.textContent.trim() : '',
        sector: secEl ? secEl.textContent.trim() : '',
      }};
    }});
    return m;
  }}

  function renderPortalSignals() {{
    const grid = document.getElementById('signalsGrid');
    const cntEl = document.getElementById('sigShownCount');
    const banner = document.getElementById('sigAlertBanner');
    if (!grid || !pSignalsData) return;

    const fundMap = getFundamentalMetaMap();
    const allList = Object.values(pSignalsData.signals || {{}}).map(s => {{
      const fm = fundMap[s.ticker] || null;
      const valAction = fm ? ((fm.action === 'WAIT' && fm.dist <= 5.0) ? 'NEAR' : fm.action) : '';
      const isResonance = (valAction === 'BUY' || valAction === 'NEAR') && (s.signal === 'BUY' || s.signal === 'REBOUND');
      const isOverheat = s.signal === 'BUY' && valAction === 'SELL' && (Boolean(s.chase_warning) || (typeof s.rsi === 'number' && s.rsi >= 70));
      return Object.assign({{}}, s, {{
        valAction,
        valBadge: fm ? fm.badge : '',
        displaySector: (fm && fm.sector) || s.sector || (s.is_tw ? '台股' : '美股'),
        isResonance,
        isOverheat,
      }});
    }});
    const q = (document.getElementById('qBox')?.value || '').trim().toLowerCase();

    // Render transition, resonance & overheat alert banner
    const resList = allList.filter(s => s.isResonance).sort((a,b) => a.ticker.localeCompare(b.ticker));
    const upBuy = allList.filter(s => s.change_dir === 'UP' && s.signal === 'BUY').sort((a,b) => a.ticker.localeCompare(b.ticker));
    const upReb = allList.filter(s => s.change_dir === 'UP' && s.signal === 'REBOUND').sort((a,b) => a.ticker.localeCompare(b.ticker));
    const overheatList = allList.filter(s => s.isOverheat).sort((a,b) => a.ticker.localeCompare(b.ticker));
    const downList = allList.filter(s => s.change_dir === 'DOWN').sort((a,b) => a.ticker.localeCompare(b.ticker));
    const sellNowList = allList.filter(s => s.signal === 'SELL').sort((a,b) => a.ticker.localeCompare(b.ticker));
    if (banner) {{
      const parts = [];
      if (resList.length) {{
        parts.push(`<div class="ab-group"><span class="ab-title">💎 基本面便宜＋技術轉強 (${{resList.length}})：</span>${{resList.map(s => `<a class="ab-chip panic mono" href="javascript:void(0)" onclick="jumpToSignalCard('${{s.ticker}}')">${{s.ticker}}</a>`).join('')}}</div>`);
      }}
      if (upBuy.length) {{
        parts.push(`<div class="ab-group"><span class="ab-title">🟢 今日剛轉多頭買進 (${{upBuy.length}})：</span>${{upBuy.map(s => `<a class="ab-chip entry mono" href="javascript:void(0)" onclick="jumpToSignalCard('${{s.ticker}}')">${{s.ticker}}</a>`).join('')}}</div>`);
      }}
      if (upReb.length) {{
        parts.push(`<div class="ab-group"><span class="ab-title">🔵 今日弱轉強／反彈 (${{upReb.length}})：</span>${{upReb.map(s => `<a class="ab-chip near mono" href="javascript:void(0)" onclick="jumpToSignalCard('${{s.ticker}}')">${{s.ticker}}</a>`).join('')}}</div>`);
      }}
      if (overheatList.length) {{
        parts.push(`<div class="ab-group"><span class="ab-title">🔥 過熱賣出警戒 (${{overheatList.length}})：</span>${{overheatList.map(s => `<a class="ab-chip sell mono" href="javascript:void(0)" onclick="jumpToSignalCard('${{s.ticker}}')">${{s.ticker}}</a>`).join('')}}</div>`);
      }}
      if (downList.length) {{
        parts.push(`<div class="ab-group"><span class="ab-title">🔴 今日剛轉弱 (${{downList.length}})：</span>${{downList.map(s => `<a class="ab-chip sell mono" href="javascript:void(0)" onclick="jumpToSignalCard('${{s.ticker}}')">${{s.ticker}}</a>`).join('')}}</div>`);
      }} else if (sellNowList.length) {{
        parts.push(`<div class="ab-group"><span class="ab-title">🔴 弱勢避開中 (${{sellNowList.length}})：</span>${{sellNowList.map(s => `<a class="ab-chip sell mono" href="javascript:void(0)" onclick="jumpToSignalCard('${{s.ticker}}')">${{s.ticker}}</a>`).join('')}}</div>`);
      }}
      if (parts.length) {{
        banner.innerHTML = parts.join('');
        banner.style.display = 'flex';
      }} else {{
        banner.style.display = 'none';
      }}
    }}

    let list = allList.filter(s => {{
      if (curSigFilter === 'RESONANCE' && !s.isResonance) return false;
      if (curSigFilter === 'OVERHEAT' && !s.isOverheat) return false;
      if (curSigFilter === 'CHANGED' && s.change_dir === 'NONE') return false;
      if (curSigFilter === 'BUY' && s.signal !== 'BUY') return false;
      if (curSigFilter === 'REBOUND' && s.signal !== 'REBOUND') return false;
      if (curSigFilter === 'WAIT' && s.signal !== 'WAIT') return false;
      if (curSigFilter === 'SELL' && s.signal !== 'SELL') return false;
      if (q) {{
        const hay = `${{s.ticker}} ${{s.name}} ${{s.displaySector}} ${{s.signal_label}} ${{s.macd_label}} ${{s.valBadge}}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }}
      return true;
    }});

    const sortMode = document.getElementById('sigSortSel')?.value || 'CHANGED';
    const sigOrder = {{ BUY: 0, REBOUND: 1, WAIT: 2, SELL: 3 }};
    const chgOrder = {{ UP: 0, DOWN: 1, NONE: 2 }};
    list.sort((a, b) => {{
      if (sortMode === 'CHANGED') {{
        const s = sigOrder[a.signal] - sigOrder[b.signal];
        if (s !== 0) return s;
        const c = chgOrder[a.change_dir] - chgOrder[b.change_dir];
        if (c !== 0) return c;
        return a.ticker.localeCompare(b.ticker);
      }}
      if (sortMode === 'BUY_FIRST') {{
        const r = (b.isResonance ? 1 : 0) - (a.isResonance ? 1 : 0);
        if (r !== 0) return r;
        const s = sigOrder[a.signal] - sigOrder[b.signal];
        if (s !== 0) return s;
        return a.ticker.localeCompare(b.ticker);
      }}
      if (sortMode === 'RSI_DESC') return (b.rsi || 0) - (a.rsi || 0);
      if (sortMode === 'RET3M_DESC') return (b.ret_3m_pct || -999) - (a.ret_3m_pct || -999);
      return a.ticker.localeCompare(b.ticker);
    }});

    if (cntEl) cntEl.textContent = `顯示 ${{list.length}} / ${{allList.length}} 檔`;
    if (!list.length) {{
      grid.innerHTML = `<div class="radar-card" style="grid-column:1/-1;text-align:center;color:var(--text-muted)">目前篩選條件下沒有符合的股票。</div>`;
      return;
    }}

    grid.innerHTML = list.map(s => {{
      const dot = s.signal === 'BUY' ? '🟢' : (s.signal === 'REBOUND' ? '🔵' : (s.signal === 'SELL' ? '🔴' : '🟡'));
      const tvUrl = `https://www.tradingview.com/chart/?symbol=${{encodeURIComponent(s.tv_symbol || s.ticker)}}`;
      const dayColor = s.change_pct >= 0 ? 'var(--green)' : 'var(--red)';
      const r3Color = s.ret_3m_pct >= 0 ? 'var(--green)' : 'var(--red)';
      const valIcon = s.valAction === 'BUY' ? '💎' : (s.valAction === 'NEAR' ? '🟡' : (s.valAction === 'SELL' ? '🔥' : '⚖️'));
      const valPill = s.valBadge
        ? `<span class="sig-val-pill val-${{s.valAction || 'WAIT'}}">${{valIcon}} 基本面：${{escHtml(s.valBadge)}}</span>`
        : '';
      const chaseHtml = s.chase_warning && s.chase_text
        ? `<div class="sig-chase">${{escHtml(s.chase_text)}}</div>`
        : '';
      const repLink = s.has_report
        ? `<a class="sig-link" href="stocks/${{encodeURIComponent(s.ticker)}}.html">📊 研究報告</a>`
        : `<span style="font-size:11.5px;color:var(--amber);font-weight:700">⭐ 自選觀察</span>`;
      return `
      <div class="sig-card sig-${{s.signal}}">
        <div class="sig-top">
          <div class="sig-id">
            <div class="sig-title-row">
              <span class="sig-tk mono">${{escHtml(s.ticker)}}</span>
              <span class="sig-name">${{escHtml(s.name || '')}}</span>
            </div>
            <div class="sig-sub-row">
              <span class="sig-sec">${{escHtml(s.displaySector)}}</span>
              ${{valPill}}
            </div>
          </div>
          <span class="sig-badge sig-${{s.signal}}">${{dot}} ${{escHtml(s.signal_label)}}</span>
        </div>
        <div class="sig-change dir-${{s.change_dir}}">${{escHtml(s.change_text)}}</div>
        ${{chaseHtml}}
        <div class="sig-metrics mono">
          <span>收盤 <strong>${{fmtSigPrice(s.ticker, s.close)}}</strong> <span style="font-size:12px;color:${{dayColor}}">(${{s.change_pct >= 0 ? '+' : ''}}${{s.change_pct.toFixed(2)}}%)</span></span>
          <span>停損價 <strong>${{fmtSigPrice(s.ticker, s.stop_price)}}</strong> <span style="font-size:12px;color:var(--text-muted)">(${{s.stop_pct.toFixed(1)}}%)</span></span>
        </div>
        <div class="sig-3m mono" style="color:${{r3Color}}">3 個月 ${{s.ret_3m_pct >= 0 ? '+' : ''}}${{s.ret_3m_pct.toFixed(1)}}%</div>
        <div class="sig-ind-row">
          <span class="sig-ind tone-${{s.ma_tone}}">均線 ${{escHtml(s.ma_label)}}</span>
          <span class="sig-ind tone-${{s.rsi_tone}} mono">RSI ${{escHtml(s.rsi_label)}}</span>
          <span class="sig-ind tone-${{s.macd_tone}}">MACD ${{escHtml(s.macd_label)}}</span>
          ${{s.vol_label ? `<span class="sig-ind tone-${{s.vol_tone || 'muted'}} mono">量 ${{escHtml(s.vol_label)}}</span>` : ''}}
        </div>
        <div class="sig-summary">${{escHtml(s.summary)}}</div>
        <div class="sig-foot">
          <span class="mono">${{escHtml(s.date)}} 收盤</span>
          <div class="sig-links">
            <button type="button" class="sig-chart-btn" onclick="openPortalTvModal('${{escHtml(s.tv_symbol || s.ticker)}}', '${{escHtml(s.ticker)}}', '${{escHtml((s.name || '').replace(/'/g, ''))}}')">📈 看K線</button>
            ${{repLink}}
            <a class="sig-link" href="${{tvUrl}}" target="_blank" rel="noopener" title="開新分頁到 TradingView">TV ↗</a>
          </div>
        </div>
      </div>`;
    }}).join('');
  }}

  async function loadPortalTechSignals() {{
    try {{
      const res = await fetch('data/signals.json?t=' + Date.now(), {{ cache: 'no-store' }});
      if (!res.ok) return;
      pSignalsData = await res.json();
      const map = pSignalsData.signals || {{}};
      const allList = Object.values(map);
      const upBuyCnt = allList.filter(s => s.change_dir === 'UP' && s.signal === 'BUY').length;
      const buyCnt = allList.filter(s => s.signal === 'BUY').length;
      const badge = document.getElementById('portalSigBadge');
      if (badge) badge.textContent = upBuyCnt > 0 ? `🟢${{buyCnt}} (⚡${{upBuyCnt}}新)` : `🟢${{buyCnt}} / ${{allList.length}}`;
      const noteEl = document.getElementById('sigRuleNote');
      if (noteEl && pSignalsData.rule_note) noteEl.textContent = '📌 規則：' + pSignalsData.rule_note;
      const updEl = document.getElementById('sigUpdatedAt');
      if (updEl && pSignalsData.updated_at) updEl.textContent = '更新：' + pSignalsData.updated_at;

      document.querySelectorAll('#cardsGrid .stock-card').forEach(card => {{
        const tk = (card.dataset.ticker || '').toUpperCase();
        const s = map[tk];
        const pill = card.querySelector('.sc-tech-pill');
        if (!s || !pill) return;
        const dot = s.signal === 'BUY' ? '🟢' : (s.signal === 'REBOUND' ? '🔵' : (s.signal === 'SELL' ? '🔴' : '🟡'));
        const bolt = s.change_dir === 'UP' ? ' ↑' : (s.change_dir === 'DOWN' ? ' ↓' : '');
        pill.className = `sc-tech-pill sig-${{s.signal}}`;
        pill.textContent = `K線 ${{dot}} ${{s.signal_label}}${{bolt}}`;
        pill.title = `${{s.change_text}}｜停損 ${{fmtSigPrice(tk, s.stop_price)}} (${{s.stop_pct}}%)｜RSI ${{s.rsi_label}}｜MACD ${{s.macd_label}}${{s.chase_warning ? '｜' + s.chase_text : ''}}`;
        pill.style.display = 'inline-block';
      }});

      if (curPortalTab === 'signals') renderPortalSignals();
    }} catch (e) {{}}
  }}

  function openPortalTvModal(tvSymbol, ticker, name) {{
    const modal = document.getElementById('tvModal');
    const titleEl = document.getElementById('tvModalTitle');
    const extEl = document.getElementById('tvModalExt');
    const body = document.getElementById('tvModalBody');
    if (!modal || !body) return;
    if (titleEl) titleEl.innerHTML = `<span class="mono">${{escHtml(ticker)}}</span><span style="font-weight:600;color:var(--text-muted);font-size:13.5px">${{escHtml(name)}}</span>`;
    if (extEl) extEl.href = `https://www.tradingview.com/chart/?symbol=${{encodeURIComponent(tvSymbol || ticker)}}`;
    body.innerHTML = '';
    const theme = document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark';
    const container = document.createElement('div');
    container.className = 'tradingview-widget-container';
    container.style.cssText = 'height:100%;width:100%';
    const inner = document.createElement('div');
    inner.className = 'tradingview-widget-container__widget';
    inner.style.cssText = 'height:calc(100% - 32px);width:100%';
    container.appendChild(inner);
    const script = document.createElement('script');
    script.type = 'text/javascript';
    script.async = true;
    script.src = 'https://s3.tradingview.com/external-embedding/embed-widget-advanced-chart.js';
    script.textContent = JSON.stringify({{
      autosize: true,
      symbol: tvSymbol || ticker,
      interval: 'D',
      timezone: 'Asia/Taipei',
      theme: theme,
      style: '1',
      locale: 'zh_TW',
      allow_symbol_change: false,
      calendar: false,
      studies: ['STD;Bollinger_Bands', 'STD;RSI', 'STD;MACD'],
      support_host: 'https://www.tradingview.com'
    }});
    container.appendChild(script);
    body.appendChild(container);
    modal.classList.add('open');
    document.body.style.overflow = 'hidden';
  }}

  function closePortalTvModal() {{
    const modal = document.getElementById('tvModal');
    const body = document.getElementById('tvModalBody');
    if (modal) modal.classList.remove('open');
    if (body) body.innerHTML = '';
    document.body.style.overflow = '';
  }}

  document.addEventListener('keydown', e => {{
    if (e.key === 'Escape') closePortalTvModal();
  }});

  function setPDigestSlot(s, btn) {{
    pDigestSlot = s;
    document.querySelectorAll('.df-slot').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    renderPortalUsDigest();
  }}
  function onPDigestDateChange() {{
    const sel = document.getElementById('portalDigestDateSel');
    pDigestDate = sel ? sel.value : 'LATEST';
    renderPortalUsDigest();
  }}
  function getPDigestSlotCode(it) {{
    if (it.slot_code === 'AM' || it.slot_code === 'PM') return it.slot_code;
    const s = String(it.slot || it.name || it.title || '');
    if (s.includes('早')) return 'AM';
    if (s.includes('晚')) return 'PM';
    return '';
  }}
  function populatePDigestDateSelector(items) {{
    const sel = document.getElementById('portalDigestDateSel');
    if (!sel) return;
    const dates = [];
    for (const it of items) {{
      const d = String(it.date || it.time || '').slice(0, 10);
      if (d && !dates.includes(d)) dates.push(d);
    }}
    const opts = ['<option value="LATEST">📅 最新早晚（預設）</option>'];
    for (const d of dates) {{
      opts.push(`<option value="${{escHtml(d)}}">📅 ${{escHtml(d)}}</option>`);
    }}
    opts.push(`<option value="ALL">📅 全部（共 ${{items.length}} 份）</option>`);
    sel.innerHTML = opts.join('');
    sel.value = pDigestDate;
    if (!sel.value) {{ pDigestDate = 'LATEST'; sel.value = 'LATEST'; }}
  }}
  function renderDigestMarkdown(md) {{
    const lines = String(md || '').replace(/\\r\\n/g, '\\n').split('\\n');
    let out = [];
    let inUl = false;
    let atTop = true;
    function inlineFmt(str) {{
      let s = escHtml(str);
      s = s.replace(/\\[([^\\]]+)\\]\\((https?:\\/\\/[^\\s)]+)\\)/g, '<a href="$2" target="_blank" rel="noopener">$1 ↗</a>');
      s = s.replace(/\\*\\*(.+?)\\*\\*/g, '<strong>$1</strong>');
      s = s.replace(/`([^`]+)`/g, '<code class="mono" style="background:var(--card-2);padding:1px 5px;border-radius:4px">$1</code>');
      return s;
    }}
    for (const raw of lines) {{
      const line = raw.trim().replace(/^(\\s*#{{1,3}}\\s+\\d+)\\\\\\./, '$1.').replace(/^(\\d+)\\\\\\./, '$1.');
      if (!line) {{
        if (inUl) {{ out.push('</ul>'); inUl = false; }}
        continue;
      }}
      if (atTop) {{
        const plain = line.replace(/^#+\\s*/, '').replace(/\\*\\*/g, '').trim();
        if (/^(?:[🌅🌃🌙☀️]+\\s*)?(?:早晨|夜間|晚間|早盤|晚盤)掃描/.test(plain)
          || /^\\d{{4}}[\\/\\-]\\d{{2}}[\\/\\-]\\d{{2}}(?:\\s*[｜|]\\s*\\d{{2}}:\\d{{2}})?$/.test(plain)
          || /^美股市場每日摘要$/.test(plain)) {{
          continue;
        }}
        atTop = false;
      }}
      const plainHeading = line.replace(/^#+\\s*/, '').replace(/\\*\\*/g, '').trim();
      if (/^資料說明(?:$|[\\s：:])/.test(plainHeading)) {{
        if (inUl) {{ out.push('</ul>'); inUl = false; }}
        while (out.length && out[out.length - 1] === '<hr>') out.pop();
        break;
      }}
      if (line === '---' || line === '***' || line === '___') {{
        if (inUl) {{ out.push('</ul>'); inUl = false; }}
        out.push('<hr>');
      }} else if (line.startsWith('### ')) {{
        if (inUl) {{ out.push('</ul>'); inUl = false; }}
        out.push(`<h3>${{inlineFmt(line.slice(4))}}</h3>`);
      }} else if (line.startsWith('## ')) {{
        if (inUl) {{ out.push('</ul>'); inUl = false; }}
        out.push(`<h2>${{inlineFmt(line.slice(3))}}</h2>`);
      }} else if (line.startsWith('# ')) {{
        if (inUl) {{ out.push('</ul>'); inUl = false; }}
        out.push(`<h1>${{inlineFmt(line.slice(2))}}</h1>`);
      }} else if (/^[-*•]\\s+/.test(line)) {{
        if (!inUl) {{ out.push('<ul>'); inUl = true; }}
        out.push(`<li>${{inlineFmt(line.replace(/^[-*•]\\s+/, ''))}}</li>`);
      }} else if (/^(?:\\*\\*)?分析[：:](?:\\*\\*)?\\s*/.test(line)) {{
        if (inUl) {{ out.push('</ul>'); inUl = false; }}
        const rest = line.replace(/^(?:\\*\\*)?分析[：:](?:\\*\\*)?\\s*/, '');
        out.push(`<div class="dg-analysis"><span class="dg-analysis-tag">💡 分析</span>${{inlineFmt(rest)}}</div>`);
      }} else if (/^(?:\\*\\*)?來源[：:](?:\\*\\*)?\\s*/.test(line)) {{
        if (inUl) {{ out.push('</ul>'); inUl = false; }}
        const rest = line.replace(/^(?:\\*\\*)?來源[：:](?:\\*\\*)?\\s*/, '');
        out.push(`<div class="dg-source">來源：${{inlineFmt(rest)}}</div>`);
      }} else {{
        if (inUl) {{ out.push('</ul>'); inUl = false; }}
        out.push(`<p>${{inlineFmt(line)}}</p>`);
      }}
    }}
    if (inUl) out.push('</ul>');
    return out.join('');
  }}
  function formatTaipeiTime(val) {{
    if (!val) return '';
    const s = String(val).trim();
    const d = new Date(s);
    if (!isNaN(d.getTime()) && /T\\d{{2}}:\\d{{2}}/.test(s)) {{
      const parts = new Intl.DateTimeFormat('en-CA', {{
        timeZone: 'Asia/Taipei',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false
      }}).formatToParts(d);
      const map = {{}};
      for (const p of parts) map[p.type] = p.value;
      const hh = map.hour === '24' ? '00' : map.hour;
      return `${{map.year}}-${{map.month}}-${{map.day}} ${{hh}}:${{map.minute}}`;
    }}
    return s.replace('T', ' ').slice(0, 16);
  }}
  function renderPortalUsDigest() {{
    const listEl = document.getElementById('portalDigestList');
    const cntEl = document.getElementById('portalDigestCount');
    if (!listEl) return;
    const kw = (document.getElementById('qBox').value || '').trim().toLowerCase();
    const dateFiltered = pDigestDate === 'ALL'
      ? pUsDigests
      : (pDigestDate === 'LATEST'
        ? pUsDigests.slice(0, 2)
        : pUsDigests.filter(it => String(it.date || it.time || '').slice(0, 10) === pDigestDate));
    const filtered = dateFiltered.filter(it => {{
      if (pDigestSlot !== 'ALL' && getPDigestSlotCode(it) !== pDigestSlot) return false;
      if (kw) {{
        const hay = `${{it.title || ''}} ${{it.name || ''}} ${{it.body || ''}}`.toLowerCase();
        if (!hay.includes(kw)) return false;
      }}
      return true;
    }});
    const scopeLbl = pDigestDate === 'LATEST'
      ? '最新早／晚兩輪，可由右側選單切換歷史日期'
      : (pDigestDate === 'ALL' ? '全部已同步摘要' : `${{pDigestDate}} 當日`);
    const slotLbl = pDigestSlot === 'AM' ? '・僅看早上' : (pDigestSlot === 'PM' ? '・僅看晚上' : '');
    if (cntEl) cntEl.textContent = `顯示 ${{filtered.length}} / ${{dateFiltered.length}} 份美股摘要（${{scopeLbl}}${{slotLbl}}）`;
    if (!filtered.length) {{
      listEl.innerHTML = pUsDigests.length
        ? '<div class="dr-card" style="color:var(--text-muted)">沒有符合篩選條件的早晚美股摘要。</div>'
        : '<div class="dr-card" style="color:var(--text-muted)">目前尚未載入早晚美股摘要。</div>';
      return;
    }}
    listEl.innerHTML = filtered.map(it => {{
      const sc = getPDigestSlotCode(it);
      const slotCls = sc === 'AM' ? 'slot-am' : 'slot-pm';
      const slotTag = sc === 'AM' ? '🌅 早上' : (sc === 'PM' ? '🌙 晚上' : '📄 摘要');
      const docLink = it.url ? `<a class="dr-doc-link" href="${{escHtml(it.url)}}" target="_blank" rel="noopener">開啟 Google 文件 ↗</a>` : '';
      const modStr = it.modified ? formatTaipeiTime(it.modified) : (it.time || '');
      return `<article class="dr-card">
        <div class="dr-head">
          <div>
            <h2 class="dr-title">${{escHtml(it.title || it.name || '美股市場每日摘要')}}</h2>
            <div class="dr-meta">日期：${{escHtml(it.date || '')}}${{modStr ? ' ｜ 更新：' + escHtml(modStr) : ''}}</div>
          </div>
          <div class="dr-head-right">
            ${{docLink}}
            <span class="r-chip ${{slotCls}}">${{slotTag}}</span>
          </div>
        </div>
        <div class="dr-body">${{renderDigestMarkdown(it.body || '')}}</div>
      </article>`;
    }}).join('');
  }}
  function mergeDigestItems(incoming, existing) {{
    const seen = new Set();
    const merged = [];
    for (const it of [...(incoming || []), ...(existing || [])]) {{
      const key = it && (it.id || `${{it.date || ''}}_${{it.slot_code || it.slot || ''}}_${{it.title || ''}}`);
      if (!key || seen.has(key)) continue;
      seen.add(key);
      merged.push(it);
    }}
    merged.sort((a, b) => {{
      const da = String(a.date || '');
      const db = String(b.date || '');
      if (da !== db) return db.localeCompare(da);
      const sa = (a.slot_code === 'PM' || a.slot === '晚上') ? 1 : 0;
      const sb = (b.slot_code === 'PM' || b.slot === '晚上') ? 1 : 0;
      if (sa !== sb) return sb - sa;
      return String(b.modified || '').localeCompare(String(a.modified || ''));
    }});
    return merged;
  }}
  function loadPortalUsDigestFullBg(force = false) {{
    if (!US_DIGEST_API || pDigestFullLoading) return;
    pDigestFullLoading = true;
    const sep = US_DIGEST_API.includes('?') ? '&' : '?';
    const url = `${{US_DIGEST_API}}${{sep}}${{force ? 'nocache=1&' : ''}}t=${{Date.now()}}`;
    fetch(url, {{ cache: 'no-store' }})
      .then(res => (res.ok ? res.json() : null))
      .then(liveData => {{
        if (!liveData || !Array.isArray(liveData.items) || !liveData.items.length) return;
        pUsDigests = mergeDigestItems(liveData.items, pUsDigests);
        pDigestFullLoaded = true;
        pDigestLastSyncMs = Date.now();
        populatePDigestDateSelector(pUsDigests);
        const badge = document.getElementById('portalDigestBadge');
        if (badge) badge.textContent = String(Math.min(2, pUsDigests.length));
        const updEl = document.getElementById('portalDigestUpdated');
        if (updEl && liveData.updated_at) {{
          updEl.textContent = `最後同步：${{formatTaipeiTime(liveData.updated_at)}}（Google 文件即時同步）`;
        }}
        if (curPortalTab === 'digest') renderPortalUsDigest();
      }})
      .catch(() => {{}})
      .finally(() => {{ pDigestFullLoading = false; }});
  }}
  function maybeAutoSyncUsDigest() {{
    if (!US_DIGEST_API || pDigestSyncing) return;
    if (!pDigestLastSyncMs || (Date.now() - pDigestLastSyncMs) >= DIGEST_STALE_MS) {{
      loadPortalUsDigest(false);
    }}
  }}
  async function loadPortalUsDigest(force = false) {{
    if (pDigestSyncing && !force) return;
    pDigestSyncing = true;
    const btn = document.getElementById('portalDigestRefreshBtn');
    const badge = document.getElementById('portalDigestBadge');
    const updEl = document.getElementById('portalDigestUpdated');
    if (btn) {{ btn.disabled = true; btn.textContent = '⏳ 同步中…'; }}
    const applyDigestPayload = (data, sourceLabel, mergeMode = false) => {{
      if (!data || !Array.isArray(data.items) || !data.items.length) return false;
      pUsDigests = mergeMode ? mergeDigestItems(data.items, pUsDigests) : data.items;
      populatePDigestDateSelector(pUsDigests);
      if (badge) badge.textContent = String(Math.min(2, pUsDigests.length));
      if (updEl && data.updated_at) {{
        updEl.textContent = `最後同步：${{formatTaipeiTime(data.updated_at)}}${{sourceLabel ? '（' + sourceLabel + '）' : ''}}`;
      }}
      if (curPortalTab === 'digest') renderPortalUsDigest();
      return true;
    }};
    try {{
      if (!force && !pUsDigests.length) {{
        try {{
          const resLocal = await fetch('data/us_digest.json?t=' + Date.now(), {{ cache: 'no-store' }});
          if (resLocal.ok) {{
            const localData = await resLocal.json();
            applyDigestPayload(localData, US_DIGEST_API ? '靜態快取・即時同步中…' : '靜態快取', false);
          }}
        }} catch (e) {{}}
      }}
      if (US_DIGEST_API) {{
        const sep = US_DIGEST_API.includes('?') ? '&' : '?';
        // 第一階段：只抓最新早＋晚 2 份（小於 GAS 快取上限、1~5 秒完成），避免 28 份超時或被平板中斷
        const fastUrl = `${{US_DIGEST_API}}${{sep}}limit=2&${{force ? 'nocache=1&' : ''}}t=${{Date.now()}}`;
        const resFast = await fetch(fastUrl, {{ cache: 'no-store' }});
        if (!resFast.ok) throw new Error('HTTP ' + resFast.status);
        const fastData = await resFast.json();
        const ok = applyDigestPayload(fastData, 'Google 文件即時同步', pUsDigests.length > 0);
        if (ok) {{
          pDigestLastSyncMs = Date.now();
          // 第二階段：背景補齊歷史日期（不卡住畫面與更新按鈕）
          if (!pDigestFullLoaded || force) {{
            loadPortalUsDigestFullBg(force);
          }}
        }}
      }} else if (force) {{
        const resLocal = await fetch('data/us_digest.json?t=' + Date.now(), {{ cache: 'no-store' }});
        if (resLocal.ok) {{
          const localData = await resLocal.json();
          applyDigestPayload(localData, '靜態快取', false);
        }}
      }}
    }} catch (e) {{
      if (!pUsDigests.length) {{
        if (badge) badge.textContent = '!';
        const cntEl = document.getElementById('portalDigestCount');
        if (cntEl) cntEl.textContent = '早晚美股摘要暫時無法連線，請稍後重試。';
      }} else if (updEl && !pDigestLastSyncMs) {{
        updEl.textContent = '即時同步失敗，目前顯示舊快取（請點「更新摘要」重試）';
      }}
    }} finally {{
      pDigestSyncing = false;
      if (btn) {{ btn.disabled = false; btn.textContent = '🔄 更新摘要'; }}
    }}
  }}

  let pEventsData = null;
  let pEventResultsMap = {{}};
  let evRange = '7D';
  let evTier = 'A';
  let evFocus = 'ALL';
  let evCat = 'ALL';
  let evShowDetails = true;

  function setEvTier(t, btn) {{
    evTier = t;
    document.querySelectorAll('.ev-tbtn').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    else {{
      const mapId = t === 'A' ? 'evTierBtnA' : (t === 'AB' ? 'evTierBtnAB' : 'evTierBtnALL');
      document.getElementById(mapId)?.classList.add('active');
    }}
    renderPortalEvents();
  }}

  function getEventTier(ev, meta) {{
    const txt = `${{ev.event || ''}} ${{(ev.detail && ev.detail.title) || ''}}`;
    // Respect explicit manual tags if written in report
    if (/[\\[【]甲級[\\]】]|^甲級[：:]/.test(txt)) return {{ tier: 'A', label: '🔴 甲級', tip: '報告手動標註甲級' }};
    if (/[\\[【]乙級[\\]】]|^乙級[：:]/.test(txt)) return {{ tier: 'B', label: '🟡 乙級', tip: '報告手動標註乙級' }};
    if (/[\\[【]丙級[\\]】]|^丙級[：:]/.test(txt)) return {{ tier: 'C', label: '⚪ 丙級', tip: '報告手動標註丙級' }};

    // Tier C: Ex-dividend / fiscal quarter-end noise
    if (ev.category === 'dividend' && (/除息|配息|股利/.test(txt) || ev.date_note === '除息日')) {{
      return {{ tier: 'C', label: '⚪ 丙級', tip: '除息／配息例行事件（預設隱藏）' }};
    }}
    if (/會計季度結束|財季結束|季度結束|季底結帳/.test(txt)) {{
      return {{ tier: 'C', label: '⚪ 丙級', tip: '會計季底結帳日，尚未公布財報（預設隱藏）' }};
    }}

    const isLowImpact = /研討會|論壇|展覽|博覽會|CES|Computex|退休|股東會/.test(txt);
    const isHighImpact = ev.category === 'earnings' || /關稅|301|232|出口管制|FDA|裁決|判決|最高法院|反壟斷|併購|收購|合併|出售|分拆|法案|抵稅|投資抵減|融資|貸款|破產|違約|解約|量產|出貨|大客戶|合約|訂單|停工|審查|聽證會|禁令|財報|法說|業績|財測|10-K|10-Q/.test(txt);
    const m = meta || getStockLiveMeta(ev.ticker);
    const isFocused = Boolean(ev.is_holding) || m.valKey === 'BUY' || m.valKey === 'NEAR';

    if (isFocused && isHighImpact && !isLowImpact) {{
      return {{ tier: 'A', label: '🔴 甲級', tip: '持股或試單／快到試單區之高衝擊事件' }};
    }}
    if (isLowImpact && !isFocused) {{
      return {{ tier: 'C', label: '⚪ 丙級', tip: '非核心標的之一般性會議／人事事件' }};
    }}
    return {{ tier: 'B', label: '🟡 乙級', tip: '觀察名單重大事件，或核心標的一般里程碑' }};
  }}

  function toggleEvDetails() {{
    evShowDetails = !evShowDetails;
    const btn = document.getElementById('evDetailToggleBtn');
    if (btn) {{
      btn.classList.toggle('active', evShowDetails);
      btn.textContent = evShowDetails ? '📖 背景詳情：開' : '📖 背景詳情：關';
    }}
    renderPortalEvents();
  }}

  function setEvRange(r, btn) {{
    evRange = r;
    document.querySelectorAll('.ev-rbtn').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    renderPortalEvents();
  }}
  function setEvFocus(f, btn) {{
    evFocus = f;
    document.querySelectorAll('.ev-fbtn').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    renderPortalEvents();
  }}
  function setEvCat(c, btn) {{
    evCat = c;
    document.querySelectorAll('.ev-cbtn').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    renderPortalEvents();
  }}
  function getTaipeiTodayIso() {{
    const now = new Date();
    const tw = new Date(now.getTime() + (now.getTimezoneOffset() + 480) * 60000);
    const y = tw.getFullYear();
    const m = String(tw.getMonth() + 1).padStart(2, '0');
    const d = String(tw.getDate()).padStart(2, '0');
    return `${{y}}-${{m}}-${{d}}`;
  }}
  function addDaysIso(iso, days) {{
    const [y, m, d] = iso.split('-').map(Number);
    const dt = new Date(Date.UTC(y, m - 1, d + days));
    return dt.toISOString().slice(0, 10);
  }}
  function diffDaysIso(a, b) {{
    const [ay, am, ad] = a.split('-').map(Number);
    const [by, bm, bd] = b.split('-').map(Number);
    return Math.round((Date.UTC(ay, am - 1, ad) - Date.UTC(by, bm - 1, bd)) / 86400000);
  }}
  function fmtDayHeading(iso, todayIso) {{
    const [y, m, d] = iso.split('-').map(Number);
    const wd = ['週日','週一','週二','週三','週四','週五','週六'][new Date(Date.UTC(y, m - 1, d)).getUTCDay()];
    const diff = diffDaysIso(iso, todayIso);
    let rel = '';
    let pillCls = '';
    if (diff === 0) {{ rel = '今天'; pillCls = 'is-today'; }}
    else if (diff === 1) {{ rel = '明天'; pillCls = 'is-soon'; }}
    else if (diff === 2) {{ rel = '後天'; pillCls = 'is-soon'; }}
    else if (diff > 2) {{ rel = `${{diff}} 天後`; pillCls = diff <= 7 ? 'is-soon' : ''; }}
    else {{ rel = `${{-diff}} 天前`; pillCls = 'is-past'; }}
    return {{ label: `${{iso}}（${{wd}}）`, rel, pillCls }};
  }}
  function getStockLiveMeta(ticker) {{
    const card = document.querySelector(`.stock-card[data-ticker="${{ticker}}"]`);
    if (!card) return {{ valKey: 'NONE', valLabel: '', price: '', chg: '', chgCls: '' }};
    const act = card.dataset.action || 'WAIT';
    const dist = parseFloat(card.dataset.dist || '999');
    let valKey = act;
    let valLabel = act === 'BUY' ? '試單' : (act === 'SELL' ? '過熱' : '觀望');
    if (act === 'WAIT' && dist > 0 && dist <= 5.0) {{
      valKey = 'NEAR';
      valLabel = `快到試單 +${{dist.toFixed(1)}}%`;
    }}
    const priceEl = card.querySelector('.sc-cur');
    const chgEl = card.querySelector('.sc-chg');
    return {{
      valKey,
      valLabel,
      price: priceEl ? priceEl.textContent.trim() : '',
      chg: chgEl ? chgEl.textContent.trim() : '',
      chgCls: chgEl ? (chgEl.classList.contains('up') ? 'up' : (chgEl.classList.contains('down') ? 'down' : '')) : '',
    }};
  }}
  function evCategoryMeta(cat) {{
    if (cat === 'earnings') return {{ label: '📊 財報 / 法說', cls: 'cat-earnings' }};
    if (cat === 'policy') return {{ label: '⚖️ 法規 / 訴訟', cls: 'cat-policy' }};
    if (cat === 'dividend') return {{ label: '💰 除息 / 營收', cls: 'cat-dividend' }};
    return {{ label: '🚀 營運 / 會議', cls: 'cat-milestone' }};
  }}
  function renderEventCardHtml(ev) {{
    const meta = getStockLiveMeta(ev.ticker);
    const cm = evCategoryMeta(ev.category);
    const tm = getEventTier(ev, meta);
    const tierHtml = `<span class="ev-tier tier-${{tm.tier}}" title="${{escHtml(tm.tip)}}">${{tm.label}}</span>`;
    const holdHtml = ev.is_holding ? '<span class="ev-hold-badge">★ 持股</span>' : '';
    const valHtml = meta.valLabel ? `<span class="sig-val-pill val-${{meta.valKey}}">${{escHtml(meta.valLabel)}}</span>` : '';
    const priceHtml = meta.price ? `<span class="ev-price-tag">${{escHtml(meta.price)}} <span class="${{meta.chgCls}}">${{escHtml(meta.chg)}}</span></span>` : '';
    const srcHtml = ev.source === 'yahoo'
      ? '<span class="ev-src is-yahoo">📡 Yahoo 自動補齊</span>'
      : (ev.source === 'tracking'
        ? '<span class="ev-src">📝 追蹤清單同步</span>'
        : '<span class="ev-src">📘 研究報告</span>');
    const noteHtml = ev.date_note ? `<span class="ev-src">${{escHtml(ev.date_note)}}</span>` : '';
    let yfDiffHtml = '';
    if (ev.source === 'report' && ev.yahoo_date && ev.yahoo_date !== ev.sort_date) {{
      yfDiffHtml = `<span class="ev-yf-diff" title="Yahoo Finance 最新顯示日期與研究報告不同">📡 Yahoo 排程：${{escHtml(ev.yahoo_date)}}</span>`;
    }}
    let dateSub = '';
    if (ev.date_kind === 'fuzzy') {{
      dateSub = `區間標註：<strong>${{escHtml(ev.date_raw)}}</strong>（預估涵蓋 ${{escHtml(ev.window_start)}} ～ ${{escHtml(ev.window_end)}}）`;
    }} else if (ev.date_raw && ev.date_raw !== ev.sort_date) {{
      dateSub = `原文日期：${{escHtml(ev.date_raw)}}`;
    }}
    const subHtml = ev.company_subtitle ? `<div class="ev-co-sub">${{escHtml(ev.company_subtitle)}}</div>` : '';
    let detailHtml = '';
    if (evShowDetails && ev.detail) {{
      const rows = [];
      if (ev.detail.status) rows.push(`<div class="ev-detail-row"><span class="ev-detail-lbl">背景現況</span><span>${{escHtml(ev.detail.status)}}</span></div>`);
      if (ev.detail.involves) rows.push(`<div class="ev-detail-row"><span class="ev-detail-lbl lbl-inv">牽涉業務</span><span>${{escHtml(ev.detail.involves)}}</span></div>`);
      if (ev.detail.impact) rows.push(`<div class="ev-detail-row"><span class="ev-detail-lbl lbl-imp">估值影響</span><span>${{escHtml(ev.detail.impact)}}</span></div>`);
      if (rows.length) detailHtml = `<div class="ev-detail-box">${{rows.join('')}}</div>`;
    }}
    let resHtml = '';
    const evRes = pEventResultsMap[ev.id];
    if (evRes) {{
      const toneCls = 'tone-' + (evRes.tone || 'muted');
      const linksHtml = (evRes.links || []).length
        ? `<div class="ev-res-links">${{evRes.links.map(lk => `<a class="ev-res-link" href="${{escHtml(lk.url)}}" target="_blank" rel="noopener">📄 ${{escHtml(lk.label)}} ↗</a>`).join('')}}</div>`
        : '';
      resHtml = `<div class="ev-res-box ${{toneCls}}">
        <div class="ev-res-head">
          <span class="ev-res-badge">${{escHtml(evRes.badge || '自動查核')}}</span>
          <span class="ev-res-meta mono">${{escHtml(evRes.source || '')}}${{evRes.checked_at ? '・查核 ' + escHtml(evRes.checked_at) : ''}}</span>
        </div>
        <div>${{escHtml(evRes.summary || '')}}</div>
        ${{linksHtml}}
      </div>`;
    }}
    return `<article class="ev-card ${{cm.cls}}${{ev.is_holding ? ' is-holding' : ''}}">
      <div class="ev-top">
        <a class="r-tk mono" href="stocks/${{encodeURIComponent(ev.ticker)}}.html">${{escHtml(ev.ticker)}}</a>
        <span class="ev-co">${{escHtml(ev.company_name || ev.ticker)}}</span>
        ${{holdHtml}}
        ${{valHtml}}
        ${{priceHtml}}
        <div class="ev-top-right">
          ${{tierHtml}}
          ${{yfDiffHtml}}
          ${{noteHtml}}
          <span class="ev-cat ${{cm.cls}}">${{cm.label}}</span>
          ${{srcHtml}}
        </div>
      </div>
      ${{subHtml}}
      <div class="ev-text">${{escHtml(ev.event)}}</div>
      ${{detailHtml}}
      ${{resHtml}}
      <div class="ev-foot">
        <span class="mono">${{dateSub}}</span>
        <a class="radar-link" href="stocks/${{encodeURIComponent(ev.ticker)}}.html">開啟個股儀表板 →</a>
      </div>
    </article>`;
  }}
  function renderPortalEvents() {{
    const bodyEl = document.getElementById('portalEventsBody');
    const cntEl = document.getElementById('evShownCount');
    if (!bodyEl) return;
    if (!pEventsData || !Array.isArray(pEventsData.events)) {{
      bodyEl.innerHTML = '<div class="ev-empty">正在載入事件資料…</div>';
      return;
    }}
    const todayIso = getTaipeiTodayIso();
    const end7 = addDaysIso(todayIso, 7);
    const end14 = addDaysIso(todayIso, 14);
    const end30 = addDaysIso(todayIso, 30);
    const past7 = addDaysIso(todayIso, -7);

    let winStart = todayIso;
    let winEnd = end7;
    let rangeLabel = `未來 7 天（${{todayIso}} ～ ${{end7}}）`;
    if (evRange === '14D') {{ winEnd = end14; rangeLabel = `未來 14 天（${{todayIso}} ～ ${{end14}}）`; }}
    else if (evRange === '30D') {{ winEnd = end30; rangeLabel = `未來 30 天（${{todayIso}} ～ ${{end30}}）`; }}
    else if (evRange === 'ALL') {{ winEnd = '2099-12-31'; rangeLabel = `所有未來事件（${{todayIso}} 起）`; }}
    else if (evRange === 'PAST7') {{ winStart = past7; winEnd = addDaysIso(todayIso, -1); rangeLabel = `近 7 天已過（${{winStart}} ～ ${{winEnd}}）`; }}

    const q = (document.getElementById('qBox')?.value || '').trim().toLowerCase();
    const srcSel = document.getElementById('evSourceSel')?.value || 'ALL';

    const matchTimeExact = (ev) => {{
      const s = ev.window_start || ev.sort_date;
      const e = ev.window_end || ev.sort_date;
      return e >= winStart && s <= winEnd;
    }};
    const matchTimeFuzzy = (ev) => {{
      if (evRange === 'PAST7') return false;
      const s = ev.window_start || ev.sort_date;
      const e = ev.window_end || ev.sort_date;
      if (evRange === 'ALL') return e >= todayIso;
      return e >= winStart && s <= winEnd;
    }};

    const exactList = [];
    const fuzzyList = [];
    let hiddenByTier = 0;
    for (const ev of pEventsData.events) {{
      if (srcSel === 'report' && ev.source === 'yahoo') continue;
      if (srcSel === 'yahoo' && ev.source !== 'yahoo') continue;
      if (evCat !== 'ALL' && ev.category !== evCat) continue;
      const m = getStockLiveMeta(ev.ticker);
      if (evFocus === 'HOLD' && !ev.is_holding) continue;
      if (evFocus === 'BUYNEAR' && m.valKey !== 'BUY' && m.valKey !== 'NEAR') continue;
      if (q) {{
        const dt = ev.detail ? `${{ev.detail.title || ''}} ${{ev.detail.status || ''}} ${{ev.detail.involves || ''}}` : '';
        const hay = `${{ev.ticker}} ${{ev.company_name || ''}} ${{ev.company_subtitle || ''}} ${{ev.event || ''}} ${{dt}} ${{ev.date_raw || ''}}`.toLowerCase();
        if (!hay.includes(q)) continue;
      }}
      const inTime = ev.date_kind === 'exact' ? matchTimeExact(ev) : matchTimeFuzzy(ev);
      if (!inTime) continue;
      const tm = getEventTier(ev, m);
      if (evTier === 'A' && tm.tier !== 'A') {{ hiddenByTier++; continue; }}
      if (evTier === 'AB' && tm.tier === 'C') {{ hiddenByTier++; continue; }}
      if (ev.date_kind === 'exact') exactList.push(ev);
      else fuzzyList.push(ev);
    }}

    const combined = exactList.concat(fuzzyList);
    const holdCnt = combined.filter(e => e.is_holding).length;
    const buyNearCnt = combined.filter(e => {{
      const m = getStockLiveMeta(e.ticker);
      return m.valKey === 'BUY' || m.valKey === 'NEAR';
    }}).length;

    const elExact = document.getElementById('evStatExact');
    const elFuzzy = document.getElementById('evStatFuzzy');
    const elHold = document.getElementById('evStatHold');
    const elBuy = document.getElementById('evStatBuy');
    const elRangeSub = document.getElementById('evStatRangeSub');
    if (elExact) elExact.textContent = `${{exactList.length}} 筆`;
    if (elFuzzy) elFuzzy.textContent = `${{fuzzyList.length}} 筆`;
    if (elHold) elHold.textContent = `${{holdCnt}} 筆`;
    if (elBuy) elBuy.textContent = `${{buyNearCnt}} 筆`;
    if (elRangeSub) elRangeSub.textContent = rangeLabel;

    if (cntEl) {{
      const tierTxt = evTier === 'A' ? '🔴 甲級必看' : (evTier === 'AB' ? '🟡 甲＋乙級' : '全部等級');
      const hidTxt = hiddenByTier > 0 ? `（已折疊其餘 ${{hiddenByTier}} 筆）` : '';
      cntEl.textContent = `${{rangeLabel}}｜${{tierTxt}}：精確 ${{exactList.length}} 筆、區間 ${{fuzzyList.length}} 筆 ${{hidTxt}}`;
    }}

    let htmlParts = [];
    if (exactList.length) {{
      const groups = new Map();
      for (const ev of exactList) {{
        const k = ev.sort_date;
        if (!groups.has(k)) groups.set(k, []);
        groups.get(k).push(ev);
      }}
      const keys = Array.from(groups.keys()).sort((a, b) => evRange === 'PAST7' ? b.localeCompare(a) : a.localeCompare(b));
      for (const k of keys) {{
        const items = groups.get(k);
        const dh = fmtDayHeading(k, todayIso);
        htmlParts.push(`<section class="ev-day-group">
          <div class="ev-day-head">
            <span class="ev-day-date">${{escHtml(dh.label)}}</span>
            <span class="ev-day-pill ${{dh.pillCls}}">${{escHtml(dh.rel)}}</span>
            <span class="ev-day-cnt">${{items.length}} 筆事件</span>
          </div>
          <div class="ev-list">${{items.map(renderEventCardHtml).join('')}}</div>
        </section>`);
      }}
    }} else {{
      const quickBtn = evTier === 'A' && hiddenByTier > 0
        ? ` <button class="f-btn" style="margin-left:8px" onclick="setEvTier('AB')">查看「甲＋乙級」（+${{hiddenByTier}} 筆）</button>`
        : '';
      htmlParts.push(`<div class="ev-empty">這個篩選條件下目前沒有精確日期事件${{fuzzyList.length ? '（請看下方區間／預估提醒）' : '，可切換時間區間或放寬分級篩選'}}。${{quickBtn}}</div>`);
    }}

    if (fuzzyList.length) {{
      htmlParts.push(`<section class="ev-fuzzy-sec">
        <div class="ev-fuzzy-head">
          <div class="ev-fuzzy-title">🗓️ 區間／模糊日期提醒（涵蓋本查詢期間，共 ${{fuzzyList.length}} 筆）</div>
          <span style="font-size:12px;color:var(--text-muted)">研究報告標註為「上旬／中旬／月初」等非精確日，避免漏接</span>
        </div>
        <div class="ev-list">${{fuzzyList.map(renderEventCardHtml).join('')}}</div>
      </section>`);
    }}

    bodyEl.innerHTML = htmlParts.join('');
  }}
  async function loadPortalEvents() {{
    const badge = document.getElementById('portalEventsBadge');
    const updEl = document.getElementById('evUpdatedAt');
    const holdSub = document.getElementById('evStatHoldSub');
    try {{
      const [res, resOut] = await Promise.all([
        fetch('data/events.json?t=' + Date.now(), {{ cache: 'no-store' }}),
        fetch('data/event_results.json?t=' + Date.now(), {{ cache: 'no-store' }}).catch(() => null),
      ]);
      if (!res.ok) throw new Error('HTTP ' + res.status);
      pEventsData = await res.json();
      if (resOut && resOut.ok) {{
        try {{
          const rJson = await resOut.json();
          pEventResultsMap = rJson.results || {{}};
        }} catch (_e) {{ pEventResultsMap = {{}}; }}
      }}
      const todayIso = getTaipeiTodayIso();
      const end7 = addDaysIso(todayIso, 7);
      const exact7List = (pEventsData.events || []).filter(ev => ev.date_kind === 'exact' && (ev.window_end || ev.sort_date) >= todayIso && (ev.window_start || ev.sort_date) <= end7);
      const exact7 = exact7List.length;
      const tierA7 = exact7List.filter(ev => getEventTier(ev).tier === 'A').length;
      const fuzzy7 = (pEventsData.events || []).filter(ev => ev.date_kind === 'fuzzy' && (ev.window_end || ev.sort_date) >= todayIso && (ev.window_start || ev.sort_date) <= end7).length;
      if (badge) {{
        badge.textContent = `7天・甲${{tierA7}}`;
        badge.title = `未來 7 天甲級必看 ${{tierA7}} 筆（全等級精確事件 ${{exact7}} 筆${{fuzzy7 > 0 ? `，區間提醒 ${{fuzzy7}} 筆` : ''}}）`;
      }}
      if (updEl && pEventsData.updated_at) {{
        const st = pEventsData.stats || {{}};
        updEl.textContent = `事件同步：${{pEventsData.updated_at}}（報告 ${{st.report_events || 0}} 筆 ＋ Yahoo 補齊 ${{st.yahoo_added || 0}} 筆）`;
      }}
      if (holdSub && pEventsData.holdings) {{
        holdSub.textContent = `已同步 ${{pEventsData.holdings.length}} 檔（${{pEventsData.holdings_source || 'sec-radar'}}）`;
      }}
      if (curPortalTab === 'events') renderPortalEvents();
    }} catch (e) {{
      if (badge) badge.textContent = '!';
      const cntEl = document.getElementById('evShownCount');
      if (cntEl) cntEl.textContent = '事件資料載入失敗，請稍後重新整理。';
    }}
  }}

  updateModeCounts();
  loadPortalCardRadarBadges();
  loadPortalDailyReports(false);
  loadPortalUsDigest(false);
  loadPortalTechSignals();
  loadPortalEvents();

  // 平板／手機常駐分頁從背景喚醒、Safari bfcache 恢復、或網路重連時自動檢查更新
  document.addEventListener('visibilitychange', () => {{
    if (document.visibilityState === 'visible') maybeAutoSyncUsDigest();
  }});
  window.addEventListener('pageshow', e => {{
    if (e.persisted) maybeAutoSyncUsDigest();
  }});
  window.addEventListener('online', () => maybeAutoSyncUsDigest());
</script>
</body>
</html>
"""
    (REPO_ROOT / "index.html").write_text(index_html, encoding="utf-8")
    (REPO_ROOT / ".nojekyll").write_text("", encoding="utf-8")
    print(f"Rendered portal index: {REPO_ROOT / 'index.html'}")

def main():
    raw_args = sys.argv[1:]
    patrol_only = "--patrol-only" in raw_args
    target_tickers = [t.upper() for t in raw_args if not t.startswith("--")]
    existing_reg = []
    if REGISTRY_PATH.exists():
        existing_reg = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))

    if patrol_only:
        from build_weekly_patrol import render_weekly_patrol
        render_weekly_patrol()
        render_portal_index(existing_reg)
        return

    reg_map = {r["ticker"]: r for r in existing_reg}

    # Discover all tickers with overview JSONs so switcher is always complete
    all_ov_tickers = sorted(p.stem.upper() for p in OVERVIEWS_DIR.glob("*.json"))
    if not target_tickers:
        target_tickers = all_ov_tickers

    # Build lightweight list for switcher dropdown
    switcher_list = []
    for t in all_ov_tickers:
        ov_data = json.loads((OVERVIEWS_DIR / f"{t}.json").read_text(encoding="utf-8"))
        switcher_list.append({"ticker": t, "company_name": ov_data.get("company_name", t)})

    # Always re-render all pages when a new ticker is added so every stock's switcher stays up-to-date
    for t in all_ov_tickers:
        entry = render_stock_page(t, switcher_list)
        reg_map[t] = entry

    registry = sorted(reg_map.values(), key=lambda x: x.get("updated_at", ""), reverse=True)
    REGISTRY_PATH.parent.mkdir(parents=True, exist_ok=True)
    REGISTRY_PATH.write_text(json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8")
    render_portal_index(registry)
    try:
        from build_weekly_patrol import render_weekly_patrol
        render_weekly_patrol()
    except Exception as exc:
        print(f"[weekly-patrol] skipped: {exc}")
    try:
        import subprocess
        subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "update_events.py"), "--local-only"], check=False)
    except Exception as exc:
        print(f"[events] skipped: {exc}")

if __name__ == "__main__":
    main()
