r"""
每週自動同步網站腳本（供週一凌晨排程呼叫）：
1. git pull --rebase origin main（先與 GitHub Actions 最新價格／事件同步）
2. python scripts/build_portal.py（自動把電腦資料夾最新追蹤清單渲染進各股 HTML 與事件曆）
3. 檢查是否有實質變更；無變更則直接結束，有變更則自動 commit 並 git push origin main。
"""
from __future__ import annotations

import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(r"C:\Users\yomin\stock-reports")
TARGET_PATHS = ["data/events.json", "data/registry.json", "index.html", "weekly-patrol.html", "stocks/"]
TIMESTAMP_LINE_PATTERNS = (
    re.compile(r'^\s*"updated_at"\s*:\s*"[^"]*"\s*,?\s*$'),
    re.compile(r'最後更新時間'),
)


def is_timestamp_only_line(content: str) -> bool:
    return any(p.search(content) for p in TIMESTAMP_LINE_PATTERNS)


def has_substantive_changes() -> bool:
    # 1. 有未追蹤的新檔案（例如新增個股頁面）一律視為實質變動
    untracked = run(["git", "ls-files", "--others", "--exclude-standard", "--", *TARGET_PATHS])
    if any(ln.strip() for ln in untracked.stdout.splitlines()):
        return True

    # 2. 檢查已追蹤檔案的 diff，忽略純時間戳行（updated_at / 最後更新時間）
    diff_proc = run(["git", "diff", "-U0", "--", *TARGET_PATHS])
    for line in diff_proc.stdout.splitlines():
        if line.startswith(("+++ ", "--- ")):
            continue
        if line.startswith(("+", "-")):
            if not is_timestamp_only_line(line[1:]):
                return True
    return False


def run(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    print(f"$ {' '.join(cmd)}")
    proc = subprocess.run(cmd, cwd=REPO_ROOT, text=True, capture_output=True, encoding="utf-8", errors="replace")
    if proc.stdout.strip():
        print(proc.stdout.strip())
    if proc.stderr.strip():
        print(proc.stderr.strip(), file=sys.stderr)
    if check and proc.returncode != 0:
        raise SystemExit(proc.returncode)
    return proc


def main():
    run(["git", "pull", "--rebase", "--autostash", "origin", "main"])
    run([sys.executable, "-X", "utf8", str(REPO_ROOT / "scripts" / "build_portal.py")])

    st = run(["git", "status", "--porcelain", "--", *TARGET_PATHS])
    changed_lines = [ln.strip() for ln in st.stdout.splitlines() if ln.strip()]
    if not changed_lines:
        print("[OK] 網站已是最新，無任何檔案變動，不需推送。")
        return

    if not has_substantive_changes():
        print("[OK] 僅偵測到時間戳（updated_at／最後更新時間）變動，無實質內容更新；還原時間戳並略過推送。")
        run(["git", "checkout", "--", *TARGET_PATHS])
        return

    print(f"[INFO] 偵測到 {len(changed_lines)} 個檔案有實質更新，準備提交並推送至 GitHub Pages...")
    run(["git", "add", *TARGET_PATHS])

    diff_check = run(["git", "diff", "--cached", "--quiet"], check=False)
    if diff_check.returncode == 0:
        print("[OK] 暫存區無需提交的網頁變動，結束。")
        return

    today = datetime.now().strftime("%Y-%m-%d")
    run(["git", "commit", "-m", f"chore: weekly auto-sync portal & tracking lists ({today})"])
    run(["git", "push", "origin", "main"])
    print(f"[OK] 已完成每週自動同步並推送至 GitHub Pages（{today}）。")


if __name__ == "__main__":
    main()
